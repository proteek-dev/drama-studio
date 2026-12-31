"""Local helper for the studio app: keeps the plan, runs one render at a time, reads the GPU.

Listens on 127.0.0.1 only. One WebSocket (/ws) carries everything as JSON:
  request  {"id": 1, "method": "put", "params": {...}}  ->  {"id": 1, "result": ...} or {"id": 1, "error": "..."}
  event    {"event": "job", "data": {...}}
"""
import asyncio
import base64
import collections
import hashlib
import io
import json
import math
import mimetypes
import os
import random
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import unicodedata
import uuid
import wave
from pathlib import Path

import aiohttp
import av
import numpy as np
from aiohttp import web
from PIL import Image, ImageOps

import choices
import command
import machine
import prereqs
import reader
import update
from film import GAP, LEAD, TAIL  # voices start at the same moments in a clip and in the joined film

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = Path(os.environ.get("STUDIO_DATA", HERE / "data")).resolve()
PORT = int(os.environ.get("STUDIO_PORT", 8210))
COMFY_PORT = int(os.environ.get("STUDIO_COMFY_PORT", 8288))  # not ComfyUI's usual 8188, so another ComfyUI on this computer is left alone
COMFY = f"http://127.0.0.1:{COMFY_PORT}"
PYTHON = str(machine.python())
COMFY_DIR = ROOT / "ComfyUI"
VOICE = ROOT / "voice-model"
SPEECH = ROOT / "speech-model"
DOWNLOADS = Path(os.environ.get("STUDIO_DOWNLOADS") or machine.downloads())
CLIENT = "studio-app"
OUR_LETTERS = ("en", "es", "pt", "fr", "de", "it", "id", "vi", "tr")  # languages that are written like English
MOTION_LORA = "H3_Anim2D_Motion_V1_768.safetensors"
KINDS = {"title", "episode", "character", "voice", "shot", "line"}
SIZES = {"draft": 0.1, "standard": 0.2, "large": 0.4}
LENGTHS = [17 * k + 5 for k in range(1, 13)]  # frame counts H3 can draw: 0.9 to 8.7 seconds
SHAPES = {"9:16": 9 / 16, "3:4": 3 / 4, "1:1": 1, "4:3": 4 / 3, "16:9": 16 / 9}
MOVEMENT = {  # how a shot is animated, in the words H3 was trained on
    "calm": "Quiet hand-drawn animation that never freezes: shoulders rise and fall with each breath, eyes blink and shift, hair and clothes flow in the wind, clouds and light drift behind.",
    "lively": "Expressive hand-drawn character animation with clear changes of pose, weight and follow-through in the hair and clothes.",
    "action": "Explosive hand-drawn fight animation: bodies lunge, twist and leap through big changes of pose, with smears, speed lines, white impact flashes and flying debris.",
}
ALPHABETS = {"HIRAGANA": "Japanese", "KATAKANA": "Japanese", "HANGUL": "Korean", "CJK": "Chinese", "DEVANAGARI": "Hindi", "CYRILLIC": "Russian", "ARABIC": "Arabic", "THAI": "Thai"}

STAGES = {
    "LoadImage": "Reading the panel", "CLIPLoaderGGUF": "Loading the prompt reader", "MiniMaxH3ImageToVideo": "Reading the panel and prompt",
    "UnetLoaderGGUF": "Loading H3", "LoraLoaderModelOnly": "Loading H3", "SamplerCustomAdvanced": "Drawing the frames",
    "VAEDecode": "Developing the picture", "VAEDecodeAudio": "Making the sound", "SaveVideo": "Saving the clip",
    "LoadVideo": "Reading the clip", "VAEEncodeTiled": "Reading the clip", "UNETLoader": "Loading SeedVR2",
    "KSampler": "Sharpening", "VAEDecodeTiled": "Developing the picture", "CreateVideo": "Saving the clip",
    "StudioReaderLoader": "Loading the picture reader", "TextGenerateV2": "Reading the picture",
}


RESERVED = r"con|prn|aux|nul|com\d|lpt\d"  # Windows doesn't allow files with these names


class Problem(Exception):
    """Something the person can act on; shown as it is."""


class Cancelled(Exception):
    pass


DRAWING = ("A single still black and white Japanese manga drawing. Crisp ink linework, screentone shading, high contrast, dynamic composition, professional manga art. "
           "Monochrome. No text, no letters, no speech bubbles. ")
YOUNG = r"child(ren)?|kids?|minors?|under-?age|toddlers?|bab(y|ies)|infants?|pre-?teens?|teens?|teenage\w*|school ?(girl|boy)s?|lolis?|shotas?|(1[0-7]|[1-9])[ -]years?[ -]old"
SEXUAL = r"nud(e|ity)|naked|nsfw|sex(ual\w*|y)?|porn\w*|hentai|ecchi|erotic\w*|topless|undress\w*|genital\w*|breasts?|lingerie"


def allowed_words(*texts):
    """The models' licences forbid harming minors, and so does this app."""
    words = " ".join(t for t in texts if t)
    if re.search(rf"\b({YOUNG})\b", words, re.I) and re.search(rf"\b({SEXUAL})\b", words, re.I):
        raise Problem("Drama Studio doesn't make sexual pictures or lines that involve anyone young. Change the words and try again.")


def has_colour(im):
    return np.asarray(im.convert("RGB").resize((64, 64)).convert("HSV"))[..., 1].mean() > 30


def slug(s, fallback):
    name = re.sub(r"[^A-Za-z0-9]+", "-", s or "").strip("-").lower()[:40] or fallback
    return name + "-1" if re.fullmatch(RESERVED, name) else name


def rel(p):
    return Path(p).resolve().relative_to(ROOT).as_posix()


class Studio:
    def __init__(self):
        for d in ("panels", "voices", "lines", "posters", "films", "uploads"):
            (DATA / d).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DATA / "studio.db")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            "create table if not exists items(id text primary key, kind text, parent text, pos real, data text, deleted int default 0);"
            "create table if not exists jobs(id text primary key, kind text, target text, state text, pos real, info text);"
            "create table if not exists meta(k text primary key, v text);"
        )
        self.leaving = False
        self.clear_leftovers()
        for r in self.db.execute("select id, data from items where kind='line' and data like '%\"audio\"%'").fetchall():
            d = json.loads(r["data"])
            if not d.get("secs") and d.get("audio") and (ROOT / d["audio"]).is_file():
                with av.open(str(ROOT / d["audio"])) as f:
                    d["secs"] = round(float(f.duration or 0) / av.time_base, 2)
                self.db.execute("update items set data=? where id=?", (json.dumps(d), r["id"]))
        self.db.commit()
        for f in (DATA / "films").glob("*.part.mp4"):  # a film that was cut off when the helper last stopped
            f.unlink()
        wanted = " ".join(r["info"] for r in self.db.execute("select info from jobs where kind='read' and (state in ('queued','running') or state='failed' and json_extract(info,'$.cleared') is null)"))
        for f in (DATA / "uploads").iterdir():  # pictures that were read, or whose reading was called off
            if f.stem not in wanted:
                f.unlink(missing_ok=True)
        self.films = {}  # being made now: item id -> {"done": shots, "of": shots}
        self.making = {}
        self.film_turn = asyncio.Semaphore(1)
        self.saved = set()
        self.sockets = set()
        self.sys = collections.deque(maxlen=300)
        self.apps = []
        self.comfy = {"up": False, "starting": False, "other": 0}
        self.preview = None
        self.wake = asyncio.Event()
        self.current = None
        self.graph = {}
        self.proc = None
        self.cancel_now = False
        self.finished = {}
        self.steps = []
        self.asked = set()
        self.ear, self.ear_turn, self.ear_used = None, asyncio.Lock(), 0  # the program that writes down what is said
        self.since = time.time()
        self.updates, self.installing = update.Updates(), None
        self.hold = False  # an update is waiting its turn: no next job is started
        self.calls, self.answers = 0, []  # requests being worked on, and what the windows said when asked whether they can close

    # ---- storage -------------------------------------------------------
    def item(self, id, deleted=False):
        r = self.db.execute("select * from items where id=?", (id,)).fetchone()
        if not r or (r["deleted"] and not deleted):
            raise Problem("That item no longer exists.")
        return self.row(r)

    @staticmethod
    def row(r):
        return {"id": r["id"], "kind": r["kind"], "parent": r["parent"], "pos": r["pos"], "deleted": bool(r["deleted"]), **{"data": json.loads(r["data"])}}

    def children(self, parent, kind):
        return [self.row(r) for r in self.db.execute("select * from items where parent=? and kind=? and deleted=0 order by pos", (parent, kind))]

    def patch(self, id, data):
        it = self.item(id, deleted=True)
        it["data"].update(data)
        self.db.execute("update items set data=? where id=?", (json.dumps(it["data"]), id))
        self.db.commit()
        self.emit("item", it)
        return it

    def job(self, id):
        r = self.db.execute("select * from jobs where id=?", (id,)).fetchone()
        if not r:
            raise Problem("That job no longer exists.")
        return self.jobrow(r)

    @staticmethod
    def jobrow(r):
        return {"id": r["id"], "kind": r["kind"], "target": r["target"], "state": r["state"], "pos": r["pos"], **json.loads(r["info"])}

    def save_job(self, j, **change):
        j.update(change)
        info = {k: v for k, v in j.items() if k not in ("id", "kind", "target", "state", "pos")}
        self.db.execute("insert or replace into jobs values(?,?,?,?,?,?)", (j["id"], j["kind"], j["target"], j["state"], j["pos"], json.dumps(info)))
        self.db.commit()
        self.emit("job", j)
        return j

    def paused(self):
        r = self.db.execute("select v from meta where k='paused'").fetchone()
        return bool(r and r["v"] == "1")

    def emit(self, event, data):
        msg = json.dumps({"event": event, "data": data})
        for ws in list(self.sockets):
            ws.queue.put_nowait(msg)

    # ---- requests from the app ------------------------------------------
    async def rpc_state(self):
        return {
            "items": [self.row(r) for r in self.db.execute("select * from items where deleted=0 order by pos")],
            "jobs": [self.jobrow(r) for r in self.db.execute("select * from jobs where state in ('queued','running') or rowid in (select rowid from jobs order by rowid desc limit 80) order by pos")],
            "sys": list(self.sys), "apps": self.apps, "comfy": self.comfy, "paused": self.paused(), "preview": self.preview, "films": self.films, "root": str(ROOT), "choices": choices.PAGE,
            "update": self.updates.view(), "code": prereqs.CODE, "since": self.since,
            "os": {"kind": machine.KIND, "files": machine.FILES, "comfy": COMFY, "home": prereqs.LIST.get("home", ""), "keys": "⌘Q" if machine.MAC else "Alt+F4"},
        }

    async def rpc_add(self, kind, parent=None, data=None):
        if kind not in KINDS:
            raise Problem("Unknown kind of item.")
        last = self.db.execute("select max(pos) m from items where kind=? and parent is ?", (kind, parent)).fetchone()["m"] or 0
        id = uuid.uuid4().hex[:12]
        self.db.execute("insert into items values(?,?,?,?,?,0)", (id, kind, parent, last + 1, json.dumps(data or {})))
        self.db.commit()
        it = self.item(id)
        self.emit("item", it)
        return it

    async def rpc_put(self, id, data):
        return self.patch(id, data)

    def under(self, id, mark):
        """The item and everything inside it, as far as it carries the same removed mark (0 = not removed)."""
        q = ("with recursive t(id) as (select id from items where id=?1 and deleted=?2 union "
             "select i.id from items i join t on i.parent=t.id where i.deleted=?2) select id from t")
        return [r["id"] for r in self.db.execute(q, (id, mark))]

    async def rpc_remove(self, id, restore=False):
        old = self.db.execute("select deleted from items where id=?", (id,)).fetchone()
        if not old:
            raise Problem("That item no longer exists.")
        if bool(old["deleted"]) != restore:
            return self.item(id, deleted=True)
        # one mark per removal, so Undo brings back exactly what that removal took
        mark = old["deleted"] if restore else time.time_ns() // 1000
        ids = self.under(id, old["deleted"])
        self.db.executemany("update items set deleted=? where id=?", [(0 if restore else mark, x) for x in ids])
        self.db.commit()
        for x in ids:
            self.emit("item", self.item(x, deleted=True))
            for r in self.db.execute("select * from jobs where target=? and state=?", (x, "cancelled" if restore else "queued")).fetchall():
                j = self.jobrow(r)
                if not restore:
                    self.save_job(j, state="cancelled", removed=mark)
                elif j.get("removed") == mark:
                    self.save_job(j, state="queued", removed=None)
        self.wake.set()
        return self.item(id, deleted=True)

    def clear_leftovers(self):
        """Earlier versions removed a title or episode but left what was inside it, and its queued renders."""
        while self.db.execute("update items set deleted=(select p.deleted from items p where p.id=items.parent) "
                              "where deleted=0 and parent in (select id from items where deleted!=0)").rowcount:
            pass
        self.db.execute("update jobs set state='cancelled' where state='queued' and target in (select id from items where deleted!=0)")
        self.db.commit()

    async def rpc_move(self, id, by):
        it = self.item(id)
        sib = self.children(it["parent"], it["kind"])
        i = next(n for n, s in enumerate(sib) if s["id"] == id)
        k = i + (1 if by > 0 else -1)
        if 0 <= k < len(sib):
            for a, pos in ((sib[i], sib[k]["pos"]), (sib[k], sib[i]["pos"])):
                self.db.execute("update items set pos=? where id=?", (pos, a["id"]))
            self.db.commit()
            self.emit("item", self.item(sib[i]["id"]))
            self.emit("item", self.item(sib[k]["id"]))

    @staticmethod
    def picture(b64):
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(base64.b64decode(b64))))
            im.load()
        except Exception:
            raise Problem("That file couldn't be opened as an image. Try a PNG or JPEG.")
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        return im.convert("RGB")

    async def rpc_image(self, id, b64):
        self.item(id)
        return self.keep_picture(id, self.picture(b64))

    def keep_picture(self, id, im):
        """Saves a picture as the panel of a shot or the portrait of a character."""
        im = im.copy()
        im.thumbnail((2000, 2000))
        name = f"{id}-{int(time.time() * 1000)}"
        full, small = DATA / "panels" / f"{name}.png", DATA / "panels" / f"{name}.jpg"
        im.save(full)
        size = im.size
        im.thumbnail((720, 720))
        im.save(small, quality=88)
        return self.patch(id, {"image": rel(full), "thumb": rel(small), "ratio": round(size[0] / size[1], 4)})

    async def rpc_recording(self, id, b64):
        self.item(id)
        out = DATA / "voices" / f"{id}-{int(time.time())}.wav"
        try:
            sound = await asyncio.to_thread(self.samples, b64, 44100)
        except Exception:
            raise Problem("That recording couldn't be read. Try a WAV, MP3 or M4A file.")
        with wave.open(str(out), "wb") as f:
            f.setparams((1, 2, 44100, 0, "NONE", ""))
            f.writeframes(sound)
        return self.patch(id, {"audio": rel(out), "from": "recording"})

    @staticmethod
    def samples(b64, rate):
        """A recording as plain 16-bit sound with one channel."""
        with av.open(io.BytesIO(base64.b64decode(b64))) as src:
            to = av.AudioResampler("s16", "mono", rate)
            return b"".join(g.to_ndarray().astype("<i2").tobytes() for f in [*src.decode(audio=0), None] for g in to.resample(f))

    # ---- voice commands ---------------------------------------------------
    async def rpc_listen(self, b64=None, here=None, language="en", dictate=False):
        """Writes down what was said. Without a recording it only gets ready, which takes a few seconds: the page asks for that when someone starts to speak."""
        async with self.ear_turn:
            if not self.ear or self.ear.returncode is not None:
                if lost := prereqs.missing("speech"):
                    raise Problem(f"Part of the setup is missing ({lost[0]}). Open About and press Check and repair prerequisites.")
                self.ear = await asyncio.create_subprocess_exec(PYTHON, "-W", "ignore", str(HERE / "listen.py"), str(SPEECH), cwd=ROOT, env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"},
                                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, **machine.SILENT)
                if not await self.ear.stdout.readline():
                    raise Problem("The speech recognition didn't start. Close other apps to free memory, then try again.")
            self.ear_used = time.time()
            if b64 is None:
                return None
            try:
                sound = await asyncio.to_thread(self.samples, b64, 16000)
            except Exception:
                raise Problem("That recording couldn't be read. Try again.")
            ask = {"bytes": len(sound), "language": language or None, "hints": self.hints(here or {}, dictate, language)}
            self.ear.stdin.write(json.dumps(ask).encode() + b"\n" + sound)
            try:
                await self.ear.stdin.drain()
                answer = json.loads(await self.ear.stdout.readline() or b'{"error": "it stopped"}')
            except (ConnectionError, ValueError):
                answer = {"error": "it stopped"}
            self.ear_used = time.time()
            if "error" in answer:
                self.deaf()
                raise Problem(f"The speech recognition couldn't do that: {answer['error']}. Try again.")
            return answer["text"]

    def deaf(self):
        """Closes the speech recognition and gives its memory back."""
        if self.ear and self.ear.returncode is None:
            self.ear.terminate()
        self.ear = None

    def hints(self, here, dictate, language="en"):
        """Names it should know, and how commands sound. Whisper takes them as what was said just before, so names in our letters would confuse it in Hindi or Japanese."""
        it = here.get("id") and self.exists(here["id"]) and self.item(here["id"])
        while it and it["parent"] and self.exists(it["parent"]):
            it = self.item(it["parent"])
        names = [c["data"].get("name") for c in (self.children(it["id"], "character") if it and it["kind"] == "title" else [])]
        if not dictate:
            rows = self.db.execute("select data from items where deleted=0 and (kind='title' or kind='voice' and ? or kind='episode' and parent=?) order by pos limit 30", (here.get("view") == "voices", it["id"] if it else "")).fetchall()
            names += [json.loads(r["data"]).get("name") for r in rows]
        names = ", ".join(dict.fromkeys(n.strip() for n in names if n and n.strip() and (language in OUR_LETTERS or not n.isascii())))[:300]
        return " ".join(x for x in (names and f"{names}.", "" if dictate else "Open shot 3. Next episode. Render this shot. Add a line. Set the mood to angry. Make a raspy, husky voice.") if x)

    async def rpc_command(self, text, here):
        """What the page should do for these words: steps, a description to plan from, or why it isn't clear."""
        return command.understand(str(text)[:2000], here, [self.row(r) for r in self.db.execute("select * from items where deleted=0")])

    async def rpc_media(self, path, at=None, size=2**20):
        p = (ROOT / path).resolve()
        if not any(p.is_relative_to(d) for d in (DATA, HERE / "demo", COMFY_DIR / "output")) or not p.is_file():
            raise Problem("That file is missing.")
        if at is not None:  # one piece of a big file
            def piece():
                with open(p, "rb") as f:
                    f.seek(at)
                    return f.read(size)
            return {"total": p.stat().st_size, "b64": base64.b64encode(await asyncio.to_thread(piece)).decode()}
        return {"type": mimetypes.guess_type(p.name)[0] or "application/octet-stream", "b64": base64.b64encode(await asyncio.to_thread(p.read_bytes)).decode()}

    async def rpc_reveal(self, path):
        p = (ROOT / path).resolve()
        if not (p.is_relative_to(ROOT) or p in self.saved) or not p.exists():
            raise Problem("That file is missing. It may have been moved.")
        machine.reveal(p)

    # ---- whole episodes and titles as one video ------------------------------
    def film_plan(self, id):
        """What goes into the film of an episode or a title, in story order."""
        it = self.item(id)
        if it["kind"] not in ("episode", "title"):
            raise Problem("Only an episode or a whole title can be played together.")
        eps = [it] if it["kind"] == "episode" else self.children(id, "episode")
        here = lambda f: str(ROOT / f) if f and (ROOT / f).is_file() else None
        shots, names, left_out, silent = [], [], 0, 0
        for e in eps:
            for s in self.children(e["id"], "shot"):
                d = s["data"]
                clips = d.get("clips") or []
                take = next((c for c in clips if c["id"] == d.get("pick")), clips[-1] if clips else {})
                clip, still = here(take.get("file")), here(d.get("image"))
                if not clip and not still:
                    left_out += 1
                    continue
                voices, waits = [], []
                for ln in self.children(s["id"], "line"):
                    if not (ln["data"].get("text") or "").strip():
                        continue
                    if v := here(ln["data"].get("audio")):
                        voices.append(v)
                        waits.append(self.wait(ln["data"]))
                    else:
                        silent += 1
                said = [x["file"] for x in take.get("said") or []] if clip else []
                lips = "none" if not clip or not (said or voices) else "match" if said == [rel(v) for v in voices] else "changed" if said else "old"
                shots.append({"clip": clip, "still": still, "frames": 0 if clip else int(d.get("frames") or 73), "voices": voices, "waits": waits, "lips": lips})
                names.append({"id": s["id"], "episode": e["id"], "still": not clip, "lips": lips})
        title = it if it["kind"] == "title" else self.item(it["parent"], deleted=True)
        return title["data"].get("shape") or "9:16", shots, names, {"leftOut": left_out, "silent": silent}

    async def rpc_film(self, id):
        """Joins the shots into one video. A film that hasn't changed since last time is ready at once."""
        shape, shots, names, notes = self.film_plan(id)
        if not shots:
            raise Problem("There is nothing to play yet. Add a panel or render a shot first.")
        code = HERE / "film.py"
        files = [f for s in shots for f in (s["clip"] or s["still"], *s["voices"])]
        key = hashlib.sha1(json.dumps([shape, shots, [os.stat(f).st_mtime_ns for f in (*files, code)]]).encode()).hexdigest()[:12]
        out = DATA / "films" / f"{id}-{key}.mp4"
        if not out.exists():
            if out.name not in self.making:
                self.making[out.name] = asyncio.create_task(self.make_film(id, shape, shots, out))
                self.making[out.name].add_done_callback(lambda _: self.making.pop(out.name, None))
            await asyncio.shield(self.making[out.name])
        marks = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        return {"file": rel(out), "size": out.stat().st_size, "length": marks[-1]["end"], "shots": [{**n, **m} for n, m in zip(names, marks)], **notes}

    async def make_film(self, id, shape, shots, out):
        part = out.with_suffix(".part.mp4")
        tell = lambda n: (self.films.update({id: {"done": n, "of": len(shots)}}), self.emit("film", {"id": id, **self.films[id]}))
        tell(0)
        try:
            async with self.film_turn:
                p = await asyncio.create_subprocess_exec(
                    PYTHON, "-B", "-W", "ignore", str(HERE / "film.py"),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, limit=2**24, **machine.SILENT)
                p.stdin.write(json.dumps({"shape": shape, "shots": shots, "out": str(part)}).encode())
                p.stdin.close()
                last, marks = "", None
                async for raw in p.stdout:
                    last = raw.decode(errors="replace").strip() or last
                    m = json.loads(last) if last.startswith("{") else {}
                    if "done" in m:
                        tell(m["done"])
                    marks = m.get("shots", marks)
                if await p.wait() or not marks:
                    raise Problem(json.loads(last)["error"] if last.startswith('{"error"') else f"The shots couldn't be joined: {last[:240] or 'no details'}")
            out.with_suffix(".json").write_text(json.dumps(marks), encoding="utf-8")
            part.replace(out)
            for old in (DATA / "films").glob(f"{id}-*"):  # earlier versions of this film
                if old.stem != out.stem:
                    try:
                        old.unlink()
                    except OSError:  # Windows keeps a file that is still being read
                        pass
        finally:
            part.unlink(missing_ok=True)
            self.films.pop(id, None)
            self.emit("film", {"id": id})

    async def rpc_film_save(self, id):
        """Puts a copy of the film in Downloads. Never replaces a file that is already there."""
        film = await self.rpc_film(id)
        it = self.item(id)
        name = it["data"].get("name") or "Untitled"
        if it["kind"] == "episode":
            n = 1 + next(i for i, e in enumerate(self.children(it["parent"], "episode")) if e["id"] == id)
            name = f"{self.item(it['parent'])['data'].get('name') or 'Untitled'}, episode {n}" + (f", {name}" if it["data"].get("name") else "")
        name = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name)).strip(" .")[:120] or "Untitled"
        if re.fullmatch(RESERVED, name, re.I):
            name += " (video)"

        def copy():
            for n in range(1, 1000):
                to = DOWNLOADS / (f"{name}.mp4" if n == 1 else f"{name} {n}.mp4")
                try:
                    f = open(to, "xb")
                except FileExistsError:
                    continue
                try:
                    with f, open(ROOT / film["file"], "rb") as src:
                        shutil.copyfileobj(src, f, 2**20)
                    return to
                except OSError:
                    to.unlink()  # half a video is no use
                    raise
        try:
            to = await asyncio.to_thread(copy)
        except OSError as e:
            raise Problem(f"The video couldn't be saved to Downloads ({e.strerror}). " + (
                "Allow it in System Settings, Privacy & Security, Files and Folders." if machine.MAC else "If Windows Security blocked it, allow Drama Studio under Controlled folder access."))
        self.saved.add(to.resolve())
        return {"name": to.name, "path": str(to)}

    async def rpc_demo(self):
        """Adds the demo title, or returns the one that is already there. Its voices and panels are made here, by this computer: nothing a model made is shipped with the app."""
        rows = [self.row(r) for r in self.db.execute("select * from items where kind in ('title','voice') and deleted=0")]
        demo = [r for r in rows if r["data"].get("demo")]
        title = next((r for r in demo if r["kind"] == "title"), None)
        if title:
            return title
        try:
            plan = json.loads((HERE / "demo" / "demo.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise Problem("The demo's story is missing from studio/demo. Download Drama Studio again to get it back.")
        made, who, voices, lines, shots = [], {}, [], [], []
        try:
            title = await self.rpc_add("title", data={**plan["title"], "demo": True})
            made.append(title["id"])
            for c in plan["characters"]:
                v = next((r for r in demo if r["kind"] == "voice" and r["data"].get("name") == c["voice"]["name"]), None)
                if not v:
                    v = await self.rpc_add("voice", data={**c["voice"], "demo": True})
                    made.append(v["id"])
                if not v["data"].get("audio"):
                    voices.append(v["id"])
                who[c["key"]] = (await self.rpc_add("character", title["id"], {k: c[k] for k in ("name", "look", "colours", "notes")} | {"voice": v["id"]}))["id"]
            for e in plan["episodes"]:
                ep = await self.rpc_add("episode", title["id"], {k: e[k] for k in ("name", "synopsis")})
                for s in e["shots"]:
                    sh = await self.rpc_add("shot", ep["id"], {k: s[k] for k in ("name", "prompt", "camera", "sound", "motion", "frames", "light", "draw", "drawSeed", "drawSize", "ratio")}
                                            | {"characters": [who[k] for k in s["who"]], "size": "standard"} | ({"portrait": who[s["portrait"]]} if s.get("portrait") else {}))
                    shots.append(sh["id"])
                    for ln in s.get("lines", []):
                        lines.append((await self.rpc_add("line", sh["id"], {"character": who[ln["who"]], **{k: ln[k] for k in ("mood", "text", "wait") if k in ln}}))["id"])
        except Exception:
            for x in made:
                await self.rpc_remove(x)
            raise
        for x in voices:
            await self.rpc_sample(x)
        for x in lines:  # queued straight away: their voices are made just before
            self.queue("line", x, label=self.label(self.item(self.item(x)["parent"]))[0], where="Voice line")
        for x in shots:
            await self.rpc_draw(x)
        return title

    # ---- a plan from pictures ----------------------------------------------
    async def rpc_upload(self, b64):
        """Takes in one picture that will be read. The answer is the name to give to rpc_read."""
        im = self.picture(b64)
        if min(im.size) < 64:
            raise Problem("That picture is too small to read. Use one that is at least a few hundred pixels wide.")
        k = min(1, 3000 / min(im.size), 16000 / max(im.size))
        if k < 1:
            im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        name = uuid.uuid4().hex[:12]
        await asyncio.to_thread(im.save, DATA / "uploads" / f"{name}.png", compress_level=1)
        im.thumbnail((720, 720))
        im.save(DATA / "uploads" / f"{name}.jpg", quality=88)
        return name

    async def rpc_read(self, pictures, into=""):
        """Reads uploaded pictures and plans from them. into: a title, "new" for a new one, or nothing to let the characters decide."""
        files = [DATA / "uploads" / f"{p}.png" for p in pictures if re.fullmatch(r"[0-9a-f]{12}", str(p))]
        if not files or len(files) != len(pictures) or not all(f.is_file() for f in files):
            raise Problem("Those pictures are no longer here. Add them again.")
        if len(files) > reader.MAX_PICTURES:
            raise Problem(f"Add up to {reader.MAX_PICTURES} pictures at a time.")
        if into and into != "new":
            self.item(into)
        with Image.open(files[0].with_suffix(".jpg")) as im:
            w, h = im.size
        n = len(files)
        j = self.queue("read", pictures[0], label="Your picture" if n == 1 else f"Your {n} pictures", where="From pictures", pictures=pictures, into=into, w=w, h=h, poster=rel(files[0].with_suffix(".jpg")), usual=100 * n)
        return self.soon(j)

    def soon(self, j):
        """Someone is waiting for this, and it is short: it goes before the renders in the queue, after others of its kind."""
        waiting = [r["pos"] for r in self.db.execute("select pos from jobs where state='queued' and id!=? order by pos", (j["id"],))]
        reads = [r["pos"] for r in self.db.execute("select pos from jobs where state='queued' and kind in ('read','tell') and id!=?", (j["id"],))]
        if waiting and j["state"] == "queued":
            after = max(reads, default=waiting[0] - 1)
            self.save_job(j, pos=(after + next((p for p in waiting if p > after), after + 1)) / 2)
        return j

    async def ask(self, j, questions):
        """Puts questions about pictures to the picture model, all in one go so it is loaded once. An answer that can't be used is asked for once more; after that it is None.
        A question: {"stage": shown meanwhile, "words", "pictures", "check": turns the answer into what is needed or raises reader.Unreadable}"""
        out = [None] * len(questions)
        for again in (False, True):
            if self.cancel_now:
                raise Cancelled()
            todo = [i for i, a in enumerate(out) if a is None]
            if not todo:
                break
            g = {"1": {"class_type": "StudioReaderLoader", "inputs": {"name": reader.MODEL}, "_meta": {"stage": "Loading the planner" if j["kind"] == "tell" else STAGES["StudioReaderLoader"]}}}
            for i in todo:
                q = questions[i]
                ask = {"clip": ["1", 0], "prompt": q["words"], "system_prompt": q.get("rules", reader.RULES), "max_length": reader.LONGEST, "thinking": False, "use_default_template": True, "mtp": "auto", "sampling_mode": "off"}
                if again:
                    ask |= {"sampling_mode": "on", "sampling_mode.temperature": 0.6, "sampling_mode.top_k": 20, "sampling_mode.top_p": 0.9, "sampling_mode.min_p": 0.0,
                            "sampling_mode.repetition_penalty": 1.05, "sampling_mode.presence_penalty": 0.0, "sampling_mode.seed": random.randrange(2**32)}
                for k, im in enumerate(q["pictures"], 1):
                    file = f"studio_{j['id']}.{i}-{k}.png"
                    await asyncio.to_thread(im.save, COMFY_DIR / "input" / file)
                    g[f"p{i}-{k}"] = {"class_type": "LoadImage", "inputs": {"image": file}, "_meta": {"stage": None}}
                    ask[f"images.image{k}"] = [f"p{i}-{k}", 0]
                g[f"q{i}"] = {"class_type": "TextGenerateV2", "inputs": ask, "_meta": {"stage": q["stage"]}}
                g[f"a{i}"] = {"class_type": "PreviewAny", "inputs": {"source": [f"q{i}", 0]}}
            said = await self.comfy_run(j, g, "words")
            for i in todo:
                try:
                    out[i] = questions[i]["check"](said.get(f"a{i}", ""))
                except reader.Unreadable:
                    print(f"an answer could not be used: {said.get(f'a{i}', '')[:400]!r}", flush=True)
        return out

    def familiar(self, into):
        """Characters that may turn up in the pictures: those of the chosen title, or else the ones added last anywhere."""
        if into == "new":
            return {}
        rows = self.children(into, "character") if into else [self.row(r) for r in self.db.execute("select * from items where kind='character' and deleted=0 order by rowid desc limit 12")]
        rows = [c for c in rows if self.exists(c["parent"]) and (c["data"].get("name") or c["data"].get("look"))]
        return {f"K{n}": c for n, c in enumerate(rows[:12], 1)}

    async def do_read(self, j, _):
        """One look at each whole picture for the story and the people, then one look at each panel for its shot. Nothing is added to the plan before everything has been read."""
        known = self.familiar(j.get("into"))
        cast, story, shots, sheets, posed, skipped = {}, {}, [], [], set(), 0
        many = len(j["pictures"]) > 1
        for n, name in enumerate(j["pictures"], 1):
            with Image.open(DATA / "uploads" / f"{name}.png") as f:
                im = f.convert("RGB")
            nth = f" {n} of {len(j['pictures'])}" if many else ""
            old = [(k, c["data"].get("name") or "", c["data"].get("look") or "", self.portrait_of(c)) for k, c in known.items()]
            old += [(c["key"], c["name"], c["look"], c.get("face")) for c in cast.values() if c["key"] not in known]
            faces = [k for k in old if k[3]][:reader.MAX_FACES]
            old = [(*k[:3], k in faces) for k in old]
            view, true = reader.whole(im)
            found, = await self.ask(j, [{"stage": f"Looking at picture{nth}" if many else "Looking at the whole picture", "words": reader.ask_overview(old), "pictures": [view, *(reader.smaller(k[3], 384) for k in faces)],
                                         "check": lambda a: reader.overview(a, {k[0] for k in old}, im.size if true else None, sum(1 for c in cast if c[0] == "C"))}])
            if not found:
                raise Problem("This picture couldn't be read. Try again, or use a larger or clearer copy of it.")
            allowed_words(json.dumps({k: v for k, v in found.items() if k != "kind"}, ensure_ascii=False))
            panels = await asyncio.to_thread(reader.panels, im)
            for c in found["cast"]:
                box = c.pop("box")
                had = cast.get(c["key"])
                before = had["name"] if had else known[c["key"]]["data"].get("name") if c["key"] in known else ""
                if before and (reader.described(c["name"]) or not reader.described(before) and found["kind"] != "sheet"):
                    c["name"] = before  # someone keeps their name, unless it was only a description until now
                if had:
                    had["name"] = c["name"]
                if not had or found["kind"] == "sheet":  # a sheet knows best what someone looks like and is called
                    cast[c["key"]] = (had or {}) | {k: v for k, v in c.items() if v or not had}
                    if box:
                        cast[c["key"]]["face"] = reader.portrait(im, box, panels)
                        posed |= {c["key"]} if found["kind"] == "sheet" else set()
            for k in ("title", "logline", "episode", "synopsis"):
                story[k] = story.get(k) or found[k]
            if found["kind"] == "sheet":
                sheets.append(im)
                continue
            if len(panels) < 2 or found["kind"] == "single" and len(panels) < 3:
                panels = [(0, 0, *im.size)]  # no gutters: better one whole picture than a wrong cut
            panels = reader.in_order(panels, found["right"])
            skipped += max(0, len(panels) - reader.MAX_PANELS)
            views = [reader.cut(im, b) for b in panels[: reader.MAX_PANELS]]
            here = [c for c in cast.values() if c["key"] in {x["key"] for x in found["cast"]}]
            self.save_job(j, usual=round(time.time() - j["started"] + 30 + 15 * len(views) + 100 * (len(j["pictures"]) - n)))
            plans = await self.ask(j, [{"stage": f"Planning shot {{}} of {len(views)}{f', picture{nth}' if many else ''}", "words": reader.ask_panel(here, found["synopsis"], i, len(views)), "pictures": [reader.enough(v)],
                                        "check": lambda a: reader.shot(reader.answer(a), {c["key"]: c["name"] for c in here})} for i, v in enumerate(views, 1)])
            for c in here:  # the best portrait is a panel that shows someone alone, unless a sheet gave one
                alone = [v for p, v in zip(plans, views) if p and p["who"] == [c["key"]]]
                if alone and c["key"] not in posed:
                    c["face"] = max(alone, key=lambda v: v.width * v.height)
            shots += [(p or reader.shot({"happens": found["synopsis"] or "The scene comes to life."}, {}), v) for p, v in zip(plans, views)]
        if not shots and cast:  # only character sheets: an opening that introduces the people on them
            opening, = await self.ask(j, [{"stage": "Planning the first shots", "words": reader.ask_opening(list(cast.values()), story["title"], story["logline"]), "pictures": [reader.whole(sheets[0])[0]],
                                           "check": lambda a: reader.opening(a, {k: c["name"] for k, c in cast.items()})}])
            if opening:
                story |= {k: v for k, v in opening.items() if k != "shots" and v}
                shots = [(s, None) for s in opening["shots"]]
        if not shots and not cast:
            raise Problem("Nothing to plan from was found in this picture. Try a manga panel, a page, or a picture with people in it.")
        shots = [part for s, view in shots for part in ((p, view) for p in reader.short_enough(s, LENGTHS[-1] / 24 - LEAD - TAIL, GAP))]
        allowed_words(json.dumps([story, [{k: v for k, v in c.items() if k != "face"} for c in cast.values()], [s for s, _ in shots]], ensure_ascii=False))
        await self.add_plan(j, story, cast, known, shots, skipped)
        for name in j["pictures"]:
            for f in (DATA / "uploads").glob(f"{name}.*"):
                f.unlink(missing_ok=True)

    def portrait_of(self, c):
        file = ROOT / (c["data"].get("thumb") or "missing")
        if file.is_file():
            with Image.open(file) as im:
                return im.convert("RGB")

    async def add_plan(self, j, story, cast, known, shots, skipped):
        """Adds what was read to the plan: the title if it is new, then characters and voices nobody had yet, the episode, its shots and their lines."""
        met = [known[c["key"]]["parent"] for c in cast.values() if c["key"] in known]
        into = j.get("into") if j.get("into") not in ("", "new", None) else max(set(met), key=met.count) if met else ""
        title = self.item(into) if into else None  # raises if it was removed meanwhile
        made, count, who, voices, lines, changed = [], collections.Counter(), {}, [], [], []  # changed: item, field, before, after

        async def add(kind, parent, data):
            it = await self.rpc_add(kind, parent, data)
            count[kind] += 1
            if kind in ("title", "voice") or parent == into:  # the rest goes with the title or episode it is in
                made.append(it["id"])
            return it
        try:
            if not title:
                ratios = sorted(v.width / v.height for _, v in shots if v)
                shape = min(SHAPES, key=lambda k: abs(math.log(SHAPES[k] / ratios[len(ratios) // 2]))) if ratios else "9:16"
                name, n = story["title"] or "New title", 1
                taken = {(json.loads(r["data"]).get("name") or "").lower() for r in self.db.execute("select data from items where kind='title' and deleted=0")}
                while (name if n == 1 else f"{name} {n}").lower() in taken:
                    n += 1
                title = await add("title", None, {"name": name if n == 1 else f"{name} {n}", "logline": story["logline"], "shape": shape})
            for key, c in cast.items():
                old = known.get(key)
                voice = (old or {"data": {}})["data"].get("voice")
                if not (voice and self.exists(voice)):
                    v = await add("voice", None, {"name": c["name"], "text": reader.sample(c)} | self.sounds(c))
                    voices.append(v["id"])
                    voice = v["id"]
                    if old:
                        changed.append([old["id"], "voice", "", voice])
                if old and old["parent"] == title["id"]:
                    who[key] = old["id"]
                    if c["name"] != old["data"].get("name") and reader.described(old["data"].get("name") or "the"):
                        before = old["data"].get("name") or ""
                        changed += [[x["id"], "name", before, c["name"]] for x in (old, self.item(voice)) if (x["data"].get("name") or "") == before]
                    continue
                new = await add("character", title["id"], {"name": c["name"], "look": c["look"], "colours": c["colours"], "notes": c["notes"], "voice": voice})
                who[key] = new["id"]
                if c.get("face"):
                    self.keep_picture(new["id"], c["face"])
            first = None
            if shots:
                ep = await add("episode", title["id"], {"name": story["episode"], "synopsis": story["synopsis"]})
                for s, view in shots:
                    sh = await add("shot", ep["id"], {k: s[k] for k in ("name", "prompt", "camera", "sound", "light", "motion", "draw")} | {"frames": 73, "size": "standard", "characters": [who[k] for k in s["who"]]})
                    if view:
                        sh = self.keep_picture(sh["id"], view)
                    first = first or sh
                    for ln in s["lines"]:
                        x = await add("line", sh["id"], {"character": who.get(ln["who"], ""), "mood": ln["mood"], "text": ln["words"], "off": "1" if ln["off"] else ""})
                        if ln["who"]:
                            lines.append(x["id"])
        except Exception:
            for x in made:
                await self.rpc_remove(x)
            raise
        for x, field, _, new in changed:
            self.patch(x, {field: new})
        for x in voices:
            await self.rpc_sample(x)
        for x in lines:  # their voices are made just before
            self.queue("line", x, label=self.label(self.item(self.item(x)["parent"]))[0], where="Voice line")
        poster = next((d["thumb"] for d in [first and self.item(first["id"])["data"], *(self.item(x)["data"] for x in who.values())] if d and d.get("thumb")), None)
        j.update(target=title["id"], label=title["data"].get("name") or "Untitled", made=made, changed=changed, count=dict(count), skipped=skipped, poster=poster, open=f"#episode-{ep['id']}" if shots else f"#characters-{title['id']}")

    @staticmethod
    def sounds(c):
        """The dropdowns of a new voice, from the reader's description of it and of the person."""
        got = {k: v for k, v in choices.guess(c["voice"], c["look"]).items() if v}
        return got if choices.chosen(got) else {"extra": "clear, natural"}

    # ---- a plan from words -------------------------------------------------
    async def rpc_tell(self, id, said):
        """Plans a shot, or the next shots of an episode, from how someone explains them."""
        it, said = self.item(id), re.sub(r"\s+", " ", str(said)).strip()[:3000]
        if it["kind"] not in ("shot", "episode"):
            raise Problem("Open a shot or an episode first, then explain what happens.")
        if not said:
            raise Problem("Nothing was said.")
        allowed_words(said)
        for r in self.db.execute("select * from jobs where target=? and kind='tell' and state='queued'", (id,)):  # said in two goes
            j = self.jobrow(r)
            return self.save_job(j, said=f"{j['said']} {said}")
        shot = it["kind"] == "shot"
        name, where = self.label(it) if shot else (it["data"].get("name") or "Episode", self.item(it["parent"])["data"].get("name") or "Untitled")
        return self.soon(self.queue("tell", id, label=name, where=where, said=said, usual=35 if shot else 60, w=1, h=1, poster=it["data"].get("thumb")))

    async def do_tell(self, j, _):
        it = self.item(j["target"])
        d, one = it["data"], it["kind"] == "shot"
        title = self.title_of(it) if one else self.item(it["parent"])
        people = {f"C{n}": c for n, c in enumerate(self.children(title["id"], "character")[:12], 1)}
        cast = [{"key": k, "name": c["data"].get("name") or "Unnamed", "look": c["data"].get("look") or ""} for k, c in people.items()]
        names = {c["key"]: c["name"] for c in cast}
        now = {k: d[f] for k, f in (("happens", "prompt"), ("camera", "camera"), ("sound", "sound"), ("light", "light"), ("movement", "motion")) if d.get(f)} if one else None
        panel = ROOT / (d.get("thumb") or "missing")
        pictures = []
        if one and panel.is_file():
            with Image.open(panel) as im:
                pictures = [reader.enough(im.convert("RGB"))]
        got, = await self.ask(j, [{"stage": "Planning from what you said", "words": reader.ask_told(cast, j["said"], now, bool(pictures), not one), "pictures": pictures, "rules": reader.TOLD_RULES,
                                   "check": lambda a: reader.told(a, names, j["said"], not one)}])
        if not got:
            raise Problem("No plan came out of that. Say it again in other words, or press Use my words as they are.")
        allowed_words(json.dumps(got, ensure_ascii=False))
        made, changed, count = [], [], collections.Counter()

        def plan(s, has):
            """What a planned shot changes. has: what is in it now."""
            new = {"prompt": "\n".join(s["beats"]), "camera": s["camera"], "sound": s["sound"], "light": s["light"], "motion": s["motion"]}
            if not has.get("name"):
                new["name"] = s["name"]
            if not has.get("image"):
                new["draw"] = s["draw"]
            if s["who"]:
                new["characters"] = [people[k]["id"] for k in s["who"]]
            long = s["seconds"] or (1.5 * len(s["beats"]) if len(s["beats"]) > 1 else 0)  # every camera angle needs time to be seen
            frames = min((f for f in command.LENGTHS), key=lambda f: abs(f / 24 - long)) if long else 0
            if s["seconds"] or frames > int(has.get("frames") or 73):
                new["frames"] = frames
            return {k: v for k, v in new.items() if v and v != has.get(k)}

        async def lines(s, shot):
            have = {command.plain(x["data"].get("text")) for x in self.children(shot, "line")}
            for ln in s["lines"]:
                if command.plain(ln["words"]) not in have:
                    x = await self.rpc_add("line", shot, {"character": people[ln["who"]]["id"] if ln["who"] in people else "", "mood": ln["mood"], "text": ln["words"], "off": "1" if ln["off"] else ""})
                    count["line"] += 1
                    if one:
                        made.append(x["id"])

        self.item(it["id"])  # raises if it was removed meanwhile
        if one:
            new = plan(got, d)
            changed = [[it["id"], k, d.get(k) or "", v] for k, v in new.items()]
            if new:
                self.patch(it["id"], new)
            await lines(got, it["id"])
        else:
            for s in got:
                sh = await self.rpc_add("shot", it["id"], {"frames": 73, "size": "standard"} | plan(s, {}))
                made.append(sh["id"])
                count["shot"] += 1
                await lines(s, sh["id"])
        j.update(made=made, changed=changed, count=dict(count), open=f"#{it['kind']}-{it['id']}")

    async def rpc_unread(self, job, restore=False):
        """Takes back everything that was planned from pictures or words, or puts it back again."""
        j = self.job(job)
        for x in j.get("made") or []:
            await self.rpc_remove(x, restore)
        for x, field, old, new in j.get("changed") or []:
            if self.exists(x) and (self.item(x)["data"].get(field) or "") == (old if restore else new):  # not if it was edited since
                self.patch(x, {field: new if restore else old})
        return self.save_job(j, undone=not restore)

    @staticmethod
    def spoken_words(text):
        """The words that are really said: directions such as [calm] are left out."""
        return re.sub(r"\s+", " ", re.sub(r"\[[^\]]*\]", "", text)).strip()

    def queue(self, kind, target, **info):
        for r in self.db.execute("select * from jobs where target=? and kind=? and kind!='tell' and state in ('queued','running')", (target, kind)):
            return self.jobrow(r)
        last = self.db.execute("select max(pos) m from jobs").fetchone()["m"] or 0
        j = {"id": uuid.uuid4().hex[:12], "kind": kind, "target": target, "state": "queued", "pos": last + 1, "created": time.time(), **info}
        self.save_job(j)
        self.wake.set()
        return j

    def label(self, shot):
        ep = self.item(shot["parent"], deleted=True)
        n = 1 + next((i for i, s in enumerate(self.children(shot["parent"], "shot")) if s["id"] == shot["id"]), 0)
        return f"Shot {n}" + (f", {shot['data']['name']}" if shot["data"].get("name") else ""), ep["data"].get("name") or "Episode"

    def usual(self, kind, frames, mp):
        for r in self.db.execute("select * from jobs where kind=? and state='done' order by rowid desc limit 40", (kind,)):
            j = self.jobrow(r)
            if j.get("frames") == frames and j.get("mp") == mp and j.get("took") and not j.get("coloured"):
                return j["took"]

    async def rpc_render(self, shot):
        s = self.item(shot)
        d = s["data"]
        if not d.get("image") and not (d.get("prompt") or "").strip():
            raise Problem("Add a panel or describe the shot first.")
        cast = [self.item(x)["data"] for x in self.cast_of(s)]
        allowed_words(d.get("prompt"), d.get("draw"), d.get("light"), *(c.get("look") for c in cast), *(ln["data"].get("text") for ln in self.children(shot, "line")))
        drawn = not d.get("image") and (d.get("draw") or "").strip()
        if drawn:  # its panel comes first
            await self.rpc_draw(shot)
        frames, mp = int(d.get("frames") or 73), SIZES.get(d.get("size"), 0.2)
        if frames < 5 or (frames - 5) % 17:
            raise Problem("Pick one of the listed lengths.")
        self.speak_first(s)
        said, need = self.script(s)
        frames = self.fit(frames, need)
        ratio = d.get("ratio") if d.get("image") or drawn and d.get("ratio") else self.shape_of(s)
        side = math.sqrt(mp * 1024 * 1024 * ratio)
        w, h = max(160, round(side / 32) * 32), max(160, round(side / ratio / 32) * 32)
        name, ep = self.label(s)
        return self.queue("clip", shot, label=name, where=ep, frames=frames, mp=mp, w=w, h=h, usual=self.usual("clip", frames, mp))

    def shape_of(self, shot):
        return SHAPES.get(self.title_of(shot)["data"].get("shape"), 9 / 16)

    async def rpc_draw(self, shot):
        """Draws a black and white panel from words, for people who have no picture for a shot."""
        s = self.item(shot)
        d = s["data"]
        words = (d.get("draw") or "").strip()
        if not words:
            raise Problem("Describe the panel first.")
        allowed_words(words)
        ratio = self.shape_of(s)
        side = math.sqrt(0.4 * 1024 * 1024 * ratio)
        w, h = d.get("drawSize") or (round(side / 32) * 32, round(side / ratio / 32) * 32)
        name, ep = self.label(s)
        return self.queue("panel", shot, label=name, where=ep, frames=5, mp=0.4, w=w, h=h, usual=self.usual("panel", 5, 0.4))

    async def do_panel(self, j, resume):
        s = self.item(j["target"])
        d = s["data"]
        if not resume:
            j["seed"] = int(d["drawSeed"]) if str(d.get("drawSeed") or "").isdigit() else random.randrange(2**32)
            g = self.h3(j, DRAWING + d["draw"].strip(), 5, None)
            g["14"] = {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["5", 0]}}
            g["15"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["14", 0], "batch_index": 4, "length": 1}}
            g["16"] = {"class_type": "PreviewImage", "inputs": {"images": ["15", 0]}}
            made = await self.comfy_run(j, g, ".png")
        else:
            made = await self.comfy_wait(j, resume=True, want=".png")
        ink = io.BytesIO()
        with Image.open(made) as im:
            im.convert("L").save(ink, "PNG")
        b64 = base64.b64encode(ink.getvalue()).decode()
        await self.rpc_image(s["id"], b64)
        self.patch(s["id"], {"drawSeed": None})  # drawing it again gives a different picture
        if d.get("portrait") and self.exists(d["portrait"]) and not self.item(d["portrait"])["data"].get("image"):
            await self.rpc_image(d["portrait"], b64)

    async def rpc_render_all(self, episode):
        shots = [s for s in self.children(episode, "shot") if not s["data"].get("clips") and (s["data"].get("image") or (s["data"].get("prompt") or "").strip())]
        return await self.rpc_render_these([s["id"] for s in shots])

    async def rpc_render_these(self, shots):
        """Every voice line first, then the pictures, so the two models don't keep swapping places in memory."""
        for id in shots:
            self.speak_first(self.item(id))
        for id in shots:
            await self.rpc_render(id)
        return len(shots)

    # ---- voices and lips ---------------------------------------------------
    def speak_first(self, shot):
        """Queues the shot's lines that have no sound yet, or whose words or mood changed. The picture is drawn around the voice, so it has to come first."""
        for ln in self.unspoken(shot):
            self.queue("line", ln["id"], label=self.label(shot)[0], where="Voice line")

    def unspoken(self, shot):
        out = []
        for ln in self.children(shot["id"], "line"):
            d = ln["data"]
            if (d.get("text") or "").strip() and (not d.get("audio") or not (ROOT / d["audio"]).is_file() or d.get("spoken", d["text"]) != d["text"] or d.get("spokenMood", self.mood(d)) != self.mood(d)):
                try:
                    self.voice_for(ln)
                except Problem:  # nobody chosen, or no voice yet: the shot can still be drawn without this line
                    continue
                out.append(ln)
        return out

    def script(self, shot):
        """The shot's spoken lines and the frame each one starts on, and how many seconds they need in all. film.py places voices the same way."""
        out, at = [], LEAD
        for ln in self.children(shot["id"], "line"):
            d = ln["data"]
            if not (d.get("text") or "").strip() or not d.get("audio") or not (ROOT / d["audio"]).is_file():
                continue
            with av.open(str(ROOT / d["audio"])) as f:
                length = float(f.duration or 0) / av.time_base
            at += self.wait(d)
            frame = round(at * 24)
            out.append({"line": ln["id"], "file": d["audio"], "frame": frame, "who": d.get("character"), "mood": self.mood(d), "words": self.spoken_words(d.get("spoken") or d["text"]), "off": bool(d.get("off")), "wait": self.wait(d)})
            at = frame / 24 + length + GAP
        return out, at - GAP + TAIL if out else 0

    @staticmethod
    def mood(line):
        return (line.get("mood") or "").strip(" []")

    @staticmethod
    def wait(line):
        """Seconds of action before this line, on top of the usual short gap."""
        try:
            return min(6.0, max(0.0, float(line.get("wait") or 0)))
        except ValueError:
            return 0.0

    @staticmethod
    def fit(frames, need):
        """The planned length, or the next one up that leaves room for the voices."""
        if need * 24 > LENGTHS[-1]:
            raise Problem(f"The lines in this shot take {need:.1f} seconds, and one shot can be {LENGTHS[-1] / 24:.1f} at most. Move a line to another shot.")
        return max(frames, next(f for f in LENGTHS if f >= need * 24))

    async def rpc_sharpen(self, shot, clip):
        s = self.item(shot)
        c = next((c for c in s["data"].get("clips", []) if c["id"] == clip), None)
        if not c:
            raise Problem("That clip no longer exists.")
        name, ep = self.label(s)
        return self.queue("sharpen", shot, clip=clip, label=name, where=ep, frames=c["frames"], mp=c["mp"], w=c["w"] * 2, h=c["h"] * 2, usual=self.usual("sharpen", c["frames"], c["mp"]))

    async def rpc_sample(self, voice):
        v = self.item(voice)
        if not (v["data"].get("text") or "").strip() and not choices.chosen(v["data"]):
            raise Problem("Choose who is speaking first, or write a sample line.")
        return self.queue("sample", voice, label=v["data"].get("name") or "New voice", where="Voices")

    async def rpc_speak(self, line):
        ln = self.item(line)
        if not (ln["data"].get("text") or "").strip():
            raise Problem("Write the line first.")
        self.voice_for(ln)
        name, _ = self.label(self.item(ln["parent"]))
        return self.queue("line", line, label=name, where="Voice line")

    def voice_for(self, ln):
        who = ln["data"].get("character")
        if not who:
            raise Problem("Choose who says this line.")
        ch = self.item(who)
        name = ch["data"].get("name") or "This character"
        if not ch["data"].get("voice"):
            raise Problem(f"{name} has no voice yet. Pick one in Characters.")
        v = self.item(ch["data"]["voice"])
        if not v["data"].get("audio") or not v["data"].get("transcript"):
            raise Problem(f"The voice “{v['data'].get('name') or 'New voice'}” needs a sample and its exact words first.")
        return v

    async def rpc_cancel(self, job):
        j = self.job(job)
        if j["state"] == "queued":
            return self.save_job(j, state="cancelled")
        if j["state"] == "running":
            self.cancel_now = True
            if self.proc and self.proc.returncode is None:
                self.proc.terminate()
            elif j.get("prompt_id"):
                await self.post("/interrupt", {"prompt_id": j["prompt_id"]})
                await self.post("/queue", {"delete": [j["prompt_id"]]})
        return j

    def needs(self, j):
        """The waiting jobs that make what this one uses, nearest first: a shot's panel, its lines, and the voices that speak them."""
        lines = self.children(j["target"], "line") if j["kind"] == "clip" else [self.item(j["target"])] if j["kind"] == "line" else []
        cast = [self.item(x["data"]["character"])["data"] for x in lines if self.exists(x["data"].get("character"))]
        want = [("panel", j["target"])] if j["kind"] == "clip" else []
        want += [("line", x["id"]) for x in lines if x["id"] != j["target"]] + [("sample", v) for v in {c["voice"] for c in cast if c.get("voice")}]
        found = [self.db.execute("select * from jobs where kind=? and target=? and state='queued'", w).fetchone() for w in want]
        return [r for r in found if r]

    async def rpc_first(self, job):
        j = self.job(job)
        low = self.db.execute("select min(pos) m from jobs where state='queued'").fetchone()["m"]
        if j["state"] == "queued":
            self.save_job(j, pos=low - 1)
            for k, r in enumerate(self.needs(j), 2):  # what it can't be made without goes just before it
                self.save_job(self.jobrow(r), pos=low - k)

    async def rpc_clear(self, undo=None):
        """Empties the list of finished jobs, or brings back what was cleared at that moment. They are only marked: the time estimates, a shot's status and Undo still need them."""
        at = undo or time.time_ns() // 1000
        which = ("json_extract(info,'$.cleared')=?", (at,)) if undo else ("state not in ('queued','running') and json_extract(info,'$.finished') is not null and json_extract(info,'$.cleared') is null", ())
        ids = [r["id"] for r in self.db.execute(f"select id from jobs where {which[0]}", which[1])]
        if not ids and not undo:
            raise Problem("The history is empty already.")
        change = "json_remove(info,'$.cleared')" if undo else f"json_set(info,'$.cleared',{at})"
        self.db.executemany(f"update jobs set info={change} where id=?", [(x,) for x in ids])
        self.db.commit()
        self.emit("cleared", {"ids": ids, "at": None if undo else at})
        return at

    async def rpc_pause(self, on):
        self.db.execute("insert or replace into meta values('paused',?)", ("1" if on else "0",))
        self.db.commit()
        self.emit("paused", bool(on))
        self.wake.set()

    async def rpc_comfy(self, action):
        if action == "start":
            await self.start_comfy()
        elif action == "stop":
            if self.current or self.comfy["other"]:
                raise Problem("Something is rendering. Stop it first.")
            await asyncio.to_thread(self.end_comfy)

    # ---- ComfyUI -----------------------------------------------------------
    async def post(self, path, body):
        async with self.http.post(f"{COMFY}/api{path}", json=body) as r:
            text = await r.text()
            if r.status >= 400:
                raise Problem(self.explain(text))
            return json.loads(text) if text.strip().startswith(("{", "[")) else None

    async def get(self, path):
        async with self.http.get(f"{COMFY}/api{path}", timeout=aiohttp.ClientTimeout(total=10)) as r:
            return await r.json()

    def comfy_pid(self):
        """The ComfyUI this app started, if it is still running."""
        try:
            pid = int((DATA / "comfyui.pid").read_text())
        except (OSError, ValueError):
            return None
        return pid if machine.running(pid, COMFY_DIR / "main.py") else None

    def end_comfy(self):
        if pid := self.comfy_pid():
            machine.end(pid)

    async def start_comfy(self):
        if self.comfy["up"]:
            return
        if lost := prereqs.missing("models"):
            raise Problem(f"Part of the setup is missing ({lost[0]}{' and more' if len(lost) > 1 else ''}). Open About, then Prerequisites, and press Check and repair.")
        self.comfy["starting"] = True
        self.emit("comfy", self.comfy)
        p = None
        if not self.comfy_pid():
            prereqs.Setup.own_node()  # an update may have brought a newer one
            args = ["--listen", "127.0.0.1", "--port", str(COMFY_PORT), "--cache-none"]
            if machine.MAC:  # the settings that make a 5 second shot fit and run three times faster on a 24 GB Mac
                args += ["--disable-smart-memory", "--reserve-vram", "1", "--use-pytorch-cross-attention"]
            args += os.environ.get("STUDIO_COMFY_ARGS", "").split()
            p = machine.detach([PYTHON, COMFY_DIR / "main.py", *args], DATA / "comfyui.log", cwd=COMFY_DIR, env={**os.environ, "PYTHONUTF8": "1"})
            (DATA / "comfyui.pid").write_text(str(p.pid))
        for _ in range(240):
            await asyncio.sleep(1)
            if self.comfy["up"]:
                return
            if p and p.poll() is not None:
                break
        self.comfy["starting"] = False
        self.emit("comfy", self.comfy)
        raise Problem("ComfyUI didn't start. Its log is studio/data/comfyui.log. If this keeps happening, open About, then Prerequisites, and press Check and repair.")

    async def watch_comfy(self):
        while True:
            try:
                async with self.http.ws_connect(f"{COMFY.replace('http', 'ws')}/ws?clientId={CLIENT}", max_msg_size=0, heartbeat=30) as ws:
                    self.comfy.update(up=True, starting=False)
                    self.emit("comfy", self.comfy)
                    async for m in ws:
                        if m.type == aiohttp.WSMsgType.TEXT:
                            self.on_comfy(json.loads(m.data))
                        elif m.type == aiohttp.WSMsgType.BINARY and self.current and struct.unpack(">I", m.data[:4])[0] == 1:
                            self.preview = {"job": self.current["id"], "jpeg": base64.b64encode(m.data[8:]).decode()}
                            self.emit("preview", self.preview)
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
                pass
            if self.comfy["up"]:
                self.comfy.update(up=False, other=0)
                self.emit("comfy", self.comfy)
            await asyncio.sleep(2)

    async def watch_others(self):
        while True:
            await asyncio.sleep(4)
            if self.comfy["up"]:
                try:
                    q = await self.get("/queue")
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    continue
                mine = (self.current or {}).get("prompt_id")
                other = sum(1 for x in q["queue_running"] + q["queue_pending"] if x[1] != mine)
                if other != self.comfy["other"]:
                    self.comfy["other"] = other
                    self.emit("comfy", self.comfy)

    def on_comfy(self, m):
        j, d = self.current, m.get("data") or {}
        if not j or d.get("prompt_id") != j.get("prompt_id") or not d.get("prompt_id"):
            return
        if m["type"] == "executing" and d.get("node"):
            node = self.graph.get(d["node"], {})
            stage = (node.get("_meta") or {}).get("stage", STAGES.get(node.get("class_type")))
            if stage and "{}" in stage:  # ComfyUI takes the questions in its own order, so they are counted as they come
                self.asked.add(d["node"])
                stage = stage.replace("{}", str(len(self.asked)))
            if stage:
                self.save_job(j, stage=stage, step=0, steps=0)
        elif m["type"] == "progress" and d.get("max", 0) > 1:
            cls = self.graph.get(d.get("node"), {}).get("class_type")
            if cls == "SamplerCustomAdvanced":
                self.steps.append(time.time())
                left = None
                if len(self.steps) > 1:
                    pace = (self.steps[-1] - self.steps[0]) / (len(self.steps) - 1)
                    left = pace * (d["max"] - d["value"]) + self.tail(j)
                if j.get("colouring"):  # the shot itself comes after this
                    left = None
                self.save_job(j, stage="Colouring the panel" if j.get("colouring") else STAGES[cls], step=d["value"], steps=d["max"], ends=left and time.time() + left)
            elif cls in STAGES and cls != "TextGenerateV2" and time.time() - j.get("beat", 0) > 1:
                self.save_job(j, stage=STAGES[cls], step=d["value"], steps=d["max"], beat=time.time())
        elif m["type"] == "execution_error":
            self.finished[d["prompt_id"]] = Problem(self.explain(f"{d.get('exception_type')} {d.get('exception_message')}"))
        elif m["type"] == "execution_interrupted":
            self.finished[d["prompt_id"]] = Cancelled()

    def tail(self, j):
        for r in self.db.execute("select * from jobs where kind='clip' and state='done' order by rowid desc limit 10"):
            o = self.jobrow(r)
            if o.get("tail"):
                return o["tail"] * j["frames"] * j["mp"] / (o["frames"] * o["mp"])
        return 0

    @staticmethod
    def explain(text):
        if re.search(r"out of memory|OutOfMemory|Invalid buffer size", text, re.I):
            return f"This needed more memory than this {machine.KIND} has free. Try a shorter or smaller shot, or close other apps."
        try:
            e = json.loads(text)
            nodes = [x["message"] + (f": {x['details']}" if x.get("details") else "") for n in (e.get("node_errors") or {}).values() for x in n["errors"]]
            text = "; ".join(nodes) or e.get("error", {}).get("message", text)
        except (ValueError, AttributeError, KeyError, TypeError):
            pass
        return "ComfyUI couldn't run this: " + text.strip()[:300]

    async def comfy_run(self, j, graph, want=".mp4"):
        await self.start_comfy()
        self.graph = graph
        self.steps = []
        self.asked = set()
        r = await self.post("/prompt", {"prompt": graph, "client_id": CLIENT, "extra_data": {"preview_method": "latent2rgb"}})
        self.save_job(j, prompt_id=r["prompt_id"], stage="Waiting for ComfyUI")
        return await self.comfy_wait(j, want=want)

    async def comfy_wait(self, j, resume=False, want=".mp4"):
        pid, missing = j["prompt_id"], 0
        if resume:
            q = await self.get("/queue")
            self.graph = next((x[2] for x in q["queue_running"] + q["queue_pending"] if x[1] == pid), {})
            self.steps = []
        while True:
            await asyncio.sleep(1.5)
            if isinstance(self.finished.get(pid), Exception):
                raise self.finished.pop(pid)
            try:
                h = (await self.get(f"/history/{pid}")).get(pid)
                if h:
                    if h["status"]["status_str"] != "success":
                        if self.cancel_now:
                            raise Cancelled()
                        err = next((m[1] for m in h["status"]["messages"] if m[0] == "execution_error"), {})
                        raise Problem(self.explain(f"{err.get('exception_type', '')} {err.get('exception_message', 'the render stopped early')}"))
                    if want == "words":
                        return {node: out["text"][0] for node, out in h["outputs"].items() if out.get("text")}
                    for out in h["outputs"].values():
                        for f in out.get("images", []):
                            if f["filename"].endswith(want):
                                return COMFY_DIR / f["type"] / f["subfolder"] / f["filename"]
                    raise Problem("The render finished but no clip was saved.")
                q = await self.get("/queue")
                missing = 0 if any(x[1] == pid for x in q["queue_running"] + q["queue_pending"]) else missing + 1
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                missing += 1
            if self.cancel_now and missing:
                raise Cancelled()
            if missing > 8:
                raise Problem("ComfyUI stopped during this render, often because memory ran out. Close other apps and try again.")

    # ---- the one-at-a-time worker ------------------------------------------
    async def worker(self):
        for r in self.db.execute("select * from jobs where state='running'").fetchall():
            j = self.jobrow(r)
            if j["kind"] in ("clip", "sharpen", "panel") and j.get("prompt_id") and not j.get("colouring"):
                for _ in range(10):
                    if self.comfy["up"]:
                        break
                    await asyncio.sleep(1)
                await self.do(j, resume=True)
            else:
                self.save_job(j, state="queued", stage=None)
        while True:
            r = None if self.paused() or self.hold else self.db.execute("select * from jobs where state='queued' order by pos limit 1").fetchone()
            if not r:
                self.wake.clear()
                await self.wake.wait()
                continue
            await self.do(self.jobrow(r))

    async def do(self, j, resume=False):
        self.current, self.cancel_now, self.preview = j, False, None
        if not resume:
            self.save_job(j, state="running", started=time.time(), stage="Getting ready", step=0, steps=0, error=None, cleared=None)
        try:
            await {"clip": self.do_clip, "sharpen": self.do_sharpen, "sample": self.do_sample, "line": self.do_line, "panel": self.do_panel, "read": self.do_read, "tell": self.do_tell}[j["kind"]](j, resume)
            self.save_job(j, state="done", finished=time.time(), took=round(time.time() - j["started"], 1), stage=None)
        except Cancelled:
            self.save_job(j, state="cancelled", finished=time.time(), stage=None)
        except Problem as e:
            self.save_job(j, state="failed", finished=time.time(), stage=None, error=str(e))
        except Exception as e:
            self.save_job(j, state="failed", finished=time.time(), stage=None, error=f"Unexpected problem: {type(e).__name__}: {e}"[:300])
        finally:
            for f in (COMFY_DIR / "input").glob(f"studio_{j['id']}.*"):
                try:
                    f.unlink()
                except OSError:  # Windows keeps a file that is still open; it is tiny and goes with the next one
                    pass
            self.current, self.proc = None, None

    def title_of(self, shot):
        return self.item(self.item(shot["parent"], deleted=True)["parent"], deleted=True)

    def prompt_for(self, shot, frames=73, said=(), colour=False):
        """The shot in the layout H3 was trained on: picture, action and speech along a timeline, then sounds, then music."""
        d, names, cast = shot["data"], {}, []
        end = lambda t: t.strip() + ("" if t.strip()[-1:] in ".!?…。！？" else ".") if t.strip() else ""
        for cid in self.cast_of(shot):
            c = self.item(cid)["data"]
            names[cid] = c.get("name") or "The character"
            if c.get("look"):
                cast.append(end(f"{names[cid]} is {c['look'].strip()}"))
        words = d.get("prompt") or ""
        if colour:
            cast.append(self.palette(shot))
            words = re.sub(r"(in )?black[ -]and[ -]white manga style\.?", "", words, flags=re.I)
        beats = [end(b) for b in words.splitlines() if b.strip()] or ["The scene comes to life with natural motion."]
        beats = beats[: max(1, int(frames / 24 / 0.7))]  # a cut needs time to be seen
        starts = self.cuts(len(beats), frames / 24, [x["frame"] / 24 for x in said])
        move = d.get("motion") if d.get("motion") in MOVEMENT else "lively"
        style = "2D-animated Japanese anime" + (", keeping the exact drawing style, line work, shading and colours of <Picture 1>." if d.get("image") else " in full colour." if colour else ".")
        same = ""  # said for every later angle: the looks name colours, which would otherwise come in at the first cut
        if d.get("image") and not colour and (ROOT / d["image"]).is_file():
            with Image.open(ROOT / d["image"]) as im:
                same = ", in the same drawing style and colours as <Picture 1>" if has_colour(im) else ", still a black and white manga drawing in the same ink and screentone as <Picture 1>, monochrome, without any colour"
        camera = (d.get("camera") or "").strip() or ("tracking the action with large amplitude at fast speed, shaking strongly on every impact" if move == "action" else "")
        ids = {}
        talk = []
        for x in said:
            who = ids.setdefault(x["who"], f"S{len(ids) + 1}")
            name = names.get(x["who"]) or "A voice"
            how = f", {x['mood']}," if x["mood"] else ""
            words = f"<d>[{self.language(x['words'])}] {x['words']}</d>"
            if x["off"] or x["who"] not in names:
                line = f"{name} ({who}) says{how} in an off-screen voiceover: {words} Everyone in the picture keeps their lips closed."
            else:
                line = f"{name} ({who}) speaks{how or ","} the mouth opening and closing clearly with every word: {words} Then {name} closes the mouth and keeps the lips together."
            at = x["frame"] / 24
            if x["wait"] and at - max(b for b in starts if b <= at) > 0.6:
                line = f"After {x['wait']:g} second{'' if x['wait'] == 1 else 's'} of this, {line}"
            talk.append((at, line))
        body = []
        for k, beat in enumerate(beats):
            until = starts[k + 1] if k + 1 < len(beats) else 1e9
            head = f"[Shot 1] {style} {MOVEMENT[move]} {' '.join(cast)}".strip() if k == 0 else f"[Shot {k + 1}] At 00:{starts[k]:06.3f}, the camera cuts to a new angle{same}."
            body.append(" ".join(p for p in (head, beat, end(f"Camera: {camera}") if camera and k == 0 else "", *(t for at, t in talk if starts[k] <= at < until)) if p))
        first = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n" if d.get("image") else ""
        sound = end(d.get("sound") or "") or "The natural sounds of the scene."
        return f"{first}integrated_multimodal_description: {'Anim2D, ' if move == 'action' else ''}{' '.join(body)}\n\noverall_soundscape: {sound}\n\nnon_diegetic_music: N/A"

    @staticmethod
    def cuts(n, length, lines):
        """When each camera angle starts: spread evenly, but a cut close to the start of a line moves to just before it, so the picture is on whoever speaks."""
        out = [0.0]
        for k in range(1, n):
            even = k * length / n
            near = min((at - 0.15 for at in lines if at > 0.8), key=lambda t: abs(t - even), default=even)
            at = near if abs(near - even) <= 1.0 else even
            room = length - 0.7 * (n - k)  # every angle needs time to be seen
            out.append(round(min(room, max(out[-1] + 0.7, at)), 1))
        return out

    @staticmethod
    def language(words):
        kinds = [unicodedata.name(c, "").split(" ")[0].split("-")[0] for c in words if c.isalpha()]
        return next((ALPHABETS[k] for k in ALPHABETS if k in kinds), "English")

    def h3(self, j, prompt, frames, panel):
        """The part every H3 render shares: the models, the panel and prompt, and drawing the frames (node 13)."""
        i2v = {"clip": ["4", 0], "vae": ["5", 0], "prompt": prompt, "width": j["w"], "height": j["h"], "length": frames}
        g = {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "MiniMax-H3-FL2VA-Pruned-Q4_K_M.gguf"}},
            "2": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": "minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors", "strength_model": 1.0}},
            "3": {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["2", 0], "shift_video": 12.0, "shift_audio": 4.0}},
            "4": {"class_type": "CLIPLoaderGGUF", "inputs": {"clip_name": "qwen3vl-32B-MiniMax-H3-Q4_K_M.gguf", "type": "minimax"}},
            "5": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
            "6": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
            "8": {"class_type": "MiniMaxH3ImageToVideo", "inputs": i2v},
            "9": {"class_type": "BasicGuider", "inputs": {"model": ["3", 0], "conditioning": ["8", 0]}},
            "10": {"class_type": "BasicScheduler", "inputs": {"model": ["3", 0], "scheduler": "beta", "steps": 8, "denoise": 1.0}},
            "11": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "12": {"class_type": "RandomNoise", "inputs": {"noise_seed": j["seed"]}},
            "13": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["12", 0], "guider": ["9", 0], "sampler": ["11", 0], "sigmas": ["10", 0], "latent_image": ["8", 1]}},
        }
        if panel:
            src = f"studio_{j['id']}.png"
            shutil.copyfile(ROOT / panel, COMFY_DIR / "input" / src)
            g["7"] = {"class_type": "LoadImage", "inputs": {"image": src}}
            i2v["first_frame"] = ["7", 0]
        return g

    async def coloured(self, j, s, t):
        """The shot's panel in full colour: H3 floods the drawing with colour over a few frames, and the last one is kept for later takes."""
        d = s["data"]
        with Image.open(ROOT / d["image"]) as im:
            if has_colour(im):
                return d["image"]
        cast = [self.item(x)["data"] for x in self.cast_of(s)]
        looks = [f"{c.get('name') or 'The character'} is {c['look'].strip(' .')}." for c in cast if (c.get("look") or "").strip()]
        palette = self.palette(s)
        key = hashlib.sha1(json.dumps([d["image"], palette]).encode()).hexdigest()[:12]
        have = d.get("coloured") or {}
        if have.get("key") == key and have.get("w", 0) >= j["w"] and (ROOT / have["file"]).is_file():
            return have["file"]
        prompt = (
            "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            "integrated_multimodal_description: [Shot 1] 2D-animated. The black and white manga drawing shown in <Picture 1> stays exactly as drawn while full colour floods across it from left to right, "
            "turning it into a finished frame of a modern Japanese TV anime with clean ink outlines, flat cel shading, rich saturated colours and glowing rim light. "
            + " ".join([*looks, palette]).strip()
            + f" The picture shows exactly the same {'figure' if len(cast) == 1 else 'figures'} as the drawing, and no one else." + " Every pose, face, outline and background building keeps its exact position. The camera holds a static shot and the characters hold still like a painted cel.\n\n"
            "overall_soundscape: Quiet air.\n\nnon_diegetic_music: N/A")
        g = self.h3(j, prompt, 22, d["image"])
        g["14"] = {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["5", 0]}}
        g["15"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["14", 0], "batch_index": 21, "length": 1}}
        g["16"] = {"class_type": "PreviewImage", "inputs": {"images": ["15", 0]}}
        rough = lambda frames: 122 + 2.66 * frames * j["mp"] / 0.2
        j.update(colouring=True, coloured=True, usual=(j.get("usual") or rough(j["frames"])) + rough(22))
        try:
            made = await self.comfy_run(j, g, ".png")
        finally:
            j["colouring"] = False
        name = DATA / "panels" / f"{s['id']}-{int(time.time() * 1000)}-colour"
        with Image.open(made) as im:
            im.convert("RGB").save(name.with_suffix(".png"))
            im.thumbnail((720, 720))
            im.convert("RGB").save(name.with_suffix(".jpg"), quality=88)
        file = rel(name.with_suffix(".png"))
        self.patch(s["id"], {"coloured": {"key": key, "of": d["image"], "w": j["w"], "file": file, "thumb": rel(name.with_suffix(".jpg"))}})
        return file

    def palette(self, shot):
        """The colours of the characters in this shot, then its light. Nobody else is mentioned, or H3 would draw them in."""
        cast = [self.item(x)["data"] for x in self.cast_of(shot)]
        words = [f"{c.get('name') or 'The character'}'s colours: {c['colours'].strip(' .')}" for c in cast if (c.get("colours") or "").strip()]
        light = (shot["data"].get("light") or "").strip(" .")
        return " ".join(w + "." for w in [*words, light and f"Light: {light}"] if w)

    def cast_of(self, shot):
        """Who is in the picture: the characters ticked for the shot, and anyone seen speaking in it."""
        ids = list(shot["data"].get("characters") or [])
        for ln in self.children(shot["id"], "line"):
            d = ln["data"]
            if (d.get("text") or "").strip() and not d.get("off") and d.get("character") and d["character"] not in ids:
                ids.append(d["character"])
        return [x for x in ids if self.exists(x)]

    def exists(self, id):
        return bool(self.db.execute("select 1 from items where id=? and deleted=0", (id,)).fetchone())

    async def do_clip(self, j, resume):
        s = self.item(j["target"])
        d = s["data"]
        if not resume:
            if not d.get("image") and (d.get("draw") or "").strip():
                raise Problem("This shot's panel hasn't been drawn. Press Draw this panel, or add a picture, then render it again.")
            for ln in self.unspoken(s):  # moved ahead of its own lines, or one of them failed
                await self.say(j, ln["id"])
            j["said"], need = self.script(s)
            j["frames"] = self.fit(int(d.get("frames") or 73), need)
            j["seed"] = int(d["seed"]) if str(d.get("seed") or "").isdigit() else random.randrange(2**32)
            t = self.title_of(s)
            panel = d.get("image")
            colour = t["data"].get("colour") == "full"
            if colour and panel:
                panel = await self.coloured(j, s, t)
            g = self.h3(j, self.prompt_for(s, j["frames"], j["said"], colour), j["frames"], panel)
            g |= {
                "14": {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["5", 0]}},
                "15": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["13", 0], "vae": ["6", 0]}},
                "16": {"class_type": "CreateVideo", "inputs": {"images": ["14", 0], "audio": ["15", 0], "fps": 24.0}},
                "17": {"class_type": "SaveVideo", "inputs": {"video": ["16", 0], "filename_prefix": f"studio/{slug(t['data'].get('name'), 'untitled')}/{slug(j['where'], 'episode')}/{slug(j['label'], 'shot')}", "format": "auto", "codec": "auto"}},
            }
            for k, x in enumerate(j["said"]):  # H3 draws the mouth to a voice it is given
                src = f"studio_{j['id']}.{k}.wav"
                shutil.copyfile(ROOT / x["file"], COMFY_DIR / "input" / src)
                g[f"3{k}"] = {"class_type": "LoadAudio", "inputs": {"audio": src}}
                g[f"4{k}"] = {"class_type": "MiniMaxH3AddGuide", "inputs": {"positive": g["9"]["inputs"]["conditioning"], "latent": ["8", 1], "audio_vae": ["6", 0], "audio": [f"3{k}", 0], "frame_idx": x["frame"]}}
                g["9"]["inputs"]["conditioning"] = [f"4{k}", 0]
            if d.get("motion") == "action":
                g["18"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": MOTION_LORA, "strength_model": 1.0}}
                g["3"]["inputs"]["model"] = ["18", 0]
            out = await self.comfy_run(j, g)
        else:
            out = await self.comfy_wait(j, resume=True)
        if self.steps:
            j["tail"] = round(time.time() - self.steps[-1], 1)
        await self.keep(j, out)

    async def do_sharpen(self, j, resume):
        s = self.item(j["target"])
        c = next(c for c in s["data"]["clips"] if c["id"] == j["clip"])
        if not resume:
            j["said"] = c.get("said")
            src = f"studio_{j['id']}.mp4"
            shutil.copyfile(ROOT / c["file"], COMFY_DIR / "input" / src)
            tiles = {"tile_size": 512, "overlap": 128, "temporal_size": 64, "temporal_overlap": 8}
            out = await self.comfy_run(j, {
                "1": {"class_type": "LoadVideo", "inputs": {"file": src}},
                "2": {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}},
                "3": {"class_type": "ImageScaleBy", "inputs": {"image": ["2", 0], "upscale_method": "lanczos", "scale_by": 2.0}},
                "4": {"class_type": "SeedVR2Preprocess", "inputs": {"resized_images": ["3", 0]}},
                "5": {"class_type": "VAELoader", "inputs": {"vae_name": "seedvr2_ema_vae_fp16.safetensors"}},
                "6": {"class_type": "VAEEncodeTiled", "inputs": {"pixels": ["4", 0], "vae": ["5", 0], **tiles}},
                "7": {"class_type": "UNETLoader", "inputs": {"unet_name": "seedvr2_3b_fp16.safetensors", "weight_dtype": "default"}},
                "13": {"class_type": "SeedVR2TemporalChunk", "inputs": {"latent": ["6", 0], "temporal_overlap": 1, "chunking_mode": "manual", "chunking_mode.frames_per_chunk": 45}},
                "8": {"class_type": "SeedVR2Conditioning", "inputs": {"model": ["7", 0], "vae_conditioning": ["13", 0]}},
                "9": {"class_type": "KSampler", "inputs": {"model": ["7", 0], "positive": ["8", 0], "negative": ["8", 1], "latent_image": ["13", 0], "seed": 1, "steps": 1, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
                "14": {"class_type": "SeedVR2TemporalMerge", "inputs": {"latents": ["9", 0], "temporal_overlap": ["13", 1]}},
                "10": {"class_type": "VAEDecodeTiled", "inputs": {"samples": ["14", 0], "vae": ["5", 0], **tiles}},
                "11": {"class_type": "SeedVR2PostProcessing", "inputs": {"images": ["10", 0], "original_resized_images": ["3", 0], "color_correction_method": "lab"}},
                "15": {"class_type": "CreateVideo", "inputs": {"images": ["11", 0], "audio": ["2", 1], "fps": ["2", 2]}},
                "16": {"class_type": "SaveVideo", "inputs": {"video": ["15", 0], "filename_prefix": Path(c["file"]).relative_to("ComfyUI/output").with_suffix("").as_posix() + "-sharp", "format": "auto", "codec": "auto"}},
            })
        else:
            out = await self.comfy_wait(j, resume=True)
        await self.keep(j, out, sharp=True)

    async def keep(self, j, out, sharp=False):
        poster = DATA / "posters" / f"{j['id']}.jpg"

        def look():
            with av.open(str(out)) as f:
                frames = [x for x in f.decode(video=0)]
            im = frames[len(frames) // 2].to_image()
            im.thumbnail((720, 720))
            im.save(poster, quality=88)
            return len(frames), frames[0].width, frames[0].height

        n, w, h = await asyncio.to_thread(look)
        clip = {"id": j["id"], "file": rel(out), "poster": rel(poster), "frames": n, "w": w, "h": h, "mp": j["mp"], "seed": j.get("seed"), "sharp": sharp, "at": time.time(), "took": round(time.time() - j["started"])}
        if j.get("said"):  # the clip carries its own voice
            clip["said"] = [{"line": x["line"], "file": x["file"]} for x in j["said"]]
        clips = self.item(j["target"], deleted=True)["data"].get("clips", [])
        self.patch(j["target"], {"clips": [*clips, clip], "pick": clip["id"]})
        j["poster"] = clip["poster"]

    async def speak(self, j, text, out, voice=None, age="", pitch=None):
        while self.comfy["other"]:
            self.save_job(j, stage="Waiting for a render started in ComfyUI")
            await asyncio.sleep(3)
            if self.cancel_now:
                raise Cancelled()
        if self.comfy["up"]:
            await self.post("/free", {"unload_models": True, "free_memory": True})
        self.save_job(j, stage="Speaking")
        allowed_words(text, "child" if age in choices.MINORS else "")
        if lost := prereqs.missing("voice"):
            raise Problem(f"Part of the setup is missing ({lost[0]}). Open About, then Prerequisites, and press Check and repair.")
        cmd = [PYTHON, "-W", "ignore", str(HERE / "speak.py"), text, str(out), "--model", str(VOICE)]
        if voice:
            cmd += ["--voice", str(ROOT / voice["audio"]), "--voice-text", voice["transcript"]]
        if pitch:
            cmd += ["--pitch", f"{pitch[0]}-{pitch[1]}"]
        self.proc = await asyncio.create_subprocess_exec(*cmd, cwd=ROOT, env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"}, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **machine.SILENT)
        log = (await self.proc.communicate())[0].decode(errors="replace")
        if self.cancel_now:
            raise Cancelled()
        if self.proc.returncode or not out.exists():
            raise Problem("Fish Audio couldn't make this: " + (log.strip().splitlines() or ["no details"])[-1][:240])

    async def do_sample(self, j, _):
        v = self.item(j["target"])["data"]
        out = DATA / "voices" / f"{j['target']}-{int(time.time())}.wav"
        await self.speak(j, choices.script(v), out, age=v.get("age"), pitch=choices.pitch(v))
        self.patch(j["target"], ({} if (v.get("name") or "").strip() else {"name": command.voice_name(v)}) | {"audio": rel(out), "transcript": self.spoken_words(choices.sample(v)), "from": "sample", "made": {k: v.get(k) or "" for k in ("text", "gender", "age", "role", "sound", "extra")}})

    async def do_line(self, j, _):
        await self.say(j, j["target"])

    async def say(self, j, line):
        ln = self.item(line)
        out = DATA / "lines" / f"{line}-{int(time.time())}.wav"
        mood, voice = self.mood(ln["data"]), self.voice_for(ln)["data"]
        await self.speak(j, (f"[{mood}] " if mood else "") + ln["data"]["text"], out, voice, voice.get("age"))
        with wave.open(str(out)) as f:
            length = round(f.getnframes() / f.getframerate(), 2)
        self.patch(line, {"audio": rel(out), "spoken": ln["data"]["text"], "spokenMood": mood, "secs": length})

    # ---- this computer ---------------------------------------------------------
    async def watch_computer(self):
        n = 0
        while True:
            try:
                s = await machine.reading(ROOT)
                self.sys.append(s)
                self.emit("sys", s)
                if n % 10 == 0:
                    self.apps = await machine.apps({os.getpid(): "Drama Studio", self.comfy_pid(): "ComfyUI", self.proc and self.proc.pid: "Voice model", self.ear and self.ear.pid: "Speech recognition"})
                    self.emit("apps", self.apps)
            except Exception as e:  # a reading that fails once must not stop the charts
                print(f"reading skipped: {type(e).__name__}: {e}", flush=True)
            n += 1
            await asyncio.sleep(2)

    async def watch_idle(self):
        """With the window closed and nothing left to do, the studio stops by itself and gives the memory back."""
        quiet = time.time()
        while True:
            await asyncio.sleep(15)
            if self.ear and not self.ear_turn.locked() and time.time() - self.ear_used > 120:
                self.deaf()
            waiting = not self.paused() and self.db.execute("select 1 from jobs where state='queued'").fetchone()
            if self.sockets or self.current or self.making or waiting or self.comfy["other"]:
                quiet = time.time()
            elif time.time() - quiet > float(os.environ.get("STUDIO_IDLE", 600)):
                await self.leave()

    async def leave(self):
        await asyncio.to_thread(self.end_comfy)
        self.over.set()

    async def rpc_quit(self):
        if self.current or self.making:
            raise Problem("Something is still being made. Stop it first, or just close the window: it carries on, and the studio stops by itself when it is done.")
        self.leaving = True
        asyncio.get_running_loop().call_later(0.4, lambda: asyncio.create_task(self.leave()))
        return True

    async def rpc_prereqs(self):
        return await asyncio.to_thread(prereqs.survey)

    async def rpc_setup(self):
        """Hands over to the setup screen, which looks at every part again and fetches what is missing."""
        if self.current or self.making:
            raise Problem("Something is still being made. Wait for it, or stop it first.")
        await asyncio.to_thread(self.end_comfy)
        machine.detach([PYTHON, HERE / "launch.py", "--setup", "--no-window"], DATA / "launch.log", cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1", "STUDIO_PORT": str(PORT)})
        asyncio.get_running_loop().call_later(0.4, self.over.set)
        return True

    # ---- new versions ------------------------------------------------------------
    def tell_update(self):
        self.emit("update", self.updates.view())

    async def watch_updates(self):
        """Looks a few times a day whether a new version was released, unless that is turned off in About."""
        while True:
            if not self.updates.phase and self.updates.view()["auto"]:
                try:
                    await asyncio.to_thread(self.updates.look)
                    self.tell_update()
                except Exception as e:  # offline, or GitHub is busy: the next look will do
                    print(f"no look for a new version: {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(update.AGAIN)

    async def rpc_update(self, do):
        u = self.updates
        if do == "look" and not u.phase:
            try:
                await asyncio.to_thread(u.look)
            except Exception as e:
                raise Problem(f"GitHub couldn't be asked for the newest version ({getattr(e, 'reason', None) or e}). Check the internet connection and try again.")
            update.remember(later=None)
        elif do in ("get", "agree") and u.phase == (None if do == "get" else "asking"):
            if not u.release or update.GIT:
                raise Problem("This copy was made with git, so it is updated with git pull." if update.GIT else "There is no newer version.")
            u.phase, u.error = "getting" if do == "get" else "waiting", None
            self.installing = asyncio.create_task(self.install(do == "agree"))
        elif do in ("later", "stop") and u.phase in (None, "asking", "waiting"):
            if u.phase == "waiting":
                self.installing.cancel()
            u.phase, u.error, self.hold = None, None, False
            self.wake.set()
            if do == "later":
                u.later()
        elif do == "close":
            update.remember(result=None)
        elif do in ("auto", "manual"):
            update.remember(auto=do == "auto")
        self.tell_update()
        return u.view()

    async def install(self, agreed):
        """Fetches the new version, waits until nothing is being made and no window has anything half done, and hands over to the updater. The queue is kept and goes on afterwards."""
        u = self.updates
        try:
            if not agreed:
                await asyncio.to_thread(u.get)
                if u.needs["bytes"]:
                    if (free := shutil.disk_usage(ROOT).free) < u.needs["disk"]:
                        raise prereqs.Stop(f"Version {u.release['version']} needs about {u.needs['disk'] / 1e9:.0f} GB of disk space for its new parts, and {free / 1e9:.0f} GB is free. Free up some space, then try again.")
                    u.phase = "asking"
                    return self.tell_update()
            u.phase = "waiting"
            self.tell_update()
            busy = lambda: self.current or self.making or self.comfy["other"] or self.calls
            while True:
                self.hold = True
                while busy():
                    await asyncio.sleep(0.5)
                if await self.windows_saved() and not busy():
                    break
                self.hold = False  # someone is in the middle of something, so the next job goes first
                self.wake.set()
                await asyncio.sleep(3)
            u.phase, self.leaving = "leaving", True
            self.tell_update()  # the windows save once more and wait for the new version
            await asyncio.to_thread(update.begin, PORT)
            await self.leave()
        except Exception as e:
            u.phase, u.error, self.leaving, self.hold = None, str(e), False, False
            self.wake.set()
            self.tell_update()

    async def windows_saved(self):
        """Every open window saves what was typed last. One where something is half done, such as a recording, says no."""
        self.answers = []
        self.emit("pack", None)
        for _ in range(25):
            if len(self.answers) >= len(self.sockets):
                return all(self.answers)
            await asyncio.sleep(0.2)
        return False

    async def rpc_packed(self, ok):
        self.answers.append(bool(ok))

    async def rpc_icon(self):
        try:
            return await asyncio.to_thread(machine.add_icon, ROOT)
        except (OSError, subprocess.CalledProcessError) as e:
            raise Problem(f"The icon couldn't be added: {e}.")

    # ---- serving -----------------------------------------------------------------
    def allowed(self, request):
        ok = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = request.headers.get("Origin")
        return request.headers.get("Host") in ok and (origin is None or origin in {f"http://{h}" for h in ok})

    async def page(self, request):
        if not self.allowed(request):
            return web.Response(status=403)
        return web.FileResponse(HERE / "index.html", headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})

    async def extra(self, request):
        """The icon, and the description browsers use to install the page as an app."""
        if request.path != "/app.webmanifest":
            file = HERE / ("fonts" if request.path.startswith("/fonts/") else "icon") / Path(request.path).name
            return web.FileResponse(file) if file.is_file() else web.Response(status=404)
        return web.json_response({"name": "Drama Studio", "short_name": "Drama Studio", "start_url": "/", "display": "standalone", "background_color": "#14141a", "theme_color": "#14141a",
                                  "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}]}, content_type="application/manifest+json")

    async def stop(self, request):
        """The starter closes an older version this way, after an update."""
        if not self.allowed(request) or request.content_type != "application/json" or self.current or self.making:
            return web.Response(status=403)
        self.leaving = True
        asyncio.get_running_loop().call_later(0.4, lambda: asyncio.create_task(self.leave()))
        return web.json_response({"ok": True})

    async def hello(self, request):
        return web.json_response({"studio": True, "root": str(ROOT), "code": prereqs.CODE, "busy": bool(self.current or self.making), "leaving": self.leaving, "version": update.VERSION, "since": self.since})

    async def socket(self, request):
        if not self.allowed(request):
            return web.Response(status=403)
        ws = web.WebSocketResponse(max_msg_size=96 * 1024 * 1024, heartbeat=30)
        await ws.prepare(request)
        ws.queue = asyncio.Queue()
        self.sockets.add(ws)

        async def pump():
            while True:
                await ws.send_str(await ws.queue.get())

        async def answer(m):
            out = {"id": m.get("id")}
            counts = m.get("method") not in ("update", "packed")
            self.calls += counts
            try:
                fn = getattr(self, f"rpc_{m['method']}", None)
                if not fn:
                    raise Problem("The app asked for something this version doesn't know. Quit and reopen Drama Studio.")
                out["result"] = await fn(**(m.get("params") or {}))
            except Problem as e:
                out["error"] = str(e)
            except Exception as e:
                out["error"] = f"Unexpected problem: {type(e).__name__}: {e}"
            finally:
                self.calls -= counts
            ws.queue.put_nowait(json.dumps(out))

        sender = asyncio.create_task(pump())
        tasks = set()
        try:
            async for m in ws:
                if m.type == aiohttp.WSMsgType.TEXT:
                    t = asyncio.create_task(answer(json.loads(m.data)))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
        finally:
            self.sockets.discard(ws)
            sender.cancel()
        return ws

    async def main(self):
        self.http = aiohttp.ClientSession()
        app = web.Application()
        app.add_routes([web.get("/", self.page), web.get("/hello", self.hello), web.get("/ws", self.socket), web.post("/stop", self.stop), web.get("/icon.png", self.extra), web.get("/cover.png", self.extra), web.get("/fonts/{name}", self.extra), web.get("/app.webmanifest", self.extra)])
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
        print(f"studio on http://127.0.0.1:{PORT}", flush=True)
        self.over = asyncio.Event()
        jobs = [asyncio.create_task(t) for t in (self.watch_comfy(), self.watch_others(), self.watch_computer(), self.watch_idle(), self.watch_updates(), self.worker(), self.over.wait())]
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for t in jobs:
            t.cancel()
        self.deaf()
        for ws in list(self.sockets):
            await ws.close()
        await self.http.close()
        await runner.cleanup()
        for t in done:
            t.result()  # a part that broke says so in the log


async def start():
    await Studio().main()


if __name__ == "__main__":
    asyncio.run(start())
