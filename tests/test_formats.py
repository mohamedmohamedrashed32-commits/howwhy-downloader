import unittest

from tests.support import YT_FORMATS
from nazel.formats import build_rows, human_size


def ids(rows, *kinds):
    return [r["id"] for r in rows if r["kind"] in kinds]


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
