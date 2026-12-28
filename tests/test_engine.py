import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tests.support import FakeYtDlp, TempHomeTest, YT_FORMATS
from nazel import config, engine, muxer
from nazel.state import State

URL = "https://example.com/v"


class EngineTest(TempHomeTest):
    def make(self, **fake):
        self.ytdlp = FakeYtDlp(**fake).install(self)
        patcher = mock.patch.object(muxer, "available", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = engine.Engine(State())
        return self.engine

    def scanned(self, **fake):
        self.make(**fake)
        self.assertTrue(self.engine.scan(URL))
        self.wait_idle(self.engine)
        return self.engine.state

    def outputs(self):
        folder = self.home / "Downloads" / config.DOWNLOAD_FOLDER
        return sorted(p.name for p in folder.glob("*")) if folder.is_dir() else []

    def test_scan(self):
        state = self.scanned()
        self.assertEqual([r["id"] for r in state.snapshot()["video"]], ["137", "18"])
        self.assertIn("Test", state.status)

    def test_link_inside_shared_text(self):
        self.make()
        self.engine.scan("شوف ده https://vm.tiktok.com/abc/ حلو")
        self.wait_idle(self.engine)
        self.assertEqual(self.engine.state.url, "https://vm.tiktok.com/abc/")

    def test_bad_link(self):
        self.assertFalse(self.make().scan("nope"))
        self.assertTrue(self.engine.state.status_bad)

    def test_post_with_several_videos_uses_the_first(self):
        state = self.scanned(info={"entries": [{"title": "First", "formats": YT_FORMATS}]})
        self.assertEqual(state.title, "First")
        self.assertTrue(state.rows)

    def test_scan_failure(self):
        state = self.scanned(error="ERROR: boom")
        self.assertEqual(state.status, "فشل الفحص: boom")
        self.assertFalse(state.busy)

    def test_download_one_file(self):
        state = self.scanned()
        self.assertTrue(self.engine.download("140"))
        self.wait_idle(self.engine)
        self.assertEqual(state.find_row("140")["state"], "done")
        self.assertEqual(self.outputs(), ["Test [tst] (صوت).m4a"])
        self.assertEqual(self.ytdlp.picked, ["140"])
        self.assertEqual(list((self.home / "app" / "staging").iterdir()), [])

    def test_download_merge(self):
        state = self.scanned()
        self.assertTrue(state.rows)
        with mock.patch.object(muxer, "merge",
                               side_effect=lambda v, a, out: Path(out).write_bytes(b"ok")):
            self.engine.download("137")
            self.wait_idle(self.engine)
        self.assertEqual(self.ytdlp.picked, ["137", "140"])
        self.assertEqual(self.outputs(), ["Test [tst].mp4"])

    def test_download_failure_frees_the_app(self):
        state = self.scanned()
        self.ytdlp.error = "network down"
        self.engine.download("18")
        self.wait_idle(self.engine)
        self.assertEqual(state.find_row("18")["state"], "failed")
        self.assertFalse(state.busy)
        self.assertIn("network down", state.status)

    def test_unknown_row(self):
        self.assertFalse(self.make().download("0"))

    def test_options(self):
        opts = self.make().options(URL)
        self.assertNotIn("cookiefile", opts)
        self.assertEqual(opts["playlist_items"], "1")


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class FfmpegMergeTest(TempHomeTest):
    def test_real_merge(self):
        video, audio, out = (self.home / n for n in ("v.mp4", "a.m4a", "o.mp4"))
        for args in (["-f", "lavfi", "-i", "testsrc=size=160x120:rate=10", "-t", "1",
                      "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                     ["-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", str(audio)]):
            subprocess.run(["ffmpeg", "-v", "error", *args], check=True)
        muxer.merge(video, audio, out)
        kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                                "-of", "csv=p=0", str(out)], capture_output=True, text=True)
        self.assertEqual(sorted(kinds.stdout.split()), ["audio", "video"])


if __name__ == "__main__":
    unittest.main()
