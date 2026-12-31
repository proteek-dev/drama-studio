"""Checks the downloader against a small server that misbehaves on purpose. Needs only Python: python tests/test_downloads.py"""
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ["STUDIO_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "studio"))
import machine  # noqa: E402
import prereqs  # noqa: E402

machine.stay_awake = lambda: lambda: None
FILE = bytes(range(256)) * 20000  # 5 MB
SHA = hashlib.sha256(FILE).hexdigest()


class Server(BaseHTTPRequestHandler):
    calls, open_now, most = [], 0, 0

    def do_GET(self):
        cls = Server
        cls.open_now += 1
        cls.most = max(cls.most, cls.open_now)
        try:
            self.answer()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            cls.open_now -= 1

    def answer(self):
        kind, n = self.path.strip("/"), sum(c[0] == self.path.strip("/") for c in Server.calls)
        start = int(re.match(r"bytes=(\d+)-", self.headers.get("Range") or "bytes=0-")[1])
        Server.calls.append((kind, start))
        body = FILE
        if kind == "damaged" or kind == "damaged-once" and n == 0:
            body = b"x" + FILE[1:]
        if kind == "bigger":
            body = FILE + b"more"
        if kind == "gone":
            return self.send_error(404)
        if kind == "busy" and n < 2:
            return self.send_error(503)
        whole = kind == "no-resume"
        part = body if whole else body[start:]
        self.send_response(206 if start and not whole else 200)
        self.send_header("Content-Length", str(len(part)))
        if start and not whole:
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        self.end_headers()
        if kind in ("cut", "no-resume") and n == 0:  # the connection drops after 2 MB
            self.wfile.write(part[:2 * 10**6])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(part)

    def log_message(self, *a):
        pass


class Downloads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        cls.web.server_close()

    def setUp(self):
        self.s = prereqs.Setup()
        self.s.state["total"] = len(FILE)
        self.s.pause.wait = lambda t=None: False  # no waiting between tries
        self.to = Path(tempfile.mkdtemp()) / "folder with spaces" / "file.bin"

    def get(self, kind):
        Server.calls.clear()
        self.s.fetch(kind, f"http://127.0.0.1:{self.web.server_port}/{kind}", self.to, len(FILE), SHA)
        self.assertEqual(self.to.read_bytes(), FILE)
        self.assertFalse(prereqs.part_of(self.to).exists())
        self.assertEqual(self.s.state["done"], self.s.state["total"])

    def test_plain(self):
        self.get("plain")

    def test_carries_on_after_a_break(self):
        self.get("cut")
        self.assertGreater(Server.calls[1][1], 0, "the second request has to start where the first stopped")

    def test_carries_on_after_a_restart(self):
        self.to.parent.mkdir(parents=True)
        prereqs.part_of(self.to).write_bytes(FILE[:3 * 10**6])
        self.s.state["total"] -= 3 * 10**6
        self.get("plain")
        self.assertEqual(Server.calls, [("plain", 3 * 10**6)])

    def test_server_without_resume(self):
        self.get("no-resume")

    def test_busy_server(self):
        self.get("busy")

    def test_damaged_once(self):
        self.get("damaged-once")

    def test_damaged_file_is_never_put_in_place(self):
        with self.assertRaisesRegex(prereqs.Stop, "damaged twice"):
            self.get("damaged")
        self.assertFalse(self.to.exists())

    def test_wrong_file(self):
        with self.assertRaisesRegex(prereqs.Stop, "different file"):
            self.get("bigger")
        self.assertFalse(self.to.exists())

    def test_gone(self):
        with self.assertRaisesRegex(prereqs.Stop, "no longer at its address"):
            self.get("gone")

    def test_pause_keeps_what_arrived(self):
        moved = self.s.moved
        self.s.moved = lambda n: (moved(n), self.s.pause.set())
        with self.assertRaisesRegex(prereqs.Stop, "Paused"):
            self.get("plain")
        self.assertGreater(prereqs.part_of(self.to).stat().st_size, 0)
        self.s.pause.clear()
        self.s.moved = moved
        self.get("plain")

    def test_one_at_a_time(self):
        """The whole setup, with stand-ins for the real files: each one is checked and in place before the next is asked for."""
        root, order = Path(tempfile.mkdtemp()), []
        files = [{"to": f"ComfyUI/models/{n}.bin", "url": f"http://127.0.0.1:{self.web.server_port}/{n}", "size": len(FILE), "sha256": SHA, "what": n, "from": "", "licence": ""} for n in ("one", "two", "three")]
        keep = {k: getattr(prereqs, k) for k in ("ROOT", "RUNTIME", "SKIP", "LIST", "lost_libraries", "python_ok")}
        real = self.s.fetch

        def fetch(what, *a):
            order.append((what, [f["what"] for f in files if prereqs.Checked.has(f)]))
            return real(what, *a)

        self.s.fetch = fetch
        try:
            prereqs.ROOT, prereqs.RUNTIME, prereqs.SKIP = root, root / "runtime", {"agreement"}
            prereqs.LIST, prereqs.lost_libraries, prereqs.python_ok = {**prereqs.LIST, "models": files, "code": []}, lambda: [], lambda: True
            Server.most = 0
            self.s.start()
            self.s.thread.join(30)
            self.assertEqual((self.s.state["phase"], self.s.state["error"]), ("done", None))
            self.assertEqual(order, [("one", []), ("two", ["one"]), ("three", ["one", "two"])])
            self.assertEqual(Server.most, 1)
            (root / files[1]["to"]).write_bytes(b"spoiled")
            self.assertEqual(prereqs.missing(), ["two"], "a changed file has to be noticed")
        finally:
            for k, v in keep.items():
                setattr(prereqs, k, v)


class List(unittest.TestCase):
    def test_every_file_has_a_safe_address_and_a_fingerprint(self):
        data = json.loads((prereqs.HERE / "prerequisites.json").read_text(encoding="utf-8"))
        files = data["models"] + [f for libs in data["libraries"].values() for x in libs for f in x["files"]]
        self.assertGreater(len(files), 200)
        for f in files:
            self.assertRegex(f["url"], r"^https://(huggingface\.co|files\.pythonhosted\.org|download(-r2)?\.pytorch\.org)/")
            self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(f["size"], 0)
        for m in data["models"]:
            self.assertRegex(m["to"], r"^(ComfyUI/models|voice-model|speech-model)/[\w./-]+$")
            self.assertRegex(m["url"], r"/resolve/[0-9a-f]{40}/")


if __name__ == "__main__":
    unittest.main()
