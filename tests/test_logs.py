"""The log file: timestamped, capped, and exported as one file."""
import unittest

from tests.support import TempHomeTest
from nazel import config, logs


class JobStore:
    def __init__(self, jobs):
        self._jobs = jobs

    def list(self):
        return [dict(job) for job in self._jobs]


class Engine:
    def __init__(self, jobs):
        self.job_store = JobStore(jobs)


class LogFileTest(TempHomeTest):
    def path(self):
        return config.files_dir() / logs.LOG_NAME

    def test_a_line_carries_its_time_and_thread(self):
        logs.log("hello from the test")
        text = self.path().read_text(encoding="utf-8")
        self.assertIn("hello from the test", text)
        self.assertRegex(text, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[")
        self.assertIn("MainThread", text)

    def test_the_file_rolls_instead_of_growing_without_a_cap(self):
        block = "x" * 4000 + "\n"
        for _ in range(int(logs.MAX_LOG_BYTES / len(block)) + 6):
            logs.log(block)
        current = self.path()
        previous = config.files_dir() / logs.PREVIOUS_NAME
        self.assertTrue(previous.is_file(), "no previous generation was kept")
        self.assertLessEqual(current.stat().st_size, logs.MAX_LOG_BYTES)
        self.assertLessEqual(previous.stat().st_size, logs.MAX_LOG_BYTES)
        self.assertTrue(logs.tail(5), "the tail came back empty")

    def test_an_exception_is_logged_with_its_traceback(self):
        try:
            raise ValueError("the real cause")
        except ValueError as error:
            logs.log_exception("job broke", error)
        text = self.path().read_text(encoding="utf-8")
        self.assertIn("job broke", text)
        self.assertIn("Traceback", text)
        self.assertIn("the real cause", text)

    def test_the_report_carries_version_settings_jobs_and_the_log(self):
        logs.log("a line that must be in the report")
        engine = Engine([{"id": "job-1", "state": "failed", "phase": "downloading",
                          "percent": 12, "bytes": 913408, "format_id": "137",
                          "url": "https://example.com/v", "error": "HTTP 403"}])
        path = logs.export_bundle(engine)
        text = path.read_text(encoding="utf-8")
        self.assertTrue(path.name.startswith("nazel-report-"))
        self.assertIn("Nazel 2.4.0", text)
        self.assertIn("max_workers", text)
        self.assertIn("job-1", text)
        self.assertIn("HTTP 403", text)
        self.assertIn("a line that must be in the report", text)

    def test_the_report_is_written_even_with_no_engine(self):
        path = logs.export_bundle(None)
        self.assertIn("jobs: none", path.read_text(encoding="utf-8"))

    def test_a_signed_url_loses_its_query_before_it_reaches_the_file(self):
        logs.log("GET https://r1.googlevideo.com/videoplayback?sig=SECRET&ip=10.0.0.7&token=T")
        text = self.path().read_text(encoding="utf-8")
        self.assertIn("https://r1.googlevideo.com/videoplayback?", text)
        for secret in ("SECRET", "10.0.0.7", "token="):
            self.assertNotIn(secret, text, "the signed query reached the log")

    def test_the_video_id_is_kept_because_it_names_what_failed(self):
        logs.log("page https://www.youtube.com/watch?v=abc123&list=PLSECRET done")
        text = self.path().read_text(encoding="utf-8")
        self.assertIn("https://www.youtube.com/watch?v=abc123", text)
        self.assertNotIn("PLSECRET", text)

    def test_the_report_redacts_the_job_urls_it_carries(self):
        engine = Engine([{"id": "job-1", "state": "failed", "phase": "downloading",
                          "percent": 12, "bytes": 913408, "format_id": "137",
                          "url": "https://r1.googlevideo.com/videoplayback?sig=SECRET&ip=10.0.0.7",
                          "error": "HTTP 403"}])
        text = logs.export_bundle(engine).read_text(encoding="utf-8")
        self.assertIn("videoplayback?", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("10.0.0.7", text)

    def test_the_report_keeps_only_the_newest_three(self):
        folder = config.files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        for index in range(5):
            (folder / ("nazel-report-2026010%d-000000.txt" % index)).write_text("old", encoding="utf-8")
        path = logs.export_bundle(None)
        kept = sorted(item.name for item in folder.glob("nazel-report-*.txt"))
        self.assertEqual(len(kept), logs.REPORT_KEEP, kept)
        self.assertIn(path.name, kept)

    def test_the_job_list_in_the_report_is_capped(self):
        jobs = [{"id": "job-%02d" % index, "state": "done", "phase": "finished",
                 "percent": 100, "bytes": 10, "format_id": "18",
                 "url": "https://example.com/v"} for index in range(25)]
        text = logs.export_bundle(Engine(jobs)).read_text(encoding="utf-8")
        self.assertIn("job-24", text)
        self.assertNotIn("job-00", text, "the report grew with the whole job history")
        self.assertIn("jobs: 25", text)


class MediaLoggerTest(TempHomeTest):
    """yt-dlp's warnings and errors have to land in the file, not just logcat."""

    def path(self):
        return config.files_dir() / logs.LOG_NAME

    def test_a_warning_reaches_the_file(self):
        logs.MediaLogger().warning("Some formats are missing: %s", "HTTP 403")
        text = self.path().read_text(encoding="utf-8")
        self.assertIn("yt-dlp warning: Some formats are missing: HTTP 403", text)

    def test_an_error_reaches_the_file(self):
        logs.MediaLogger().error("Unable to download: %s", "HTTP Error 403")
        self.assertIn("yt-dlp error: Unable to download: HTTP Error 403",
                      self.path().read_text(encoding="utf-8"))

    def test_progress_chatter_stays_out(self):
        logs.MediaLogger().debug("[download] 12.5%% of 4MiB")
        logs.MediaLogger().info("some info line")
        self.assertFalse(self.path().exists(), "debug chatter was written")

    def test_yt_dlp_options_carry_the_logger(self):
        from unittest import mock
        from nazel import extract
        with mock.patch.object(extract, "js_runtime", return_value=""):
            opts = extract.options(mock.Mock(), "https://example.com/v")
        self.assertIsInstance(opts["logger"], logs.MediaLogger)
