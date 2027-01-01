import unittest
from unittest import mock

from tests.support import YT_FORMATS
from nazel import formats as formats_module
from nazel.formats import build_rows, clean_title, direct, human_size


def ids(rows, *kinds):
    return [r["id"] for r in rows if r["kind"] in kinds]


class DirectFiles(unittest.TestCase):
    """A segment stream needs a remuxer we do not ship, so prefer a plain file."""

    def test_a_direct_file_beats_a_segment_stream_of_the_same_quality(self):
        formats = [
            {"format_id": "270", "ext": "mp4", "protocol": "m3u8_native",
             "vcodec": "avc1.640028", "acodec": "none", "height": 1080, "tbr": 4688},
            {"format_id": "137", "ext": "mp4", "protocol": "https",
             "vcodec": "avc1.640028", "acodec": "none", "height": 1080,
             "filesize": 80911999, "tbr": 3038},
            {"format_id": "140", "ext": "m4a", "protocol": "https", "vcodec": "none",
             "acodec": "mp4a.40.2", "abr": 129, "filesize": 3449447},
            {"format_id": "233", "ext": "mp4", "protocol": "m3u8_native",
             "vcodec": "none", "acodec": "none"},
        ]
        rows = build_rows(formats, True, 213)
        video = [r for r in rows if r["kind"] != "audio"]
        self.assertEqual([r["id"] for r in video], ["137"])
        self.assertEqual(video[0]["size"], 80911999 + 3449447)
        self.assertNotIn("غير معروف", video[0]["meta"])

    def test_a_site_with_only_segment_streams_still_offers_rows(self):
        formats = [
            {"format_id": "h1", "ext": "mp4", "protocol": "m3u8_native",
             "vcodec": "avc1.4d401f", "acodec": "mp4a.40.2", "height": 720, "tbr": 1500},
            {"format_id": "a1", "ext": "m4a", "protocol": "m3u8_native",
             "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
        ]
        rows = build_rows(formats, False, 60)
        self.assertEqual([r["id"] for r in rows], ["h1", "a1"])
        self.assertEqual(rows[0]["size"], 11250000)
        self.assertNotIn("غير معروف", rows[0]["meta"])

    def test_the_best_audio_track_is_kept_when_two_share_a_container(self):
        formats = [
            {"format_id": "139", "ext": "m4a", "protocol": "https", "vcodec": "none",
             "acodec": "mp4a.40.5", "abr": 48, "filesize": 1300631},
            {"format_id": "140", "ext": "m4a", "protocol": "https", "vcodec": "none",
             "acodec": "mp4a.40.2", "abr": 129, "filesize": 3449447},
        ]
        rows = build_rows(formats, False, 213)
        self.assertEqual([r["id"] for r in rows], ["140"])
        self.assertEqual(rows[0]["size"], 3449447)

    def test_a_higher_quality_in_a_playlist_is_not_hidden_by_a_lower_direct_file(self):
        """The quality the user picks is the point; the container is a detail."""
        formats = [
            {"format_id": "hls-1080", "ext": "mp4", "protocol": "m3u8_native",
             "vcodec": "avc1.640028", "acodec": "mp4a.40.2", "height": 1080, "tbr": 4000},
            {"format_id": "direct-360", "ext": "mp4", "protocol": "https",
             "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "height": 360,
             "filesize": 9000000},
        ]
        rows = build_rows(formats, True)
        self.assertEqual([r["id"] for r in rows], ["hls-1080", "direct-360"])

    def test_at_one_quality_the_plain_file_wins(self):
        formats = [
            {"format_id": "hls-720", "ext": "mp4", "protocol": "m3u8_native",
             "vcodec": "avc1.4d401f", "acodec": "mp4a.40.2", "height": 720, "tbr": 3000},
            {"format_id": "direct-720", "ext": "mp4", "protocol": "https",
             "vcodec": "avc1.4d401f", "acodec": "mp4a.40.2", "height": 720,
             "filesize": 40000000},
        ]
        rows = build_rows(formats, True)
        self.assertEqual([r["id"] for r in rows], ["direct-720"])

    def test_a_progressive_webm_is_kept_beside_an_mp4(self):
        """Android plays VP8/VP9 in WebM; dropping it hid qualities the page offered."""
        formats = [
            {"format_id": "18", "ext": "mp4", "protocol": "https", "vcodec": "avc1.42001E",
             "acodec": "mp4a.40.2", "height": 360, "filesize": 9000000},
            {"format_id": "43", "ext": "webm", "protocol": "https", "vcodec": "vp8",
             "acodec": "opus", "height": 480, "filesize": 8000000},
        ]
        rows = build_rows(formats, True)
        self.assertEqual([r["id"] for r in rows], ["43", "18"],
                         "the WebM quality the page offers is not hidden by the MP4")

    def test_one_row_per_height_so_the_labels_stay_distinct(self):
        formats = [
            {"format_id": "18", "ext": "mp4", "protocol": "https", "vcodec": "avc1.42001E",
             "acodec": "mp4a.40.2", "height": 360, "filesize": 9000000},
            {"format_id": "43", "ext": "webm", "protocol": "https", "vcodec": "vp8",
             "acodec": "opus", "height": 360, "filesize": 8000000},
        ]
        self.assertEqual([r["id"] for r in build_rows(formats, True)], ["18"])

    def test_a_playlist_url_is_never_a_plain_file(self):
        self.assertFalse(direct({"ext": "mp4", "protocol": "https",
                                 "url": "https://cdn.example.com/v/master.m3u8?sig=1"}))
        self.assertFalse(direct({"ext": "mp4", "protocol": "https",
                                 "url": "https://cdn.example.com/v/manifest.mpd"}))
        self.assertTrue(direct({"ext": "mp4", "protocol": "https",
                                "url": "https://cdn.example.com/v/clip.mp4"}))

    def test_what_was_hidden_is_said_in_the_log(self):
        from tests.support import TempHomeTest  # noqa: F401  (kept for symmetry)
        formats = [
            {"format_id": "drm1", "ext": "mp4", "vcodec": "avc1", "acodec": "none",
             "height": 720, "has_drm": True},
            {"format_id": "v1", "ext": "webm", "vcodec": "vp9", "acodec": "none",
             "height": 2160},
        ]
        with mock.patch.object(formats_module, "log") as written:
            rows = build_rows(formats, True)
        self.assertEqual(rows, [])
        self.assertTrue(written.called)
        line = written.call_args[0][0]
        self.assertIn("DRM: 1", line)
        self.assertIn("video-only", line)

    def test_the_page_counters_are_stripped_from_the_title(self):
        self.assertEqual(clean_title("مشاكل | 12K views · 513 reactions"), "مشاكل")
        self.assertEqual(clean_title("Rick Astley - Never Gonna Give You Up (Official Video)"),
                         "Rick Astley - Never Gonna Give You Up (Official Video)")
        self.assertEqual(clean_title("  spaced   out  "), "spaced out")
        self.assertEqual(clean_title(None), "")


class BuildRows(unittest.TestCase):
    def test_without_merging(self):
        rows = build_rows(YT_FORMATS, False)
        self.assertEqual([(r["id"], r["kind"]) for r in rows], [("18", "video"), ("140", "audio")])
        self.assertTrue(rows[0]["label"].endswith("مع صوت"))

    def test_with_merging(self):
        rows = build_rows(YT_FORMATS, True)
        self.assertEqual(ids(rows, "video", "merge"), ["137", "18"])
        self.assertEqual(ids(rows, "audio"), ["140"])
        top = rows[0]
        self.assertEqual((top["kind"], top["audio_id"], top["size"]), ("merge", "140", 54_000_000))
        self.assertNotIn("دمج", top["label"])
        self.assertTrue(all(r["state"] == "idle" and r["percent"] == 0 for r in rows))

    def test_no_row_label_mentions_merging(self):
        rows = build_rows(YT_FORMATS, True)
        self.assertTrue(rows)
        self.assertFalse([r["label"] for r in rows if "دمج" in r["label"]])

    def test_no_aac_means_no_split_video_and_opus_audio(self):
        rows = build_rows([f for f in YT_FORMATS if f["format_id"] != "140"], True)
        self.assertEqual(ids(rows, "video", "merge"), ["18"])
        self.assertEqual(ids(rows, "audio"), ["251"])

    def test_h264_alias(self):
        rows = build_rows([
            {"format_id": "299", "ext": "mp4", "vcodec": "h264", "acodec": "none", "height": 1080},
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "aac", "abr": 128},
        ], True)
        self.assertEqual(rows[0]["kind"], "merge")

    def test_direct_link_and_duplicates(self):
        direct = {"format_id": "0", "ext": "mp4"}
        rows = build_rows([direct, direct], True)
        self.assertEqual([(r["id"], r["kind"], r["label"]) for r in rows],
                         [("0", "video", "فيديو")])

    def test_sorted_by_height_even_without_sizes(self):
        rows = build_rows([{"format_id": str(h), "ext": "mp4", "vcodec": "avc1", "acodec": "aac",
                            "height": h} for h in (360, 1080, 720)], True)
        self.assertEqual([r["id"] for r in rows], ["1080", "720", "360"])

    def test_instagram_unknown_progressive_mp4_is_kept(self):
        rows = build_rows([{"format_id": "ig1", "ext": "mp4", "vcodec": "unknown",
                            "acodec": "none", "height": 720, "filesize": 123456}], True)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["id"], rows[0]["kind"]), ("ig1", "video"))

    def test_near_duplicates_are_merged_and_the_list_is_capped(self):
        formats = [
            {"format_id": "v%d" % height, "ext": "mp4", "vcodec": "avc1.4d401f",
             "acodec": "mp4a.40.2", "height": height, "filesize": 1000 * height}
            for height in (2160, 1440, 1080, 720, 720, 480, 360, 240, 180, 144, 120)
        ]
        formats.append({"format_id": "a1", "ext": "m4a", "vcodec": "none",
                        "acodec": "mp4a.40.2", "abr": 128, "filesize": 1000})
        rows = build_rows(formats, False)
        video = [r for r in rows if r["kind"] != "audio"]
        audio = [r for r in rows if r["kind"] == "audio"]
        self.assertEqual(len(video), 8, "the video list is capped")
        self.assertEqual(len(audio), 1)
        self.assertEqual([r["height"] for r in video].count(720), 1, "a duplicate quality is dropped")
        self.assertTrue(video[0]["recommended"], "the best balance comes first")
        self.assertEqual(video[0]["height"], 1080)
        self.assertEqual([r["height"] for r in video[1:]], sorted([r["height"] for r in video[1:]], reverse=True))

    def test_human_size(self):
        self.assertEqual(human_size(0), "الحجم غير معروف")
        self.assertEqual(human_size(2048), "2.0 ك.بايت")


if __name__ == "__main__":
    unittest.main()
