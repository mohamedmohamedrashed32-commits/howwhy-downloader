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
                         {"id", "label", "meta", "state", "percent", "recommended", "job_id"})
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


class CookieHeaderTest(TempHomeTest):
    """The jar the user pasted has to reach the paths that fetch the page."""

    JAR = ("# Netscape HTTP Cookie File\n"
           ".facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t123\n"
           "#HttpOnly_.facebook.com\tTRUE\t/\tTRUE\t0\tdatr\t456\n"
           ".youtube.com\tTRUE\t/\tFALSE\t1\told\tgone\n"
           ".tiktok.com\tTRUE\t/\tTRUE\t9999999999\ttt_chain\tlive\n")

    def setUp(self):
        super().setUp()
        from nazel import files
        files.write_private("cookies.txt", self.JAR)

    def test_a_page_on_the_cookie_domain_gets_them(self):
        from nazel import cookies
        header = cookies.header_for("https://www.facebook.com/watch/?v=1")
        self.assertIn("c_user=123", header)
        self.assertIn("datr=456", header, "#HttpOnly_ rows are cookies, not comments")
        self.assertNotIn("tt_chain", header)

    def test_an_expired_cookie_is_left_out(self):
        from nazel import cookies
        self.assertEqual(cookies.header_for("https://www.youtube.com/watch?v=x"), "")

    def test_another_host_gets_nothing(self):
        from nazel import cookies
        self.assertEqual(cookies.header_for("https://r1.googlevideo.com/videoplayback?x=1"), "")

    def test_the_headers_keep_what_they_had(self):
        from nazel import cookies
        merged = cookies.with_cookies({"User-Agent": "x"}, "https://m.tiktok.com/v/1")
        self.assertEqual(merged["User-Agent"], "x")
        self.assertEqual(merged["Cookie"], "tt_chain=live")

    def test_a_site_module_sends_them_with_its_page_request(self):
        import urllib.request
        from unittest import mock
        from nazel.sites import facebook

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, limit=None):
                return b"<html></html>"

        with mock.patch.object(urllib.request, "urlopen", return_value=Reply()) as opened:
            facebook._get("https://www.facebook.com/watch/?v=1")
        request = opened.call_args[0][0]
        self.assertIn("c_user=123", request.get_header("Cookie") or "")

    def test_the_fallback_page_read_carries_them(self):
        from nazel import cookies
        headers = cookies.with_cookies({"User-Agent": "x"},
                                       "https://www.facebook.com/watch/?v=1")
        self.assertIn("c_user=123", headers["Cookie"])
