"""The media socket answers a player's Range the way a player actually asks.

Every request goes through the real HTTP server the page uses, never a
re-called handler, and every answer must deliver exactly the bytes its
Content-Length promised: a player waiting for missing bytes freezes.
"""
import urllib.error
import urllib.request

from nazel import config, downloads
from nazel.engine import Engine
from nazel.server import MAX_STREAM_BYTES, start
from nazel.state import State
from tests.support import TempHomeTest

TOKEN = "t" * 32


class MediaRangeTest(TempHomeTest):
    def setUp(self):
        super().setUp()
        self.server = start(Engine(State()), TOKEN, port=0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.port
        # Bigger than the cap, so a cap that never bites cannot pass here.
        self.data = bytes(range(256)) * ((MAX_STREAM_BYTES + 2000) // 256 + 1)
        self.data = self.data[:MAX_STREAM_BYTES + 2000]
        path = self.home / "media-range.bin"
        path.write_bytes(self.data)
        record = downloads.add("Range clip", {"uri": path.as_uri(), "path": str(path),
                                              "mime": "video/mp4"}, "video")
        self.download_id = record["id"]

    def get(self, range_header=None):
        headers = {"Accept-Encoding": "identity",
                   "Cookie": "%s=%s" % (config.COOKIE, TOKEN)}
        if range_header:
            headers["Range"] = range_header
        request = urllib.request.Request(
            "%s/api/media?id=%s" % (self.base, self.download_id), headers=headers)
        try:
            return urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            return error

    def body_of(self, response):
        data = response.read()
        self.assertEqual(len(data), int(response.headers["Content-Length"]),
                         "the socket promised bytes it did not send")
        return data

    def test_without_a_range_the_whole_file_arrives_in_one_answer(self):
        response = self.get()
        self.assertEqual(response.status, 200)
        self.assertIsNone(response.headers.get("Content-Range"))
        self.assertEqual(self.body_of(response), self.data)

    def test_a_range_inside_the_cap_gets_its_exact_bytes(self):
        response = self.get("bytes=100-199")
        self.assertEqual(response.status, 206)
        self.assertEqual(response.headers["Content-Range"],
                         "bytes 100-199/%d" % len(self.data))
        self.assertEqual(self.body_of(response), self.data[100:200])

    def test_a_range_over_the_cap_is_one_capped_answer_not_the_whole_file(self):
        response = self.get("bytes=0-%d" % (len(self.data) * 10))
        self.assertEqual(response.status, 206)
        self.assertEqual(response.headers["Content-Length"], str(MAX_STREAM_BYTES))
        self.assertEqual(response.headers["Content-Range"],
                         "bytes 0-%d/%d" % (MAX_STREAM_BYTES - 1, len(self.data)))
        self.assertEqual(self.body_of(response), self.data[:MAX_STREAM_BYTES])

    def test_a_suffix_range_reads_the_tail(self):
        response = self.get("bytes=-100")
        self.assertEqual(response.status, 206)
        self.assertEqual(response.headers["Content-Range"],
                         "bytes %d-%d/%d" % (len(self.data) - 100, len(self.data) - 1,
                                             len(self.data)))
        self.assertEqual(self.body_of(response), self.data[-100:])

    def test_a_start_past_the_file_is_refused(self):
        response = self.get("bytes=%d-" % len(self.data))
        self.assertEqual(response.status, 416)
        self.assertEqual(response.headers["Content-Range"],
                         "bytes */%d" % len(self.data))