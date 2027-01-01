import json
import unittest
from unittest import mock

from nazel import files, jobs
from tests.support import TempHomeTest


class JobStoreTest(TempHomeTest):
    def test_round_trip_and_running_jobs_restore_as_paused(self):
        store = jobs.JobStore()
        created = store.create("https://example.com/v", {
            "id": "137", "audio_id": "140", "kind": "merge"}, "/jobs/a", "My title")
        partial = self.home / "app" / "jobs" / "a" / "media.mp4.part"
        partial.parent.mkdir(parents=True)
        partial.write_bytes(b"partial-data")
        store.update(created["id"], state="running", percent=41, bytes=1024)
        restored = jobs.JobStore()
        item = restored.get(created["id"])
        self.assertEqual(item["state"], "paused")
        self.assertEqual(item["percent"], 41)
        self.assertEqual(item["bytes"], 1024)
        self.assertEqual(item["folder"], "/jobs/a")
        self.assertEqual(item["title"], "My title")
        self.assertEqual(partial.read_bytes(), b"partial-data")

    def test_invalid_state_is_rejected(self):
        store = jobs.JobStore()
        item = store.create("https://example.com/v", {"id": "18", "kind": "video"}, "/jobs/b")
        with self.assertRaises(ValueError):
            store.update(item["id"], state="unknown")


class StreamOnCreateTest(unittest.TestCase):
    """The stream must be in the record from the moment the job exists."""

    def test_create_keeps_the_stream_it_was_given(self):
        from nazel import jobs
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            store = jobs.JobStore.__new__(jobs.JobStore)
            store._lock = __import__("threading").RLock()
            store._jobs = {}
            store.path = __import__("pathlib").Path(folder) / "jobs.json"
            store._write_locked = lambda: None
            stream = {"url": "https://cdn/x.mp4", "headers": {"User-Agent": "U"},
                      "id": "vid", "ext": "mp4", "via": "native"}
            job = store.create("https://e.com/v", {"id": "18", "kind": "video"},
                               __import__("pathlib").Path(folder), "T",
                               streams={"18": stream})
            self.assertEqual(job["streams"]["18"]["url"], "https://cdn/x.mp4")
            self.assertEqual(store.get(job["id"])["streams"]["18"]["via"], "native")

    def test_the_stream_survives_a_restart(self):
        import json
        import tempfile
        from pathlib import Path
        from nazel import files, jobs
        with tempfile.TemporaryDirectory() as folder:
            saved = {}
            real_read = files.read_private
            real_write = files.write_private
            files.read_private = lambda name: saved.get(name, "")
            files.write_private = lambda name, text: saved.__setitem__(name, text)
            try:
                store = jobs.JobStore()
                stream = {"url": "https://cdn/x.mp4", "headers": {"User-Agent": "U"},
                          "id": "vid", "ext": "mp4", "via": "native"}
                job = store.create("https://e.com/v", {"id": "18", "kind": "video"},
                                   Path(folder), "T", streams={"18": stream})
                reopened = jobs.JobStore()
                self.assertEqual(reopened.get(job["id"])["streams"]["18"]["url"],
                                 "https://cdn/x.mp4",
                                 "the stream was dropped when the store reloaded")
            finally:
                files.read_private = real_read
                files.write_private = real_write
