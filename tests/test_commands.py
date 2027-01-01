"""Notification button presses: one file per press, applied oldest first."""
from tests.support import TempHomeTest
from nazel import app


class FakeEngine:
    def __init__(self):
        self.calls = []

    def pause(self, job_id):
        self.calls.append(("pause", job_id))

    def resume(self, job_id):
        self.calls.append(("resume", job_id))

    def cancel(self, job_id):
        self.calls.append(("cancel", job_id))

    def cancel_all(self):
        self.calls.append(("cancel-all", None))


class DeleteResultTest(TempHomeTest):
    """The system's delete confirmation answers with a file, not a return value."""

    def folder(self):
        path = self.home / "results"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def record(self, name="clip.mp4"):
        from nazel import downloads
        return downloads.add(name, {"uri": "content://media/external/downloads/1",
                                    "path": "", "display_name": name, "size": 10,
                                    "mime": "video/mp4"}, "video")

    def test_an_approved_delete_drops_the_record(self):
        from nazel import downloads
        record = self.record()
        folder = self.folder()
        (folder / ("delete-result-%s.txt" % record["id"])).write_text("ok\n", encoding="utf-8")
        self.assertEqual(app.apply_delete_results(folder), 1)
        self.assertIsNone(downloads.get(record["id"]))

    def test_a_cancelled_delete_keeps_the_record(self):
        from nazel import downloads
        record = self.record()
        folder = self.folder()
        (folder / ("delete-result-%s.txt" % record["id"])).write_text("cancelled\n", encoding="utf-8")
        self.assertEqual(app.apply_delete_results(folder), 0)
        self.assertIsNotNone(downloads.get(record["id"]))

    def test_the_answer_is_consumed_once(self):
        record = self.record()
        folder = self.folder()
        (folder / ("delete-result-%s.txt" % record["id"])).write_text("ok\n", encoding="utf-8")
        app.apply_delete_results(folder)
        self.assertEqual(list(folder.glob("delete-result-*")), [])


class CommandTest(TempHomeTest):
    def folder(self):
        path = self.home / "commands"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def test_two_quick_taps_are_both_applied(self):
        folder = self.folder()
        (folder / "notification-command-1000.txt").write_text("pause:job-1\n", encoding="utf-8")
        (folder / "notification-command-1001.txt").write_text("cancel:job-2\n", encoding="utf-8")
        engine = FakeEngine()
        self.assertEqual(app.apply_notification_commands(engine, folder), 2)
        self.assertEqual(engine.calls, [("pause", "job-1"), ("cancel", "job-2")])
        self.assertEqual(list(folder.glob("notification-command*.txt")), [])

    def test_a_file_with_several_lines_is_drained_in_order(self):
        folder = self.folder()
        (folder / "notification-command-1.txt").write_text(
            "pause:job-1\nresume:job-1\ncancel-all\n", encoding="utf-8")
        engine = FakeEngine()
        self.assertEqual(app.apply_notification_commands(engine, folder), 3)
        self.assertEqual(engine.calls, [("pause", "job-1"), ("resume", "job-1"), ("cancel-all", None)])

    def test_an_empty_folder_is_a_no_op(self):
        self.assertEqual(app.apply_notification_commands(FakeEngine(), self.folder()), 0)
