"""The native transfer: what the wrapper does with the Java job's answers."""
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.support import FakeYtDlp, TempHomeTest
from nazel import engine, native
from nazel.state import State

URL = "https://example.com/v"
WITH_URLS = [
    {"format_id": "137", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none",
     "height": 1080, "filesize": 50_000_000, "url": "https://cdn.example.com/137.mp4",
     "http_headers": {"User-Agent": "UA/1.0", "Referer": "https://example.com/"}},
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2",
     "height": 360, "filesize": 9_000_000, "url": "https://cdn.example.com/18.mp4"},
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2",
     "abr": 129, "filesize": 4_000_000, "url": "https://cdn.example.com/140.m4a"},
]


class FakeJob:
    """Stands in for com.nazel.downloader.NativeDownloader."""

    def __init__(self, ok=True, error="", written=0, total=1000, writes=True,
                 boom=None, work_seconds=0.0):
        self.ok, self._error = ok, error
        self._written, self._total = written, total
        self.writes, self.boom, self.work = writes, boom, work_seconds
        self.calls = []
        self.target = ""

    def start(self, url, target, user_agent, referer, cookie="", state_path=""):
        self.calls.append(("start", url, target, user_agent, referer))
        self.cookie = cookie
        self.state_path = state_path
        self.target = target
        if self.work:
            threading.Event().wait(self.work)
        if self.boom:
            raise self.boom
        if self.writes:
            Path(target).write_bytes(b"x" * max(1, self._written or 1))
        return self.ok

    def bytes(self):
        return self._written

    def total(self):
        return self._total

    def error(self):
        return self._error

    def pause(self):
        self.calls.append(("pause",))

    def resume(self):
        self.calls.append(("resume",))

    def cancel(self):
        self.calls.append(("cancel",))


    def test_the_page_cookies_reach_the_native_transfer(self):
        job = FakeJob()
        with mock.patch.object(native.android, "app_instance", return_value=job), \
                mock.patch.object(native.android, "detach_thread"):
            native.download("https://cdn.example.com/137.mp4", str(self.home / "clip.mp4"),
                            headers={"User-Agent": "UA/1.0",
                                     "Referer": "https://example.com/",
                                     "Cookie": "SID=abc; HSID=def"})
        self.assertEqual(job.cookie, "SID=abc; HSID=def",
                         "a login-only host answers 403 without the page's cookies")

class NativeTest(TempHomeTest):
    def install(self, job):
        return mock.patch.object(native.android, "app_instance", return_value=job)

    def target(self, name="out.mp4"):
        folder = self.home / "dl"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / name

    def test_a_finished_transfer_returns_the_file_and_reports_progress(self):
        job = FakeJob(written=1000, total=1000, work_seconds=0.3)
        seen = []
        with self.install(job):
            out = native.download("https://cdn/x.mp4", self.target(), {"User-Agent": "UA/1"},
                                  progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(out, self.target())
        self.assertTrue(self.target().is_file())
        self.assertTrue(seen, "progress was never reported")
        self.assertEqual(seen[-1], (1000, 1000))
        self.assertEqual(job.calls[0][3], "UA/1")
        self.assertIn(("resume",), job.calls)

    def test_the_java_error_text_reaches_the_caller(self):
        job = FakeJob(ok=False, error="java.io.IOException: HTTP 403 for https://cdn/x.mp4")
        with self.install(job):
            with self.assertRaises(OSError) as caught:
                native.download("https://cdn/x.mp4", self.target())
        self.assertIn("HTTP 403", str(caught.exception))

    def test_a_bridge_failure_is_reported_with_its_type(self):
        job = FakeJob(boom=RuntimeError("no such class"))
        with self.install(job):
            with self.assertRaises(OSError) as caught:
                native.download("https://cdn/x.mp4", self.target())
        self.assertIn("RuntimeError", str(caught.exception))
        self.assertIn("no such class", str(caught.exception))

    def test_a_pause_raises_the_pause_signal_not_a_failure(self):
        from nazel.transfer import PauseRequested
        job = FakeJob(written=10, total=1000, work_seconds=0.3)
        control = {"pause": False, "cancel": False}
        with self.install(job):
            timer = threading.Timer(0.1, lambda: control.update(pause=True))
            timer.start()
            self.addCleanup(timer.cancel)
            with self.assertRaises(PauseRequested):
                native.download("https://cdn/x.mp4", self.target(), control=control)
        self.assertIn(("pause",), job.calls)

    def test_a_cancel_raises_the_cancel_signal_not_a_failure(self):
        from nazel.transfer import CancelRequested
        job = FakeJob(written=10, total=1000, work_seconds=0.3)
        control = {"pause": False, "cancel": False}
        with self.install(job):
            timer = threading.Timer(0.1, lambda: control.update(cancel=True))
            timer.start()
            self.addCleanup(timer.cancel)
            with self.assertRaises(CancelRequested):
                native.download("https://cdn/x.mp4", self.target(), control=control)
        self.assertIn(("cancel",), job.calls)

    def test_the_class_comes_from_the_app_loader_on_the_calling_thread(self):
        # The phone's own failure: a plain autoclass here cannot see classes.dex.
        seen = {}

        def failing(name):
            seen["name"] = name
            seen["thread"] = threading.current_thread().name
            raise RuntimeError("ClassNotFoundException: com.nazel.downloader.NativeDownloader")

        with mock.patch.object(native.android, "app_instance", side_effect=failing):
            with self.assertRaises(OSError) as caught:
                native.download("https://cdn/x.mp4", self.target())
        self.assertEqual(seen["name"], "com.nazel.downloader.NativeDownloader")
        self.assertEqual(seen["thread"], threading.current_thread().name)
        self.assertIn("ClassNotFoundException", str(caught.exception))

    def test_the_worker_detaches_from_the_jvm_before_it_exits(self):
        job = FakeJob(written=1000, total=1000, work_seconds=0.2)
        detached = []
        with self.install(job), \
                mock.patch.object(native.android, "detach_thread",
                                  side_effect=lambda: detached.append(threading.current_thread().name)):
            native.download("https://cdn/x.mp4", self.target())
        self.assertEqual(len(detached), 1, "the worker never detached")
        self.assertNotEqual(detached[0], threading.current_thread().name)

    def test_native_is_off_until_the_app_runs_on_android(self):
        self.assertFalse(native.available())


class PlainMapTest(TempHomeTest):
    def test_a_plain_http_format_keeps_its_url_for_the_native_transfer(self):
        FakeYtDlp(info={"id": "vid123", "title": "Test", "formats": WITH_URLS}).install(self)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(engine.muxer, "available", return_value=True).start()
        subject = engine.Engine(State())
        self.assertTrue(subject.scan(URL))
        self.wait_idle(subject)
        plain = subject._plain["137"]
        self.assertEqual(plain["url"], "https://cdn.example.com/137.mp4")
        self.assertEqual(plain["headers"]["Referer"], "https://example.com/")
        self.assertEqual(plain["id"], "vid123")
        self.assertEqual(plain["ext"], "mp4")
        # A format the extractor did not hand a URL is not in the map.
        self.assertNotIn("251", subject._plain)

    def test_a_direct_format_is_downloaded_by_the_native_transfer(self):
        FakeYtDlp(info={"id": "vid123", "title": "Test", "formats": WITH_URLS}).install(self)
        mock.patch.object(engine.muxer, "available", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        subject = engine.Engine(State())
        self.assertTrue(subject.scan(URL))
        self.wait_idle(subject)
        calls = []
        states = []

        def fake_download(url, target, headers=None, progress=None, control=None,
                          state_path=None):
            calls.append((url, str(target), headers))
            states.append(state_path)
            Path(target).write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            if progress:
                progress(2064, 2064)
            return target

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=fake_download):
            self.assertTrue(subject.download("18"))
            self.wait_idle(subject)
        self.assertEqual(len(calls), 1)
        self.assertTrue(str(states[0]).endswith(".parts"),
                        "the segment state was not put in the job store")
        self.assertEqual(calls[0][0], "https://cdn.example.com/18.mp4")
        self.assertEqual(subject.state.find_row("18")["state"], "done")
        files = sorted(p.name for p in (self.home / "Downloads" / "Nazel").rglob("*")
                       if p.is_file())
        self.assertEqual(files, ["Test.mp4"])

    def test_a_job_still_transfers_after_a_restart_wiped_the_scan(self):
        FakeYtDlp(info={"id": "vid123", "title": "Test", "formats": WITH_URLS}).install(self)
        mock.patch.object(engine.muxer, "available", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        subject = engine.Engine(State())
        self.assertTrue(subject.scan(URL))
        self.wait_idle(subject)

        def fake_download(url, target, headers=None, progress=None, control=None,
                          state_path=None):
            Path(target).write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            return target

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=fake_download):
            self.assertTrue(subject.download("18"))
            self.wait_idle(subject)
        job = subject.job_store.list()[-1]
        self.assertEqual(job["streams"]["18"]["url"], "https://cdn.example.com/18.mp4")

        # A fresh process: the scan map is empty, only the job record survives.
        subject._plain.clear()
        calls = []

        def recording(url, target, headers=None, progress=None, control=None, state_path=None):
            calls.append(url)
            return fake_download(url, target)

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=recording):
            folder = self.home / "restart"
            folder.mkdir(parents=True, exist_ok=True)
            subject.fetch(URL, "18", folder, "فيديو", job["id"], 0, 92, {})
        self.assertEqual(calls, ["https://cdn.example.com/18.mp4"],
                         "after a restart the job lost the direct URL")
