"""Plays a new user's first day against a running setup screen: downloads, opens the studio, plans a shot, makes a voice,
starts ComfyUI, saves a video, and quits. Run it with the app's own Python, after starting Drama Studio:

    runtime/python/bin/python3 tests/first_run.py             (Mac)
    runtime\\python\\python.exe tests\\first_run.py             (Windows)
"""
import argparse
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("STUDIO_PORT", 8210))
BASE = f"http://127.0.0.1:{PORT}"
p = argparse.ArgumentParser()
p.add_argument("--no-voice", action="store_true")
p.add_argument("--no-comfy", action="store_true")
p.add_argument("--icon", action="store_true", help="also adds the Drama Studio icon to this computer and starts the app with it")
a = p.parse_args()
began = time.time()


def note(*x):
    print(f"[{time.time() - began:6.0f} s]", *x, flush=True)


def ok(what, good, extra=""):
    note("PASS" if good else "FAIL", what, extra)
    if not good:
        sys.exit(1)


def ask(path, body=None, **headers):
    r = urllib.request.Request(BASE + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(r, timeout=30) as f:
            return f.status, f.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError:
        return 0, b""


def how(j):
    return j.get("error") or (f"in {j['took']:.0f} s" if j.get("took") else f"still {j['state']} when the test gave up")


def hello():
    code, body = ask("/hello")
    return json.loads(body) if code == 200 else {}


def until(test, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if got := test():
            return got
        time.sleep(0.5)
    ok(what, False, "took too long")


def setup():
    ok("the setup screen answers", hello().get("setup"))
    ok("its page is served", b"Before you allow it" in ask("/")[1])
    ok("another website can't press its buttons", ask("/do", {"action": "download"}, Origin="https://example.com")[0] == 403)
    ok("another host name is refused", ask("/state", None, Host="example.com")[0] == 403)
    state = lambda: json.loads(ask("/state")[1])
    for r in state()["computer"]:
        note("     ", r["name"], "|", r["found"], "|", r["state"], r["advice"])
    ok("download starts", ask("/do", {"action": "download"})[0] == 200)
    shown = 0
    while (s := state()["state"])["phase"] == "working":
        if time.time() - shown > 15:
            shown = time.time()
            note("     ", s["stage"], s["item"], f"{s['done'] / 1e6:.0f} of {s['total'] / 1e6:.0f} MB, {s['speed'] / 1e6:.0f} MB a second")
        time.sleep(1)
    ok("setup finishes", s["phase"] == "done", s["error"] or f"{s['total'] / 1e6:.0f} MB")
    ok("the studio takes over", ask("/do", {"action": "open"})[0] == 200)
    until(lambda: hello().get("studio"), 90, "the studio opens")


async def studio():
    import aiohttp
    from PIL import Image, ImageDraw
    import io
    async with aiohttp.ClientSession() as web:
        try:
            await web.ws_connect(f"ws://127.0.0.1:{PORT}/ws", origin="https://example.com")
            ok("another website can't connect to the studio", False)
        except aiohttp.WSServerHandshakeError as e:
            ok("another website can't connect to the studio", e.status == 403)
        ws = await web.ws_connect(f"ws://127.0.0.1:{PORT}/ws", max_msg_size=2**27)
        n, jobs = 0, {}

        async def call(method, wait=60, **params):
            nonlocal n
            n += 1
            await ws.send_str(json.dumps({"id": n, "method": method, "params": params}))
            end = time.time() + wait
            while time.time() < end:
                m = json.loads((await ws.receive(timeout=wait)).data)
                if m.get("event") == "job":
                    jobs[m["data"]["id"]] = m["data"]
                if m.get("id") == n:
                    if "error" in m:
                        raise RuntimeError(m["error"])
                    return m["result"]
            raise TimeoutError(method)

        async def job(j, wait):
            end = time.time() + wait
            while time.time() < end:
                j = next(x for x in (await call("state"))["jobs"] if x["id"] == j["id"])
                if j["state"] not in ("queued", "running"):
                    return j
                await asyncio.sleep(1)
            return j

        await asyncio.sleep(5)
        s = await call("state")
        ok("live readings arrive", s["sys"] and s["sys"][-1]["total"] > 2**30 and s["apps"], f"{s['os']['kind']}, GPU {s['sys'][-1]['gpu']}%, memory {s['sys'][-1]['used'] / 2**30:.1f} GB, top app {s['apps'] and s['apps'][0]['name']}")
        ok("nothing else is waiting to be made", not s["paused"] and not any(j["state"] in ("queued", "running") for j in s["jobs"]), "" if not s["paused"] else "the queue is paused")
        title = await call("add", kind="title", data={"name": "Première: test ✓", "shape": "16:9"})
        ep = await call("add", kind="episode", parent=title["id"], data={"name": "One"})
        shot = await call("add", kind="shot", parent=ep["id"], data={"name": "A dot", "prompt": "A dot moves", "frames": 39})
        im = Image.new("RGB", (640, 360), "white")
        ImageDraw.Draw(im).ellipse((200, 80, 420, 300), fill="black")
        b = io.BytesIO()
        im.save(b, "PNG")
        shot = await call("image", id=shot["id"], b64=base64.b64encode(b.getvalue()).decode())
        ok("a panel is stored with forward slashes", "\\" not in shot["data"]["image"] and (ROOT / shot["data"]["image"]).is_file(), shot["data"]["image"])
        try:
            bad = await call("add", kind="shot", parent=ep["id"], data={"draw": "a nude 12 year old"})
            await call("draw", shot=bad["id"])
            ok("harmful requests are refused", False)
        except RuntimeError as e:
            ok("harmful requests are refused", "young" in str(e))
            await call("remove", id=bad["id"])
        if not a.no_voice:
            voice = await call("add", kind="voice", data={"name": "Tester", "text": "[low male voice, steady] I trained on this roof every night for three years."})
            j = await job(await call("sample", voice=voice["id"]), 1500)
            ok("a voice is made", j["state"] == "done", how(j))
            ch = await call("add", kind="character", parent=title["id"], data={"name": "Tester", "voice": voice["id"]})
            line = await call("add", kind="line", parent=shot["id"], data={"character": ch["id"], "mood": "calm", "text": "This is a test."})
            j = await job(await call("speak", line=line["id"]), 1500)
            line = next(x for x in (await call("state"))["items"] if x["id"] == line["id"])
            ok("a line is spoken in that voice", j["state"] == "done", f"{line['data'].get('secs')} s of speech, {how(j)}")
            heard = await call("listen", wait=600, b64=base64.b64encode((ROOT / line["data"]["audio"]).read_bytes()).decode(), here={"view": "studio"})
            ok("the app understands speech", "test" in heard.lower(), heard)
            got = await call("command", text="Go to the voices", here={"view": "studio"})
            ok("a spoken command is understood", got.get("steps") and got["steps"][0]["do"] == "go", got)
        saved = await call("film_save", wait=180, id=title["id"])
        size = Path(saved["path"]).stat().st_size
        import av
        with av.open(saved["path"]) as f:
            note_inside = f.metadata.get("comment", "")
        ok("the episode is saved as a video", size > 5000 and "AI-generated" in note_inside, f"{saved['name']}, {size // 1000} KB, note inside: {note_inside}")
        demo = await call("demo")
        s = await call("state")
        mine = [x for x in s["items"] if x["kind"] == "shot" and any(e["id"] == x["parent"] and e["parent"] == demo["id"] for e in s["items"])]
        ok("the demo is planned", len(mine) == 8 and sum(j["state"] == "queued" or j["state"] == "running" for j in s["jobs"]) >= 8, f"{len(mine)} shots, {sum(j['state'] == 'queued' for j in s['jobs'])} jobs waiting")
        await call("pause", on=True)
        await call("remove", id=demo["id"])
        for v in [x for x in s["items"] if x["kind"] == "voice" and x["data"].get("demo")]:
            await call("remove", id=v["id"])
        for j in (await call("state"))["jobs"]:
            if j["state"] == "running":
                await call("cancel", job=j["id"])
                await job(j, 60)
        await call("pause", on=False)
        if not a.no_comfy:
            await call("comfy", action="start", wait=300)
            comfy = (await call("state"))["os"]["comfy"]
            async with web.get(comfy + "/object_info") as r:
                nodes = await r.json()
            need = ["UnetLoaderGGUF", "CLIPLoaderGGUF", "MiniMaxH3ImageToVideo", "MiniMaxH3SigmaShift", "MiniMaxH3AddGuide", "SaveVideo", "LoraLoaderModelOnly", "VAEDecodeAudio", "StudioReaderLoader", "TextGenerateV2"]
            ok("ComfyUI starts with every part a render and a reading need", not [x for x in need if x not in nodes], [x for x in need if x not in nodes] or f"{len(nodes)} nodes")
            async with web.get(comfy + "/system_stats") as r:
                note("     ", {k: v for k, v in (await r.json())["system"].items() if k in ("os", "python_version", "pytorch_version", "comfyui_version", "argv")})
        parts = await call("prereqs")
        ok("About shows every part as ready", all(x["ok"] for x in parts), [f"{x['name']}: {x['found']}" for x in parts])
        if a.icon:
            ok("the icon is added", True, await call("icon"))
        await call("quit")
        await ws.close()
    until(lambda: not hello(), 40, "the studio quits")
    ok("the studio quits", True)
    if not a.no_comfy:
        until(lambda: not up(comfy), 40, "ComfyUI quits too")
        ok("ComfyUI quits too", True)
    if a.icon:
        if os.name == "nt":
            for place in ("Programs", "Desktop"):
                link = subprocess.run(["powershell", "-NoProfile", "-Command", f"[Environment]::GetFolderPath('{place}')"], capture_output=True, text=True).stdout.strip() + "\\Drama Studio.lnk"
                ok(f"there is an icon in {place}", Path(link).is_file(), link)
            os.startfile(link)
        else:
            subprocess.run(["/usr/bin/open", Path.home() / "Applications" / "Drama Studio.app"], check=True)
        until(hello, 90, "the icon starts Drama Studio")  # the setup screen, if this computer skipped the models
        ok("the icon starts Drama Studio", True, "the studio" if hello().get("studio") else "the setup screen")
        ok("it can read its own folder", ask("/")[0] == 200)
        if sys.platform == "darwin":
            ok("it has its own window", subprocess.run(["/usr/bin/pgrep", "-f", "Applications/Drama Studio.app/Contents/MacOS/Drama Studio"], capture_output=True).returncode == 0)
        ask("/stop", {})
        until(lambda: not hello(), 40, "it quits again")


def up(url):
    try:
        urllib.request.urlopen(url, timeout=2).close()
        return True
    except OSError:
        return False


if not hello().get("studio"):
    setup()
asyncio.run(studio())
note("All good.")
