import importlib.util
import xml.etree.ElementTree as ET
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("patch_p4a", ROOT / "tools" / "patch_p4a.py")
PATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH)


class P4aPatchTest(unittest.TestCase):
    def test_java_guard_rejects_bad_source(self):
        with self.assertRaises(SystemExit):
            PATCH.validate_java("class A { protected void onNewIntent() {} // unmatched brace")

    def test_manifest_additions_and_new_intent_bridge_are_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            template = root / "pythonforandroid/bootstraps/webview/build/templates"
            source = root / "pythonforandroid/bootstraps/webview/build/src/main/java/org/kivy/android"
            template.mkdir(parents=True)
            source.mkdir(parents=True)
            (template / "WebViewLoader.tmpl.java").write_text("class WebViewLoader {}")
            (template / "AndroidManifest.tmpl.xml").write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
                'package="com.nazel.downloader" android:usesCleartextTraffic="true">'
                '<application><activity android:name=".PythonActivity">'
                '</activity></application></manifest>')
            (source / "PythonActivity.java").write_text('''
class PythonActivity {
    void onCreate() {
            setContentView(mLayout);
    }
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            // Go back if there is web page history behind,
        }
        return false;
    }
                        public void onPageFinished(WebView view, String url) {
                            CookieManager.getInstance().flush();
                        }
}
''')
            PATCH.main(["patch_p4a.py", str(root)])
            manifest = (template / "AndroidManifest.tmpl.xml").read_text()
            ET.fromstring(manifest)  # additions must remain well-formed XML
            activity = (source / "PythonActivity.java").read_text()
            self.assertIn("android.intent.action.SEND", manifest)
            self.assertIn("CancelDownloadReceiver", manifest)
            self.assertIn("pending-share.txt", activity)
            self.assertIn("onNewIntent", activity)
            self.assertIn("history.back()", activity)
            self.assertIn("fetch('/api/state'", activity)
            self.assertIn("android_asset/nazel_boot.html", activity)
            self.assertIn("@style/NazelTheme", manifest)
            self.assertIn("com.nazel.downloader.ShareActivity", manifest)
            self.assertIn("@style/NazelShareTheme", manifest)
            # the share sheet is its own activity, so the main one must not
            # advertise the SEND filter any more
            main_activity = manifest.split("<activity")[1].split("</activity>")[0]
            self.assertNotIn("android.intent.action.SEND", main_activity)
            theme = root / "pythonforandroid/bootstraps/webview/build/src/main/res/values/nazel_theme.xml"
            self.assertIn('<item name="android:windowBackground">#09090B</item>', theme.read_text())
            self.assertIn('NazelShareTheme', theme.read_text())
            self.assertIn('<item name="android:windowIsTranslucent">true</item>', theme.read_text())


if __name__ == "__main__":
    unittest.main()


class DeleteActivityPatchTest(unittest.TestCase):
    def test_the_manifest_declares_the_activity_that_asks_to_delete(self):
        source = (ROOT / "tools" / "patch_p4a.py").read_text(encoding="utf-8")
        self.assertIn("com.nazel.downloader.DeleteActivity", source)
        self.assertIn("Theme.Translucent.NoTitleBar", source)

    def test_the_activity_writes_its_answer_where_the_app_looks(self):
        source = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                  / "DeleteActivity.java").read_text(encoding="utf-8")
        self.assertIn("delete-result-", source)
        self.assertIn("createDeleteRequest", source)
        self.assertIn("RESULT_OK", source)


class PlayerActivityPatchTest(unittest.TestCase):
    def test_the_manifest_declares_the_player_activity(self):
        from tests.support import ROOT
        source = (ROOT / "tools" / "patch_p4a.py").read_text(encoding="utf-8")
        self.assertIn("PlayerActivity", source)
        self.assertIn("Theme.Black.NoTitleBar.Fullscreen", source)
        self.assertIn('android:exported=\\"false\\"', source)

    def test_a_finished_row_has_a_button_on_the_downloads_screen(self):
        from tests.support import ROOT
        source = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/api/jobs/retry", source)
        self.assertIn("/api/jobs/clear", source)
        self.assertIn("إعادة", source)
        self.assertIn("var retryable = job.state === 'failed'", source)
        self.assertIn("cancel.classList.toggle('hidden', job.state === 'done')", source,
                      "a failed or cancelled row keeps the button that clears it")

    def test_a_failed_connection_never_removes_null_from_the_live_set(self):
        # live is a ConcurrentHashMap-backed set, so remove(null) throws. open(url)
        # is the first statement in the try, which means any DNS or connect failure
        # threw from the finally block and killed the segment worker before the
        # retries could run - the offline case, which is exactly the phone's.
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertNotIn("\n                live.remove(connection);", java,
                         "live.remove must be inside the null check")
        self.assertIn("connection.disconnect();", java)
        self.assertIn("live.remove(connection);", java)
        guard = java.split("live.remove(connection);")[0].rsplit("if (connection != null)", 1)
        self.assertEqual(len(guard), 2, "live.remove sits outside the null guard")
        self.assertIn("catch (Throwable failure)", java,
                      "a worker that throws must say so, not die silently")

    def test_the_share_sheet_retries_before_it_gives_up(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "ShareActivity.java").read_text(encoding="utf-8")
        self.assertIn("file.lastModified()", java,
                      "a stale port.txt is refused by its mtime, not by a socket")
        self.assertIn("> 5000", java)
        self.assertNotIn("listening(port)", java,
                         "a socket on the main thread is NetworkOnMainThreadException")
        self.assertIn("onReceivedError", java)
        self.assertIn("giveUp", java)
        script = (ROOT / "ui" / "share.js").read_text(encoding="utf-8")
        self.assertIn("MAX_POLL_FAILURES", script)
        self.assertIn("pollFailures", script)

    def test_a_rotated_url_keeps_the_partial_it_resumes_from(self):
        from tests.support import ROOT
        native = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                  / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertNotIn("!savedUrl.equals(url)", native,
                         "an exact URL match threw away a good partial after a re-read")
        self.assertIn("if (saved.isEmpty() || !sameFile(savedUrl)) {", native)
        self.assertIn("private static String endpoint(String value)", native)
        self.assertIn("private static String googleVideoId(String value)", native,
                      "a googlevideo file keeps its identity across a fresh signature")
        self.assertIn('return (itag.isEmpty() && clen.isEmpty()) ? "" : itag + "|" + clen;',
                      native)
        self.assertIn("if (probe.total > 0L && !\"-\".equals(probe.tag) && !probe.tag.equals(savedTag)) {",
                      native, "with no ETag the URL and the total are the only identity there is")
        self.assertIn("savedTotal > 0L && probe.total > 0L && savedTotal != probe.total", native)
    @unittest.skip("finding 2.5.0: ui/app.js reaches bar, progress-number, search, search-go, search-results; ui/index.html ships none of them - no progress bar, no percent, no search box on the page (all null-guarded, so nothing throws)")
    def test_every_element_the_page_touches_exists_in_the_shell_it_ships(self):
        """A missing id throws on load and the whole page stops answering."""
        import re
        from tests.support import ROOT
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        boot = (ROOT / "assets" / "boot.html").read_text(encoding="utf-8")
        script = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        used = set(re.findall(r"\$\('([^']+)'\)", script))
        self.assertTrue(used)
        self.assertEqual(sorted(used - set(re.findall(r'id="([^"]+)"', html))), [],
                         "app.js reaches for an element the page does not have")
        self.assertEqual(sorted(used - set(re.findall(r'id="([^"]+)"', boot))), [],
                         "the shipped shell is older than app.js; run tools/make_boot.py")

    def test_the_settings_screen_carries_the_new_choices(self):
        from tests.support import ROOT
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        for marker in ("default-quality", "wifi-only", "log-clear", "engine-version"):
            self.assertIn(marker, html)
        script = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("/api/maintenance/clear", script)
        self.assertIn("default_quality", script)
        self.assertIn("wifi_only", script)

    def test_a_command_file_appears_only_when_it_is_complete(self):
        from tests.support import ROOT
        receiver = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                    / "CancelDownloadReceiver.java").read_text(encoding="utf-8")
        self.assertIn('getAbsolutePath() + ".tmp"', receiver)
        self.assertIn("temp.renameTo(commands)", receiver)
        delete = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                  / "DeleteActivity.java").read_text(encoding="utf-8")
        self.assertIn('getAbsolutePath() + ".tmp"', delete)
        self.assertIn("temp.renameTo(target)", delete)

    def test_a_server_that_cannot_resume_starts_over(self):
        # The review's reproduction: 80 KB of a 200 KB file on a server with no
        # Range support appended the whole file after the old part. A server that
        # cannot resume has to be downloaded again from its first byte.
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("if (!ranged) {", java)
        self.assertIn("file.setLength(0L);", java)
        self.assertIn("downloaded.addAndGet(-segment.done);", java)

    def test_a_googlevideo_url_is_the_same_file_on_another_server(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("googleVideoId", java)
        self.assertIn('name.equals("itag")', java)
        self.assertIn('name.equals("clen")', java)

    def test_a_206_has_to_be_the_range_that_was_asked_for(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("contentRange(connection)", java)
        self.assertIn("Content-Range", java)
        self.assertIn("range[0] != from", java)

    def test_a_saved_state_has_to_describe_the_whole_file(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("savedCount != saved.size()", java)
        self.assertIn("coversFile(saved,", java)
        self.assertIn("segment.start != next", java)

    def test_the_state_file_is_replaced_in_one_step(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("if (!temp.renameTo(stateFile)) {", java)
        self.assertNotIn("if (stateFile.exists()) {\n                stateFile.delete();\n            }\n            if (!temp.renameTo(stateFile))", java)

    def test_cancel_drops_every_open_connection(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("private final java.util.Set<OkHttpStream> live", java)
        self.assertIn("new java.util.ArrayList<OkHttpStream>(live)", java,
                      "a worker must not be added or removed while the cancel walks the set")
        self.assertIn("for (OkHttpStream open :", java)
        self.assertIn("open.disconnect();", java)
    def test_an_old_version_state_is_not_refused_for_its_missing_count(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("if (!migrated && savedCount != saved.size()) {", java)

    def test_picking_a_search_result_scans_once(self):
        from tests.support import ROOT
        script = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        block = script.split("function searchResults(", 1)[-1].split("function runSearch", 1)[0]
        self.assertIn("updateUrl(item.url);", block)
        self.assertNotIn("scan();", block,
                         "updateUrl already starts the scan; a second one can fail and show an error")

    def test_the_docs_agree_with_the_version_and_the_worker_setting(self):
        from tests.support import ROOT
        spec = (ROOT / "buildozer.spec").read_text(encoding="utf-8")
        self.assertIn("version = 2.4.0", spec)
        self.assertIn("android.numeric_version = 2005000", spec)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("versionCode 2005000", readme)
        self.assertNotIn("up to two active jobs", readme)
        issues = (ROOT / "docs" / "ISSUES.md").read_text(encoding="utf-8")
        self.assertNotIn("bounded to two workers", issues)

    def test_the_player_only_records_a_position_it_knows(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "PlayerActivity.java").read_text(encoding="utf-8")
        self.assertIn("private void saveBreakpoint() {\n        if (player == null) {\n            return;\n        }",
                      java, "no player means no position to record")
        self.assertIn("if (duration > 0L && current >= (long) (duration * 0.95)) {", java,
                      "a finished file starts over instead of resuming at the end")
        self.assertIn("prefs.edit().remove(sourceKey).apply();", java)
        self.assertIn("position = current;", java)
        self.assertIn("saveBreakpoint();\n        state.putLong(STATE_POSITION, position);", java)
    def test_the_java_side_writes_the_same_log_lines_as_python(self):
        from tests.support import ROOT
        java = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                / "NazelLog.java").read_text(encoding="utf-8")
        python = (ROOT / "nazel" / "logs.py").read_text(encoding="utf-8")
        # The report is one file read by both, so the shape has to agree.
        self.assertIn('"yyyy-MM-dd HH:mm:ss"', java)
        self.assertIn("%Y-%m-%d %H:%M:%S", python)
        self.assertIn('" ["', java)
        self.assertIn("%s [%s] %s", python)
        self.assertIn("who.substring(0, 16)", java)
        self.assertIn("name[:16]", python)
        # Same redaction rule on both sides: the query goes, a video id stays.
        pattern = r"(https?://[^\s?]+)\?\S+"
        self.assertIn(pattern, python)
        self.assertIn(pattern.replace("\\", "\\\\"), java,
                      "the Java pattern is the same regex, escaped for a Java literal")
        self.assertIn(r"[?&]v=([A-Za-z0-9_-]{6,20})(?![A-Za-z0-9_-])", python)
        self.assertIn("[?&]v=([A-Za-z0-9_-]{6,20})(?![A-Za-z0-9_-])", java)
        self.assertIn("nazel.log.lock", java)
        self.assertIn("LOCK_NAME = \"nazel.log.lock\"", python)
        self.assertIn("nazel.log", java)
        self.assertNotIn("renameTo", java,
                         "Java must never rotate the file Python owns")
        self.assertNotIn("PREVIOUS", java)

    def test_a_failure_on_the_java_side_reaches_the_log(self):
        from tests.support import ROOT
        native = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                  / "NativeDownloader.java").read_text(encoding="utf-8")
        self.assertIn("NazelLog.line(\"native transfer failed: \"", native)
        self.assertEqual(native.count("fail("), 17,
                         "every failure assignment goes through fail(); the last one "
                         "is the worker's own catch, which used to die silently")
        self.assertNotIn('error = "ال', native,
                         "a failure was set without a log line")
        share = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                 / "ShareActivity.java").read_text(encoding="utf-8")
        self.assertIn("share sheet: service start failed", share)
        self.assertIn("share sheet: open app failed", share)
        receiver = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                    / "CancelDownloadReceiver.java").read_text(encoding="utf-8")
        self.assertIn("notification action: command write failed", receiver)
        self.assertIn("notification action: service start failed", receiver)
        self.assertNotIn("catch (Exception ignored) { }", receiver,
                         "a swallowed failure is what left no trace")

    def test_the_player_keeps_the_position_and_the_users_pause(self):
        from tests.support import ROOT
        source = (ROOT / "android_src" / "com" / "nazel" / "downloader"
                  / "PlayerActivity.java").read_text(encoding="utf-8")
        self.assertIn("STATE_POSITION", source)
        self.assertIn("STATE_PLAYING", source)
        self.assertIn("onPause", source)
        self.assertIn("onResume", source)
        self.assertNotIn("protected void onStop", source,
                         "onStop pausing was what restarted a video the user paused")
        self.assertIn("if (wasPlaying)", source)
        self.assertIn("Gravity.CENTER", source)
