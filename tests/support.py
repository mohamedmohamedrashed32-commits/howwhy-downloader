"""Shared setup: an isolated files dir, and stand-ins for yt-dlp and Java."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

YT_FORMATS = [
    {"format_id": "137", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none",
     "height": 1080, "filesize": 50_000_000},
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2",
     "abr": 129, "filesize": 4_000_000},
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2",
     "height": 360, "filesize": 9_000_000},
    {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus",
     "abr": 140, "filesize": 3_500_000},
    {"format_id": "313", "ext": "webm", "vcodec": "vp9", "acodec": "none",
     "height": 2160, "filesize": 90_000_000},
    {"format_id": "drm1", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none",
     "height": 720, "has_drm": True, "filesize": 20_000_000},
    {"format_id": "233", "ext": "mp4", "vcodec": "none", "acodec": "none"},
]

COOKIES = ("# Netscape HTTP Cookie File\n"
           ".facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t123\n"
           "#HttpOnly_.facebook.com\tTRUE\t/\tFALSE\t0\tdatr\t456\n")


class TempHomeTest(unittest.TestCase):
    """Every test gets its own HOME and private files dir."""

    def setUp(self):
        # Worker threads can still be finishing when a test ends; a leftover
        # file must not turn a green run red.
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        changes = {"HOME": str(self.home), "NAZEL_HOME": str(self.home / "app")}
        # Playwright keeps its browsers under the real HOME, and swapping HOME
        # hides them, so point it at the browsers that are actually installed.
        browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        if not browsers:
            installed = Path(os.environ.get("HOME", "")) / ".cache" / "ms-playwright"
            if installed.is_dir():
                browsers = str(installed)
        if browsers:
            changes["PLAYWRIGHT_BROWSERS_PATH"] = browsers
        env = mock.patch.dict(os.environ, changes)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ANDROID_PRIVATE", None)

    def wait_idle(self, engine, timeout=10):
        engine.worker.join(timeout)
        self.assertFalse(engine.worker.is_alive(), "job never finished")


class FakeYtDlp:
    """Just enough of yt_dlp.YoutubeDL for the engine."""

    def __init__(self, info=None, error=None):
        self.info = info if info is not None else {"title": "Test", "formats": YT_FORMATS}
        self.error = error
        self.options = []
        self.picked = []
        fake = self

        class YoutubeDL:
            def __init__(self, params):
                self.params = params
                fake.options.append(params)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download=False):
                if fake.error:
                    raise OSError(fake.error)
                return fake.info

            def download(self, urls):
                if fake.error:
                    raise OSError(fake.error)
                chosen = list(self.params["format"]({"formats": fake.info["formats"]}))
                fake.picked.extend(f["format_id"] for f in chosen)
                path = Path(self.params["outtmpl"]
                            .replace("%(title).100B", "Test")
                            .replace("%(id).40B", "tst")
                            .replace("%(ext)s", chosen[0]["ext"]))
                if chosen[0]["ext"] in ("mp4", "m4a", "mov"):
                    path.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
                elif chosen[0]["ext"] == "webm":
                    path.write_bytes(b"\x1a\x45\xdf\xa3" + b"x" * 2048)
                else:
                    path.write_bytes(b"x" * 2048)
                for hook in self.params["progress_hooks"]:
                    hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
                    hook({"status": "finished"})
                return 0

        self.module = types.ModuleType("yt_dlp")
        self.module.YoutubeDL = YoutubeDL

    def install(self, test):
        patcher = mock.patch.dict(sys.modules, {"yt_dlp": self.module})
        patcher.start()
        test.addCleanup(patcher.stop)
        return self
