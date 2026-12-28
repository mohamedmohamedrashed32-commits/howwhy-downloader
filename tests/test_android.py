"""The Java glue against a fake jnius, so a typo cannot reach the phone."""
import compileall
import os
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.support import ROOT, TempHomeTest
from nazel import android, app, config


class FakeJava:
    def __init__(self, in_service):
        self.classes = {}
        self.activity = self.get("org.kivy.android.PythonActivity")
        service = self.get("org.kivy.android.PythonService")
        service.mService = mock.MagicMock(name="service") if in_service else None
        self.activity.mActivity = None if in_service else mock.MagicMock(name="activity")
        self.module = types.ModuleType("jnius")
        self.module.autoclass = self.get
        self.module.detach = mock.Mock()

    def get(self, name):
        return self.classes.setdefault(name, mock.MagicMock(name=name))


class AndroidTest(TempHomeTest):
    def java(self, in_service=False):
        fake = FakeJava(in_service)
        patcher = mock.patch.dict(sys.modules, {"jnius": fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_activity_class", "_context", "_service"):
            reset = mock.patch.object(android, name, None)
            reset.start()
            self.addCleanup(reset.stop)
        android.init()
        return fake

    def test_load_url_reaches_the_webview(self):
        # regression: an undefined name here left the app on the splash forever
        fake = self.java()
        android.load_url("http://127.0.0.1:1/boot?t=x")
        fake.activity.loadUrl.assert_called_once_with("http://127.0.0.1:1/boot?t=x")

    def test_startup_error_is_shown(self):
        fake = self.java()
        android.show_error("Traceback <boom>")
        self.assertTrue(fake.activity.loadUrl.call_args[0][0].startswith("data:text/html"))

    def test_service_can_save_without_an_activity(self):
        # regression: the service used mActivity, which is null in its process
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        resolver.openFileDescriptor.return_value.detachFd.return_value = write_end
        resolver.update.return_value = 1
        source = self.home / "clip.mp4"
        source.write_bytes(b"data")
        android.save_to_downloads(source)
        self.assertEqual(os.read(read_end, 4), b"data")
        resolver.delete.assert_not_called()

    def test_failed_save_removes_the_pending_entry(self):
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        resolver.openFileDescriptor.return_value = None
        with self.assertRaises(OSError):
            android.save_to_downloads(self.home / "clip.mp4")
        resolver.delete.assert_called_once()

    def test_activity_loads_the_service_page(self):
        fake = self.java()
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "ask_notification_permission"), \
                mock.patch.object(app, "wait_for_service", return_value=5391), \
                mock.patch.object(app, "_sleep_forever"):
            app.run_activity()
        self.assertIn("127.0.0.1:5391/boot?t=", fake.activity.loadUrl.call_args[0][0])

    def test_both_processes_share_the_files_dir(self):
        with mock.patch.dict(os.environ, {"ANDROID_PRIVATE": "/data/files"}):
            self.assertEqual(config.files_dir(), Path("/data/files"))


class PackagingTest(TempHomeTest):
    def test_spec_ships_what_the_app_needs(self):
        spec = (ROOT / "buildozer.spec").read_text()
        extensions = spec.split("source.include_exts = ")[1].split("\n")[0].split(",")
        # regression: without pem, certifi has no CA file and every HTTPS scan fails
        for needed in ("py", "html", "css", "js", "ttf", "pem"):
            self.assertIn(needed, extensions)

    def test_runs_from_sourceless_pyc_like_the_apk(self):
        target = self.home / "apk"
        shutil.copytree(ROOT / "nazel", target / "nazel",
                        ignore=shutil.ignore_patterns("__pycache__"))
        compileall.compile_dir(target, legacy=True, quiet=1, optimize=2)
        for source in target.rglob("*.py"):
            source.unlink()
        code = "from nazel import sites, app; assert sites.failure_hint('https://instagram.com/x')"
        subprocess.run([sys.executable, "-c", code], cwd=target, check=True)


if __name__ == "__main__":
    unittest.main()
