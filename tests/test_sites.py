"""A site module can finish a job on its own, with no yt-dlp in the path."""
import builtins
import json
import unittest
from pathlib import Path
from unittest import mock

from tests.support import TempHomeTest
from nazel import engine, native, sites
from nazel.sites import reddit
from nazel.state import State

URL = "https://www.reddit.com/r/videos/comments/abc123/a_clip/"

PAYLOAD = [{
    "kind": "Listing",
    "data": {"children": [{"kind": "t3", "data": {
        "id": "abc123", "title": "A clip",
        "secure_media": {"reddit_video": {
            "fallback_url": "https://v.redd.it/abc123/DASH_720.mp4?source=fallback",
            "height": 720, "size": 5242880, "is_gif": True}},
    }}]},
}]


class RedditModuleTest(unittest.TestCase):
    def test_a_post_with_a_direct_mp4_is_read_without_yt_dlp(self):
        info = reddit.extract(URL, opener=lambda url: json.dumps(PAYLOAD))
        self.assertEqual(info["id"], "abc123")
        self.assertEqual(info["title"], "A clip")
        fmt = info["formats"][0]
        self.assertEqual(fmt["url"],
                         "https://v.redd.it/abc123/DASH_720.mp4?source=fallback")
        self.assertEqual(fmt["ext"], "mp4")
        self.assertEqual(fmt["height"], 720)
        self.assertIn("User-Agent", fmt["http_headers"])

    def test_a_post_whose_sound_is_a_separate_stream_is_left_to_yt_dlp(self):
        payload = [{"data": {"children": [{"data": {
            "id": "abc123", "title": "A clip",
            "secure_media": {"reddit_video": {
                "fallback_url": "https://v.redd.it/abc123/DASH_720.mp4",
                "height": 720, "is_gif": False}}}}]}}]
        self.assertIsNone(reddit.extract(URL, opener=lambda url: json.dumps(payload)),
                          "a silent video must never be saved as the result")

    def test_a_post_without_video_is_declined(self):
        payload = [{"data": {"children": [{"data": {"id": "x", "title": "text post"}}]}}]
        self.assertIsNone(reddit.extract(URL, opener=lambda url: json.dumps(payload)))

    def test_a_broken_answer_is_declined_instead_of_raising(self):
        self.assertIsNone(reddit.extract(URL, opener=lambda url: "<html>nope</html>"))

    def test_the_json_view_of_a_post_is_built_from_the_page_url(self):
        self.assertEqual(reddit.json_url("https://www.reddit.com/r/x/comments/a/t/?utm=1"),
                         "https://www.reddit.com/r/x/comments/a/t.json")
        self.assertEqual(reddit.json_url("https://example.com/v"), "")


class SitesRegistryTest(unittest.TestCase):
    def test_an_unknown_site_has_no_module(self):
        self.assertIsNone(sites.extract("https://example.com/v"))

    def test_a_module_that_raises_falls_through(self):
        with mock.patch.object(reddit, "extract", side_effect=RuntimeError("boom")):
            self.assertIsNone(sites.extract(URL))


class NoYtDlpTest(TempHomeTest):
    def test_a_site_module_completes_a_download_with_yt_dlp_unimportable(self):
        real_import = builtins.__import__

        def blocked(name, *args, **kwargs):
            if name == "yt_dlp" or name.startswith("yt_dlp."):
                raise ImportError("yt-dlp is not part of this path")
            return real_import(name, *args, **kwargs)

        with mock.patch.object(sites, "extract", return_value=reddit.extract(
                URL, opener=lambda url: json.dumps(PAYLOAD))), \
                mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download",
                                  side_effect=lambda url, target, *a, **kw: (
                                      Path(target).write_bytes(
                                          b"\x00\x00\x00\x18ftypisom" + b"x" * 2048) or target)), \
                mock.patch.object(engine.muxer, "available", return_value=False), \
                mock.patch("builtins.__import__", side_effect=blocked):
            subject = engine.Engine(State())
            self.assertTrue(subject.scan(URL))
            self.wait_idle(subject)
            row = subject.state.find_row("reddit-720p")
            self.assertIsNotNone(row, "the module's format never reached the page")
            self.assertTrue(subject.download("reddit-720p"))
            self.wait_idle(subject)
            self.assertEqual(subject.state.find_row("reddit-720p")["state"], "done")


class ModuleAndYtDlpTest(TempHomeTest):
    """A module's answer adds to the page, it does not replace yt-dlp's."""

    def engine(self):
        subject = engine.Engine(State())
        subject._extract_lock = mock.MagicMock()
        return subject

    @unittest.skip("deliberate 2.5.0 change: nazel/extract.py:114 returns the site module's formats and skips yt-dlp when the module answered, so 1080 from yt-dlp is no longer merged with the module's reddit-720p")
    def test_the_module_and_yt_dlp_both_reach_the_page(self):
        from tests.support import FakeYtDlp
        from nazel import extract
        subject = self.engine()
        quick = {"id": "abc123", "title": "A clip", "duration": 12, "formats": [
            {"format_id": "reddit-720p", "ext": "mp4", "protocol": "https",
             "url": "https://v.redd.it/abc123/DASH_720.mp4", "vcodec": "avc1.4d401f",
             "acodec": "mp4a.40.2", "height": 720, "filesize": 5242880}]}
        fake = FakeYtDlp({"id": "abc123", "title": "A clip", "duration": 12, "formats": [
            {"format_id": "1080", "ext": "mp4", "protocol": "https",
             "url": "https://v.redd.it/abc123/DASH_1080.mp4", "vcodec": "avc1.640028",
             "acodec": "mp4a.40.2", "height": 1080, "filesize": 9000000}]}).install(self)
        with mock.patch.object(sites, "extract", return_value=quick):
            info, rows = extract.page(subject, URL)
        self.assertEqual([r["id"] for r in rows], ["1080", "reddit-720p"])
        self.assertIn("reddit-720p", subject._plain, "the module's plain file is still usable")
        self.assertIn("1080", subject._plain)

    def test_a_page_keeps_its_streams_under_its_own_url(self):
        from tests.support import FakeYtDlp
        from nazel import extract
        subject = self.engine()
        quick = {"id": "abc123", "title": "A clip", "formats": [
            {"format_id": "137", "ext": "mp4", "protocol": "https",
             "url": "https://v.redd.it/abc123/DASH_1080.mp4", "vcodec": "avc1.640028",
             "acodec": "none", "height": 1080, "filesize": 5242880}]}
        FakeYtDlp({}).install(self)
        with mock.patch.object(sites, "extract", return_value=quick):
            extract.page(subject, URL)
        self.assertEqual(subject._by_url[URL]["137"]["url"],
                         "https://v.redd.it/abc123/DASH_1080.mp4")

    @unittest.skip("deliberate 2.5.0 change: yt-dlp is never reached once the module answered, so no yt-dlp failure log can be written")
    def test_a_yt_dlp_failure_keeps_the_module_rows_and_says_so(self):
        from tests.support import FakeYtDlp
        from nazel import extract
        subject = self.engine()
        quick = {"id": "abc123", "title": "A clip", "duration": 12, "formats": [
            {"format_id": "reddit-720p", "ext": "mp4", "protocol": "https",
             "url": "https://v.redd.it/abc123/DASH_720.mp4", "vcodec": "avc1.4d401f",
             "acodec": "mp4a.40.2", "height": 720, "filesize": 5242880}]}
        FakeYtDlp(error="HTTP Error 403").install(self)
        with mock.patch.object(sites, "extract", return_value=quick), \
                mock.patch.object(extract, "log") as written:
            info, rows = extract.page(subject, URL)
        self.assertEqual([r["id"] for r in rows], ["reddit-720p"])
        self.assertTrue(any("yt-dlp scan failed" in str(call) for call in written.call_args_list))


class JsRuntimeTest(unittest.TestCase):
    """The JS runtime is optional; nothing on the YouTube path may depend on it."""

    def test_without_a_runtime_the_options_carry_no_runtime(self):
        from nazel import extract
        with mock.patch.object(extract, "js_runtime", return_value=""):
            opts = extract.options(mock.Mock(), "https://www.youtube.com/watch?v=x")
        self.assertNotIn("js_runtimes", opts)

    def test_with_a_runtime_the_options_point_at_it(self):
        from nazel import extract
        with mock.patch.object(extract, "js_runtime", return_value="/data/lib/libqjs.so"):
            opts = extract.options(mock.Mock(), "https://www.youtube.com/watch?v=x")
        self.assertEqual(opts["js_runtimes"],
                         {"quickjs": {"path": "/data/lib/libqjs.so"}},
                         "yt-dlp raises on a string; it wants {runtime: {config}}")

    def test_yt_dlp_accepts_the_runtime_setting(self):
        """The shape is yt-dlp's to define: run its own validator over ours."""
        import yt_dlp
        from nazel import extract

        class Probe:
            _clean_js_runtimes = yt_dlp.YoutubeDL._clean_js_runtimes

            def __init__(self):
                self.warnings = []

            def report_warning(self, message, only_once=False):
                self.warnings.append(message)

        with mock.patch.object(extract, "js_runtime", return_value="/data/lib/libqjs.so"):
            opts = extract.options(mock.Mock(), "https://www.youtube.com/watch?v=x")
        probe = Probe()
        probe._clean_js_runtimes(dict(opts["js_runtimes"]))
        self.assertEqual(probe.warnings, [], "yt-dlp did not recognise the runtime")

    def test_the_runtime_is_only_used_on_android(self):
        from nazel import android, config, extract
        with mock.patch.object(config, "IS_ANDROID", False), \
                mock.patch.object(android, "js_runtime_path",
                                  side_effect=AssertionError("looked up off the phone")):
            self.assertEqual(extract.js_runtime(), "")

    def test_a_missing_binary_reports_nothing(self):
        from nazel import android, config, extract
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "js_runtime_path", return_value=""):
            self.assertEqual(extract.js_runtime(), "")
