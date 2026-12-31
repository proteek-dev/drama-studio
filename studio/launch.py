"""Opens Drama Studio: the setup screen if something is missing, the studio itself if everything is here.

Uses only what comes with Python. The two starters in the main folder, and the icon, run this file.
"""
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import update
if __name__ == "__main__" and not {"--serve", "--updated"} & set(sys.argv) and update.mend():
    sys.exit(subprocess.run([sys.executable, *sys.argv]).returncode)  # the files changed after this one was read
import machine  # noqa: E402
import prereqs  # noqa: E402

BASE = int(os.environ.get("STUDIO_PORT", 8210))
APP = "--app" in sys.argv  # started by the Mac app, which shows the page in its own window
UPDATED = "--updated" in sys.argv  # started by the updater: no message boxes, and the answer is whether the app opened and stayed open
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png"}
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this computer talking to itself never goes through a proxy


def hello(port):
    try:
        with direct.open(f"http://127.0.0.1:{port}/hello", timeout=2) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def free(port):
    with socket.socket() as s:
        if not machine.WIN:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def wait(test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if got := test():
            return got
        time.sleep(0.3)


def start(port, script, *args):
    """Starts the setup screen or the studio on its own, and waits until it answers."""
    log = prereqs.DATA / ("launch.log" if script == "launch.py" else "helper.log")
    env = {**os.environ, "PYTHONUTF8": "1", "STUDIO_PORT": str(port), "STUDIO_COMFY_PORT": os.environ.get("STUDIO_COMFY_PORT", str(port + 78))}
    p = machine.detach([machine.python(), "-u", prereqs.HERE / script, *args], log, cwd=prereqs.ROOT, env=env)
    up = wait(lambda: hello(port) or p.poll() is not None, 60) and hello(port)
    if UPDATED:
        if up:
            wait(lambda: p.poll() is not None, 3)
        elif p.poll() is None:
            p.kill()
            return False
        return p.returncode in (None, 0)  # still open, or closed on purpose. Breaking down gives another number
    if up:
        return True
    try:
        why = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1]
    except (OSError, IndexError):
        why = "It gave no reason."
    machine.say(f"Drama Studio didn't start.\n\n{why[:300]}\n\nThe full message is in {log}")
    return False


def show(port):
    url = f"http://127.0.0.1:{port}/"
    if APP:
        print(url, flush=True)
    else:
        machine.open_window(url, prereqs.ROOT)


def main():
    setup, window = "--setup" in sys.argv, "--no-window" not in sys.argv
    if setup:  # the studio is closing to make room
        wait(lambda: free(BASE), 25)
    if APP:
        try:
            machine.renew_icon(prereqs.ROOT)  # after an update, for the next time it is opened
        except (OSError, subprocess.CalledProcessError):
            pass
    for port in range(BASE, BASE + 10):
        there = hello(port)
        if there and Path(there.get("root", "")) == prereqs.ROOT:
            if there.get("leaving"):  # it was just quit: let it finish closing
                wait(lambda: free(port), 25)
            elif there.get("code") != prereqs.CODE and not there.get("busy"):  # Drama Studio was updated since it started
                direct.open(urllib.request.Request(f"http://127.0.0.1:{port}/stop", data=b"{}", method="POST", headers={"Content-Type": "application/json"}), timeout=5).close()
                wait(lambda: free(port), 25)
            else:
                if window:
                    show(port)
                return True
        if free(port):
            break
    else:
        return None if UPDATED else machine.say("Every place Drama Studio could use on this computer is taken. Restart the computer and try again.")
    ready = start(port, "launch.py", "--serve") if setup or prereqs.missing() else start(port, "engine.py")
    if ready and window:
        show(port)
    return ready


# ---- the setup screen --------------------------------------------------------------------
class Screen:
    def __init__(self, port):
        self.port = port
        self.since = time.time()
        self.setup = prereqs.Setup()
        self.updates = update.Updates()
        self.seen = time.time()
        self.look()
        self.server = ThreadingHTTPServer(("127.0.0.1", port), type("Page", (Page,), {"screen": self}), bind_and_activate=False)
        self.server.allow_reuse_address = not machine.WIN
        self.server.daemon_threads = True
        socketserver.TCPServer.server_bind(self.server)  # HTTPServer's own way also looks up this computer's name, which can take long
        self.server.server_activate()

    def look(self):
        """Checks the computer and every part again."""
        self.looked = self.stand()
        self.computer, self.parts, self.fetch = prereqs.computer(), prereqs.survey(), prereqs.to_fetch()

    def stand(self):
        return len(self.setup.state["log"]), self.setup.state["phase"]

    def busy(self):
        return bool(self.setup.thread and self.setup.thread.is_alive())

    def view(self):
        self.seen = time.time()
        if self.looked != self.stand():
            self.look()
        blocked = [r["advice"] for r in self.computer if r["state"] == "bad"] if not os.environ.get("STUDIO_ANY_COMPUTER") else []
        return {"state": self.setup.state, "agreed": prereqs.agreed(), "computer": self.computer, "blocked": blocked, "parts": self.parts, "fetch": self.fetch,
                "missing": not all(p["ok"] for p in self.parts), "root": str(prereqs.ROOT), "terms": {"h3": prereqs.H3_TERMS, "fish": prereqs.FISH_TERMS}, "files": machine.FILES, "kind": machine.KIND, "update": self.updates.view(), "since": self.since}

    def do(self, action):
        if action == "allow":
            prereqs.agree()
        elif action in ("download", "verify"):
            self.look()
            if self.view()["blocked"]:
                raise prereqs.Stop("This computer is missing something the app can't work without. See the list.")
            self.setup.start(again=action == "verify")
        elif action == "pause":
            self.setup.pause.set()
        elif action == "look":
            self.look()
        elif action == "open":
            if self.busy():
                raise prereqs.Stop("The setup is still running.")
            if lost := prereqs.missing():
                raise prereqs.Stop(f"Still missing: {', '.join(lost[:3])}.")
            threading.Thread(target=self.hand_over, daemon=True).start()
        elif action == "update":
            if not self.updates.release or update.GIT:
                raise prereqs.Stop("There is no newer version.")
            if not self.updates.phase:
                self.updates.phase, self.updates.error = "getting", None
                threading.Thread(target=self.renew, daemon=True).start()
        elif action == "quit":
            self.setup.pause.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            raise prereqs.Stop("Unknown request.")

    def look_for_update(self):
        try:
            if self.updates.view()["auto"]:
                self.updates.look()
        except Exception as e:  # offline, or GitHub is busy
            print(f"no look for a new version: {type(e).__name__}: {e}", flush=True)

    def renew(self):
        """Puts a new version in place. A download that is running stops first, and carries on afterwards where it was."""
        try:
            self.updates.get()
            self.setup.pause.set()
            if self.setup.thread:
                self.setup.thread.join()
            update.begin(self.port)
        except (prereqs.Stop, OSError, subprocess.SubprocessError) as e:
            self.updates.phase, self.updates.error = None, str(e)
        else:
            self.updates.phase = "leaving"
            time.sleep(1)  # let the page see it
            self.server.shutdown()

    def hand_over(self):
        time.sleep(0.3)  # let the answer reach the page first
        self.next = True
        self.server.shutdown()

    def serve(self):
        self.next = False
        threading.Thread(target=self.watch, daemon=True).start()
        threading.Thread(target=self.look_for_update, daemon=True).start()
        self.server.serve_forever(0.3)
        if self.setup.thread:
            self.setup.thread.join(20)
        self.server.server_close()
        if self.next:
            start(self.port, "engine.py")

    def watch(self):
        """With the window closed and nothing being downloaded, the setup screen goes away by itself."""
        while True:
            time.sleep(10)
            if self.busy():
                self.seen = max(self.seen, time.time() - 540)
            elif time.time() - self.seen > 600:
                return self.server.shutdown()


class Page(BaseHTTPRequestHandler):
    screen = None

    def ours(self):
        """Only this computer's own page may talk to the setup, not another website that is open in the browser."""
        ok = {f"127.0.0.1:{self.screen.port}", f"localhost:{self.screen.port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in ok and (origin is None or origin in {f"http://{h}" for h in ok})

    def send(self, body, kind="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.ours():
            return self.send({"error": "not allowed"}, status=403)
        path = self.path.split("?")[0]
        if path == "/hello":
            return self.send({"studio": False, "setup": True, "root": str(prereqs.ROOT), "code": prereqs.CODE, "busy": self.screen.busy(), "version": update.VERSION, "since": self.screen.since})
        if path == "/state":
            return self.send(self.screen.view())
        file = prereqs.HERE / ("setup.html" if path == "/" else "icon/icon.png" if path == "/icon.png" else "fonts/" + Path(path).name if path.startswith("/fonts/") else "none")
        if not file.is_file():
            return self.send({"error": "not here"}, status=404)
        self.send(file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))

    def do_POST(self):
        if not self.ours() or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.send({"error": "not allowed"}, status=403)
        try:
            said = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10000)) or b"{}")
            self.screen.do("quit" if self.path == "/stop" else said.get("action"))
            self.send({"ok": True})
        except prereqs.Stop as e:
            self.send({"error": str(e)}, status=409)
        except (ValueError, AttributeError):
            self.send({"error": "That request couldn't be read."}, status=400)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if "--serve" in sys.argv:
        Screen(BASE).serve()
    else:
        opened = main()
        if UPDATED:
            sys.exit(0 if opened else 1)
