import json
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

from tests.support import COOKIES, TempHomeTest
from nazel import config, server
from nazel.engine import Engine
from nazel.state import State

TOKEN = "t" * 32


class ServerTest(TempHomeTest):
    def setUp(self):
        super().setUp()
        self.server = server.start(Engine(State()), TOKEN, port=0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.port

    def open(self, path, data=None, cookie=True, headers=None):
        headers = dict(headers or {})
        if cookie:
            headers["Cookie"] = "%s=%s" % (config.COOKIE, TOKEN)
        return urllib.request.urlopen(
            urllib.request.Request(self.base + path, data=data, headers=headers), timeout=10)

    def post(self, path, payload):
        return json.load(self.open(path, data=json.dumps(payload).encode()))

    def assert_status(self, code, path, **kwargs):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.open(path, **kwargs)
        self.assertEqual(caught.exception.code, code)
        caught.exception.close()

    def test_boot_sets_the_cookie_and_serves_the_page(self):
        jar = CookieJar()
        browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        page = browser.open(self.server.boot_url(), timeout=10).read().decode()
        self.assertIn('id="video"', page)
        self.assertIn('id="audio"', page)
        self.assertNotIn(TOKEN, page)
        self.assertEqual([c.value for c in jar], [TOKEN])

    def test_every_asset_is_served(self):
        for path in server.ASSETS:
            with self.open(path) as response:
                self.assertTrue(response.read(), path)

    def test_refusals(self):
        self.assert_status(403, "/", cookie=False)
        self.assert_status(403, "/static/Cairo-Regular.ttf", cookie=False)
        self.assert_status(403, "/boot?t=wrong", cookie=False)
        self.assert_status(403, "/api/state", cookie=False, headers={"X-HowWhy-Token": TOKEN})
        self.assert_status(403, "/api/state?t=" + TOKEN, cookie=False)
        self.assert_status(403, "/api/state", headers={"Host": "evil.example"})
        self.assert_status(404, "/../main.py")
        self.assert_status(400, "/api/scan", data=b"[1]")
        self.assert_status(400, "/api/scan", data=b"not json")

    def test_api(self):
        self.assertTrue(self.post("/api/cookies", {"text": COOKIES})["saved"])
        self.assertTrue(self.post("/api/cookies/clear", {})["cleared"])
        self.assertFalse(self.post("/api/scan", {"url": "nope"})["accepted"])
        self.assertFalse(self.post("/api/download", {"id": "0"})["accepted"])
        state = json.load(self.open("/api/wait?since=-1&timeout=1"))
        self.assertLessEqual({"version", "busy", "status", "progress", "video", "audio"},
                             set(state))


if __name__ == "__main__":
    unittest.main()
