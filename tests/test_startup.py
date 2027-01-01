"""The activity must never start a second engine over the service's job store."""
import unittest

from tests.support import ROOT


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
