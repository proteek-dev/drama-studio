"""Joins an episode's or a title's shots into one video, with the voice lines on top.

A shot lasts as long as its clip, or longer if someone is still speaking. Until they finish, a quiet shot sways gently
back and forth over its last moments, as anime cycles hair and breathing. An action shot would look wrong in reverse,
so its last frame is held with a slow push in.
A shot that isn't rendered yet appears as its still panel.
"""
import json
import math
import sys
import wave
from fractions import Fraction

import av
import numpy as np
from PIL import Image, ImageFilter

import machine

FPS, RATE = 24, 48000
PER_FRAME = RATE // FPS
SIZES = {"9:16": (720, 1280), "3:4": (768, 1024), "1:1": (960, 960), "4:3": (1024, 768), "16:9": (1280, 720)}
LEAD, GAP, TAIL = 0.25, 0.2, 0.35  # seconds before, between and after voice lines


def sound(path):
    """The file's sound as stereo samples at RATE, or None if it has none."""
    with av.open(str(path)) as f:
        if not f.streams.audio:
            return None
        rs, out = av.AudioResampler("fltp", "stereo", RATE), []
        for frame in f.decode(audio=0):
            out += [x.to_ndarray() for x in rs.resample(frame)]
        out += [x.to_ndarray() for x in rs.resample(None)]
    return np.concatenate(out, axis=1).T.astype(np.float32) if out else None


def pictures(path):
    """Every frame of a clip, on the film's own frame rate."""
    with av.open(str(path)) as f:
        rate = float(f.streams.video[0].average_rate or FPS)
        frames = [x.to_image() for x in f.decode(video=0)]
    n = max(1, round(len(frames) * FPS / rate))
    return [frames[min(len(frames) - 1, int(k * rate / FPS))] for k in range(n)]


def place(im, size, zoom=1.0):
    """The whole picture inside the film's frame. If the shapes differ, a dark blurred copy fills the rest."""
    W, H = size
    w, h = im.size
    cw, ch = w / zoom, h / zoom
    box = ((w - cw) / 2, (h - ch) / 2, (w + cw) / 2, (h + ch) / 2)
    if abs(w / h / (W / H) - 1) < 0.04:  # close enough to fill: trim the sliver instead of adding bars
        k = min(cw / W, ch / H)
        box = ((w - W * k) / 2, (h - H * k) / 2, (w + W * k) / 2, (h + H * k) / 2)
        return im.resize(size, Image.LANCZOS, box=box)
    s = min(W / w, H / h)
    fg = im.resize((round(w * s), round(h * s)), Image.LANCZOS, box=box)
    k = min(w / W, h / H)
    bg = im.resize((W // 20, H // 20), Image.BILINEAR, box=((w - W * k) / 2, (h - H * k) / 2, (w + W * k) / 2, (h + H * k) / 2))
    bg = bg.filter(ImageFilter.GaussianBlur(3)).point(lambda v: v * 0.35).resize(size, Image.BICUBIC)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return bg


def quiet_end(frames):
    """How many frames back from the end the picture moves gently enough to be swayed back and forth. 0 if it doesn't."""
    size = (160, max(1, round(160 * frames[0].height / frames[0].width)))
    small = [np.asarray(f.convert("L").resize(size, Image.BOX), np.float32) for f in frames[-31:]]
    steps = [float(np.abs(b - a).mean()) for a, b in zip(small, small[1:])][::-1]
    n = next((i for i, d in enumerate(steps) if d > 5), len(steps))
    return n if n >= 10 and sum(steps[:n]) / n < 4 else 0


def voice_length(paths, waits=()):
    total = sum(waits)
    for p in paths:
        with wave.open(str(p)) as w:
            total += w.getnframes() / w.getframerate()
    return LEAD + total + GAP * (len(paths) - 1) + TAIL if paths else 0


def mix(own, voices, n, lips="old", waits=()):
    """The clip's own sound, turned down while someone speaks, with the voices on top.

    A clip drawn around its voice already has it, exactly on the lips, so it plays alone. If the lines changed since,
    the clip would say the old words, so only the new voice is heard."""
    out = np.zeros((n, 2), np.float32)
    if lips == "changed":
        own = None
    if own is not None:
        own = own[:n].copy()
        if lips == "match":
            own, voices = own * min(4.0, 0.85 / max(1e-4, float(np.abs(own).max()))), []
        k = min(len(own) // 2, RATE // 50)
        if k:
            ramp = np.linspace(0, 1, k, dtype=np.float32)[:, None]
            own[:k] *= ramp
            own[-k:] *= ramp[::-1]
        out[: len(own)] = own
    if voices:
        talk, gain, at = np.zeros_like(out), np.ones(n, np.float32), int(LEAD * RATE)
        for k, v in enumerate(voices):
            at += int(waits[k] * RATE) if k < len(waits) else 0
            v = v * min(4.0, 0.85 / max(1e-4, float(np.abs(v).max())))
            end = min(n, at + len(v))
            talk[at:end] += v[: end - at]
            gain[max(0, at - RATE // 10) : min(n, end + RATE // 10)] = 0.28
            at = end + int(GAP * RATE)
        soft = RATE // 10
        c = np.cumsum(np.concatenate([np.full(soft, gain[0]), gain, np.full(soft, gain[-1])]).astype(np.float64))
        out = out * ((c[2 * soft - 1 : 2 * soft - 1 + n] - np.concatenate([[0.0], c])[: n]) / (2 * soft))[:, None].astype(np.float32) + talk
    peak = float(np.abs(out).max()) if n else 0
    return out * (0.97 / peak) if peak > 0.97 else out


def join(shots, shape, out, tick=lambda done: None):
    """shots: [{"clip": path or None, "still": path or None, "frames": planned length, "voices": [paths], "waits": [seconds before each], "lips": see mix}].

    Returns each shot's start and end, and how long it ran past the end of its clip to let the voice finish."""
    size, marks, at = SIZES.get(shape, SIZES["9:16"]), [], 0
    with av.open(str(out), "w", format="mp4", options={"movflags": "+faststart"}) as f:
        f.metadata["comment"] = "AI-generated with MiniMax H3 and Fish Audio S2 Pro, in Drama Studio"
        vs = f.add_stream("libx264", rate=FPS, options={"crf": "20", "preset": "veryfast"})
        vs.width, vs.height, vs.pix_fmt = *size, "yuv420p"
        vs.codec_context.colorspace, vs.codec_context.color_range = 1, 1  # BT.709, the usual tags for HD
        vs.codec_context.color_primaries, vs.codec_context.color_trc = 1, 1
        au = f.add_stream("aac", rate=RATE, layout="stereo", bit_rate=192000)
        for i, s in enumerate(shots):
            tick(i)
            try:
                if s["clip"]:
                    frames, own = pictures(s["clip"]), sound(s["clip"])
                else:
                    with Image.open(s["still"]) as im:
                        frames, own = [im.convert("RGB")], None
                voices = [v for v in map(sound, s["voices"]) if v is not None]
            except (OSError, av.FFmpegError) as e:
                raise SystemExit(json.dumps({"error": f"Shot {i + 1} couldn't be read: {e}"}))
            n = max(len(frames) if s["clip"] else s["frames"], math.ceil(voice_length(s["voices"], s.get("waits", ())) * FPS))
            last = len(frames) - 1
            sway = quiet_end(frames) if n > len(frames) + FPS // 4 else 0
            for k in range(n):
                over = max(0, k - last)
                if sway:
                    pic = place(frames[min(k, last) - round(sway * (1 - math.cos(math.pi * over / (sway * 1.25))) / 2)], size)
                else:
                    pic = place(frames[min(k, last)], size, 1 + 0.018 * over / FPS)
                v = av.VideoFrame.from_image(pic).reformat(format="yuv420p", dst_colorspace="ITU709", dst_color_range="MPEG")
                v.pts, v.time_base = at + k, Fraction(1, FPS)
                f.mux(vs.encode(v))
            x = mix(own, voices, n * PER_FRAME, s.get("lips", "old"), s.get("waits", ()))
            a = av.AudioFrame.from_ndarray(np.ascontiguousarray(x.T), format="fltp", layout="stereo")
            a.sample_rate, a.pts, a.time_base = RATE, at * PER_FRAME, Fraction(1, RATE)
            f.mux(au.encode(a))
            marks.append({"start": round(at / FPS, 3), "end": round((at + n) / FPS, 3), "over": round((n - len(frames)) / FPS, 2) if s["clip"] else 0, "sway": bool(sway)})
            at += n
        f.mux(vs.encode(None))
        f.mux(au.encode(None))
    tick(len(shots))
    return marks


if __name__ == "__main__":
    machine.step_back()
    job = json.load(sys.stdin)
    print(json.dumps({"shots": join(job["shots"], job["shape"], job["out"], lambda n: print(json.dumps({"done": n}), flush=True))}), flush=True)
