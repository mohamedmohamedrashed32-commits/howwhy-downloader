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
