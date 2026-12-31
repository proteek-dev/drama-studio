"""What Drama Studio needs on this computer: checks each part, and downloads what is missing.

One download at a time. Each file's size and SHA-256 fingerprint must match before it is put in place and the next one starts.
A download that was cut off carries on where it stopped. Uses only what comes with Python, because it runs before anything is installed.
"""
import collections
import hashlib
import importlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import machine

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RUNTIME = ROOT / "runtime"
DATA = Path(os.environ.get("STUDIO_DATA", HERE / "data")).resolve()
LIST = json.loads((HERE / "prerequisites.json").read_text(encoding="utf-8"))
SYSTEM = "mac" if machine.MAC else "windows"
SKIP = set(os.environ.get("STUDIO_SKIP", "").split(","))  # for automatic tests: "models", "voice", "speech", "agreement"
SPARE = 5 * 10**9  # disk space left alone, for clips and for the computer itself
GB = 10**9
# tells a running studio from newer files on disk
CODE = hashlib.sha256(b"".join(p.read_bytes() for p in sorted([*HERE.glob("*.py"), HERE / "index.html", HERE / "setup.html", HERE / "prerequisites.json"]) if p.is_file())).hexdigest()[:16]
H3_TERMS = "https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE"
FISH_TERMS = "https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md"


class Stop(Exception):
    """A pause or a problem, in words for the person at the screen."""


def read(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write(name, value):
    DATA.mkdir(parents=True, exist_ok=True)
    part = DATA / f"{name}.part"
    part.write_text(json.dumps(value, indent=1), encoding="utf-8")
    part.replace(DATA / name)


# ---- what is already here ---------------------------------------------------------
def agreed():
    return "agreement" in SKIP or bool(read("agreement.json", {}).get("agreed"))


def agree():
    write("agreement.json", {"agreed": time.strftime("%Y-%m-%d %H:%M:%S"), "h3": H3_TERMS, "fish": FISH_TERMS, "outside": ["European Union", "United Kingdom", "South Korea", "United States"]})


def mark(path):
    st = path.stat()
    return [st.st_size, st.st_mtime_ns]


class Checked:
    """Files whose fingerprint was right, with their size and date, so a start doesn't have to read 58 GB again."""
    lock = threading.Lock()

    @staticmethod
    def has(m):
        try:
            return read("checked.json", {}).get(m["to"]) == [m["sha256"], *mark(ROOT / m["to"])]
        except OSError:
            return False

    @classmethod
    def add(cls, m):
        with cls.lock:
            write("checked.json", read("checked.json", {}) | {m["to"]: [m["sha256"], *mark(ROOT / m["to"])]})

    @classmethod
    def forget(cls):
        with cls.lock:
            write("checked.json", {})


def part(m):
    """What a model file is for: "voice" speaks, "speech" understands what is said, and "models" draw."""
    return {"voice-model": "voice", "speech-model": "speech"}.get(m["to"].split("/")[0], "models")


def models():
    return [m for m in LIST["models"] if part(m) not in SKIP]


def installed():
    importlib.invalidate_caches()
    return {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d.version for d in importlib.metadata.distributions() if d.metadata["Name"]}


def lost_libraries():
    have = installed()
    return [x for x in LIST["libraries"][SYSTEM] if have.get(re.sub(r"[-_.]+", "-", x["name"]).lower()) != x["version"]]


def code_there(c):
    try:
        return (ROOT / c["to"] / ".version").read_text().strip() == c["commit"]
    except OSError:
        return False


def python_ok():
    return platform.python_version().startswith(LIST["python"] + ".")


def missing(only=None):
    """The names of the parts that aren't here. only: "voice", "speech" or "models", to look at what just that needs."""
    out = [] if agreed() else ["your agreement to the licences"]
    out += [] if python_ok() else [f"Python {LIST['python']}"]
    out += [x["name"] for x in lost_libraries()]
    if only in (None, "models"):
        out += [c["name"] for c in LIST["code"] if not code_there(c)]
    out += [m["what"] for m in models() if not Checked.has(m) and only in (None, part(m))]
    return out


# ---- the computer itself -------------------------------------------------------------
def computer():
    """Checks of the machine: [{"name", "found", "state": ok|warn|bad, "advice"}]."""
    c = machine.computer()
    rows = []

    def add(name, found, state, advice=""):
        rows.append({"name": name, "found": found, "state": state, "advice": advice})

    gb = lambda n: f"{n / 2**30:.0f} GB"
    if machine.MAC:
        major = int((platform.mac_ver()[0] or "0").split(".")[0])
        add("System", c["system"], "ok" if major >= 15 else "bad", "" if major >= 15 else "The voice engine needs macOS 15 or newer. Update in System Settings, General, Software Update.")
        add("Graphics", c["gpu"] or "Intel Mac", "ok" if c["gpu"] else "bad", "" if c["gpu"] else "Rendering needs a Mac with an Apple chip (M1 or newer).")
        few = c["memory"] < 23 * 2**30
        add("Memory", gb(c["memory"]), "warn" if few else "ok", "Tested with 24 GB. With less, renders will be very slow or stop for lack of memory." if few else "")
    else:
        add("System", c["system"], "ok" if c["ok"] else "bad", "" if c["ok"] else "Drama Studio needs 64-bit Windows 10 or 11 on an Intel or AMD processor.")
        if not c["gpu"]:
            add("Graphics", "No NVIDIA card found", "bad", "Rendering needs an NVIDIA card, best with 16 GB or more of its own memory. If you have one, install its driver from nvidia.com and check again.")
        else:
            driver = int(re.match(r"\d+", c["driver"] or "0")[0])
            old = re.search(r"GTX|Quadro [PM]\d|TITAN X", c["gpu"])
            if old:
                add("Graphics", c["gpu"], "bad", "This card is too old for the graphics library. An RTX 20 series card or newer is needed.")
            elif driver < 580:
                add("Graphics", f"{c['gpu']}, driver {c['driver']}", "bad", "The driver is too old. Install the newest one from nvidia.com, then check again.")
            else:
                small = c["vram"] < 15 * 2**30
                add("Graphics", f"{c['gpu']}, {gb(c['vram'])}", "warn" if small else "ok", "16 GB or more is recommended. With less, renders will be slow and may stop for lack of memory." if small else "")
        few = c["memory"] < 31 * 2**30
        add("Memory", gb(c["memory"]), "warn" if few else "ok", "32 GB or more is recommended." if few else "")
    free, need = shutil.disk_usage(ROOT).free, to_fetch()["disk"]
    add("Free space", f"{free / GB:.0f} GB free", "ok" if free > need else "bad", "" if free > need else f"The setup needs about {need / GB:.0f} GB. Free up some space, or move this folder to a larger disk.")
    long = machine.WIN and len(str(ROOT)) > 90
    if long:
        add("Folder", str(ROOT), "warn", "Windows has trouble with long folder names. Move Drama Studio somewhere short, such as C:\\DramaStudio.")
    if re.search(r"OneDrive|Dropbox|Google ?Drive|iCloud|Mobile Documents", str(ROOT), re.I):
        add("Folder", str(ROOT), "warn", "This folder is synced to the cloud, which would upload about 60 GB. Move Drama Studio out of it first.")
    return rows


def best_file(lib):
    """The file made for exactly this system, out of the ones that would run."""
    if len(lib["files"]) == 1:
        return lib["files"][0]
    from pip._vendor.packaging.tags import sys_tags
    from pip._vendor.packaging.utils import parse_wheel_filename
    rank = {t: i for i, t in enumerate(sys_tags())}
    return min(lib["files"], key=lambda f: min((rank.get(t, 10**6) for t in parse_wheel_filename(f["file"])[3]), default=10**6))


def part_of(target):
    return target.with_name(target.name + ".part")


def to_fetch():
    """What is still to download, and the disk space it takes once unpacked."""
    libs = sum(best_file(x)["size"] for x in lost_libraries())
    code = sum(c["size"] for c in LIST["code"] if not code_there(c))
    big = [m for m in models() if not Checked.has(m)]
    have = sum((ROOT / m["to"]).stat().st_size if (ROOT / m["to"]).is_file() else part_of(ROOT / m["to"]).stat().st_size if part_of(ROOT / m["to"]).is_file() else 0 for m in big)
    left = max(0, sum(m["size"] for m in big) - have)
    return {"bytes": libs + code + left, "disk": round(libs * 3.5 + code * 4 + left) + (SPARE if libs + code + left else 0)}


def survey():
    """Every part in plain words, for the setup screen and for About."""
    lost = {x["name"] for x in lost_libraries()}
    libs = LIST["libraries"][SYSTEM]
    group = lambda name, found, ok, size, items=None: {"name": name, "found": found, "ok": ok, "size": size, "items": items or []}
    out = [
        group("Python", platform.python_version(), python_ok(), 0),
        group("Libraries", f"{len(libs) - len(lost)} of {len(libs)}", not lost, sum(best_file(x)["size"] for x in libs), [{"name": f"{x['name']} {x['version'].split('+')[0]}", "ok": x["name"] not in lost, "size": best_file(x)["size"]} for x in libs]),
    ]
    out += [group(c["name"], "Ready" if code_there(c) else "Missing", code_there(c), c["size"], [{"name": f"{c['repo']}, {c['licence']}", "ok": code_there(c), "size": c["size"]}]) for c in LIST["code"]]
    for name, kind in (("Video models", "models"), ("Voice model", "voice"), ("Speech recognition", "speech")):
        rows = [m for m in models() if part(m) == kind]
        ok = [Checked.has(m) for m in rows]
        if rows:
            out.append(group(name, f"{sum(ok)} of {len(ok)} files", all(ok), sum(m["size"] for m in rows), [{"name": m["what"], "file": m["to"].rsplit("/", 1)[1], "from": m["from"], "licence": m["licence"], "ok": k, "size": m["size"]} for m, k in zip(rows, ok)]))
    return out


# ---- downloading ------------------------------------------------------------------------
def secure():
    """The computer's own list of trusted sites plus the one that comes with pip: a new Windows PC may not have them all yet."""
    ctx = ssl.create_default_context()
    try:
        from pip._vendor import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return ctx


class Setup:
    """The whole setup, one step after the other, on a thread of its own. `state` is what the screen shows."""

    def __init__(self):
        self.state = {"phase": "idle", "item": None, "stage": None, "done": 0, "total": 0, "itemDone": 0, "itemTotal": 0, "speed": 0, "left": None, "error": None, "log": []}
        self.pause = threading.Event()
        self.thread = None
        self.recent = collections.deque()
        self.ctx = secure()

    def start(self, again=False):
        if self.thread and self.thread.is_alive():
            return
        if not agreed():
            raise Stop("Allow the setup first.")
        self.pause.clear()
        self.thread = threading.Thread(target=self.run, args=(again,), daemon=True)
        self.state.update(phase="working", error=None, stage="Checking what is already here")
        self.thread.start()

    def run(self, again):
        awake = machine.stay_awake()
        try:
            self.everything(again)
            self.state.update(phase="done", item=None, stage=None, left=0, speed=0)
        except Stop as e:
            self.state.update(phase="paused" if self.pause.is_set() else "failed", stage=None, speed=0, left=None, error=None if self.pause.is_set() else str(e))
        except Exception as e:
            self.state.update(phase="failed", stage=None, speed=0, left=None, error=f"Unexpected problem: {type(e).__name__}: {e}"[:400])
        finally:
            awake()
            if self.state["error"]:
                print(self.state["error"], flush=True)

    def everything(self, again):
        if not python_ok():
            raise Stop(f"This is Python {platform.python_version()}, but {LIST['python']} is needed. Close this window and start Drama Studio with its own starter file.")
        if again:
            Checked.forget()
        self.state["log"] = []
        self.adopt()
        need = to_fetch()
        if shutil.disk_usage(ROOT).free < need["disk"]:
            raise Stop(f"There isn't enough free space. The setup needs about {need['disk'] / GB:.0f} GB, and {shutil.disk_usage(ROOT).free / GB:.0f} GB is free.")
        self.state.update(done=0, total=need["bytes"])
        self.recent.clear()
        self.get_libraries()
        for c in LIST["code"]:
            if not code_there(c):
                self.get_code(c)
        self.own_node()
        for m in models():
            if not Checked.has(m):
                target = ROOT / m["to"]
                self.fetch(m["what"], m["url"], target, m["size"], m["sha256"])
                Checked.add(m)
                self.log(m["what"])
        if lost := missing():
            raise Stop(f"Something is still missing: {', '.join(lost[:3])}. Press Try again.")

    def log(self, what):
        self.state["log"].append(what)
        print(f"ready: {what}", flush=True)

    def adopt(self):
        """Model files that are already in place, such as ones copied from another computer, are checked instead of downloaded again."""
        for m in models():
            target = ROOT / m["to"]
            if not Checked.has(m) and target.is_file():
                if target.stat().st_size == m["size"] and self.digest(target, m["what"]).hexdigest() == m["sha256"]:
                    Checked.add(m)
                    self.log(m["what"])
                elif not part_of(target).exists():
                    target.replace(part_of(target))  # not the right file: perhaps the start of one
                else:
                    target.unlink()

    def digest(self, path, what, limit=None):
        """Reads a file and returns its running fingerprint."""
        h, size, at = hashlib.sha256(), limit or path.stat().st_size, 0
        self.state.update(item=what, stage="Checking", itemDone=0, itemTotal=size, speed=0)
        with open(path, "rb") as f:
            while at < size and (b := f.read(min(2**23, size - at))):
                if self.pause.is_set():
                    raise Stop("Paused")
                h.update(b)
                at += len(b)
                self.state["itemDone"] = at
        return h

    def moved(self, n):
        """Counts downloaded bytes and works out the speed over the last ten seconds."""
        now = time.monotonic()
        self.state["done"] += n
        self.recent.append((now, n))
        while self.recent and now - self.recent[0][0] > 10:
            self.recent.popleft()
        span = now - self.recent[0][0]
        if span > 1:
            self.state["speed"] = sum(x for _, x in self.recent) / span
            self.state["left"] = max(0, self.state["total"] - self.state["done"]) / max(1, self.state["speed"])

    def fetch(self, what, url, target, size=None, sha=None):
        """Downloads one file next to its final place, carries on after a break, and only then checks it and moves it in."""
        target.parent.mkdir(parents=True, exist_ok=True)
        part = part_of(target)
        tries = fresh = 0
        while True:
            have = part.stat().st_size if part.is_file() else 0
            if size and have > size:
                part.unlink()
                have = 0
            h = self.digest(part, what) if have else hashlib.sha256()
            self.state.update(item=what, stage="Downloading", itemDone=have, itemTotal=size or 0)
            try:
                if not size or have < size:
                    have = self.stream(url, part, have, h, size)
                if size and have != size:
                    raise ConnectionError("the connection closed early")
            except urllib.error.HTTPError as e:
                if e.code == 416 and have:  # the part is longer than the file: start again
                    self.state["total"] += have
                    part.unlink()
                    continue
                if e.code in (401, 403, 404, 410):
                    raise Stop(f"{what} is no longer at its address ({e.code} from {url.split('/')[2]}). Look for a newer version of Drama Studio.")
                problem = e
            except (OSError, ssl.SSLError, urllib.error.URLError) as e:  # includes timeouts and lost connections
                if isinstance(e, OSError) and e.errno == 28:
                    raise Stop("The disk is full. Free up some space, then press Try again.")
                problem = e
            except Exception as e:
                if type(e).__module__ != "http.client":
                    raise
                problem = e
            else:
                self.state.update(stage="Checking", speed=0)
                if sha is None or h.hexdigest() == sha:
                    part.replace(target)
                    return target
                self.state["total"] += have
                part.unlink()
                fresh += 1
                if fresh > 1:
                    raise Stop(f"{what} arrived damaged twice. Something between this computer and {url.split('/')[2]} changes the file. Try another network.")
                continue
            now = part.stat().st_size if part.is_file() else 0
            tries = 0 if now > have else tries + 1
            if tries > 5:
                raise Stop(f"The connection to {url.split('/')[2]} keeps failing ({getattr(problem, 'reason', None) or problem}). What has arrived is kept. Check the internet connection, then press Try again.")
            self.state.update(stage="Reconnecting", speed=0)
            if self.pause.wait(min(30, 2 ** tries)):
                raise Stop("Paused")

    def stream(self, url, part, have, h, size):
        ask = urllib.request.Request(url, headers={"User-Agent": "DramaStudio", "Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})})
        with urllib.request.urlopen(ask, timeout=60, context=self.ctx) as r:
            if have and (r.status != 206 or not (r.headers.get("Content-Range") or "").startswith(f"bytes {have}-")):
                part.unlink()  # this server only sends whole files: start this one again
                self.state["total"] += have
                raise ConnectionError("this file has to start again")
            with open(part, "ab") as f:
                while b := r.read(2**20):
                    f.write(b)
                    h.update(b)
                    have += len(b)
                    self.state["itemDone"] = have
                    self.moved(len(b))
                    if self.pause.is_set():
                        raise Stop("Paused")
                    if size and have > size:
                        raise Stop(f"{url.split('/')[2]} sent a different file than expected. Look for a newer version of Drama Studio.")
        return have

    # ---- libraries and ComfyUI ---------------------------------------------------------
    def get_libraries(self):
        lost, ready, box = lost_libraries(), [], RUNTIME / "downloads"
        total = len(lost)
        for n, x in enumerate(lost, 1):
            f = best_file(x)
            name = f"{x['name']} {x['version'].split('+')[0]}"
            target = box / f["file"]
            if not (target.is_file() and target.stat().st_size == f["size"] and self.digest(target, name).hexdigest() == f["sha256"]):
                self.fetch(f"{name} (library {n} of {total})", f["url"], target, f["size"], f["sha256"])
            else:
                self.moved(f["size"])
            ready.append(target)
            if n == total or sum(p.stat().st_size for p in ready) > 400 * 10**6:
                self.install(ready)
                ready = []
        if still := lost_libraries():
            raise Stop(f"These libraries didn't install: {', '.join(x['name'] for x in still[:5])}. Press Try again.")
        if total:
            self.log(f"{total} librar{'y' if total == 1 else 'ies'}")

    def install(self, wheels):
        self.state.update(item=f"{len(wheels)} librar{'y' if len(wheels) == 1 else 'ies'}", stage="Installing", itemDone=0, itemTotal=0, speed=0)
        cmd = [str(machine.python()), "-m", "pip", "install", "--no-deps", "--no-index", "--no-warn-script-location", "--disable-pip-version-check", "--no-input", "--force-reinstall", *map(str, wheels)]
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PIP_", "PYTHONPATH", "PYTHONHOME"))}
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env | {"PYTHONUTF8": "1", "PIP_CONFIG_FILE": os.devnull}, **machine.SILENT)
        if done.returncode:
            print(done.stdout[-3000:], done.stderr[-3000:], flush=True)
            why = next((ln for ln in reversed(done.stderr.splitlines()) if "ERROR" in ln), "pip stopped")
            raise Stop(f"A library didn't install. {why.replace('ERROR: ', '')[:300]}")
        for w in wheels:
            w.unlink()

    def get_code(self, c):
        """Downloads a project from GitHub at an exact version, and checks that every file in it is the published one."""
        box = RUNTIME / "downloads" / f"{c['commit']}.zip"
        self.fetch(c["name"], c["url"], box)
        self.state.update(stage="Unpacking", itemDone=0, itemTotal=0)
        try:
            with zipfile.ZipFile(box) as z:
                if tree(z) != c["tree"]:
                    raise zipfile.BadZipFile
                target = ROOT / c["to"]
                for i in z.infolist():
                    path = i.filename.split("/", 1)[1]
                    if not path:
                        continue
                    out = target / path
                    if target.resolve() not in out.resolve().parents:
                        raise Stop(f"{c['name']} holds a file that points outside its folder, so it wasn't unpacked.")
                    if i.is_dir():
                        out.mkdir(parents=True, exist_ok=True)
                    else:
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_bytes(z.read(i))
                        if not machine.WIN and i.external_attr >> 16 & stat.S_IXUSR:
                            out.chmod(0o755)
        except zipfile.BadZipFile:
            box.unlink()
            raise Stop(f"{c['name']} arrived damaged. Press Try again.")
        (target / ".version").write_text(c["commit"])
        box.unlink()
        self.log(c["name"])

    @staticmethod
    def own_node():
        """The small add-on that shows every frame while a shot is being drawn."""
        there = ROOT / "ComfyUI" / "custom_nodes" / "studio_preview"
        there.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / "nodes" / "studio_preview" / "__init__.py", there / "__init__.py")


def tree(z, crlf=()):
    """The fingerprint Git gives to a whole folder of files, worked out from the zip. crlf: the kinds of files that Git stores with other line ends than the zip has."""
    root = {}
    for i in z.infolist():
        path = i.filename.split("/")[1:]
        if i.is_dir() or not path:
            continue
        b, mode = z.read(i), i.external_attr >> 16
        if crlf and path[-1].endswith(crlf):
            b = b.replace(b"\r\n", b"\n")
        d = root
        for x in path[:-1]:
            d = d.setdefault(x, {})
        d[path[-1]] = (b"120000" if stat.S_ISLNK(mode) else b"100755" if mode & 0o111 else b"100644", hashlib.sha1(b"blob %d\0" % len(b) + b).digest())

    def add_up(d):
        out = b""
        for n, v in sorted(d.items(), key=lambda kv: (kv[0] + "/" * isinstance(kv[1], dict)).encode()):
            out += b"40000 " + n.encode() + b"\0" + add_up(v) if isinstance(v, dict) else v[0] + b" " + n.encode() + b"\0" + v[1]
        return hashlib.sha1(b"tree %d\0" % len(out) + out).digest()

    return add_up(root).hex()
