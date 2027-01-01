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


class SizeProbeTest(unittest.TestCase):
    """A size the server will give for one byte, without downloading the file."""

    def response(self, headers):
        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def __init__(self):
                self.headers = headers

        return Reply()

    def test_the_total_comes_from_content_range(self):
        from nazel import transfer
        reply = self.response({"Content-Range": "bytes 0-0/1234567"})
        with mock.patch.object(transfer.urllib.request, "urlopen", return_value=reply) as opened:
            self.assertEqual(transfer.probe_size("https://cdn.example/v.mp4"), 1234567)
        request = opened.call_args[0][0]
        self.assertEqual(request.get_header("Range"), "bytes=0-0")
        self.assertEqual(request.get_method(), "GET", "HEAD is what did not work before")

    def test_a_server_that_ignores_the_range_still_answers(self):
        from nazel import transfer
        reply = self.response({"Content-Length": "9000"})
        with mock.patch.object(transfer.urllib.request, "urlopen", return_value=reply):
            self.assertEqual(transfer.probe_size("https://cdn.example/v.mp4"), 9000)

    def test_a_server_that_says_nothing_gives_zero(self):
        from nazel import transfer
        with mock.patch.object(transfer.urllib.request, "urlopen",
                               side_effect=OSError("no route")):
            self.assertEqual(transfer.probe_size("https://cdn.example/v.mp4"), 0)

    def test_the_fallback_asks_for_a_range_not_a_head(self):
        from nazel import fallback
        with mock.patch.object(fallback, "probe_size", return_value=4242) as probe:
            self.assertEqual(fallback.head_size("https://cdn.example/v.mp4"), 4242)
        self.assertEqual(probe.call_args[0][0], "https://cdn.example/v.mp4")


class NetworkClassificationTest(unittest.TestCase):
    """A phone with no signal is not a broken link."""

    def test_a_dns_failure_pauses_instead_of_failing(self):
        from nazel import queue
        for text in ("[Errno -2] Name or service not known",
                     "[Errno -3] Temporary failure in name resolution",
                     "Unable to resolve host \"r1.googlevideo.com\": No address associated with hostname",
                     "nodename nor servname provided, or not known"):
            self.assertTrue(queue.is_transient_network_error(OSError(text)), text)

    def test_the_row_says_it_in_arabic(self):
        from nazel import transfer
        line = transfer.short(OSError("[Errno -2] Name or service not known"))
        self.assertIn("مفيش اتصال بالإنترنت", line)
        self.assertIn("Name or service not known", line, "the real cause stays visible")

    def test_the_native_downloader_s_words_are_a_network_problem(self):
        from nazel import queue
        for text in ("الشبكة قطعت التحميل",
                     "الملف مانزلش كامل",
                     "الملف مانزلش كامل أو حجمه غير صالح"):
            self.assertTrue(queue.is_transient_network_error(OSError(text)), text)

    def test_java_s_own_wordings_count_too(self):
        from nazel import queue
        for text in ("java.net.UnknownHostException",
                     "java.net.ConnectException: failed to connect to r1.googlevideo.com/142.250.1.1:443",
                     "could not connect to the server",
                     "java.net.NoRouteToHostException: No route to host",
                     "HTTP Error 408: Request Timeout"):
            self.assertTrue(queue.is_transient_network_error(OSError(text)), text)

    def test_a_whole_file_that_cannot_be_merged_stays_permanent(self):
        from nazel import queue
        for text in ("مقدرتش أقرا عينة كاملة من الملف",
                     "إكس بيرجّع صفحاته من غير تسجيل دخول ناقصة. جرّب لينك الفيديو المباشر"):
            self.assertFalse(queue.is_transient_network_error(OSError(text)), text)

    def test_the_truncated_body_from_the_fallback_pauses(self):
        from nazel import queue
        self.assertTrue(queue.is_transient_network_error(
            OSError("الملف نزل ناقص (1000 من 200000 بايت) ومحفوظ عشان تكمّل")))

    def test_a_bad_link_is_still_not_a_network_problem(self):
        from nazel import queue
        self.assertFalse(queue.is_transient_network_error(
            OSError("Unsupported URL: https://example.com/page")))


class TruncatedBodyTest(TempHomeTest):
    """A body that stops short is a failure, and its .part is what resumes."""

    def serve(self, total, sent, honour_range=False):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                start = 0
                header = self.headers.get("Range") or ""
                if honour_range and header.startswith("bytes="):
                    start = int(header.split("=", 1)[1].split("-", 1)[0] or 0)
                body = b"x" * max(0, total - start)
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                if start:
                    self.send_header("Content-Range", "bytes %d-%d/%d"
                                     % (start, total - 1, total))
                self.send_header("Content-Type", "video/mp4")
                self.end_headers()
                self.wfile.write(body[:sent])
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d/v.mp4" % server.server_port

    def test_a_short_body_is_a_failure_and_leaves_no_finished_file(self):
        from nazel import fallback
        url = self.serve(total=200000, sent=1000)
        target = self.home / "out" / "clip.mp4"
        with self.assertRaises(OSError) as caught:
            fallback.download(url, target, timeout=5)
        self.assertIn("ناقص", str(caught.exception), "the failure has to say what happened")
        self.assertFalse(target.exists(), "a short file was published as finished")
        part = target.with_name(target.name + ".part")
        self.assertTrue(part.exists(), "the bytes that did arrive were thrown away")
        self.assertGreater(part.stat().st_size, 0)

    def test_a_complete_body_is_published(self):
        from nazel import fallback
        url = self.serve(total=4096, sent=4096)
        target = self.home / "out" / "clip.mp4"
        fallback.download(url, target, timeout=5)
        self.assertEqual(target.stat().st_size, 4096)
        self.assertFalse(target.with_name(target.name + ".part").exists())

    def test_the_short_body_is_worth_another_attempt(self):
        from nazel import queue
        self.assertTrue(queue.is_transient_network_error(
            OSError("الملف نزل ناقص (1000 من 200000 بايت) ومحفوظ عشان تكمّل")))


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

    def test_a_playlist_candidate_is_not_offered_as_a_video(self):
        page = PAGE.replace('<video src="https://cdn.example/clip.webm"></video>',
                            '<video src="https://cdn.example/master.m3u8"></video>')
        with mock.patch.object(fallback, "fetch_page", return_value=page), \
                mock.patch.object(fallback, "probe_size", return_value=0):
            info = fallback.search("https://example.com/post")
        self.assertEqual([f["url"] for f in info["formats"]],
                         ["https://cdn.example/clip.mp4?token=a&b=1"])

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
