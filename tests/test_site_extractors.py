"""Facebook and TikTok read the page's own JSON; YouTube stays on yt-dlp."""
import json
import unittest

from nazel.sites import facebook, tiktok

FACEBOOK_HTML = '''<html><head><title>CNN - clip</title></head><body>
<script>require("ScheduledApplyEach");{"video":{"playable_url":"https:\\/\\/video.xx.fbcdn.net\\/sd.mp4?token=1",
"playable_url_quality_hd":"https:\\/\\/video.xx.fbcdn.net\\/hd.mp4?token=2",
"browser_native_sd_url":"https:\\/\\/video.xx.fbcdn.net\\/sd.mp4?token=1",
"browser_native_hd_url":"https:\\/\\/video.xx.fbcdn.net\\/hd.mp4?token=2"}}</script>
</body></html>'''

TIKTOK_HTML = '''<html><body><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">
{"__DEFAULT_SCOPE__":{"webapp.video-detail":{"itemInfo":{"itemStruct":{
"id":"7400000000000000000","desc":"a clip worth watching",
"video":{"height":1024,"playAddr":"https://v16.tiktokcdn.com/play.mp4?a=1",
"bitrateInfo":[{"GearName":"normal_720","Bitrate":1200000,
"PlayAddr":{"UrlList":["https://v16.tiktokcdn.com/hd.mp4?b=2"]}}]}}}}}}
</script></body></html>'''


class FacebookTest(unittest.TestCase):
    def test_the_page_json_gives_both_qualities_once_each(self):
        formats = facebook.formats_from_html(FACEBOOK_HTML)
        urls = [f["url"] for f in formats]
        self.assertEqual(urls, ["https://video.xx.fbcdn.net/hd.mp4?token=2",
                                "https://video.xx.fbcdn.net/sd.mp4?token=1"])
        self.assertEqual({f["ext"] for f in formats}, {"mp4"})

    def test_extract_returns_what_the_page_offered(self):
        info = facebook.extract("https://www.facebook.com/x/videos/1/",
                                opener=lambda url: FACEBOOK_HTML)
        self.assertEqual(info["title"], "CNN - clip")
        self.assertEqual(len(info["formats"]), 2)

    def test_a_page_without_video_json_is_declined(self):
        self.assertIsNone(facebook.extract("https://www.facebook.com/x",
                                           opener=lambda url: "<html>login</html>"))


class TikTokTest(unittest.TestCase):
    def test_the_universal_data_block_gives_the_play_addresses(self):
        formats = tiktok.formats_from_html(TIKTOK_HTML)
        urls = [f["url"] for f in formats]
        self.assertEqual(urls, ["https://v16.tiktokcdn.com/play.mp4?a=1",
                                "https://v16.tiktokcdn.com/hd.mp4?b=2"])

    def test_a_shell_without_the_data_block_is_declined(self):
        self.assertIsNone(tiktok.extract("https://www.tiktok.com/@x/video/1",
                                         opener=lambda url: "<html>verify</html>"))

    def test_broken_json_is_declined_instead_of_raising(self):
        broken = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{not json</script>'
        self.assertEqual(tiktok.formats_from_html(broken), [])

    def test_the_data_block_is_found_when_nested(self):
        nested = {"a": [{"b": {"itemInfo": {"itemStruct": {
            "video": {"playAddr": "https://cdn/tiktok.mp4"}}}}}]}
        html = ('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
                + json.dumps(nested) + "</script>")
        self.assertEqual([f["url"] for f in tiktok.formats_from_html(html)],
                         ["https://cdn/tiktok.mp4"])


class QualityLabellingTest(unittest.TestCase):
    def test_one_url_published_as_hd_and_sd_keeps_the_better_label(self):
        html = ('{"browser_native_hd_url":"https:\\/\\/v\\/same.mp4",'
                '"playable_url":"https:\\/\\/v\\/same.mp4",'
                '"browser_native_sd_url":"https:\\/\\/v\\/small.mp4"}')
        formats = facebook.formats_from_html(html)
        labels = {f["url"]: f["format_id"].split("-")[1] for f in formats}
        self.assertEqual(labels["https://v/same.mp4"], "hd")
        self.assertEqual(labels["https://v/small.mp4"], "sd")

    def test_tiktok_rows_carry_a_height_or_a_bitrate_and_a_title(self):
        formats = tiktok.formats_from_html(TIKTOK_HTML)
        self.assertTrue(any(f.get("height") for f in formats) or
                        any(f.get("tbr") for f in formats),
                        "every row looks the same without a size hint")
        self.assertEqual(len({f["format_id"] for f in formats}), len(formats))
        info = tiktok.extract("https://www.tiktok.com/@x/video/1",
                              opener=lambda url: TIKTOK_HTML)
        self.assertEqual(info["title"], "a clip worth watching")


class YouTubeStaysOnYtDlpTest(unittest.TestCase):
    def test_youtube_has_no_extractor_of_its_own(self):
        from nazel import sites
        module = sites.for_url("https://www.youtube.com/watch?v=x")
        self.assertFalse(hasattr(module, "extract"),
                         "YouTube needs a JS runtime; it must stay on yt-dlp")
