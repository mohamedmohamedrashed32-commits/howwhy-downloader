"""Regressions from the second 2.4.0 review."""
import importlib.util
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from nazel import config, cookies, engine, fallback, jobs, muxer
from nazel.state import State
from tests.support import ROOT, TempHomeTest


class Site(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("Cookie")))
        if self.path == "/away":
            self.send_response(302)
            self.send_header("Location", "http://localhost:%d/end" % self.server.server_port)
            self.end_headers()
            return
        self.send_response(200)
        if self.path == "/unframed":
            # No length and no chunks: the close is the only "end".
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            self.close_connection = True
            return
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class ReviewTest(TempHomeTest):
    def serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Site.seen = []
        return "http://127.0.0.1:%d" % server.server_port

    def jar(self, text):
        config.files_dir().mkdir(parents=True, exist_ok=True)
        cookies.path().write_text(text, encoding="utf-8")

    def test_a_redirect_to_another_host_leaves_the_cookie_behind(self):
        base = self.serve()
        import urllib.request
        request = urllib.request.Request(base + "/away", headers={"Cookie": "login=secret"})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.read(), b"ok")
        self.assertEqual(Site.seen, [("/away", "login=secret"), ("/end", None)])

    def test_a_host_only_cookie_stays_on_its_host(self):
        self.jar("example.com\tFALSE\t/\tFALSE\t0\ta\t1\n")
        self.assertEqual(cookies.header_for("http://example.com/"), "a=1")
        self.assertEqual(cookies.header_for("http://sub.example.com/"), "")

    def test_a_body_with_no_length_is_not_taken_as_complete(self):
        base = self.serve()
        target = self.home / "v.mp4"
        with self.assertRaises(OSError):
            fallback.download(base + "/unframed", target, timeout=5)
        self.assertFalse(target.exists())

    def test_a_waiting_job_goes_back_in_line_after_a_restart(self):
        store = jobs.JobStore()
        row = {"id": "18", "kind": "video"}
        waiting = store.create("https://example.com/v", row, self.home / "j")
        held = store.create("https://example.com/w", row, self.home / "k")
        store.update(held["id"], state="paused")
        with mock.patch.object(engine.Engine, "_dispatch_locked"):
            subject = engine.Engine(State())
        self.assertEqual(subject._queue, [waiting["id"]])

    def test_only_a_public_https_thumbnail_reaches_the_page(self):
        good = "https://i.ytimg.com/vi/x/hq.jpg"
        self.assertEqual(engine.safe_thumbnail(good), good)
        for bad in ("http://i.ytimg.com/a.jpg", "https://127.0.0.1/a", "https://127.1/a",
                    "https://[::1]/a", "https://router.local/a", "https://localhost/a",
                    "https://u@host.com/a", "https://host.com:8443/a", "file:///etc/x"):
            self.assertEqual(engine.safe_thumbnail(bad), "", bad)

    def test_a_chatty_ffmpeg_does_not_hang_the_merge(self):
        fake = self.home / "ffmpeg"
        fake.write_text("#!/bin/sh\nhead -c 1000000 /dev/zero >&2\n"
                        "echo broken >&2\nexit 1\n")
        fake.chmod(0o755)
        with mock.patch.object(muxer.shutil, "which", return_value=str(fake)):
            with self.assertRaisesRegex(OSError, "broken"):
                muxer._mux_ffmpeg("a", "b", self.home / "out.mp4")

    def test_the_manifest_declares_the_viewers_it_looks_for(self):
        source = (ROOT / "tools" / "patch_p4a.py").read_text(encoding="utf-8")
        self.assertIn("<queries>", source)
        self.assertIn("android.intent.action.VIEW", source)
