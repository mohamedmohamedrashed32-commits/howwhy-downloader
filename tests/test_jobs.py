import json
import time
import unittest
from unittest import mock

from nazel import files, jobs
from tests.support import TempHomeTest


class JobStoreWriteRateTest(TempHomeTest):
    """A running download must not rewrite the store on every progress tick."""

    def counter(self):
        # 2.5.0 keeps the jobs in SQLite (nazel/db.py) and writes them with
        # JobStore._upsert_rows, so that is the write this test counts. The rate
        # rule itself did not change: PERSIST_INTERVAL still holds progress back.
        real = jobs.JobStore._upsert_rows
        calls = {"n": 0}

        def counted(store, rows):
            calls["n"] += 1
            return real(store, rows)

        return calls, mock.patch.object(jobs.JobStore, "_upsert_rows", counted)

    def test_progress_alone_does_not_write_every_time(self):
        store = jobs.JobStore()
        job = store.create("https://example.com/v", {"id": "18", "kind": "video"},
                           "/jobs/a", "clip")
        calls, patched = self.counter()
        with patched:
            for percent in range(1, 60):
                store.update(job["id"], percent=percent, bytes=percent * 1000, speed=900)
        self.assertLessEqual(calls["n"], 2,
                             "the whole store was rewritten for every progress tick")

    def test_a_state_change_is_saved_at_once(self):
        store = jobs.JobStore()
        job = store.create("https://example.com/v", {"id": "18", "kind": "video"},
                           "/jobs/a", "clip")
        calls, patched = self.counter()
        with patched:
            store.update(job["id"], state="done", percent=100)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(jobs.JobStore().get(job["id"])["state"], "done")

    def test_a_flush_writes_what_progress_held_back(self):
        store = jobs.JobStore()
        job = store.create("https://example.com/v", {"id": "18", "kind": "video"},
                           "/jobs/a", "clip")
        # The first update writes (nothing was written yet), which starts the rate
        # window; the tick right after it is held back, and flush() is what saves it.
        store.update(job["id"], percent=41)
        store.update(job["id"], percent=42)
        calls, patched = self.counter()
        with patched:
            store.flush()
        self.assertEqual(calls["n"], 1)
        self.assertEqual(jobs.JobStore().get(job["id"])["percent"], 42)


class PruneTest(TempHomeTest):
    """Finished jobs are rows nobody can act on, and they carry their streams."""

    def test_old_finished_jobs_are_dropped_and_live_ones_are_not(self):
        store = jobs.JobStore()
        now = time.time()
        old = store.create("https://example.com/old", {"id": "18", "kind": "video"},
                           "/jobs/old", "old")
        store.update(old["id"], state="done")
        store.update(old["id"], created_at=now - 30 * 86400)
        fresh = store.create("https://example.com/new", {"id": "18", "kind": "video"},
                             "/jobs/new", "new")
        store.update(fresh["id"], state="done")
        live = store.create("https://example.com/live", {"id": "18", "kind": "video"},
                            "/jobs/live", "live")
        store.update(live["id"], state="paused")
        store.update(live["id"], created_at=now - 30 * 86400)
        dropped = store.prune(keep=1, days=7, now=now)
        self.assertEqual([job["id"] for job in dropped], [old["id"]],
                         "prune hands back the jobs themselves, folders and all")
        self.assertIsNotNone(store.get(fresh["id"]))
        self.assertIsNotNone(store.get(live["id"]), "a paused job is not pruned")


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


class ExpectedSizeTest(TempHomeTest):
    """The free-space check reads a field that has to survive a restart."""

    def test_expected_size_is_saved_and_read_back(self):
        store = jobs.JobStore()
        job = store.create("https://example.com/v", {"id": "18", "kind": "video", "size": 123456},
                           "/jobs/a", "clip")
        self.assertEqual(job["expected_size"], 123456)
        again = jobs.JobStore()
        self.assertEqual(again.get(job["id"])["expected_size"], 123456,
                         "a restart must not lose the size the space check needs")
