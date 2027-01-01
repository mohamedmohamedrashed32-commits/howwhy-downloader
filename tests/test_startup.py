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
