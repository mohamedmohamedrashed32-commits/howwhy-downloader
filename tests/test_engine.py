import shutil
import subprocess
import unittest
import threading
import time
from pathlib import Path
from unittest import mock

from tests.support import FakeYtDlp, TempHomeTest, YT_FORMATS
from nazel import config, engine, jobs, muxer, storage, settings
from nazel.state import State

URL = "https://example.com/v"


class SpaceAndDuplicateTest(TempHomeTest):
    """A second tap is not a second download, and a full disk is refused early."""

    def test_two_taps_on_one_quality_make_one_job(self):
        from nazel import engine as engine_module
        from nazel.formats import build_rows
        subject = engine_module.Engine(State())
        subject.runner.start_job = lambda job_id: None
        rows = build_rows(YT_FORMATS, True)
        subject.state.update(url="https://example.com/w", rows=rows)
        row = subject.state.find_row(rows[0]["id"])
        with subject._lock:
            first = subject._enqueue(row, "https://example.com/w", "clip")
            second = subject._enqueue(row, "https://example.com/w", "clip")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(subject.job_store.list()), 1)

    def test_a_download_the_phone_cannot_hold_is_refused_before_it_starts(self):
        from nazel import config, queue
        config.files_dir().mkdir(parents=True, exist_ok=True)
        job = {"id": "job-1", "expected_size": 10 ** 15}
        with self.assertRaises(OSError) as caught:
            queue.Queue._check_space(job)
        self.assertIn("المساحة مش كفاية", str(caught.exception))

    def test_a_job_with_no_known_size_is_not_held_back(self):
        from nazel import queue
        queue.Queue._check_space({"id": "job-1", "expected_size": 0})


class WifiOnlyGateTest(TempHomeTest):
    """Wi-Fi only is a setting, and it must not lose a job it holds back."""

    def engine(self, wifi):
        from nazel import engine as engine_module
        subject = engine_module.Engine(State())
        subject.runner.start_job = lambda job_id: None
        patcher = mock.patch.object(engine_module.android, "on_wifi", return_value=wifi)
        patcher.start()
        self.addCleanup(patcher.stop)
        return subject

    def queued(self, subject):
        from nazel import config
        folder = config.files_dir() / "jobs" / "pending"
        folder.mkdir(parents=True, exist_ok=True)
        job = subject.job_store.create("https://example.com/v",
                                       {"id": "18", "kind": "video"}, folder, "clip")
        subject.job_store.update(job["id"], state="queued")
        with subject._lock:
            subject._queue.append(job["id"])
        return job["id"]

    def test_a_download_waits_for_wifi_when_the_setting_is_on(self):
        from nazel import settings
        settings.update(wifi_only=True)
        subject = self.engine(wifi=False)
        job_id = self.queued(subject)
        with subject._lock:
            subject._dispatch_locked()
        self.assertEqual(subject.job_store.get(job_id)["state"], "queued")
        self.assertIn(job_id, subject._queue, "a held-back job stays in the queue")

    def test_it_starts_as_soon_as_wifi_is_back(self):
        from nazel import settings
        settings.update(wifi_only=True)
        subject = self.engine(wifi=True)
        job_id = self.queued(subject)
        with subject._lock:
            subject._dispatch_locked()
        self.assertNotEqual(subject.job_store.get(job_id)["state"], "queued")

    def test_mobile_data_is_fine_when_the_setting_is_off(self):
        from nazel import settings
        settings.update(wifi_only=False)
        subject = self.engine(wifi=False)
        job_id = self.queued(subject)
        with subject._lock:
            subject._dispatch_locked()
        self.assertNotEqual(subject.job_store.get(job_id)["state"], "queued")

    def test_wifi_going_away_pauses_a_running_download(self):
        from nazel import settings
        settings.update(wifi_only=True)
        subject = self.engine(wifi=False)
        folder = subject.job_store  # keep the name close to the store below
        from nazel import config
        base = config.files_dir() / "jobs" / "running"
        base.mkdir(parents=True, exist_ok=True)
        job = subject.job_store.create("https://example.com/v",
                                       {"id": "18", "kind": "video"}, base, "clip")
        subject.job_store.update(job["id"], state="running")
        subject._controls[job["id"]] = {"pause": False, "cancel": False}
        self.assertEqual(subject.enforce_network_gate(), 1)
        self.assertTrue(subject._controls[job["id"]]["pause"],
                        "a download on mobile data has to stop when the setting is on")

    def test_wifi_going_away_leaves_work_alone_when_the_setting_is_off(self):
        from nazel import settings
        settings.update(wifi_only=False)
        subject = self.engine(wifi=False)
        from nazel import config
        base = config.files_dir() / "jobs" / "running"
        base.mkdir(parents=True, exist_ok=True)
        job = subject.job_store.create("https://example.com/v",
                                       {"id": "18", "kind": "video"}, base, "clip")
        subject.job_store.update(job["id"], state="running")
        subject._controls[job["id"]] = {"pause": False, "cancel": False}
        self.assertEqual(subject.enforce_network_gate(), 0)
        self.assertFalse(subject._controls[job["id"]]["pause"])

    def test_an_unknown_network_does_not_hold_anything_back(self):
        from nazel import settings
        settings.update(wifi_only=True)
        subject = self.engine(wifi=None)
        job_id = self.queued(subject)
        with subject._lock:
            subject._dispatch_locked()
        self.assertNotEqual(subject.job_store.get(job_id)["state"], "queued",
                            "a failed lookup must not stop the download")


class RetryAndClearTest(TempHomeTest):
    """A row that is over has to leave the screen, and a failed one can run again."""

    def engine(self):
        from nazel import engine as engine_module
        subject = engine_module.Engine(State())
        subject.runner.start_job = lambda job_id: None  # no worker thread here
        return subject

    def job(self, subject, state):
        from nazel import config
        folder = config.files_dir() / "jobs" / "pending"
        folder.mkdir(parents=True, exist_ok=True)
        job = subject.job_store.create("https://example.com/v",
                                       {"id": "18", "kind": "video"}, folder, "clip")
        subject.job_store.update(job["id"], state=state)
        return job["id"]

    def test_a_failed_job_goes_back_on_the_queue(self):
        subject = self.engine()
        job_id = self.job(subject, "failed")
        self.assertTrue(subject.retry(job_id))
        # dispatch takes it straight out of the queue and marks it running; the
        # worker is stubbed here, so nothing is transferred.
        self.assertNotEqual(subject.job_store.get(job_id)["state"], "failed")
        self.assertIn(job_id, subject.runner.pending + list(subject.runner.active))

    def test_a_failed_job_can_be_cleared(self):
        subject = self.engine()
        job_id = self.job(subject, "failed")
        self.assertTrue(subject.clear(job_id))
        self.assertIsNone(subject.job_store.get(job_id))
        self.assertEqual(subject.job_store.list(), [])

    def test_a_cancelled_job_can_be_cleared_too(self):
        subject = self.engine()
        job_id = self.job(subject, "cancelled")
        self.assertTrue(subject.clear(job_id))
        self.assertIsNone(subject.job_store.get(job_id))

    def test_a_live_job_is_neither_retried_nor_cleared(self):
        subject = self.engine()
        job_id = self.job(subject, "running")
        self.assertFalse(subject.retry(job_id))
        self.assertFalse(subject.clear(job_id))
        self.assertIsNotNone(subject.job_store.get(job_id))


class ClearTempSafetyTest(TempHomeTest):
    """Clearing old jobs must never reach outside the jobs folder."""

    def test_the_current_directory_survives_a_clear(self):
        import os
        from nazel import config, engine as engine_module
        subject = engine_module.Engine(State())
        base = config.files_dir() / "jobs"
        old = int(time.time()) - 30 * 86400
        for index in range(55):
            folder = base / ("old%02d" % index)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "clip.mp4").write_bytes(b"x")
            job = subject.job_store.create("https://example.com/%d" % index,
                                           {"id": str(index)}, folder, "old")
            # Distinct ages: the oldest are the ones a prune drops.
            subject.job_store.update(job["id"], state="done", created_at=old + index)
        here = self.home / "here"
        here.mkdir(parents=True, exist_ok=True)
        (here / "keep.txt").write_text("keep", encoding="utf-8")
        was = Path.cwd()
        os.chdir(here)
        try:
            subject.clear_temp()
            self.assertTrue((here / "keep.txt").exists(),
                            "clear_temp deleted the current directory")
        finally:
            os.chdir(was)
        self.assertFalse((base / "old00").exists(),
                         "an old job's own folder inside jobs/ should be gone")
        self.assertTrue((base / "old54").exists(), "the newest jobs are kept")

    def test_a_folder_outside_the_jobs_folder_is_left_alone(self):
        from nazel import config, engine as engine_module
        subject = engine_module.Engine(State())
        outside = self.home / "documents"
        outside.mkdir(parents=True, exist_ok=True)
        (outside / "keep.txt").write_text("keep", encoding="utf-8")
        old = int(time.time()) - 30 * 86400
        for index in range(55):
            job = subject.job_store.create("https://example.com/%d" % index,
                                           {"id": str(index)}, outside, "old")
            subject.job_store.update(job["id"], state="done", created_at=old)
        subject.clear_temp()
        self.assertTrue((outside / "keep.txt").exists(),
                        "a folder the app did not make under jobs/ must survive")


class EngineTest(TempHomeTest):
    def make(self, **fake):
        self.ytdlp = FakeYtDlp(**fake).install(self)
        patcher = mock.patch.object(muxer, "available", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = engine.Engine(State())
        return self.engine

    def scanned(self, **fake):
        self.make(**fake)
        self.assertTrue(self.engine.scan(URL))
        self.wait_idle(self.engine)
        return self.engine.state

    def outputs(self):
        folder = self.home / "Downloads" / config.DOWNLOAD_FOLDER
        return sorted(p.name for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []

    def test_video_and_audio_output_paths_are_separate(self):
        self.assertEqual(storage.download_target("video"),
                         self.home / "Downloads" / "Nazel" / "Video")
        self.assertEqual(storage.download_target("audio"),
                         self.home / "Downloads" / "Nazel" / "Audio")
        self.assertEqual(storage.download_target("video", "Clips/Archive"),
                         self.home / "Downloads" / "Clips" / "Archive" / "Video")

    def test_scan(self):
        state = self.scanned()
        self.assertEqual([r["id"] for r in state.snapshot()["video"]], ["137", "18"])
        self.assertIn("Test", state.status)

    def test_link_inside_shared_text(self):
        self.make()
        self.engine.scan("شوف ده https://vm.tiktok.com/abc/ حلو")
        self.wait_idle(self.engine)
        self.assertEqual(self.engine.state.url, "https://vm.tiktok.com/abc/")
        self.assertEqual(engine.extract_url("لينك: https://example.com/video)."),
                         "https://example.com/video")

    def test_bad_link(self):
        self.assertFalse(self.make().scan("nope"))
        self.assertTrue(self.engine.state.status_bad)

    def test_post_with_several_videos_uses_the_first(self):
        state = self.scanned(info={"entries": [{"title": "First", "formats": YT_FORMATS}]})
        self.assertEqual(state.title, "First")
        self.assertTrue(state.rows)

    def test_scan_failure_carries_the_real_cause(self):
        state = self.scanned(error="ERROR: boom")
        self.assertIn("boom", state.status, "a screenshot of the row must show why")
        self.assertTrue(state.status.startswith("فشل الفحص: "))
        self.assertFalse(state.busy)

    def test_the_error_text_keeps_the_cause_and_falls_back_to_arabic(self):
        self.assertIn("HTTP Error 403: Forbidden", engine._short(OSError("HTTP Error 403: Forbidden")))
        self.assertIn("timed out", engine._short(OSError("timed out")))
        self.assertIn("مشكلة في الاتصال", engine._short(OSError("timed out")))
        self.assertEqual(engine._short(OSError("")),
                         "حصل خطأ أثناء العملية. راجع الرابط وحاول تاني.")
        long_error = OSError("x" * 500)
        self.assertLessEqual(len(engine._short(long_error)), 200)

    def test_a_job_saved_by_an_older_build_gets_its_title_cleaned(self):
        state = self.scanned()
        job = self.engine._enqueue(
            {"id": "137", "kind": "video", "audio_id": "140"},
            "https://example.com/v",
            "ناس فشلت تشحن ٤ موبيل لمدة سنت | 41K views · 494 reactions")
        reloaded = jobs.JobStore()
        self.assertEqual(reloaded.get(job["id"])["title"],
                         "ناس فشلت تشحن ٤ موبيل لمدة سنت")

    def test_download_one_file(self):
        state = self.scanned()
        self.assertTrue(self.engine.download("140"))
        self.wait_idle(self.engine)
        self.assertEqual(state.find_row("140")["state"], "done")
        self.assertEqual(self.outputs(), ["Test.m4a"])
        self.assertEqual(self.ytdlp.picked, ["140"])
        self.assertEqual(list((self.home / "app" / "staging").iterdir()), [])

    def test_download_merge(self):
        state = self.scanned()
        self.assertTrue(state.rows)
        with mock.patch.object(muxer, "merge",
                               side_effect=lambda v, a, out, **kwargs: Path(out).write_bytes(
                                   b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)):
            self.engine.download("137")
            self.wait_idle(self.engine)
        self.assertEqual(self.ytdlp.picked, ["137", "140"])
        self.assertEqual(self.outputs(), ["Test.mp4"])

    def test_job_records_speed_and_never_says_merge(self):
        state = self.scanned()
        with mock.patch.object(muxer, "merge",
                               side_effect=lambda v, a, out, **kwargs: Path(out).write_bytes(
                                   b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)):
            self.engine.download("137")
            self.wait_idle(self.engine)
        job = self.engine.job_store.list()[-1]
        self.assertEqual(job["state"], "done")
        self.assertIn("speed", job)
        self.assertNotIn("دمج", state.status)

    def test_a_job_keeps_the_url_of_the_video_it_was_asked_for(self):
        # The reproduction from the review: a format id repeats across videos, so
        # a job that read the scan's dictionaries later took another video's URL.
        self.make()
        self.engine._plain["137"] = {"url": "https://cdn/a/137.mp4", "via": "native",
                                     "id": "a", "ext": "mp4", "headers": {}}
        first = self.engine._streams_for({"id": "137", "kind": "video"})
        self.engine._plain["137"] = {"url": "https://cdn/b/137.mp4", "via": "native",
                                     "id": "b", "ext": "mp4", "headers": {}}
        job = self.engine.job_store.create(
            "https://site/a", {"id": "137", "kind": "video"}, self.home / "app" / "jobs" / "x",
            "A", streams=first)
        self.assertEqual(job["streams"]["137"]["url"], "https://cdn/a/137.mp4",
                         "the job must keep the URL it was created with")

    def test_a_page_keeps_its_own_stream_for_a_repeated_format_id(self):
        # The second reproduction from the review: the flat map holds whatever the
        # last scan found, so a page's streams have to be read back per page.
        self.make()
        self.engine._by_url["https://site/a"] = {
            "137": {"url": "https://cdn/a/137.mp4", "via": "native", "id": "a",
                    "ext": "mp4", "headers": {}}}
        self.engine._plain["137"] = {"url": "https://cdn/b/137.mp4", "via": "native",
                                     "id": "b", "ext": "mp4", "headers": {}}
        streams = self.engine._streams_for({"id": "137", "kind": "video"}, "https://site/a")
        self.assertEqual(streams["137"]["url"], "https://cdn/a/137.mp4",
                         "a scan of another video must not change this page's stream")

    def test_a_merge_job_keeps_both_halves(self):
        self.make()
        self.engine._plain["137"] = {"url": "https://cdn/v.mp4", "via": "native",
                                     "id": "v", "ext": "mp4", "headers": {}}
        self.engine._plain["140"] = {"url": "https://cdn/a.m4a", "via": "native",
                                     "id": "v", "ext": "m4a", "headers": {}}
        streams = self.engine._streams_for({"id": "137", "audio_id": "140", "kind": "merge"})
        self.assertEqual(sorted(streams), ["137", "140"])
        self.assertEqual(streams["140"]["url"], "https://cdn/a.m4a")

    def test_the_queue_runs_the_transfer_with_its_repair_step(self):
        # Regression: the queue was handed Engine.fetch, so the retry and the
        # expired-URL refresh had no caller outside the tests.
        self.make()
        self.assertEqual(self.engine.runner.fetch, self.engine._fetch)

    def test_java_403_is_an_expired_url_not_an_ordinary_failure(self):
        from nazel import transfer
        self.assertTrue(transfer.expired_url(OSError("HTTP 403 for https://cdn/x")))
        self.assertTrue(transfer.expired_url(OSError("HTTP 410")))
        self.assertFalse(transfer.expired_url(OSError("connection reset")))

    def test_a_network_drop_pauses_the_job_and_keeps_its_partial(self):
        state = self.scanned()
        self.ytdlp.error = "network down"
        self.engine.download("18")
        self.wait_idle(self.engine)
        job = self.engine.list_jobs()[-1]
        self.assertEqual(job["state"], "paused", "a dropped connection is resumable, not a failure")
        self.assertIn("مشكلة في الاتصال بالإنترنت", job["error"])
        self.assertEqual(state.find_row("18")["state"], "paused")
        self.assertFalse(state.busy)
        self.assertIn("اتقطع الاتصال", state.status)
        self.assertTrue(Path(job["folder"]).is_dir(), "the partial folder must survive")

    def test_a_permanent_error_still_fails(self):
        state = self.scanned()
        self.ytdlp.error = "HTTP Error 404: Not Found"
        self.engine.download("18")
        self.wait_idle(self.engine)
        job = self.engine.list_jobs()[-1]
        self.assertEqual(job["state"], "failed")
        self.assertEqual(state.find_row("18")["state"], "failed")
        self.assertIn("فشل التحميل", state.status)

    def test_row_updates_are_tied_to_the_job_identity(self):
        self.make()
        self.engine.state.url = URL
        self.engine.state.rows = [{"id": "18", "label": "v", "meta": "mp4",
                                   "state": "idle", "percent": 0, "kind": "video",
                                   "job_id": "another-job"}]
        job = self.engine.job_store.create(URL, {"id": "18", "kind": "video"},
                                           self.home / "app" / "jobs" / "x")
        self.assertFalse(self.engine._set_job_row(job, state="done", percent=100),
                         "a row owned by another job must not be painted")
        self.assertEqual(self.engine.state.find_row("18")["state"], "idle")
        self.engine.state.set_row("18", job_id=job["id"])
        self.assertTrue(self.engine._set_job_row(job, state="done", percent=100))
        self.assertEqual(self.engine.state.find_row("18")["state"], "done")
        self.engine.state.url = "https://example.com/other"
        self.assertFalse(self.engine._set_job_row(job, state="failed"),
                         "a job from another link must not paint this page")

    def test_interrupted_jobs_resume_but_user_paused_ones_do_not(self):
        self.ytdlp = FakeYtDlp().install(self)
        with mock.patch.object(muxer, "available", return_value=True):
            first = engine.Engine(State())
            interrupted = first.job_store.create(
                URL, {"id": "18", "kind": "video"}, self.home / "app" / "jobs" / "a")
            first.job_store.update(interrupted["id"], state="running")
            user_paused = first.job_store.create(
                URL, {"id": "140", "kind": "audio"}, self.home / "app" / "jobs" / "b")
            first.job_store.update(user_paused["id"], state="paused", error="متوقف مؤقتًا")
            # A new app process builds a new engine; the job that died mid-flight
            # carries the interruption marker and comes back by itself.
            second = engine.Engine(State())
        self.assertEqual(second.job_store.get(user_paused["id"])["state"], "paused")
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if second.job_store.get(interrupted["id"])["state"] in ("done", "failed"):
                break
            time.sleep(0.02)
        self.assertEqual(second.job_store.get(interrupted["id"])["state"], "done")
        self.assertEqual(second.job_store.get(user_paused["id"])["state"], "paused",
                         "a pause the user asked for must never resume on its own")

    def test_a_job_that_died_mid_flight_is_marked_interrupted(self):
        store = jobs.JobStore()
        job = store.create(URL, {"id": "18", "kind": "video"}, self.home / "app" / "jobs" / "c")
        store.update(job["id"], state="running")
        reloaded = jobs.JobStore()
        self.assertEqual(reloaded.get(job["id"])["state"], "paused")
        self.assertEqual(reloaded.get(job["id"])["error"], jobs.INTERRUPTED_ERROR)

    def test_unknown_row(self):
        self.assertFalse(self.make().download("0"))


    def test_queue_never_exceeds_the_worker_cap_and_preserves_fifo_order(self):
        self.make()
        self.engine.state.url = URL
        self.engine.state.title = "Queue test"
        self.engine.state.rows = [
            {"id": str(index), "label": str(index), "meta": "audio",
             "state": "idle", "percent": 0, "kind": "audio"}
            for index in range(3)
        ]
        release = threading.Event()
        first_started = threading.Event()
        two_started = threading.Event()
        started = []

        def blocked(job_id):
            started.append(job_id)
            if len(started) == 1:
                first_started.set()
            if len(started) == 2:
                two_started.set()
            release.wait(3)
            with self.engine._lock:
                self.engine._active.discard(job_id)
                self.engine._dispatch_locked()

        with mock.patch.object(self.engine, "_run_job", side_effect=blocked):
            self.assertTrue(self.engine.download("0"))
            self.assertTrue(first_started.wait(2))
            self.assertTrue(self.engine.download("1"))
            self.assertTrue(two_started.wait(2))
            self.assertTrue(self.engine.download("2"))
            self.assertEqual(len(self.engine._active), 3,
                             "the cap is the three workers 2.5.0 starts with")
            self.assertEqual(len(self.engine._queue), 0)
            release.set()
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline and len(started) < 3:
                time.sleep(0.01)
            self.assertEqual(len(started), 3)
            self.assertEqual(started, [j["id"] for j in self.engine.list_jobs()])



    def test_dispatch_uses_saved_worker_limit(self):
        self.make()
        settings.update(1, None)
        self.engine.state.url = URL
        self.engine.state.rows = [
            {"id": str(index), "label": str(index), "meta": "audio",
             "state": "idle", "percent": 0, "kind": "audio"}
            for index in range(2)
        ]
        release = threading.Event()
        started = []
        def blocked(job_id):
            started.append(job_id)
            release.wait(2)
            with self.engine._lock:
                self.engine._active.discard(job_id)
                self.engine._dispatch_locked()
        with mock.patch.object(self.engine, "_run_job", side_effect=blocked):
            self.assertTrue(self.engine.download("0"))
            self.assertTrue(self.engine.download("1"))
            self.assertEqual(len(self.engine._active), 1)
            self.assertEqual(len(self.engine._queue), 1)
            release.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and len(started) < 2:
                time.sleep(.01)
            self.assertEqual(len(started), 2)

    def test_queued_job_can_pause_resume_and_cancel(self):
        self.make()
        self.engine.state.url = URL
        self.engine.state.title = "Control test"
        self.engine.state.rows = [{"id": "140", "label": "audio", "meta": "m4a",
                                   "state": "idle", "percent": 0, "kind": "audio"}]
        with mock.patch.object(self.engine.runner, "dispatch_locked"):
            self.assertTrue(self.engine.download("140"))
            job = self.engine.list_jobs()[0]
            self.assertEqual(job["state"], "queued")
            self.assertTrue(self.engine.pause(job["id"]))
            self.assertEqual(self.engine.job_store.get(job["id"])["state"], "paused")
            self.assertTrue(self.engine.resume(job["id"]))
            self.assertEqual(self.engine.job_store.get(job["id"])["state"], "queued")
            self.assertTrue(self.engine.cancel(job["id"]))
            self.assertEqual(self.engine.job_store.get(job["id"])["state"], "cancelled")

    def test_cancel_paused_job_removes_its_partial_folder(self):
        self.make()
        self.engine.state.url = URL
        self.engine.state.rows = [{"id": "140", "label": "audio", "meta": "m4a",
                                   "state": "paused", "percent": 40, "kind": "audio"}]
        root = self.home / "app" / "jobs" / "paused-job"
        root.mkdir(parents=True)
        part = root / "media.part"
        part.write_bytes(b"partial")
        job = self.engine.job_store.create(URL, {"id": "140", "kind": "audio"}, root)
        self.engine.job_store.update(job["id"], state="paused", percent=40)
        self.assertTrue(self.engine.cancel(job["id"]))
        self.assertFalse(root.exists())
        self.assertEqual(self.engine.job_store.get(job["id"])["state"], "cancelled")


    def test_scan_can_start_while_download_queue_is_busy(self):
        self.make()
        self.engine.state.update(url=URL, title="before", rows=[{
            "id": "140", "label": "audio", "meta": "m4a", "state": "idle",
            "percent": 0, "kind": "audio"}], busy=True)
        self.engine._active.add("simulated-active")
        self.assertTrue(self.engine.scan(URL + "?new=1"))
        self.wait_idle(self.engine)
        self.assertEqual(self.engine.state.url, URL + "?new=1")


    def test_clearing_url_invalidates_an_inflight_scan_result(self):
        self.make()
        started = threading.Event()
        release = threading.Event()
        original = self.engine._scan
        def delayed(url, epoch):
            started.set()
            release.wait(2)
            original(url, epoch)
        with mock.patch.object(self.engine, "_scan", side_effect=delayed):
            self.assertTrue(self.engine.scan(URL))
            self.assertTrue(started.wait(1))
            self.assertTrue(self.engine.set_url(""))
            release.set()
            self.engine.worker.join(3)
        self.assertEqual(self.engine.state.url, "")
        self.assertEqual(self.engine.state.rows, [])
        self.assertEqual(self.engine.state.title, "")


    def test_new_url_supersedes_an_inflight_scan(self):
        self.make()
        started = threading.Event()
        release = threading.Event()
        old_done = threading.Event()
        original = self.engine._scan
        def delayed(url, epoch):
            try:
                if url == URL:
                    started.set()
                    release.wait(2)
                original(url, epoch)
            finally:
                if url == URL:
                    old_done.set()
        with mock.patch.object(self.engine, "_scan", side_effect=delayed):
            self.assertTrue(self.engine.scan(URL))
            self.assertTrue(started.wait(1))
            self.assertTrue(self.engine.scan(URL + "?latest=1"))
            deadline = time.monotonic() + 2
            while self.engine.scan_running and time.monotonic() < deadline:
                time.sleep(.01)
            release.set()
            self.assertTrue(old_done.wait(2))
        self.assertEqual(self.engine.state.url, URL + "?latest=1")
        self.assertTrue(self.engine.state.rows)

    def test_job_keeps_its_own_title(self):
        state = self.scanned()
        state.title = "First title"
        self.assertTrue(self.engine.download("140"))
        self.wait_idle(self.engine)
        record = __import__("nazel.downloads", fromlist=["list_downloads"]).list_downloads()[0]
        self.assertEqual(record["title"], "First title")

    def test_url_extraction_rejects_non_http_and_java_uri_text(self):
        self.assertEqual(engine.extract_url("content://media/video/4"), "")
        self.assertEqual(engine.extract_url("java.lang.IllegalArgumentException: Unknown URL <android.net.Uri>"), "")
        self.assertEqual(engine.extract_url("شوف https://example.com/watch حلو"), "https://example.com/watch")

    def test_a_stream_is_kept_under_its_real_container(self):
        """TikTok and Facebook serve HLS: the file is saved, never refused."""
        self.make()
        path = self.home / "clip.mp4"
        path.write_bytes(b"x" * 20)
        with self.assertRaises(OSError):
            self.engine._ensure_media(path)
        transport = bytearray(b"x" * 4096)
        transport[0] = 0x47
        transport[188] = 0x47
        path.write_bytes(bytes(transport))
        saved = self.engine._ensure_media(path)
        self.assertEqual(saved.suffix, ".ts")
        self.assertTrue(saved.is_file())
        self.assertFalse(path.exists())
        webm = self.home / "clip2.webm"
        webm.write_bytes(b"\x1aE\xdf\xa3" + b"x" * 4096)
        self.assertEqual(self.engine._ensure_media(webm).suffix, ".webm")
        mp4 = self.home / "clip3.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 4096)
        self.assertEqual(self.engine._ensure_media(mp4).name, "clip3.mp4")
        junk = self.home / "clip4.mp4"
        junk.write_bytes(b"<html>not media</html>" * 100)
        with self.assertRaises(OSError):
            self.engine._ensure_media(junk)

    def test_a_stream_without_a_total_still_updates_the_notification(self):
        """HLS reports no total bytes, so the percent never moves; time must."""
        state = self.scanned()
        with mock.patch.object(config, "IS_ANDROID", True), \
             mock.patch.object(engine.Engine, "sync_notifications") as synced:
            self.assertTrue(self.engine.download("140"))
            self.wait_idle(self.engine)
            hook = self.ytdlp.options[-1]["progress_hooks"][0]
            hook({"status": "downloading", "downloaded_bytes": 4096,
                  "fragment_index": 3, "fragment_count": 10})
        self.assertTrue(synced.called)

    def test_a_cut_transfer_is_retried_once_and_resumes(self):
        state = self.scanned()
        saved = self.home / "retry.mp4"
        saved.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 4096)
        calls = []

        def fake_fetch(url, format_id, folder, suffix, job_id, low, high, control=None):
            calls.append(format_id)
            if len(calls) == 1:
                raise OSError("HTTP Error 403: Forbidden")
            return saved

        with mock.patch.object(self.engine, "fetch", side_effect=fake_fetch):
            result = self.engine._fetch("https://e.com/v", "137", self.home, "فيديو",
                                        None, 0, 90, {})
        self.assertEqual(calls, ["137", "137"], "a 403 is retried once")
        self.assertEqual(result, saved)

    def test_a_refusal_that_will_not_heal_is_not_retried(self):
        self.make()
        calls = []

        def fake_fetch(*args, **kwargs):
            calls.append(1)
            raise OSError("Unsupported URL: https://e.com/v")

        with mock.patch.object(self.engine, "fetch", side_effect=fake_fetch):
            with self.assertRaises(OSError):
                self.engine._fetch("https://e.com/v", "137", self.home, "فيديو", None, 0, 90, {})
        self.assertEqual(len(calls), 1)

    def test_the_download_name_does_not_depend_on_the_page_title(self):
        """A title that changes between attempts must not restart a resume."""
        state = self.scanned()
        self.assertTrue(self.engine.download("140"))
        self.wait_idle(self.engine)
        template = self.ytdlp.options[-1]["outtmpl"]
        self.assertNotIn("%(title)", template)
        self.assertIn("140", template)

    def test_options(self):
        opts = self.make().options(URL)
        self.assertNotIn("cookiefile", opts)
        self.assertEqual(opts["playlist_items"], "1")
        # A phone link stalls; a two-second timeout with no retries aborted
        # ordinary downloads.
        self.assertGreaterEqual(opts["socket_timeout"], 15)
        self.assertGreaterEqual(opts["retries"], 2)
        self.assertGreaterEqual(opts["fragment_retries"], 5)


class WordingTest(unittest.TestCase):
    def test_the_merging_word_never_appears_in_shipped_source(self):
        root = Path(engine.__file__).resolve().parent
        ui = root.parent / "ui"
        sources = list(root.glob("*.py")) + [p for p in ui.glob("*") if p.suffix in (".js", ".html", ".css")]
        self.assertTrue(sources)
        for path in sources:
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("\u062f\u0645\u062c", text, "%s shows the merging word" % path.name)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class FfmpegMergeTest(TempHomeTest):
    def test_real_merge(self):
        video, audio, out = (self.home / n for n in ("v.mp4", "a.m4a", "o.mp4"))
        for args in (["-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-t", "1",
                      "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                     ["-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", str(audio)]):
            subprocess.run(["ffmpeg", "-v", "error", *args], check=True)
        muxer.merge(video, audio, out)
        kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                                "-of", "csv=p=0", str(out)], capture_output=True, text=True)
        self.assertEqual(sorted(kinds.stdout.split()), ["audio", "video"])


if __name__ == "__main__":
    unittest.main()
