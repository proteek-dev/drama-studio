"""Speaks one line with Fish Audio S2 Pro: on a Mac with mlx-audio, on Windows with fish.py. Both read the same model files.

python speak.py "[angry] You again!" line1.wav
python speak.py "Hello." line2.wav --voice sample.wav --voice-text "What the sample says"
python speak.py "[elderly female voice] Come in, come in." new.wav --pitch 145-330
"""
import argparse
import os
import sys
import wave
from pathlib import Path

import numpy as np

TRIES = 4


def pitch(x, rate):
    """The usual height of a voice in hertz: the middle of all moments with a clear tone. 0 if there are none."""
    x = np.asarray(x, np.float32)
    step, size, near, far = rate // 100, rate // 25, rate // 600, rate // 60
    found = []
    for i in range(0, len(x) - size, step):
        w = x[i: i + size] - x[i: i + size].mean()
        f = np.fft.rfft(w, 2 * size)
        c = np.fft.irfft(f * f.conj())[:size] / (np.arange(size, 0, -1) / size)  # how alike the sound is to itself a little later
        if c[0] <= 0:
            continue
        c = c[: far + 1] / c[0]
        top = c[near:].max()
        k = near + int(np.argmax(c[near:] > 0.9 * top))  # the first good match: later ones are the same tone, counted twice
        while k < far and c[k + 1] > c[k]:
            k += 1
        found.append((np.sqrt((w * w).mean()), rate / k, top))
    loud = 0.3 * np.percentile([e for e, *_ in found], 90) if found else 0
    clear = [hz for e, hz, top in found if e > loud and top > 0.6]
    return float(np.median(clear)) if len(clear) > 10 else 0.0


def fitting(make, rate, wanted):
    """Has the line spoken again until the voice is as high as asked for ("160-330"), and returns the best try."""
    if not wanted:
        return make()
    low, high = map(float, wanted.split("-"))
    best = None
    for n in range(TRIES):
        sound = make()
        hz = pitch(sound, rate)
        off = max(low / hz, hz / high, 1) if hz else 9
        print(f"try {n + 1}: {hz:.0f} Hz, wanted {wanted}", flush=True)
        if best is None or off < best[0]:
            best = off, sound
        if off == 1:
            break
    return best[1]


def on_mac(a):
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    from mlx_audio.utils import load_audio

    model = load_model(Path(a.model))
    voice = load_audio(a.voice, model.sample_rate) if a.voice else None

    def make():
        parts = list(model.generate(text=a.text, ref_audio=voice, ref_text=a.voice_text))
        if not parts:
            raise SystemExit("The voice model returned no sound. Try the line again, or make it a little longer.")
        return np.array(mx.concatenate([r.audio for r in parts]).astype(mx.float32))
    return make, model.sample_rate


def with_torch(a):
    import av

    import fish

    voice = None
    if a.voice:
        with av.open(a.voice) as f:
            to = av.AudioResampler("fltp", "mono", fish.RATE)
            voice = np.concatenate([x.to_ndarray()[0] for frame in [*f.decode(audio=0), None] for x in to.resample(frame)])
    return lambda: fish.speak(a.text, a.model, voice, a.voice_text or ""), fish.RATE


def main():
    p = argparse.ArgumentParser()
    p.add_argument("text")
    p.add_argument("out")
    p.add_argument("--voice", help="recording of the voice to use, with that person's permission")
    p.add_argument("--voice-text", help="exact words spoken in the recording")
    p.add_argument("--pitch", help="how high a new voice should be, in hertz, such as 160-330")
    p.add_argument("--model", default=str(Path(__file__).resolve().parent.parent / "voice-model"))
    a = p.parse_args()
    mac = sys.platform == "darwin" and os.environ.get("STUDIO_VOICE") != "torch"  # that setting is for testing the Windows way on a Mac
    make, rate = (on_mac if mac else with_torch)(a)
    sound = fitting(make, rate, a.pitch)
    with wave.open(a.out, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    print(f"{a.out}: {len(sound) / rate:.1f}s")


if __name__ == "__main__":
    main()
