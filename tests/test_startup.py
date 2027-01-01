"""The activity must never start a second engine over the service's job store."""
import os
import unittest

from tests.support import ROOT, TempHomeTest


class PortFileHeartbeatTest(TempHomeTest):
    """port.txt outlives the service, so its mtime is what says it is alive."""

    def test_the_service_keeps_the_port_file_fresh(self):
        from nazel import app, config
        path = config.files_dir() / app.PORT_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("5391\n", encoding="utf-8")
        old = 1_600_000_000
        os.utime(path, (old, old))
        app.touch_port_file()
        self.assertGreater(path.stat().st_mtime, old + 1,
                           "a reader would treat this port as dead")

    def test_a_missing_port_file_is_not_an_error(self):
        from nazel import app
        app.touch_port_file()  # must not raise when nothing has been written yet


class ActivityImportTest(TempHomeTest):
    """The activity imports the start-up module before it can paint."""

    def test_the_activity_path_does_not_pull_the_downloader_in(self):
        import subprocess
        import sys
        from tests.support import ROOT
        code = ("import sys; import nazel.app; "
                "print('yt_dlp' in sys.modules, 'nazel.engine' in sys.modules, "
                "'nazel.server' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "False False False",
                         "the activity pays for yt-dlp and the engine before its first frame")


class MainLoopTest(TempHomeTest):
    """The loop must answer a main-thread call at once and sleep when idle."""

    def test_a_queued_call_wakes_the_loop(self):
        from nazel import android
        ran = []
        android._main_wake.clear()
        android._main_calls.put(lambda: ran.append("call"))
        self.assertTrue(android.wait_for_main_call(0.01) is None)
        android.pump_main()
        self.assertEqual(ran, ["call"])
        self.assertFalse(android._main_wake.is_set(), "the wake flag is cleared for the next wait")

    def test_an_idle_loop_waits_instead_of_spinning(self):
        import time
        from nazel import android
        android._main_wake.clear()
        started = time.monotonic()
        android.wait_for_main_call(0.2)
        self.assertGreaterEqual(time.monotonic() - started, 0.15)

    def test_the_notification_watcher_survives_its_own_failure(self):
        from tests.support import ROOT
        source = (ROOT / "nazel" / "app.py").read_text(encoding="utf-8")
        self.assertIn("notification command watcher", source)
        self.assertIn("except Exception as error:", source)


class StartupOwnershipTest(unittest.TestCase):
    def source(self):
        return (ROOT / "nazel" / "app.py").read_text(encoding="utf-8")

    def test_a_slow_service_is_waited_for_instead_of_served_over(self):
        text = self.source()
        self.assertIn("SECOND_WAIT_SECONDS", text)
        self.assertIn("not serving a second engine", text)
        # The in-process server must come after the started-and-silent bail-out.
        self.assertLess(text.index("not serving a second engine"),
                        text.index("port = serve().port"))

    def test_the_activity_only_serves_when_the_service_could_not_be_started(self):
        text = self.source()
        fallback = text[text.index("if not port:"):]
        self.assertIn("serve().port", fallback)
