"""The second extraction path: what it reads off a page, and how it resumes."""
import http.server
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.support import TempHomeTest
from nazel import engine, fallback
from nazel.state import State

PAGE = """<html><head>
<meta property="og:title" content="فيديو تجريبي | 12K views">
<meta property="og:video" content="https://cdn.example/clip.mp4?token=a&amp;b=1">
</head><body>
<video src="https://cdn.example/clip.webm"></video>
<source src="https://cdn.example/clip.mp4?token=a&amp;b=1">
</body></html>"""


class SearchTest(unittest.TestCase):
    def test_search_reads_the_video_the_page_advertises(self):
        with mock.patch.object(fallback, "fetch_page", return_value=PAGE):
            info = fallback.search("https://example.com/post")
        self.assertEqual(info["title"], "فيديو تجريبي | 12K views")
        self.assertEqual([f["url"] for f in info["formats"]],
                         ["https://cdn.example/clip.mp4?token=a&b=1",
                          "https://cdn.example/clip.webm"])
        self.assertEqual([f["ext"] for f in info["formats"]], ["mp4", "webm"])
        self.assertTrue(all(f["format_id"].startswith("direct-") for f in info["formats"]))

    def test_format_ids_are_stable_so_a_resume_finds_the_same_file(self):
        with mock.patch.object(fallback, "fetch_page", return_value=PAGE):
            first = fallback.search("https://example.com/post")
            second = fallback.search("https://example.com/post")
        self.assertEqual([f["format_id"] for f in first["formats"]],
                         [f["format_id"] for f in second["formats"]])

    def test_search_raises_when_the_page_has_nothing_to_download(self):
        with mock.patch.object(fallback, "fetch_page", return_value="<html></html>"):
            with self.assertRaises(OSError):
                fallback.search("https://example.com/post")


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    payload = b"0123456789" * 1000

    def log_message(self, *args):
        pass

    def do_GET(self):
        start = 0
        header = self.headers.get("Range", "")
        if header.startswith("bytes="):
            start = int(header[6:].split("-")[0] or 0)
        body = self.payload[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(body)))
        if start:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (
                start, len(self.payload) - 1, len(self.payload)))
        self.end_headers()
        self.wfile.write(body)


class DownloadTest(TempHomeTest):
    def serve(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d/clip.mp4" % server.server_port

    def test_download_writes_the_file_and_reports_progress(self):
        url = self.serve()
        target = self.home / "clip.mp4"
        seen = []
        fallback.download(url, target, progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(target.read_bytes(), _RangeHandler.payload)
        self.assertEqual(seen[-1], (len(_RangeHandler.payload), len(_RangeHandler.payload)))

    def test_download_continues_a_leftover_part_file(self):
        url = self.serve()
        target = self.home / "clip.mp4"
        part = target.with_name(target.name + ".part")
        part.write_bytes(_RangeHandler.payload[:2500])
        fallback.download(url, target)
        self.assertEqual(target.read_bytes(), _RangeHandler.payload)
        self.assertFalse(part.exists())


class EngineFallbackTest(TempHomeTest):
    def test_a_scan_falls_back_when_the_first_path_fails(self):
        state = State()
        scan_engine = engine.Engine(state)
        with mock.patch.object(engine.Engine, "_extract",
                               side_effect=OSError("Unsupported URL")), \
             mock.patch.object(fallback, "fetch_page", return_value=PAGE):
            scan_engine.scan("https://example.com/post")
            scan_engine.worker.join(10)
        snapshot = state.snapshot()
        ids = [row["id"] for row in snapshot["video"] + snapshot["audio"]]
        self.assertTrue(ids, "the fallback list reaches the page")
        self.assertTrue(all(str(i).startswith("direct-") for i in ids))
        self.assertEqual(state.title, "فيديو تجريبي", "the counters are stripped")
        self.assertIn("direct-", " ".join(scan_engine._direct))


if __name__ == "__main__":
    unittest.main()
