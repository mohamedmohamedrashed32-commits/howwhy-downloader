import json
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock
from http.cookiejar import CookieJar

from tests.support import COOKIES, TempHomeTest
from nazel import config, server
from nazel import downloads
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

    def test_the_settings_screen_can_name_the_yt_dlp_version(self):
        values = json.load(self.open("/api/settings"))
        self.assertIn("ytdlp_version", values)
        self.assertTrue(values["ytdlp_version"], "the version is how a report names the extractor")

    def test_one_button_clears_the_log_and_the_temporary_files(self):
        from nazel import logs
        logs.log("a line to be cleared")
        self.assertTrue((logs.config.files_dir() / logs.LOG_NAME).is_file())
        result = self.post("/api/maintenance/clear", {})
        self.assertTrue(result["cleared"])
        self.assertFalse((logs.config.files_dir() / logs.LOG_NAME).is_file())

    def test_a_screen_request_is_handed_out_once(self):
        from nazel.state import State
        state = State()
        state.update(pending_screen="downloads")
        first = state.snapshot()["pending_screen"]
        second = state.snapshot()["pending_screen"]
        self.assertEqual(first, "downloads")
        self.assertEqual(second, "", "the page would navigate back to it forever")

    def test_a_finished_row_can_be_retried_or_cleared_through_the_api(self):
        self.assertEqual(self.post("/api/jobs/retry", {"id": "nope"}),
                         {"accepted": False})
        self.assertEqual(self.post("/api/jobs/clear", {"id": "nope"}),
                         {"cleared": False})

    def assert_status(self, code, path, **kwargs):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.open(path, **kwargs)
        self.assertEqual(caught.exception.code, code)
        caught.exception.close()

    def test_the_first_state_also_marks_the_app_fully_drawn(self):
        from nazel import android
        with mock.patch.object(android, "report_fully_drawn", return_value=True) as drawn:
            self.open("/api/state")
            self.open("/api/state")
        self.assertEqual(drawn.call_count, 1, "fully-drawn must be reported once")

    def test_the_first_state_request_releases_the_engine_warm_up(self):
        from nazel import app
        self.assertFalse(self.server.first_state.is_set())
        self.open("/api/state")
        self.assertTrue(self.server.first_state.is_set(),
                        "the page asked for state but the engine was not released")

    def test_warm_up_loads_the_engine_once_the_page_asked_for_state(self):
        from nazel import app, engine as engine_module
        loaded = []
        self.server.first_state.set()
        started = time.monotonic()
        with mock.patch.object(engine_module, "preload", side_effect=lambda: loaded.append(True)):
            app._warm_up(self.server)
        self.assertLess(time.monotonic() - started, 1.0, "warm-up waited although the page was up")
        self.assertEqual(loaded, [True], "warm-up did not load after the state request")

    def test_playing_a_file_uses_the_platform_player_first(self):
        from nazel import android, downloads
        record = downloads.add("t", {"uri": "content://media/1", "mime": "video/mp4",
                                     "display_name": "clip.mp4", "path": ""}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "content_uri_exists", return_value=True), \
                mock.patch.object(android, "play_media", return_value=True) as play:
            result = self.post("/api/downloads/play", {"id": record["id"]})
        self.assertTrue(result["played"])
        self.assertEqual(play.call_args[0][0], "content://media/1")
        self.assertEqual(play.call_args[0][1], "video/mp4")

    def test_a_file_the_platform_player_refuses_goes_to_an_external_player(self):
        from nazel import android, downloads
        record = downloads.add("t", {"uri": "content://media/2", "mime": "video/mp4",
                                     "display_name": "clip.mp4", "path": ""}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "content_uri_exists", return_value=True), \
                mock.patch.object(android, "play_media", side_effect=OSError("no codec")), \
                mock.patch.object(android, "open_content_uri") as external:
            result = self.post("/api/downloads/play", {"id": record["id"]})
        self.assertFalse(result["played"])
        self.assertTrue(result["opened_external"])
        self.assertEqual(external.call_args[0][0], "content://media/2")

    def test_off_the_phone_the_page_keeps_its_own_player(self):
        from nazel import downloads
        record = downloads.add("t", {"uri": "", "mime": "video/mp4",
                                     "display_name": "clip.mp4", "path": ""}, "video")
        result = self.post("/api/downloads/play", {"id": record["id"]})
        self.assertFalse(result["played"])
        self.assertIn("أندرويد", result["error"])

    def test_search_returns_links_the_page_can_pick(self):
        from nazel import search
        found = [{"url": "https://youtu.be/x", "title": "T", "channel": "C",
                  "duration": 61, "thumbnail": ""}]
        with mock.patch.object(search, "results", return_value=found):
            result = self.post("/api/search", {"query": "anything"})
        self.assertEqual(result["results"], found)

    def test_search_that_returns_nothing_is_not_an_error(self):
        from nazel import search
        with mock.patch.object(search, "results", return_value=[]):
            result = self.post("/api/search", {"query": "zzzz"})
        self.assertEqual(result["results"], [])
        self.assertNotIn("error", result)

    def test_the_downloads_screen_offers_the_clear_button(self):
        # 2.5.0 dropped the search box from the downloads screen; what it offers now
        # is the running list, the saved list and the button that clears finished
        # rows. The test follows the screen instead of the box that is gone.
        page = self.open("/").read().decode("utf-8")
        self.assertIn('id="jobs-clear"', page)
        self.assertIn('id="downloads-list"', page)
        self.assertIn("الملفات المحفوظة", page)

    def test_the_log_export_writes_a_file_off_the_phone(self):
        result = self.post("/api/logs", {})
        self.assertFalse(result["shared"])
        self.assertTrue(result.get("path"), "no report path came back")
        from pathlib import Path
        report = Path(result["path"])
        self.assertTrue(report.is_file())
        text = report.read_text(encoding="utf-8")
        self.assertIn("Nazel 2.4.0", text)
        self.assertIn("log:", text)

    def test_the_log_export_returns_the_report_when_sharing_fails(self):
        # The failure we shipped was invisible: the report stayed in a file on
        # the phone. The text has to come back with the error.
        from nazel import android, config
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "save_to_downloads",
                                  side_effect=RuntimeError(
                                      "ClassNotFoundException: android.content.ContentValues")):
            result = self.post("/api/logs", {})
        self.assertFalse(result["shared"])
        self.assertIn("ClassNotFoundException", result["error"])
        self.assertIn("Nazel 2.4.0", result["report"])
        self.assertIn("log:", result["report"])

    def test_settings_offer_the_log_share_button(self):
        page = self.open("/").read().decode()
        self.assertIn('id="log-share"', page)
        self.assertIn("مشاركة السجل", page)

    def test_download_ui_uses_inline_search_and_exposes_download_settings(self):
        page = self.open("/").read().decode()
        self.assertIn('id="scan"', page)
        self.assertIn('id="max-workers"', page)
        self.assertIn('id="download-folder"', page)
        self.assertIn('id="video"', page)
        self.assertIn('id="jobs-list"', page)
        self.assertNotIn("الفقاعة العائمة", page)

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

    def test_downloads_api_is_cookie_protected_and_persistent(self):
        published = {"uri": "file:///tmp/clip.mp4", "path": "/tmp/clip.mp4",
                     "display_name": "clip.mp4", "size": 123, "mime": "video/mp4"}
        record = downloads.add("Clip", published, "video")
        self.assertEqual(json.load(self.open("/api/downloads"))["downloads"][0]["id"], record["id"])
        self.assert_status(403, "/api/downloads", cookie=False)
        self.assert_status(403, "/api/downloads/open", cookie=False, data=b"{}",
                           headers={"Content-Type": "application/json"})
        self.assert_status(403, "/api/downloads/delete", cookie=False, data=b"{}",
                           headers={"Content-Type": "application/json"})
        self.assert_status(403, "/api/metrics", cookie=False, data=b"{}",
                           headers={"Content-Type": "application/json"})
        self.assertTrue(downloads.get(record["id"]))

    def test_download_record_can_open_and_delete(self):
        target = self.home / "saved.mp4"
        target.write_bytes(b"movie")
        record = downloads.add("Saved clip", {"uri": target.as_uri(), "path": str(target),
                                "display_name": target.name, "size": 5,
                                "mime": "video/mp4"}, "video")
        with mock.patch("webbrowser.open") as opened:
            self.assertTrue(self.post("/api/downloads/open", {"id": record["id"]})["opened"])
            opened.assert_called_once_with(target.resolve().as_uri())
        self.assertTrue(self.post("/api/downloads/delete", {"id": record["id"]})["deleted"])
        self.assertFalse(target.exists())
        self.assertIsNone(downloads.get(record["id"]))


    def test_media_endpoint_streams_ranges_for_the_in_app_player(self):
        target = self.home / "clip.mp4"
        payload = bytes(range(256)) * 40
        target.write_bytes(payload)
        record = downloads.add("Clip", {"uri": target.as_uri(), "path": str(target),
                                        "display_name": target.name, "size": len(payload),
                                        "mime": "video/mp4"}, "video")
        with self.open("/api/media?id=" + record["id"]) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Accept-Ranges"], "bytes")
            self.assertEqual(response.headers["Content-Type"], "video/mp4")
            self.assertEqual(response.read(), payload)
        with self.open("/api/media?id=" + record["id"], headers={"Range": "bytes=100-199"}) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers["Content-Range"], "bytes 100-199/%d" % len(payload))
            self.assertEqual(response.read(), payload[100:200])
        # A player that asks for more than the file holds must not be promised
        # a length the file cannot deliver.
        with self.open("/api/media?id=" + record["id"],
                       headers={"Range": "bytes=100-999999999"}) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers["Content-Length"], str(len(payload) - 100))
            self.assertEqual(response.headers["Content-Range"],
                             "bytes 100-%d/%d" % (len(payload) - 1, len(payload)))
            self.assertEqual(response.read(), payload[100:])
        # A player asking for the whole file gets one capped slice, with the
        # true range, and can ask for the rest: the page's own socket stays free.
        from unittest import mock
        from nazel import server as server_module
        with mock.patch.object(server_module, "MAX_STREAM_BYTES", 4096):
            with self.open("/api/media?id=" + record["id"],
                           headers={"Range": "bytes=0-999999999"}) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Range"],
                                 "bytes 0-4095/%d" % len(payload))
                self.assertEqual(response.headers["Content-Length"], "4096")
                self.assertEqual(response.read(), payload[:4096])
        self.assert_status(403, "/api/media?id=" + record["id"], cookie=False)
        self.assert_status(404, "/api/media?id=missing")

    def test_delete_can_keep_the_file_on_the_device(self):
        target = self.home / "keep.mp4"
        target.write_bytes(b"movie")
        record = downloads.add("Keep clip", {"uri": target.as_uri(), "path": str(target),
                                             "display_name": target.name, "size": 5,
                                             "mime": "video/mp4"}, "video")
        result = self.post("/api/downloads/delete", {"id": record["id"], "keep_file": True})
        self.assertTrue(result["deleted"])
        self.assertTrue(result["kept_file"])
        self.assertTrue(target.exists(), "the file stays when the option is off")
        self.assertIsNone(downloads.get(record["id"]))

    def test_a_refused_delete_keeps_the_record_and_says_so(self):
        # Telling the user the file is gone when Android refused the delete is
        # worse than saying the delete failed.
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/9",
            "path": "", "display_name": "clip.mp4", "size": 2048,
            "mime": "video/mp4"}, "video")
        from nazel import android, config
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "content_uri_exists", return_value=True), \
                mock.patch.object(android, "delete_content_uri",
                                  side_effect=RuntimeError("SecurityException: not owner")):
            result = self.post("/api/downloads/delete", {"id": record["id"]})
        self.assertFalse(result["deleted"])
        self.assertTrue(result["kept_file"])
        self.assertIn("SecurityException", result["error"])
        self.assertIsNotNone(downloads.get(record["id"]), "the row must stay")

    def test_a_delete_the_system_must_confirm_keeps_the_record(self):
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/10",
            "path": "", "display_name": "clip.mp4", "size": 2048,
            "mime": "video/mp4"}, "video")
        from nazel import android, config
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "content_uri_exists", return_value=True), \
                mock.patch.object(android, "delete_content_uri", return_value="requested"):
            result = self.post("/api/downloads/delete", {"id": record["id"]})
        self.assertFalse(result["deleted"])
        self.assertTrue(result["kept_file"])
        self.assertIsNotNone(downloads.get(record["id"]))

    def test_job_routes_and_job_listing_require_the_session_cookie(self):
        self.assertEqual(json.load(self.open("/api/jobs"))["jobs"], [])
        for path in ("/api/jobs",):
            self.assert_status(403, path, cookie=False)
        for path in ("/api/jobs/pause", "/api/jobs/resume", "/api/jobs/cancel",
                     "/api/downloads/share"):
            self.assert_status(403, path, cookie=False, data=b'{"id":"x"}',
                               headers={"Content-Type": "application/json"})
        self.assertFalse(self.post("/api/jobs/pause", {"id": "missing"})["accepted"])
        self.assertFalse(self.post("/api/jobs/resume", {"id": "missing"})["accepted"])
        self.assertFalse(self.post("/api/jobs/cancel", {"id": "missing"})["accepted"])

    def test_api(self):
        self.assertTrue(self.post("/api/cookies", {"text": COOKIES})["saved"])
        self.assertTrue(self.post("/api/cookies/clear", {})["cleared"])
        self.assertFalse(self.post("/api/scan", {"url": "nope"})["accepted"])
        self.assertFalse(self.post("/api/download", {"id": "0"})["accepted"])
        state = json.load(self.open("/api/wait?since=-1&timeout=1"))
        self.assertLessEqual({"version", "busy", "status", "progress", "video", "audio"},
                             set(state))



    def test_a_failed_existence_probe_never_blocks_open_or_share(self):
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/7",
            "path": "", "display_name": "clip.mp4", "size": 2048,
            "mime": "video/mp4"}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
             mock.patch.object(server.android, "content_uri_exists", return_value=None), \
             mock.patch.object(server.android, "open_content_uri") as opened, \
             mock.patch.object(server.android, "share_content_uri") as shared:
            self.assertTrue(self.post("/api/downloads/open", {"id": record["id"]})["opened"])
            self.assertTrue(self.post("/api/downloads/share", {"id": record["id"]})["shared"])
        opened.assert_called_once()
        shared.assert_called_once()

    def test_open_says_so_when_nothing_can_play_the_file(self):
        # The emulator answered opened:true while nothing appeared. A refused open
        # must come back as a refusal with a sentence that says what is missing.
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/7",
                                        "path": "", "display_name": "clip.mp4", "size": 10,
                                        "mime": "video/mp4"}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
             mock.patch.object(server.android, "content_uri_exists", return_value=True), \
             mock.patch.object(server.android, "open_content_uri",
                               side_effect=server.android.NoPlayer(
                                   "مفيش مشغل على الموبايل يشغل النوع ده. جرّب مشاركته.")):
            answer = self.post("/api/downloads/open", {"id": record["id"]})
        self.assertFalse(answer["opened"])
        self.assertIn("مشغل", answer["error"])

    def test_delete_removes_the_record_when_the_file_is_already_gone(self):
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/8",
            "path": "", "display_name": "clip.mp4", "size": 2048,
            "mime": "video/mp4"}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
             mock.patch.object(server.android, "content_uri_exists", return_value=False):
            result = self.post("/api/downloads/delete", {"id": record["id"]})
        self.assertTrue(result["deleted"])
        self.assertIsNone(downloads.get(record["id"]))

    def test_open_falls_back_to_share_when_no_view_handler_exists(self):
        record = downloads.add("Clip", {"uri": "content://media/external/downloads/9",
            "path": "", "display_name": "clip.mp4", "size": 2048,
            "mime": "video/mp4"}, "video")
        with mock.patch.object(config, "IS_ANDROID", True), \
             mock.patch.object(server.android, "content_uri_exists", return_value=True), \
             mock.patch.object(server.android, "open_content_uri",
                               side_effect=RuntimeError("android.content.ActivityNotFoundException")), \
             mock.patch.object(server.android, "share_content_uri") as share:
            result = self.post("/api/downloads/open", {"id": record["id"]})
        self.assertFalse(result["opened"])
        self.assertTrue(result["shared"])
        share.assert_called_once_with(record["uri"], "video/mp4", "clip.mp4")

    def test_url_sync_endpoint_clears_results_and_is_cookie_protected(self):
        state = self.server.engine.state
        state.update(url="https://example.com/v", title="Old title", rows=[{
            "id": "18", "label": "old", "meta": "mp4", "state": "idle",
            "percent": 0, "kind": "video"}], busy=False)
        self.assertTrue(self.post("/api/url", {"url": ""})["accepted"])
        snapshot = json.load(self.open("/api/state"))
        self.assertEqual((snapshot["url"], snapshot["title"], snapshot["video"]), ("", "", []))
        self.assert_status(403, "/api/url", cookie=False, data=b'{"url":""}',
                           headers={"Content-Type":"application/json"})

    def test_settings_route_is_protected_and_persists_values(self):
        saved = self.post("/api/settings", {"max_workers": 4, "download_folder": "Clips",
                                            "default_quality": "720", "wifi_only": True})
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["settings"], {"max_workers": 4, "download_folder": "Clips",
                                             "default_quality": "720", "wifi_only": True,
                                             "ytdlp_version": saved["settings"]["ytdlp_version"]})
        self.assertEqual(json.load(self.open("/api/settings")), saved["settings"])
        self.assert_status(403, "/api/settings", cookie=False, data=b'{}',
                           headers={"Content-Type":"application/json"})


if __name__ == "__main__":
    unittest.main()
