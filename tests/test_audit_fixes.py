"""Regressions found in the 2.4.0 audit."""
from nazel import config, cookies, downloads, engine, logs, settings, transfer
from nazel.state import State
from tests.support import TempHomeTest

URL = "https://example.com/watch"
ROW = {"id": "18", "label": "360p", "kind": "video", "meta": "", "state": "idle",
       "percent": 0, "size": 0, "audio_id": None}


class AuditFixTest(TempHomeTest):
    def subject(self):
        subject = engine.Engine(State())
        subject._dispatch_locked = lambda: None
        subject.sync_notifications = lambda *a, **k: None
        subject.state.update(url=URL, rows=[dict(ROW)])
        return subject

    def test_tapping_a_paused_download_resumes_it(self):
        subject = self.subject()
        self.assertTrue(subject.download("18"))
        job_id = subject.job_store.list()[0]["id"]
        subject._queue.clear()
        subject.job_store.update(job_id, state="paused")
        self.assertTrue(subject.download("18"))
        self.assertEqual(subject.job_store.get(job_id)["state"], "queued")
        self.assertEqual(subject._queue, [job_id])

    def test_a_resumed_job_waits_for_its_old_worker(self):
        subject = engine.Engine(State())
        subject.sync_notifications = lambda *a, **k: None
        started = []
        subject.runner.start_job = started.append
        job = subject.job_store.create(URL, ROW, self.home / "jobs" / "x")
        subject._active.add(job["id"])
        subject._queue.append(job["id"])
        subject.runner.dispatch_locked()
        self.assertEqual(started, [])
        self.assertEqual(subject._queue, [job["id"]])

    def test_a_deleted_file_can_be_downloaded_again(self):
        subject = self.subject()
        job = subject.job_store.create(URL, ROW, self.home / "jobs" / "x")
        saved = self.home / "a.mp4"
        saved.write_bytes(b"x")
        record = downloads.add("a", {"uri": saved.as_uri(), "path": str(saved)}, "video")
        subject.job_store.update(job["id"], state="done", published_uri=record["uri"])
        self.assertIsNotNone(subject._existing_download(URL, "18"))
        saved.unlink()
        self.assertIsNone(subject._existing_download(URL, "18"))

    def test_a_long_emoji_title_still_fits_a_file_name(self):
        source = self.home / "v.mp4"
        source.write_bytes(b"x")
        result = transfer.pretty_name(source, "\U0001F600" * 90)
        self.assertLessEqual(len(result.name.encode("utf-8")), 255)
        self.assertTrue(result.is_file())

    def test_a_cookie_path_stops_at_a_segment(self):
        config.files_dir().mkdir(parents=True, exist_ok=True)
        (config.files_dir() / "cookies.txt").write_text(
            "example.com\tTRUE\t/foo\tFALSE\t0\ta\t1\n", encoding="utf-8")
        self.assertEqual(cookies.header_for("http://example.com/foo/x"), "a=1")
        self.assertEqual(cookies.header_for("http://example.com/foobar"), "")

    def test_wifi_only_refuses_a_string(self):
        with self.assertRaises(ValueError):
            settings.update(wifi_only="false")

    def test_a_video_id_survives_trailing_punctuation(self):
        self.assertIn("?v=abcdefgh123", logs.redact("(https://y.test/w?v=abcdefgh123)"))
