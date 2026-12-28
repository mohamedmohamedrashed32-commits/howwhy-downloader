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
