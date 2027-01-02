"""The page must show a download that is running.

The emulator run on 20270102 caught the app's own /api/state at version 317 with
progress 74 and one job running while the page still showed 0% and an empty
running list: the long poll is the only thing that brings state to the page, and
during a transfer it can sit there. These are the pieces that keep a live
download on screen; the behaviour itself is proven on the emulator, not here.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")


class LiveDownloadsTest(unittest.TestCase):
    def test_the_page_polls_while_a_download_runs(self):
        self.assertIn("function liveTick", PAGE)
        self.assertIn("window.setInterval(liveTick", PAGE)
        self.assertIn("function startLive", PAGE)

    def test_the_poll_starts_when_a_download_is_accepted_and_on_the_downloads_screen(self):
        accepted = PAGE.index("post('/api/download'")
        self.assertGreater(PAGE.index("startLive()", accepted), accepted,
                           "a download that was just accepted must start the poll")
        self.assertIn("if (name === 'downloads') { refreshDownloads(); startLive(); }", PAGE)

    def test_the_poll_stops_once_nothing_is_live(self):
        self.assertIn("function stopLive", PAGE)
        self.assertIn("window.clearInterval(liveTimer)", PAGE)
        self.assertIn("if (liveQuiet >= 6)", PAGE)

    def test_the_poll_redraws_the_jobs_and_the_state_together(self):
        tick = PAGE[PAGE.index("function liveTick"):PAGE.index("function startLive")]
        self.assertIn("refreshJobs(next.url)", tick)
        self.assertIn("render(next)", tick)

    def test_the_running_list_and_its_counter_are_on_the_page(self):
        self.assertIn('id="jobs-list"', HTML)
        self.assertIn('id="count-jobs"', HTML)


if __name__ == "__main__":
    unittest.main()
