import unittest

from tests.support import COOKIES, YT_FORMATS, TempHomeTest
from nazel import cookies, files, sites
from nazel.formats import build_rows
from nazel.state import State


class StateTest(TempHomeTest):
    def test_snapshot_splits_the_lists(self):
        state = State()
        state.update(rows=build_rows(YT_FORMATS, True))
        snap = state.snapshot()
        self.assertEqual([r["id"] for r in snap["video"]], ["137", "18"])
        self.assertEqual([r["id"] for r in snap["audio"]], ["140"])
        self.assertEqual(set(snap["video"][0]),
                         {"id", "label", "meta", "state", "percent", "recommended"})
        self.assertTrue(snap["video"][0]["recommended"])
        self.assertFalse(snap["video"][1]["recommended"])

    def test_only_one_job(self):
        state = State()
        self.assertTrue(state.claim())
        self.assertFalse(state.claim())

    def test_unchanged_progress_does_not_wake_the_page(self):
        state = State()
        state.update(rows=build_rows(YT_FORMATS, True))
        state.set_progress("18", 10.2)
        version = state.version
        state.set_progress("18", 10.9)
        self.assertEqual(state.version, version)

    def test_wait_returns_for_a_stale_larger_version(self):
        self.assertEqual(State().wait(since=999, timeout=5)["version"], 0)

    def test_restore_comes_back_with_a_clean_scan_screen(self):
        """A saved scan belongs to a page that is gone; the title must not linger."""
        state = State()
        state.update(url="https://e.com/v", title="عنوان قديم",
                     rows=build_rows(YT_FORMATS, True), busy=True)
        state.set_row("137", state="active", percent=40)
        state.save()
        again = State()
        self.assertTrue(again.restore())
        self.assertEqual(again.rows, [])
        self.assertEqual(again.url, "")
        self.assertEqual(again.title, "")
        self.assertFalse(again.busy)
        self.assertIn("اتقطع", again.status)

    def test_restore_ignores_damage(self):
        files.write_private("state.json", "{broken")
        self.assertFalse(State().restore())

    def test_token_is_stable(self):
        self.assertEqual(files.load_token(), files.load_token())


class CookieTest(TempHomeTest):
    def test_save_and_clear(self):
        state = State()
        self.assertFalse(cookies.save(state, "just some words"))
        self.assertFalse(cookies.path().exists())
        self.assertTrue(cookies.save(state, COOKIES))
        self.assertEqual(state.cookie_count, 2)
        self.assertTrue(cookies.clear(state))
        self.assertEqual(state.cookie_count, 0)
        self.assertFalse(cookies.path().exists())

    def test_missing_header_is_added(self):
        cookies.save(State(), COOKIES.split("\n", 1)[1])
        self.assertTrue(cookies.path().read_text().startswith("# Netscape"))


class SitesTest(unittest.TestCase):
    def test_hosts(self):
        self.assertIsNotNone(sites.failure_hint("https://m.facebook.com/x"))
        self.assertIsNotNone(sites.failure_hint("https://youtu.be/x"))
        self.assertIsNone(sites.failure_hint("https://notfacebook.com/x"))
        self.assertIsNone(sites.failure_hint("https://[broken"))


if __name__ == "__main__":
    unittest.main()
