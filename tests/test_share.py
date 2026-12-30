"""The share sheet's server side: one session per share, a pick starts a job."""
import json
import time
import unittest

from tests.support import YT_FORMATS, FakeYtDlp, TempHomeTest
from nazel import engine, state


class ShareSessionTest(TempHomeTest):
    def setUp(self):
        super().setUp()
        self.ytdlp = FakeYtDlp().install(self)
        self.state = state.State()
        self.engine = engine.Engine(self.state)

    def wait_ready(self, session_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            session = self.engine.share_get(session_id)
            if session and session["status"] != "scanning":
                return session
            time.sleep(0.02)
        self.fail("share session never finished scanning")

    def test_a_share_extracts_its_own_qualities_without_touching_the_page(self):
        session = self.engine.share_start("شوف https://example.com/video")
        self.assertIn(session["status"], ("scanning", "ready"))
        ready = self.wait_ready(session["id"])
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(ready["title"], "Test")
        self.assertTrue(ready["video"])
        self.assertTrue(ready["audio"])
        # the ordinary scan state is untouched
        self.assertEqual(self.state.rows, [])
        self.assertEqual(self.state.url, "")

    def test_picking_a_quality_starts_a_job_and_keeps_the_page_alone(self):
        session = self.engine.share_start("https://example.com/video")
        ready = self.wait_ready(session["id"])
        # a single-file video row: merging needs ffmpeg, which the phone has not
        row = next(r for r in ready["video"] if r["kind"] == "video")
        result = self.engine.share_pick(ready["id"], row["id"])
        self.assertTrue(result["accepted"])
        job = self.engine.job_store.get(result["job_id"])
        self.assertEqual(job["url"], "https://example.com/video")
        self.assertEqual(job["format_id"], row["id"])
        self.assertEqual(self.engine.share_get(ready["id"])["status"], "started")
        self.wait_idle(self.engine)
        self.assertEqual(self.engine.job_store.get(result["job_id"])["state"], "done")

    def test_a_finished_file_is_reported_as_already_downloaded(self):
        session = self.engine.share_start("https://example.com/video")
        ready = self.wait_ready(session["id"])
        row = next(r for r in ready["video"] if r["kind"] == "video")
        first = self.engine.share_pick(ready["id"], row["id"])
        self.wait_idle(self.engine)
        self.assertTrue(first["accepted"])
        second_session = self.engine.share_start("https://example.com/video")
        second = self.wait_ready(second_session["id"])
        again = self.engine.share_pick(second["id"], row["id"])
        self.assertFalse(again["accepted"])
        self.assertEqual(again["existing"]["job_id"], first["job_id"])

    def test_a_bad_share_fails_with_an_arabic_message(self):
        session = self.engine.share_start("مفيش رابط هنا")
        self.assertEqual(session["status"], "failed")
        self.assertIn("الرابط", session["error"])

    def test_a_failed_scan_is_reported_inside_the_session(self):
        self.ytdlp.error = "HTTP Error 429: Too Many Requests"
        session = self.engine.share_start("https://youtube.com/watch?v=x")
        failed = self.wait_ready(session["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertIn("كوكيز", failed["error"])

    def test_unknown_session_and_row_are_refused(self):
        self.assertEqual(self.engine.share_get("nope"), None)
        self.assertFalse(self.engine.share_pick("nope", "1")["accepted"])
        session = self.engine.share_start("https://example.com/video")
        ready = self.wait_ready(session["id"])
        self.assertFalse(self.engine.share_pick(ready["id"], "missing")["accepted"])


class ShareRoutesTest(TempHomeTest):
    def test_share_routes_need_the_session_cookie(self):
        import threading
        import urllib.error
        import urllib.request
        from nazel import server

        self.ytdlp = FakeYtDlp().install(self)
        page_state = state.State()
        worker = engine.Engine(page_state)
        running = server.start(worker, "test-token-1234567890")
        self.addCleanup(running.shutdown)
        base = "http://127.0.0.1:%d" % running.port

        def get(path, cookie=None):
            request = urllib.request.Request(base + path)
            if cookie:
                request.add_header("Cookie", cookie)
            return urllib.request.urlopen(request, timeout=5)

        with self.assertRaises(urllib.error.HTTPError) as refused:
            get("/share?t=wrong&u=https://example.com/v")
        self.assertEqual(refused.exception.code, 403)

        response = get("/share?t=test-token-1234567890&u=https://example.com/v")
        self.assertEqual(response.status, 200)
        cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertIn("بيجيب الجودات", response.read().decode("utf-8"))

        request = urllib.request.Request(base + "/api/share/start", method="POST",
                                         data=json.dumps({"url": "https://example.com/v"}).encode(),
                                         headers={"Content-Type": "application/json"})
        request.add_header("Cookie", cookie)
        started = json.loads(urllib.request.urlopen(request, timeout=5).read())
        self.assertTrue(started["id"])
        ready = self.wait_ready(worker, started["id"])
        self.assertEqual(ready["status"], "ready")

    def wait_ready(self, worker, session_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            session = worker.share_get(session_id)
            if session and session["status"] != "scanning":
                return session
            time.sleep(0.02)
        self.fail("share session never finished scanning")


if __name__ == "__main__":
    unittest.main()
