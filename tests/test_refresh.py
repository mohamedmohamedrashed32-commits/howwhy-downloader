"""An expired media URL is re-extracted, not retried against the same address."""
import unittest
from pathlib import Path
from unittest import mock

from tests.support import FakeYtDlp, TempHomeTest
from nazel import engine, native
from nazel.state import State

URL = "https://example.com/v"
FIRST = {"id": "vid", "title": "T", "formats": [
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
     "height": 360, "url": "https://cdn.example.com/old.mp4", "protocol": "https"}]}
SECOND = {"id": "vid", "title": "T", "formats": [
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
     "height": 360, "url": "https://cdn.example.com/new.mp4", "protocol": "https"}]}


class RefreshTest(TempHomeTest):
    def engine(self):
        FakeYtDlp(info=FIRST).install(self)
        mock.patch.object(engine.muxer, "available", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        subject = engine.Engine(State())
        self.assertTrue(subject.scan(URL))
        self.wait_idle(subject)
        return subject

    def test_a_403_makes_the_app_read_the_page_again(self):
        subject = self.engine()
        seen = []

        def download(url, target, *args, **kwargs):
            seen.append(url)
            if len(seen) == 1:
                raise OSError("java.io.IOException: HTTP Error 403: Forbidden")
            Path(target).write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            return target

        refreshed = []

        def re_extract(url):
            refreshed.append(url)
            subject._plain.clear()
            subject._plain["18"] = {"url": SECOND["formats"][0]["url"], "headers": {},
                                    "id": "vid", "ext": "mp4", "via": "native"}
            return SECOND, []

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=download), \
                mock.patch.object(subject, "_extract", side_effect=re_extract):
            subject._fetch(URL, "18", self.home / "dl", "فيديو", None, 0, 92, {})
        self.assertEqual(seen, ["https://cdn.example.com/old.mp4",
                                "https://cdn.example.com/new.mp4"])
        self.assertEqual(refreshed, [URL])

    def test_a_cut_connection_is_not_re_extracted(self):
        subject = self.engine()
        calls = []

        def download(url, target, *args, **kwargs):
            calls.append(url)
            if len(calls) == 1:
                raise OSError("connection reset by peer")
            Path(target).write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            return target

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=download), \
                mock.patch.object(subject, "_extract",
                                  side_effect=AssertionError("re-extracted")):
            subject._fetch(URL, "18", self.home / "dl2", "فيديو", None, 0, 92, {})
        self.assertEqual(calls, ["https://cdn.example.com/old.mp4"] * 2)

    def test_a_format_that_is_gone_after_re_extraction_stays_failed(self):
        subject = self.engine()

        def download(url, target, *args, **kwargs):
            raise OSError("HTTP Error 410: Gone")

        def re_extract(url):
            subject._plain.clear()
            return SECOND, []

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=download), \
                mock.patch.object(subject, "_extract", side_effect=re_extract):
            with self.assertRaises(OSError):
                subject._fetch(URL, "18", self.home / "dl3", "فيديو", None, 0, 92, {})

    def test_a_number_in_a_url_is_not_a_refusal(self):
        subject = self.engine()
        calls = []

        def download(url, target, *args, **kwargs):
            calls.append(url)
            if len(calls) == 1:
                raise OSError("connection reset while reading https://cdn/x/clen=1403.mp4")
            Path(target).write_bytes(b"\x00\x00\x00\x18ftypisom" + b"x" * 2048)
            return target

        with mock.patch.object(native, "available", return_value=True), \
                mock.patch.object(native, "download", side_effect=download), \
                mock.patch.object(subject, "_extract",
                                  side_effect=AssertionError("re-extracted over a number in a URL")):
            subject._fetch(URL, "18", self.home / "dl4", "فيديو", None, 0, 92, {})
        self.assertEqual(calls, ["https://cdn.example.com/old.mp4"] * 2)
