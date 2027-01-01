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
