"""Checks that an update reaches people only through a release, and that nothing of theirs is lost on the way.

Runs the real app in a temporary folder, with a stand-in for GitHub and one for ComfyUI. Needs the app's own Python, with its libraries:

    runtime/python/bin/python3 tests/test_update.py             (Mac)
    runtime\\python\\python.exe tests\\test_update.py             (Windows)
"""
import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
BOX = Path(tempfile.mkdtemp(prefix="drama-update-")).resolve()
APP = BOX / "Drama Studio é"
PORT = int(os.environ.get("TEST_PORT", 8410))  # tests that run at the same time each need their own, 100 apart
COMFY, HUB = PORT + 78, PORT + 79
os.environ.update(STUDIO_PORT=str(PORT), STUDIO_COMFY_PORT=str(COMFY), STUDIO_RELEASES=f"http://127.0.0.1:{HUB}", STUDIO_SKIP="models,voice,speech,agreement", STUDIO_ALLOW="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
os.environ.pop("STUDIO_DATA", None)
shutil.copytree(HERE, APP, ignore=lambda d, names: [n for n in names if n in (".git", "__pycache__", ".DS_Store") or Path(d) == HERE and n in ("runtime", "ComfyUI", "voice-model", "speech-model") or Path(d) == HERE / "studio" and n == "data"])
sys.path.insert(0, str(APP / "studio"))
import av  # noqa: E402
from aiohttp import ClientSession, web  # noqa: E402
from PIL import Image  # noqa: E402

import prereqs  # noqa: E402
import update  # noqa: E402

REPO = update.repo()


def release(version, change=None, tag=None):
    """A release as GitHub would give it out: the app as it is here, with some files changed."""
    commit = hashlib.sha1(f"{version}{time.time()}".encode()).hexdigest()
    files = {p.relative_to(APP).as_posix(): p.read_bytes() for p in APP.rglob("*") if p.is_file() and update.fits(p.relative_to(APP).as_posix())}
    files |= {"studio/version.txt": version.encode(), "studio/brand new.txt": b"new"} | (change or {})
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            i = zipfile.ZipInfo(f"drama-studio-{commit}/{n}")
            i.external_attr = (0o100755 if n.endswith((".sh", ".command", "mac/window")) else 0) << 16
            z.writestr(i, d)
    with zipfile.ZipFile(b) as z:
        tree = prereqs.tree(z, (".bat", ".ps1"))
    tag = tag or f"v{version}"
    return {"tag": tag, "commit": commit, "tree": tree, "zip": b.getvalue(), "json": {"tag_name": tag, "draft": False, "prerelease": False, "body": "> [!NOTE]\n> skip\n\n## New\n\n**Rain** in every [shot](https://x.y).\n\nMore."}}


class Hub:
    """Stands in for GitHub: what is released can change at any moment."""
    out = None

    async def answer(self, q):
        r, path = Hub.out, q.path
        if path == f"/repos/{REPO}/releases/latest" and r:
            return web.json_response(r["json"])
        if r and path == f"/repos/{REPO}/commits/{r['tag']}":
            return web.json_response({"sha": r["commit"], "commit": {"tree": {"sha": r["tree"]}}})
        if r and path == f"/{REPO}/zip/{r['commit']}":
            return web.Response(body=r["zip"])
        return web.json_response({"message": "Not Found"}, status=404)


class Comfy:
    """Stands in for ComfyUI: a render is done when the test says so."""
    asked, done = [], set()

    async def ws(self, q):
        s = web.WebSocketResponse()
        await s.prepare(q)
        async for _ in s:
            pass
        return s

    async def prompt(self, q):
        Comfy.asked.append(f"p{len(Comfy.asked) + 1}")
        return web.json_response({"prompt_id": Comfy.asked[-1]})

    async def queue(self, q):
        return web.json_response({"queue_running": [[0, p, {}] for p in Comfy.asked if p not in Comfy.done], "queue_pending": []})

    async def history(self, q):
        p = q.match_info["id"]
        return web.json_response({p: {"status": {"status_str": "success", "messages": []}, "outputs": {"16": {"images": [{"filename": "clip.mp4", "subfolder": "", "type": "output"}]}}}} if p in Comfy.done else {})


class Window:
    """An open window of the studio."""
    def __init__(self, http):
        self.http, self.n, self.waits, self.jobs, self.update = http, 0, {}, {}, None
        self.can_close, self.typing, self.asked = True, None, 0

    async def open(self):
        self.ws = await self.http.ws_connect(f"ws://127.0.0.1:{PORT}/ws", max_msg_size=0)
        self.task = asyncio.create_task(self.listen())
        s = await self.call("state")
        self.update, self.jobs = s["update"], {j["id"]: j for j in s["jobs"]}
        return s

    async def listen(self):
        async for m in self.ws:
            m = json.loads(m.data)
            if "id" in m:
                self.waits.pop(m["id"]).set_result(m)
            elif m["event"] == "job":
                self.jobs[m["data"]["id"]] = m["data"]
            elif m["event"] == "update":
                self.update = m["data"]
            elif m["event"] == "pack":
                self.asked += 1
                asyncio.create_task(self.pack())

    async def pack(self):
        if self.can_close and self.typing:
            await self.call("put", id=self.typing[0], data=self.typing[1])
        await self.call("packed", ok=self.can_close)

    async def call(self, method, **params):
        self.n += 1
        self.waits[self.n] = f = asyncio.get_running_loop().create_future()
        await self.ws.send_str(json.dumps({"id": self.n, "method": method, "params": params}))
        m = await asyncio.wait_for(f, 60)
        if "error" in m:
            raise RuntimeError(m["error"])
        return m["result"]


def hello():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/hello", timeout=2) as r:
            return json.load(r)
    except (OSError, ValueError):
        return {}


async def until(test, what, seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        got = test()
        if got:
            return got
        await asyncio.sleep(0.1)
    raise AssertionError(f"took too long: {what}")


def launch(*args):
    p = subprocess.run([sys.executable, str(APP / "studio" / "launch.py"), "--no-window", *args], cwd=APP, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=200)
    assert p.returncode == 0


def stop():
    if hello():
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/stop", b"{}", {"Content-Type": "application/json"}), timeout=5).close()
    end = time.time() + 40
    while hello() and time.time() < end:
        time.sleep(0.2)
    time.sleep(0.5)


def app_files():
    return {p.relative_to(APP).as_posix(): p.read_bytes() for p in APP.rglob("*") if p.is_file() and update.fits(p.relative_to(APP).as_posix()) and "__pycache__" not in p.parts}


def treasures():
    """Everything of the person's that an update must leave alone, apart from the plan itself and the logs."""
    out = {}
    for d in ("ComfyUI", "voice-model", "speech-model", "studio/data"):
        for p in (APP / d).rglob("*"):
            if p.is_file() and p.suffix not in (".log", ".db", ".json", ".pid", ".db-journal") and p.name != ".version" and not p.name.startswith("studio_"):  # studio_…: what one render reads, gone when it is done
                out[p.relative_to(APP).as_posix()] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


class Releases(unittest.TestCase):
    def setUp(self):
        self.said, update.ask = update.ask, lambda path: self.answer
        self.addCleanup(setattr, update, "ask", self.said)

    def offered(self, tag, **more):
        self.answer = {"tag_name": tag, "draft": False, "prerelease": False, "body": "Hi", **more}
        return update.latest()

    def test_only_a_newer_full_release_is_offered(self):
        a, b, c = update.number(update.VERSION)
        self.assertEqual(self.offered(f"v{a}.{b}.{c + 1}")["version"], f"{a}.{b}.{c + 1}")
        self.assertEqual(self.offered(f"{a}.{b + 1}")["version"], f"{a}.{b + 1}.0")
        self.assertTrue(self.offered(f"v{a}.{b + 10}.0"), "1.10 is newer than 1.9")
        self.assertIsNone(self.offered(f"v{a}.{b}.{c}"), "this very version")
        self.assertIsNone(self.offered("v0.0.1"))
        self.assertIsNone(self.offered(f"v{a + 1}.0.0", draft=True))
        self.assertIsNone(self.offered(f"v{a + 1}.0.0", prerelease=True))
        self.assertIsNone(self.offered(f"v{a + 1}.0.0-beta"))
        self.assertIsNone(self.offered("nightly"))

    def test_places_of_the_person(self):
        for n in ("studio/data/studio.db", "Studio/Data/x", "comfyui/models/x", "ComfyUI", "voice-model/a", "speech-model/a", "runtime/python/x", "../x", "a/../b", "/etc/x", "C:/x", "a\\b", "studio/data./x", "studio./data/x", "", "a//b"):
            self.assertFalse(update.fits(n), n)
        for n in (".gitignore", ".github/workflows/check.yml", "studio/engine.py", "studio/database.py", "Drama Studio (Mac).command", "studio/nodes/studio_preview/__init__.py"):
            self.assertTrue(update.fits(n), n)
        ours = {x.strip().strip("/").casefold() for x in (HERE / ".gitignore").read_text().splitlines() if x.startswith("/")}
        self.assertEqual(ours, set(update.KEPT), "every folder that .gitignore keeps out of the repository is protected")

    def test_the_first_words_of_the_notes(self):
        self.assertEqual(update.opening("# Hi\r\n\r\n> no\r\n\r\n**Rain** and [snow](https://a.b), `now`.\r\n\r\nMore"), "Rain and snow, now.")
        self.assertLessEqual(len(update.opening("word " * 200)), 301)
        self.assertEqual(update.opening(None), "")


class Updating(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        hub, comfy, self.runners = web.Application(client_max_size=10**8), web.Application(), []
        hub.add_routes([web.get("/{x:.*}", Hub().answer)])
        c = Comfy()
        comfy.add_routes([web.get("/ws", c.ws), web.post("/api/prompt", c.prompt), web.post("/api/free", c.queue), web.get("/api/queue", c.queue), web.get("/api/history/{id}", c.history)])
        for a, port in ((hub, HUB), (comfy, COMFY)):
            r = web.AppRunner(a, shutdown_timeout=1)
            await r.setup()
            await web.TCPSite(r, "127.0.0.1", port).start()
            self.runners.append(r)
        Hub.out, Comfy.asked, Comfy.done = None, [], set()
        self.http = ClientSession()
        self.first = app_files()
        for c in prereqs.LIST["code"]:
            (APP / c["to"]).mkdir(parents=True, exist_ok=True)
            (APP / c["to"] / ".version").write_text(c["commit"])
        for n in ("ComfyUI/models/big.gguf", "ComfyUI/output/studio/old.mp4", "voice-model/v.bin", "speech-model/s.bin", "studio/data/voices/mine.wav", "ComfyUI/input/x"):
            (APP / n).parent.mkdir(parents=True, exist_ok=True)
            (APP / n).write_bytes(n.encode())
        with av.open(str(APP / "ComfyUI" / "output" / "clip.mp4"), "w") as f:
            s = f.add_stream("mpeg4", rate=24)
            s.width, s.height, s.pix_fmt = 64, 64, "yuv420p"
            for _ in range(5):
                f.mux(s.encode(av.VideoFrame.from_image(Image.new("RGB", (64, 64), "red"))))
            f.mux(s.encode())

    async def asyncTearDown(self):
        Comfy.done.update(Comfy.asked)
        await asyncio.sleep(2)
        await self.http.close()
        await asyncio.to_thread(stop)
        for r in self.runners:
            await r.cleanup()
        now = app_files()  # every test starts from the same version
        for n in now.keys() - self.first.keys():
            (APP / n).unlink()
        for n, d in self.first.items():
            if now.get(n) != d:
                (APP / n).write_bytes(d)
        for d in (APP / "runtime", APP / "studio" / "data", APP / "ComfyUI"):
            shutil.rmtree(d, ignore_errors=True)

    async def window(self):
        w = Window(self.http)
        return w, await w.open()

    async def plan(self, w):
        t = await w.call("add", kind="title", data={"name": "Première ✓"})
        e = await w.call("add", kind="episode", parent=t["id"], data={"name": "One"})
        b = io.BytesIO()
        Image.new("RGB", (300, 400), "white").save(b, "PNG")
        shots = []
        for n in ("first", "second", "third"):
            s = await w.call("add", kind="shot", parent=e["id"], data={"name": n, "prompt": "A dot moves", "frames": 22})
            shots.append(await w.call("image", id=s["id"], b64=base64.b64encode(b.getvalue()).decode()))
        return t, shots

    async def test_an_update_during_a_render(self):
        await asyncio.to_thread(launch)
        w, s = await self.window()
        self.assertEqual((s["update"]["version"], s["update"]["release"]), (update.VERSION, None))
        self.assertIsNone((await w.call("update", do="look"))["release"], "a push to main without a release says nothing")
        t, shots = await self.plan(w)
        for x in shots[:2]:
            await w.call("render", shot=x["id"])
        await until(lambda: Comfy.asked, "the first render starts")

        Hub.out = release("90.1.0")
        u = await w.call("update", do="look")
        self.assertEqual((u["release"]["version"], u["release"]["about"], u["later"]), ("90.1.0", "Rain in every shot.", False))
        self.assertTrue((await w.call("update", do="later"))["later"])
        self.assertEqual(hello()["version"], update.VERSION, "Later changes nothing")
        w.typing = (t["id"], {"name": "Typed at the last moment"})
        await w.call("update", do="get")
        await until(lambda: w.update["phase"] == "waiting", "the new version is fetched")
        await asyncio.sleep(3)
        self.assertEqual((hello()["version"], w.asked, len(Comfy.asked)), (update.VERSION, 0, 1), "a running render is left alone")
        before = treasures()
        old = hello()["since"]
        Comfy.done.add("p1")
        await until(lambda: hello().get("since", old) != old, "the new version opens")
        self.assertEqual(hello()["version"], "90.1.0")

        w, s = await self.window()
        kept = treasures()
        self.assertEqual({k: v for k, v in kept.items() if k in before}, before, "work and models are untouched")
        self.assertEqual((s["update"]["result"]["ok"], s["update"]["result"]["to"], s["update"]["release"]), (True, "90.1.0", None))
        items = {x["id"]: x["data"] for x in s["items"]}
        self.assertEqual(items[t["id"]]["name"], "Typed at the last moment")
        self.assertEqual((len(items), len(items[shots[0]["id"]]["clips"])), (5, 1), "the finished clip is in the plan")
        await until(lambda: len(Comfy.asked) == 2, "the queue goes on by itself")
        Comfy.done.add("p2")
        await until(lambda: sum(j["state"] == "done" for j in w.jobs.values()) == 2, "the second render finishes in the new version")
        self.assertEqual((APP / "studio" / "brand new.txt").read_bytes(), b"new")
        if os.name != "nt":
            self.assertTrue(os.access(APP / "studio" / "start.sh", os.X_OK))
        self.assertIsNone((await w.call("update", do="close"))["result"])

    async def test_someone_in_the_middle_of_something(self):
        await asyncio.to_thread(launch)
        w, _ = await self.window()
        _, shots = await self.plan(w)
        for x in shots[:2]:
            await w.call("render", shot=x["id"])
        await until(lambda: Comfy.asked, "the first render starts")
        Hub.out = release("90.1.0")
        await w.call("update", do="look")
        w.can_close = False
        await w.call("update", do="get")
        await until(lambda: w.update["phase"] == "waiting", "the new version is fetched")
        Comfy.done.add("p1")
        await until(lambda: len(Comfy.asked) == 2, "the queue isn't held up by a window that is busy")
        self.assertEqual((hello()["version"], w.asked), (update.VERSION, 1))
        Comfy.done.add("p2")
        await until(lambda: w.asked > 2, "it asks again")
        self.assertEqual(hello()["version"], update.VERSION)
        self.assertIsNone((await w.call("update", do="stop"))["phase"])
        n = w.asked
        await w.call("render", shot=shots[2]["id"])
        await until(lambda: len(Comfy.asked) == 3, "after calling it off, renders start as usual")
        self.assertEqual((w.asked, hello()["version"]), (n, update.VERSION))

    async def test_a_version_that_does_not_open(self):
        await asyncio.to_thread(launch)
        w, _ = await self.window()
        t, _ = await self.plan(w)
        before, files, old = treasures(), app_files(), hello()["since"]
        spoil = b"import sqlite3, prereqs\nc = sqlite3.connect(prereqs.DATA / 'studio.db')\nc.execute('drop table items')\nc.commit()\nraise SystemExit('broken on purpose')\n"
        Hub.out = release("90.1.0", {"studio/engine.py": spoil})
        await w.call("update", do="look")
        await w.call("update", do="get")
        await until(lambda: hello().get("since", old) != old, "the earlier version comes back", 200)
        w, s = await self.window()
        self.assertEqual((s["update"]["version"], s["update"]["result"]["ok"]), (update.VERSION, False))
        self.assertEqual(json.loads((APP / "studio" / "data" / "update.json").read_text(encoding="utf-8"))["later"]["version"], "90.1.0", "it isn't offered again right away")
        self.assertEqual(app_files(), files, "every file is what it was, and nothing was left behind")
        self.assertEqual(treasures(), before)
        self.assertEqual(len(s["items"]), 5, "the plan is back too")
        self.assertTrue((await w.call("update", do="look"))["release"])
        update_file = json.loads((APP / "studio" / "data" / "update.json").read_text(encoding="utf-8"))
        self.assertIsNone(update_file["later"], "asking for it by hand shows it again")

    async def test_releases_that_are_refused(self):
        await asyncio.to_thread(launch)
        w, _ = await self.window()
        files, old = app_files(), hello()["since"]
        good = release("90.1.0")
        for what, out in {"yours": release("90.1.0", {"studio/data/studio.db": b"x"}), "damaged": good | {"zip": good["zip"][:-2000]}, "damaged ": good | {"tree": "0" * 40}, "doesn't work": release("90.1.0", {"studio/prereqs.py": b"1/0"}), "doesn't work ": release("90.1.0", {"studio/reader.py": b"def"})}.items():
            Hub.out = out
            await w.call("update", do="look")
            await w.call("update", do="get")
            await until(lambda: w.update["phase"] is None and w.update["error"], what)
            self.assertIn(what.strip(), w.update["error"])
            self.assertEqual((hello()["since"], app_files() == files), (old, True), "the studio stays open and as it was")

    async def test_new_parts_and_the_setup_screen(self):
        await asyncio.to_thread(launch)
        w, _ = await self.window()
        t, _ = await self.plan(w)
        old = hello()["since"]
        more = json.loads((APP / "studio" / "prerequisites.json").read_text(encoding="utf-8"))
        more["code"][0] |= {"commit": "f" * 40, "size": 3 * 10**6}
        Hub.out = release("90.1.0", {"studio/prerequisites.json": json.dumps(more).encode()})
        await w.call("update", do="look")
        await w.call("update", do="get")
        await until(lambda: w.update["phase"] == "asking", "it says how much more there is to download")
        self.assertEqual((w.update["needs"]["bytes"], hello()["since"]), (3 * 10**6, old))
        await w.call("update", do="agree")
        await until(lambda: hello().get("since", old) != old, "the new version opens")
        self.assertEqual((hello().get("setup"), hello()["version"]), (True, "90.1.0"))
        old = hello()["since"]
        Hub.out = release("90.2.0", {"studio/prerequisites.json": (HERE / "studio" / "prerequisites.json").read_bytes()})
        # The setup screen looks when it opens, so open it again. Closing it this soon after the update must not count as a version that broke down.
        await asyncio.to_thread(stop)
        await asyncio.sleep(5)
        self.assertFalse(hello(), "it stays closed")
        await asyncio.to_thread(launch)
        self.assertEqual((hello().get("setup"), hello()["version"]), (True, "90.1.0"))
        view = lambda: json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/state", timeout=20))["update"]
        for _ in range(50):  # from a thread, because the stand-in for GitHub runs in this one
            if (await asyncio.to_thread(view))["release"]:
                break
            await asyncio.sleep(0.2)
        self.assertEqual((await asyncio.to_thread(view))["release"]["version"], "90.2.0", "the setup screen hears of a version too")
        old = hello()["since"]
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/do", b'{"action": "update"}', {"Content-Type": "application/json"}), timeout=5).close()
        await until(lambda: hello().get("since", old) != old, "a version that repairs the setup opens")
        self.assertEqual((hello().get("studio"), hello()["version"]), (True, "90.2.0"))
        w, s = await self.window()
        self.assertEqual(len(s["items"]), 5)

    async def test_a_power_cut_in_the_middle(self):
        files = app_files()
        Hub.out = release("90.1.0")
        r = Hub.out["json"]
        cut = ("import json, os, sys, update\n"
               "update.prepare({'version': '90.1.0', 'tag': 'v90.1.0', 'page': ''})\n"
               "real, n = update.move, [0]\n"
               "def move(a, b):\n    n[0] += 1\n    if n[0] == 12: os._exit(9)\n    real(a, b)\n"
               "update.move = move\nupdate.swap(json.loads(update.JOB.read_text()))\n")
        self.assertEqual(r["tag_name"], "v90.1.0")
        p = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", cut], cwd=APP / "studio", capture_output=True, text=True)
        self.assertEqual(p.returncode, 9, p.stderr)
        self.assertNotEqual(app_files(), files, "some files are new and some are old")
        await asyncio.to_thread(launch)
        self.assertEqual(app_files(), files)
        _, s = await self.window()
        self.assertEqual((s["update"]["version"], s["update"]["result"]["ok"]), (update.VERSION, False))


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(BOX, ignore_errors=True)
