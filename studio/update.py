"""New versions: finds out that one was released, and puts it in place without touching anything the person made.

Only a full release on GitHub counts. A push to main, a draft and a pre-release are not offered to anyone.

An update is the app's own files, about 1 MB. They are checked against GitHub's fingerprint of that release, and tried out, before anything changes.
Then the studio closes, a program of its own (--apply) swaps the files, and the studio opens again. If the new version doesn't open, the old one comes back.
Titles, clips, voices, models and the queue live in folders that no release may write to.

Uses only what comes with Python, and loads the rest of the app late: this has to work while the other files are being swapped.
A version is installed by the one before it, so --needs and --apply, job.json and swap.json, and launch.py's --updated have to keep their meaning.
"""
import contextlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BOX = ROOT / "runtime" / "update"
NEW, OLD = BOX / "new", BOX / "old"
JOB, SWAP = BOX / "job.json", BOX / "swap.json"  # what to install; and which files are being swapped right now
KEPT = ("runtime", "comfyui", "voice-model", "speech-model", "studio/data")  # the person's work and the models: .gitignore names the same folders
VERSION = (HERE / "version.txt").read_text(encoding="utf-8").strip()
GIT = (ROOT / ".git").exists()  # a copy made with git is updated with git
TEST = os.environ.get("STUDIO_RELEASES")  # for automatic tests: an address that stands in for GitHub
AGAIN = 6 * 3600  # seconds between two looks
LATER = 3 * 86400  # how long "Later" is quiet about a version


# ---- finding out ---------------------------------------------------------------------
def number(text):
    m = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})(?:\.(\d{1,5}))?", (text or "").strip())
    return m and tuple(int(x or 0) for x in m.groups())


def repo():
    import prereqs
    return prereqs.LIST["home"].split("github.com/")[1].strip("/")


def ask(path):
    import prereqs
    r = urllib.request.Request(f"{TEST or 'https://api.github.com'}/repos/{repo()}/{path}", headers={"User-Agent": "DramaStudio", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(r, timeout=20, context=prereqs.secure()) as f:
        return json.loads(f.read(5 * 10**6))


def opening(notes):
    """The first paragraph of the release notes, as plain words."""
    for p in re.split(r"\n\s*\n", (notes or "").replace("\r", "")):
        p = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", re.sub(r"<[^>]*>", "", p)).strip()
        if p and not re.match(r"[#>|]|```", p):
            p = re.sub(r"\s+", " ", re.sub(r"[*`]|^[-+] ", "", p, flags=re.M))
            return p if len(p) <= 300 else p[:300].rsplit(" ", 1)[0] + "…"
    return ""


def latest():
    """The newest release, if it is newer than this version."""
    try:
        r = ask("releases/latest")
    except urllib.error.HTTPError as e:
        if e.code == 404:  # nothing was ever released
            return None
        raise
    new = number(r.get("tag_name"))
    if not new or r.get("draft") or r.get("prerelease") or new <= number(VERSION):
        return None
    return {"version": ".".join(map(str, new)), "tag": r["tag_name"].strip(), "about": opening(r.get("body")), "page": f"https://github.com/{repo()}/releases/tag/{r['tag_name'].strip()}"}


# ---- getting it ready ------------------------------------------------------------------
def save(path, data, runs=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())  # a power cut right after the swap must not leave empty files
    if runs and os.name != "nt":
        path.chmod(0o755)


def empty(folder):
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)


def fits(name):
    """May a release write to this place?"""
    p = name.casefold()
    return not re.search(r"(^|/)(/|$)|[. ](/|$)|[\\:]", p) and not any(p == k or p.startswith(k + "/") for k in KEPT)


def prepare(release):
    """Downloads a release and checks it, next to the app and without changing the app. Returns what it will want to download itself: {"bytes", "disk"}."""
    import prereqs
    try:
        c = ask(f"commits/{release['tag']}")
    except (OSError, ValueError) as e:
        raise prereqs.Stop(f"The new version couldn't be fetched ({getattr(e, 'reason', None) or e}). Check the internet connection and try again.")
    commit, tree = c["sha"], c["commit"]["tree"]["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise prereqs.Stop("GitHub gave an answer that can't be right. Try again later.")
    empty(NEW)
    file = BOX / f"{commit}.zip"
    prereqs.Setup().fetch(f"Drama Studio {release['version']}", f"{TEST or 'https://codeload.github.com'}/{repo()}/zip/{commit}", file)
    try:
        with zipfile.ZipFile(file) as z:
            if prereqs.tree(z, (".bat", ".ps1")) != tree:
                raise zipfile.BadZipFile
            for i in z.infolist():
                name = i.filename.split("/", 1)[1]
                if i.is_dir():
                    continue
                if not fits(name) or stat.S_ISLNK(i.external_attr >> 16):
                    raise prereqs.Stop(f"Version {release['version']} holds a file in a place that is yours ({name}), so it wasn't installed.")
                save(NEW / name, z.read(i), runs=bool(i.external_attr >> 16 & stat.S_IXUSR))
    except zipfile.BadZipFile:
        raise prereqs.Stop("The new version arrived damaged. Nothing was changed. Try again.")
    finally:
        file.unlink(missing_ok=True)
    save(NEW / "studio" / "version.txt", (release["version"] + "\n").encode())  # also right when the release was made without raising the number
    needs = trial()
    save(JOB, json.dumps({"from": VERSION, "to": release["version"], "page": release["page"]}).encode())
    return needs


def trial():
    """Lets the new version look at this computer from where it lies. One that can't even do that isn't installed."""
    import machine
    import prereqs
    p = subprocess.run([str(machine.python()), "-B", str(NEW / "studio" / "update.py"), "--needs", str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                       cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1", "STUDIO_DATA": str(prereqs.DATA)}, **machine.SILENT)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print(p.stderr[-2000:], flush=True)
        raise prereqs.Stop("The new version doesn't work on this computer, so it wasn't installed. Nothing was changed.")


def needs(root):
    """Runs in the new version, before it is in place."""
    import prereqs
    for p in HERE.glob("*.py"):
        compile(p.read_bytes(), str(p), "exec")
    prereqs.ROOT = Path(root)
    print(json.dumps(prereqs.to_fetch()))


# ---- putting it in place ---------------------------------------------------------------------
@contextlib.contextmanager
def alone(seconds):
    """Only one program at a time may swap files. The computer itself lets go of this if that program stops. Gives False if it took too long."""
    BOX.mkdir(parents=True, exist_ok=True)
    end = time.time() + seconds
    with open(BOX / "lock", "a+b") as f:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    yield False
                    return
                time.sleep(0.2)
        try:
            yield True
        finally:
            if os.name == "nt":  # a Mac does this by itself when the file closes
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def move(src, dst):
    """Each file is the old one or the new one, never half of it."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    for left in range(40, -1, -1):
        try:
            return os.replace(src, dst)
        except PermissionError:  # Windows: something, often a virus scanner, is still reading it
            if not left:
                raise
            time.sleep(0.25)


def swap(job):
    """Keeps a copy of every file that is about to change, then moves the new ones in."""
    names = [p.relative_to(NEW).as_posix() for p in NEW.rglob("*") if p.is_file()]
    if not names or not all(map(fits, names)):
        raise OSError("the new version isn't complete")
    empty(OLD)
    there = [n for n in names if (ROOT / n).is_file()]
    for n in there:
        save(OLD / n, (ROOT / n).read_bytes(), runs=os.access(ROOT / n, os.X_OK))
    save(SWAP, json.dumps({**job, "changed": there, "added": [n for n in names if n not in there]}).encode())
    for n in names:
        move(NEW / n, ROOT / n)


def put_back():
    """Undoes a swap, whether or not it was finished."""
    s = json.loads(SWAP.read_text(encoding="utf-8"))
    for n in s["changed"]:
        copy = BOX / "back"
        save(copy, (OLD / n).read_bytes(), runs=os.access(OLD / n, os.X_OK))
        move(copy, ROOT / n)
    for n in s["added"]:
        (ROOT / n).unlink(missing_ok=True)
    SWAP.unlink()
    return s


def data():
    return Path(os.environ.get("STUDIO_DATA", HERE / "data")).resolve()


def remember(**change):
    """What this app remembers about updates: the last result, "Later", and whether it looks by itself."""
    file = data() / "update.json"
    try:
        old = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if change:
        old |= change
        save(file.with_name("update.json.part"), json.dumps(old, indent=1).encode())
        move(file.with_name("update.json.part"), file)
    return old


def failed(job, why):
    """The version that didn't work is not offered again for a while. A newer one is, at once."""
    remember(result={"ok": False, "from": job["from"], "to": job["to"], "page": job.get("page"), "why": why}, later={"version": job["to"], "until": time.time() + LATER})


def mend():
    """At every start: waits for an update that is being put in place, and undoes one that was cut off, for example by a power cut. True if files may have changed meanwhile."""
    if not BOX.exists():
        return False
    with alone(0) as mine:
        if mine and not SWAP.exists():
            return False
    with alone(240) as mine:
        if mine and SWAP.exists():
            failed(put_back(), "The computer stopped in the middle of it.")
        return mine


def begin(port):
    """Starts the program that installs the update, and waits until it has taken over. Raises Stop if it doesn't: then nothing has changed and the app stays open."""
    import machine
    import prereqs
    p = machine.detach([machine.python(), "-B", "-u", HERE / "update.py", "--apply", port], prereqs.DATA / "update.log", cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1", "STUDIO_PORT": str(port)})
    end = time.time() + 20
    while time.time() < end and p.poll() is None:
        with alone(0) as mine:
            if not mine:
                return
        time.sleep(0.1)
    if p.poll() is None:
        p.kill()
    raise prereqs.Stop("The update couldn't be started. Nothing was changed.")


def apply(port):
    import launch  # everything that is needed later is loaded now, while all files are from one version
    import machine
    import prereqs
    log = lambda *x: print(time.strftime("%Y-%m-%d %H:%M:%S"), *x, flush=True)

    def opened():
        """Starts the app the way the icon does. It says whether that worked."""
        return subprocess.run([str(machine.python()), str(HERE / "launch.py"), "--no-window", "--updated"], cwd=ROOT, stdin=subprocess.DEVNULL, timeout=150, **machine.SILENT).returncode == 0

    with alone(10) as mine:
        if not mine:
            return log("another update is running")
        job = json.loads(JOB.read_text(encoding="utf-8"))
        log("installing", job["to"], "over", job["from"])
        if not launch.wait(lambda: launch.free(port), 90):
            failed(job, "The studio didn't close in time.")
            return log("the studio didn't close")
        plan, copy, tried = prereqs.DATA / "studio.db", BOX / "studio.db", False
        try:
            copy.unlink(missing_ok=True)
            if plan.exists():  # a new version may write to it before it turns out not to work
                with contextlib.closing(sqlite3.connect(plan)) as a, contextlib.closing(sqlite3.connect(copy)) as b:
                    a.backup(b)
            swap(job)
            remember(result={**job, "ok": True})
            SWAP.replace(BOX / "swapped.json")  # from here on the files are complete, and a start needn't mend anything
            tried = True
            good, why = opened(), "The new version didn't open."
        except (OSError, sqlite3.Error, subprocess.SubprocessError) as e:
            good, why = False, f"{type(e).__name__}: {e}"
        if good:
            JOB.unlink()
            return log("done")
        log("putting", job["from"], "back:", why)
        if tried:
            (BOX / "swapped.json").replace(SWAP)
            if copy.exists():
                for x in ("-journal", "-wal", "-shm"):
                    plan.with_name(plan.name + x).unlink(missing_ok=True)
                move(copy, plan)
        if SWAP.exists():
            put_back()
        failed(job, why)
        log("the earlier version is", "open again" if opened() else "back, but did not open")


# ---- what the studio and the setup screen know about it ------------------------------------------
class Updates:
    def __init__(self):
        self.release = self.needs = self.error = None
        self.phase = None  # or "getting", "asking" (it has more to download), "waiting" (for a render) and "leaving"

    def view(self):
        known = remember()
        later = known.get("later") or {}
        return {"version": VERSION, "git": GIT, "auto": known.get("auto", True), "release": self.release, "phase": self.phase, "needs": self.needs, "error": self.error, "result": known.get("result"),
                "later": bool(self.release) and later.get("version") == self.release["version"] and later.get("until", 0) > time.time()}

    def look(self):
        self.release = latest()

    def get(self):
        """Fetches and checks the new version."""
        self.needs = prepare(self.release)

    def later(self):
        if self.release:
            remember(later={"version": self.release["version"], "until": time.time() + LATER})


if __name__ == "__main__":
    if sys.argv[1:2] == ["--needs"]:
        needs(sys.argv[2])
    elif sys.argv[1:2] == ["--apply"]:
        apply(int(sys.argv[2]))
