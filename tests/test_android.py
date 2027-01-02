"""The Java glue against a fake jnius, so a typo cannot reach the phone."""
import compileall
import json
import os
import shutil
import subprocess
import sys
import threading
import time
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
        # pyjnius cast() names a type for overload resolution; the fake keeps the
        # value and records that a cast was asked for.
        self.module.cast = mock.Mock(side_effect=lambda name, value: value)

    def get(self, name):
        if name == "java.lang.String":
            # the real class turns a Python str into a Java String; the fake keeps
            # the text so a test can still read the words on a button
            return lambda text="": str(text)
        return self.classes.setdefault(name, mock.MagicMock(name=name))


class AndroidTest(TempHomeTest):
    def java(self, in_service=False):
        fake = FakeJava(in_service)
        patcher = mock.patch.dict(sys.modules, {"jnius": fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_activity_class", "_context", "_service", "_loader", "_main_thread"):
            reset = mock.patch.object(android, name, None)
            reset.start()
            self.addCleanup(reset.stop)
        cache = mock.patch.object(android, "_app_classes", {})
        cache.start()
        self.addCleanup(cache.stop)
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

    def test_an_app_class_is_resolved_through_the_app_loader(self):
        # The phone's ClassNotFoundException: a plain lookup cannot see
        # classes.dex from a worker thread, the app's own loader can. The lookup
        # goes through loadClass, not Class.forName(name, boolean, loader): on the
        # phone pyjnius could not match a Python True to that overload and every
        # transfer died with "No static methods called forName".
        fake = self.java()
        Class = fake.get("java.lang.Class")
        instance = android.app_instance("com.nazel.downloader.NativeDownloader")
        # p4a's own path first: autoclass, which resolves through the app loader.
        resolved = fake.get("com.nazel.downloader.NativeDownloader")
        self.assertIs(instance, resolved.return_value)
        android._loader.loadClass.assert_not_called()
        Class.forName.assert_not_called()

    def test_a_call_from_a_worker_thread_runs_on_the_main_thread(self):
        self.java()
        main_thread = threading.get_ident()
        answer = {}

        def worker():
            answer["value"] = android.run_on_main(lambda: threading.get_ident())

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.monotonic() + 5
        while thread.is_alive() and time.monotonic() < deadline:
            android.pump_main()
            time.sleep(0.005)
        thread.join(1)
        self.assertEqual(answer.get("value"), main_thread)

    def test_a_silent_main_thread_does_not_fail_the_button(self):
        # A blocked main thread used to mean a dead button and a 30 second wait.
        self.java()
        android._main_thread = -1  # a thread that is not this one and never pumps
        answer = {}
        started = time.monotonic()
        answer["value"] = android.run_on_main(lambda: "ran here", timeout=0.2)
        self.assertEqual(answer["value"], "ran here")
        self.assertLess(time.monotonic() - started, 2)

    def test_a_claimed_call_that_never_finishes_raises_instead_of_returning_none(self):
        # A silent None would look like a successful Java call that did nothing.
        self.java()
        android._main_thread = -1

        def pump_once():
            call = android._main_calls.get(timeout=5)
            threading.Thread(target=call, daemon=True).start()  # claims it, then hangs

        threading.Thread(target=pump_once, daemon=True).start()
        with self.assertRaises(OSError):
            android.run_on_main(lambda: time.sleep(5), timeout=0.2)

    def test_the_call_runs_once_even_when_the_pump_wins_the_race(self):
        self.java()
        android._main_thread = -1
        calls = []
        result = {}
        thread = threading.Thread(
            target=lambda: result.setdefault(
                "value", android.run_on_main(lambda: calls.append(1) or "done", timeout=0.5)))
        thread.start()
        time.sleep(0.2)
        android.pump_main()
        thread.join(3)
        self.assertEqual(result.get("value"), "done")
        self.assertEqual(len(calls), 1, "the share sheet must not open twice")

    def test_a_failure_on_the_main_thread_comes_back_to_the_caller(self):
        self.java()
        answer = {}

        def worker():
            try:
                android.run_on_main(lambda: (_ for _ in ()).throw(OSError("no share sheet")))
            except OSError as error:
                answer["error"] = str(error)

        thread = threading.Thread(target=worker)
        thread.start()
        deadline = time.monotonic() + 5
        while thread.is_alive() and time.monotonic() < deadline:
            android.pump_main()
            time.sleep(0.005)
        thread.join(1)
        self.assertEqual(answer.get("error"), "no share sheet")

    def test_a_refused_delete_goes_through_the_activity_that_can_show_it(self):
        # Only an Activity can start Android's delete confirmation and hear the
        # answer, so a row we do not own must go through DeleteActivity.
        fake = self.java(in_service=True)
        context = fake.get("org.kivy.android.PythonService").mService
        context.getContentResolver.return_value.delete.side_effect = RuntimeError(
            "SecurityException: not owner")
        Intent = fake.get("android.content.Intent")
        outcome = android.delete_content_uri("content://media/external/downloads/5", "rec-1")
        self.assertEqual(outcome, "requested")
        context.startActivity.assert_called_once()
        self.assertEqual(Intent.return_value.putExtra.call_count, 2)
        extras = [call.args for call in Intent.return_value.putExtra.call_args_list]
        self.assertIn(("uri", "content://media/external/downloads/5"), extras)
        self.assertIn(("id", "rec-1"), extras)

    def test_the_share_extra_is_cast_to_parcelable(self):
        # The phone's failure: putExtra(String, Uri) resolves to (String, String)
        # and throws "Invalid instance of 'android/net/Uri'".
        fake = self.java(in_service=True)
        android.share_content_uri("content://media/external/downloads/9", "video/mp4")
        cast = sys.modules["jnius"].cast
        names = [call.args[0] for call in cast.call_args_list]
        self.assertEqual(names, ["android.os.Parcelable"],
                         "only putExtra takes a Parcelable; cast() refuses a Python str")
        for call in cast.call_args_list:
            self.assertIsInstance(call.args[1], mock.MagicMock,
                                  "only a Java object can be cast")

    def test_the_clip_data_gets_the_uri_and_not_the_parcelable(self):
        # The emulator's failure, and the reason a file sitting in MediaStore was
        # reported as missing: newRawUri(CharSequence, Uri) was given the
        # Parcelable cast meant for putExtra, and pyjnius refused it with
        # TypeError("Invalid instance of 'android/os/Parcelable' passed for a
        # 'android/net/Uri'"). The whole share sheet was skipped because of it.
        fake = self.java(in_service=True)
        android.share_content_uri("content://media/external/downloads/9", "video/mp4")
        Uri = fake.get("android.net.Uri")
        clip = fake.get("android.content.ClipData")
        clip.newRawUri.assert_called_once()
        label, given = clip.newRawUri.call_args[0]
        self.assertIsInstance(label, str, "the label goes in as a java.lang.String")
        self.assertIs(given, Uri.parse.return_value,
                      "newRawUri must get the Uri object itself, not a Parcelable")

    def test_open_refuses_when_no_player_would_take_the_file(self):
        # The emulator answered opened:true with nothing on screen: startActivity
        # does not raise when the intent is merely dropped, so "no exception" was
        # being reported as "opened". Resolving first is the honest check.
        fake = self.java(in_service=True)
        context = fake.get("org.kivy.android.PythonService").mService
        context.getPackageManager.return_value.resolveActivity.return_value = None
        with self.assertRaises(android.NoPlayer):
            android.open_content_uri("content://media/external/downloads/9", "video/mp4")
        context.startActivity.assert_not_called()

    def test_open_starts_the_viewer_when_one_resolves(self):
        fake = self.java(in_service=True)
        context = fake.get("org.kivy.android.PythonService").mService
        context.getPackageManager.return_value.resolveActivity.return_value = mock.MagicMock()
        self.assertTrue(android.open_content_uri(
            "content://media/external/downloads/9", "video/mp4"))
        context.startActivity.assert_called_once()

    def test_the_chooser_prints_the_file_name_and_not_the_uri_object(self):
        # With an empty clip label the sheet printed the parcelable proxy's repr:
        # "Uri jself=<LocalRef obj=...>>". The label is the file's own name.
        fake = self.java(in_service=True)
        android.share_content_uri("content://media/external/downloads/9", "video/mp4", "clip.mp4")
        clip = fake.get("android.content.ClipData")
        label, _uri = clip.newRawUri.call_args[0]
        self.assertEqual(label, "clip.mp4")

    def test_the_chooser_title_is_a_java_string(self):
        # createChooser is static: a Python str found no overload and threw
        # "No static methods called createChooser in android/content/Intent
        # matching your arguments". The title has to arrive as a java.lang.String.
        fake = self.java(in_service=True)
        android.share_content_uri("content://media/external/downloads/9", "video/mp4")
        Intent = fake.get("android.content.Intent")
        Intent.createChooser.assert_called_once()
        _intent, title = Intent.createChooser.call_args[0]
        self.assertIsInstance(title, str, "the fake String class returns the text")
        self.assertEqual(title, "مشاركة الملف")

    def test_the_dark_webview_colour_is_a_signed_int(self):
        # setBackgroundColor(int) has one overload, (I)V. 0xFF09090B is
        # 4278782219, which pyjnius boxes as a long, so the call threw
        # "No methods called setBackgroundColor ... requested: (4278782219,)"
        # and the WebView kept its white background behind the page.
        fake = self.java()
        android._paint_dark()
        webview = fake.get("org.kivy.android.PythonActivity").mWebView
        colours = [call.args[0] for call in webview.setBackgroundColor.call_args_list]
        self.assertTrue(colours, "the WebView background was never set")
        for value in colours:
            self.assertIsInstance(value, int)
            self.assertTrue(-2 ** 31 <= value < 2 ** 31,
                            "a 32-bit signed int is the only thing (I)V accepts")
            self.assertEqual(value & 0xFFFFFFFF, 0xFF09090B)

    def test_the_notification_receiver_is_named_with_two_strings(self):
        # setClassName(Context, String) lost to (String, String) on the phone.
        fake = self.java(in_service=True)
        host = fake.get("org.kivy.android.PythonService").mService
        builder = mock.MagicMock()
        android._add_cancel_action(builder)
        intent = fake.get("android.content.Intent").return_value
        package = str(host.getPackageName())
        intent.setClassName.assert_called_once_with(
            package, package + ".CancelDownloadReceiver")

    def descriptors(self, resolver, write_end, stored):
        """A writer for the copy, then a reader over what "MediaStore" kept."""
        kept = self.home / "kept.bin"
        kept.write_bytes(stored)

        def open_descriptor(uri, mode):
            handle = mock.MagicMock()
            handle.detachFd.return_value = (
                write_end if mode == "w" else os.open(kept, os.O_RDONLY))
            return handle

        resolver.openFileDescriptor.side_effect = open_descriptor

    def test_an_entry_that_reads_back_short_is_removed(self):
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.descriptors(resolver, write_end, b"")
        source = self.home / "clip.mp4"
        source.write_bytes(b"data")
        with self.assertRaises(OSError):
            android.save_to_downloads(source)
        resolver.delete.assert_called_once()

    def test_service_can_save_without_an_activity(self):
        # regression: the service used mActivity, which is null in its process
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.descriptors(resolver, write_end, b"data")
        resolver.update.return_value = 1
        source = self.home / "clip.mp4"
        source.write_bytes(b"data")
        android.save_to_downloads(source)
        self.assertEqual(os.read(read_end, 4), b"data")
        resolver.delete.assert_not_called()

    def test_notification_progress_update_is_silent_and_best_effort(self):
        fake = self.java(in_service=True)
        service = fake.get("org.kivy.android.PythonService").mService
        manager = service.getSystemService.return_value
        android.update_notification("بيتحمل... 42%", 42)
        manager.notify.assert_called_once()
        builder = fake.get("android.app.Notification$Builder" ).return_value
        builder.setOnlyAlertOnce.assert_called_with(True)
        builder.setProgress.assert_called_with(100, 42, False)
        manager.notify.side_effect = RuntimeError("notification denied")
        android.update_notification("تم التحميل", 100, finished=True)


    def test_notification_contains_cancel_broadcast_action(self):
        fake = self.java(in_service=True)
        android.post_notification("جاهز للتحميل")
        builder = fake.get("android.app.Notification$Builder").return_value
        builder.addAction.assert_called_once()
        intent = fake.get("android.content.Intent")
        self.assertEqual(intent.call_args[0][0], "com.nazel.downloader.CANCEL_DOWNLOADS")

    def test_each_job_gets_its_own_notification_with_its_own_actions(self):
        fake = self.java(in_service=True)
        service = fake.get("org.kivy.android.PythonService").mService
        service.getPackageName.return_value = "com.nazel.downloader"
        manager = service.getSystemService.return_value
        android._posted_ids.clear()
        android._foreground_id[0] = android.NOTIFICATION_ID
        jobs = [{"id": "a" * 32, "title": "one", "state": "running",
                 "percent": 40, "speed": 1024, "bytes": 2048},
                {"id": "b" * 32, "title": "two", "state": "paused",
                 "percent": 10, "speed": 0, "bytes": 512}]
        android.sync_job_notifications(jobs, {"id": "c" * 32, "title": "three", "state": "done"})
        ids = [call[0][0] for call in manager.notify.call_args_list]
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3, "two jobs must not share a notification id")
        service.startForeground.assert_called()
        builder = fake.get("android.app.Notification$Builder").return_value
        # A button is either a Notification.Action (the form Android took on the
        # emulator) or the three-argument addAction; the labels live in both.
        action = fake.get("android.app.Notification$Action")
        labels = [call[0][1] for call in action.Builder.call_args_list]
        labels += [call[0][1] for call in builder.addAction.call_args_list if len(call[0]) == 3]
        self.assertIn("إيقاف", labels)
        self.assertIn("استكمال", labels)
        self.assertIn("إلغاء", labels)

    def notifications(self):
        fake = self.java(in_service=True)
        service = fake.get("org.kivy.android.PythonService").mService
        service.getPackageName.return_value = "com.nazel.downloader"
        android._posted_ids.clear()
        android._finished_ids.clear()
        android._id_by_job.clear()
        android._job_by_id.clear()
        android._foreground_id[0] = android.NOTIFICATION_ID
        return fake, service.getSystemService.return_value

    def test_a_finished_notification_survives_the_next_sync(self):
        fake, manager = self.notifications()
        done = {"id": "c" * 32, "title": "three", "state": "done", "percent": 100}
        android.sync_job_notifications([], done)
        finished_id = android._job_notification_id("c" * 32)
        manager.cancel.reset_mock()
        android.sync_job_notifications([], None)
        cancelled = [call[0][0] for call in manager.cancel.call_args_list]
        self.assertNotIn(finished_id, cancelled,
                         "the finished notification was torn down by the next event")

    def test_a_retried_job_gets_its_own_notification_again(self):
        fake, manager = self.notifications()
        done = {"id": "c" * 32, "title": "three", "state": "done", "percent": 100}
        android.sync_job_notifications([], done)
        finished_id = android._job_notification_id("c" * 32)
        self.assertIn(finished_id, android._finished_ids)
        android.sync_job_notifications([{"id": "c" * 32, "title": "three",
                                        "state": "running", "percent": 5}], None)
        self.assertNotIn(finished_id, android._finished_ids,
                         "a job that is running again is not a finished one")

    def test_two_jobs_whose_ids_used_to_fold_together_stay_apart(self):
        self.java(in_service=True)
        android._id_by_job.clear()
        android._job_by_id.clear()
        first = android._job_notification_id("000001" + "a" * 26)
        second = android._job_notification_id("000001" + "b" * 26)
        self.assertNotEqual(first, second)
        self.assertEqual(android._job_notification_id("000001" + "a" * 26), first,
                         "a job keeps its notification id")

    def test_a_paused_job_is_never_posted_as_finished(self):
        from nazel import engine
        from nazel.state import State
        subject = engine.Engine(State())
        paused = {"id": "d" * 32, "title": "four", "state": "paused", "percent": 20}
        with mock.patch.object(engine.android, "sync_job_notifications") as synced, \
                mock.patch.object(engine.config, "IS_ANDROID", True):
            subject.sync_notifications(paused)
        self.assertIsNone(synced.call_args[0][1],
                          "a paused job lost the notification with its resume button")

    def test_a_pile_of_finished_notifications_is_capped(self):
        fake, manager = self.notifications()
        ids = []
        for index in range(12):
            job = {"id": "%032x" % (index + 1), "title": "clip %d" % index,
                   "state": "done", "percent": 100}
            android.sync_job_notifications([], job)
            ids.append(android._job_notification_id(job["id"]))
        self.assertLessEqual(len(android._finished_ids), android.FINISHED_KEEP_COUNT)
        cancelled = [call[0][0] for call in manager.cancel.call_args_list]
        self.assertIn(ids[0], cancelled, "the oldest finished notification is the one dropped")
        self.assertNotIn(ids[-1], cancelled)

    def test_finished_file_share_uses_content_uri_and_read_grant(self):
        fake = self.java(in_service=True)
        android.share_content_uri("content://media/external/downloads/9", "video/mp4")
        intent = fake.get("android.content.Intent").return_value
        intent.setType.assert_called_once_with("video/mp4")
        intent.putExtra.assert_called_once()
        intent_class = fake.get("android.content.Intent")
        intent.addFlags.assert_any_call(intent_class.FLAG_GRANT_READ_URI_PERMISSION)
        chooser = intent_class.createChooser.return_value
        chooser.addFlags.assert_any_call(intent_class.FLAG_ACTIVITY_NEW_TASK)
        chooser.addFlags.assert_any_call(intent_class.FLAG_GRANT_READ_URI_PERMISSION)
        clip = fake.get("android.content.ClipData")
        clip.newRawUri.assert_called_once()
        fake.get("org.kivy.android.PythonService").mService.startActivity.assert_called_once()

    def test_incoming_share_text_is_extracted_from_activity_intent(self):
        fake = self.java()
        intent_class = fake.get("android.content.Intent")
        intent = fake.activity.mActivity.getIntent.return_value
        intent.getAction.return_value = intent_class.ACTION_SEND
        intent.getCharSequenceExtra.return_value = "شوف https://example.com/video"
        self.assertEqual(android.get_shared_text(), "شوف https://example.com/video")

    def test_audio_uses_its_own_mediastore_folder(self):
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.descriptors(resolver, write_end, b"audio")
        resolver.update.return_value = 1
        source = self.home / "sound.m4a"
        source.write_bytes(b"audio")
        android.save_to_downloads(source, "audio", "MyClips")
        values = resolver.insert.call_args[0][1]
        self.assertIn("MyClips/Audio/", str(values.put.call_args_list))

    def test_save_passes_only_strings_to_content_values(self):
        """The device failed with a PyJNIus overload mismatch on ContentValues.

        Only String values go in now: a boxed Integer or a Python bool cannot be
        matched to an overload from Python, and the crash came from exactly that.
        """
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.descriptors(resolver, write_end, b"movie" * 1000)
        source = self.home / "clip.mp4"
        source.write_bytes(b"movie" * 1000)
        android.save_to_downloads(source, "video", "Nazel")
        values = resolver.insert.call_args[0][1]
        for call in values.put.call_args_list:
            column, value = call[0]
            self.assertIsInstance(value, str, "%s got %r" % (column, value))
        columns = [call[0][0] for call in values.put.call_args_list]
        self.assertNotIn("is_pending", columns)

    def test_a_short_copy_is_reported_instead_of_publishing(self):
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        resolver.openFileDescriptor.return_value.detachFd.return_value = write_end
        os.close(write_end)  # the pipe is gone: the copy cannot finish
        source = self.home / "clip.mp4"
        source.write_bytes(b"movie" * 1000)
        with self.assertRaises(OSError):
            android.save_to_downloads(source, "video", "Nazel")
        resolver.delete.assert_called_once()

    def test_failed_save_removes_the_pending_entry(self):
        fake = self.java(in_service=True)
        resolver = fake.get("org.kivy.android.PythonService").mService.getContentResolver()
        resolver.openFileDescriptor.return_value = None
        with self.assertRaises(OSError):
            android.save_to_downloads(self.home / "clip.mp4")
        resolver.delete.assert_called_once()

    def test_the_shell_is_not_replaced_by_a_splash(self):
        """The activity paints the app's own shell; Python must not paint over it."""
        self.java()
        with mock.patch.object(config, "IS_ANDROID", True), \
                mock.patch.object(android, "show_splash") as splash, \
                mock.patch.object(android, "init"), \
                mock.patch.object(android, "ask_notification_permission"), \
                mock.patch.object(android, "get_shared_text", return_value=""), \
                mock.patch.object(android, "start_service", return_value=True), \
                mock.patch.object(app, "wait_for_service", return_value=5391), \
                mock.patch.object(android, "load_url"), \
                mock.patch.object(app, "_sleep_forever"):
            app.run_activity()
        splash.assert_not_called()

    def test_the_first_frame_is_the_real_ui(self):
        shell = (ROOT / "assets" / "boot.html").read_text(encoding="utf-8")
        self.assertIn("nazel-shell", shell)
        self.assertIn('id="screen-download"', shell)
        self.assertIn("بنجهّز التطبيق...", shell)
        self.assertNotIn('/app.js', shell, "the shell must not wait on the engine")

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
        self.assertIn("package.name = downloader", spec)
        self.assertIn("package.domain = com.nazel", spec)
        self.assertIn("version = 2.4.0", spec)
        self.assertIn("android.numeric_version = 2005000", spec)
        self.assertIn("orientation = portrait", spec)
        self.assertIn("android.manifest.orientation = user", spec)
        self.assertIn("presplash.filename", spec)
        self.assertIn("icon.filename", spec)
        self.assertTrue((ROOT / "assets/presplash.png").is_file())
        self.assertIn("android.add_src = android_src", spec)
        # the first frame comes from the APK itself, before Python is ready
        self.assertIn("android.add_assets = assets/boot.html:nazel_boot.html", spec)
        self.assertTrue((ROOT / "assets/boot.html").is_file())
        extensions = spec.split("source.include_exts = ")[1].split("\n")[0].split(",")
        # regression: without pem, certifi has no CA file and every HTTPS scan fails
        for needed in ("py", "html", "css", "js", "ttf", "pem", "png"):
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

    def test_the_idle_notification_does_not_show_a_frozen_progress_bar(self):
        source = (ROOT / "nazel" / "android.py").read_text(encoding="utf-8")
        self.assertNotIn("setProgress(100, 0, False)", source,
                         "an idle notification would draw a 0% bar")
        self.assertIn("setProgress(0, 0, False)", source)


class NotificationSyncThreadsTest(unittest.TestCase):
    """The sync can be called from more than one thread; its bookkeeping has to hold."""

    class FakeManager:
        def __init__(self):
            self.posted = {}
            self.cancelled = []

        def createNotificationChannel(self, channel):
            pass

        def notify(self, notification_id, notification):
            self.posted[notification_id] = notification

        def cancel(self, notification_id):
            self.cancelled.append(notification_id)

    class FakeBuilder:
        def __init__(self, *args):
            pass

        def setSmallIcon(self, *args):
            return self

        def setContentTitle(self, *args):
            return self

        def setContentText(self, *args):
            return self

        def setOngoing(self, *args):
            return self

        def setOnlyAlertOnce(self, *args):
            return self

        def setProgress(self, *args):
            return self

        def setContentIntent(self, *args):
            return self

        def addAction(self, *args):
            return self

        def setStyle(self, *args):
            return self

        def setShowWhen(self, *args):
            return self

        def setPriority(self, *args):
            return self

        def build(self):
            return object()

    def test_two_threads_leave_the_sets_consistent(self):
        import threading
        from nazel import android
        manager = self.FakeManager()

        class Host:
            def getSystemService(self, name):
                return manager

            def startForeground(self, *args):
                pass

        patches = [
            mock.patch.object(android, "_autoclass", side_effect=lambda name: (
                type(name.split(".")[-1], (),
                     {"__init__": lambda self, *a: None, "IMPORTANCE_LOW": 2,
                      "NOTIFICATION_SERVICE": "notification"})),
            ),
            mock.patch.object(android, "_service", Host()),
            mock.patch.object(android, "_context", Host()),
            mock.patch.object(android, "_posted_ids", set()),
            mock.patch.object(android, "_finished_ids", {}),
            mock.patch.object(android, "_foreground_id", [0]),
            mock.patch.object(android, "_job_notification", lambda job: self.FakeBuilder()),
            mock.patch.object(android, "_idle_notification", lambda: self.FakeBuilder()),
            mock.patch.object(android, "_finished_notification", lambda job: self.FakeBuilder()),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        jobs = [{"id": "a" * 32, "state": "running", "percent": 10},
                {"id": "b" * 32, "state": "queued", "percent": 0}]
        errors = []

        def run():
            try:
                for _ in range(50):
                    android.sync_job_notifications(jobs)
            except Exception as error:      # a race shows up here, not in the sets
                errors.append(error)

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(android._posted_ids), 2,
                         "the posted set has to match the two jobs, not a half-written mix")


class WakeLockRenewTest(unittest.TestCase):
    """A lease that is not renewed goes away in the middle of a long download."""

    class FakeLock:
        def __init__(self):
            self.held = False
            self.acquired = 0

        def acquire(self, timeout):
            self.held = True
            self.acquired += 1

        def release(self):
            self.held = False

        def isHeld(self):
            return self.held

    def test_a_held_lock_is_taken_again_before_it_expires(self):
        from nazel import android
        lock = self.FakeLock()
        lock.held = True
        with mock.patch.object(android, "_wake_lock", lock), \
                mock.patch.object(android, "_wake_lock_refs", 1), \
                mock.patch.object(android, "_wake_lock_at", 1000.0):
            self.assertFalse(android.renew_wake_lock(now=1001.0), "too early to renew")
            self.assertTrue(android.renew_wake_lock(now=1000.0 + android.WAKE_LOCK_RENEW_MS / 1000.0 + 1))
            self.assertEqual(lock.acquired, 1)

    def test_nothing_is_renewed_when_no_job_holds_it(self):
        from nazel import android
        lock = self.FakeLock()
        lock.held = True
        with mock.patch.object(android, "_wake_lock", lock), \
                mock.patch.object(android, "_wake_lock_refs", 0), \
                mock.patch.object(android, "_wake_lock_at", 0.0):
            self.assertFalse(android.renew_wake_lock(now=10 ** 6))
            self.assertEqual(lock.acquired, 0)


class AppClassLookupTest(unittest.TestCase):
    """The class the transfer needs has to be asked for in a shape the phone can answer."""

    def test_autoclass_is_tried_first(self):
        from nazel import android
        asked = []

        class FakeLoader:
            def loadClass(self, name):
                asked.append(("loader", name))
                return "from the loader"

        def fake_autoclass(name):
            asked.append(("autoclass", name))
            return "from autoclass"

        with mock.patch.object(android, "_loader", FakeLoader()), \
                mock.patch.object(android, "_app_classes", {}), \
                mock.patch.object(android, "_autoclass", fake_autoclass):
            self.assertEqual(android.app_class("com.nazel.downloader.NativeDownloader"),
                             "from autoclass")
        self.assertEqual(asked, [("autoclass", "com.nazel.downloader.NativeDownloader")])

    def test_the_loader_is_the_fallback_and_the_failure_is_logged(self):
        from nazel import android
        lines = []

        class FakeLoader:
            def loadClass(self, name):
                return "from the loader"

            def __str__(self):
                return "the app loader"

        def fake_autoclass(name):
            raise RuntimeError("autoclass cannot see it")

        with mock.patch.object(android, "_loader", FakeLoader()), \
                mock.patch.object(android, "_app_classes", {}), \
                mock.patch.object(android, "_autoclass", fake_autoclass), \
                mock.patch.object(android, "log", lines.append):
            self.assertEqual(android.app_class("com.nazel.downloader.NativeDownloader"),
                             "from the loader")
        self.assertTrue(any("autoclass failed" in line and "the app loader" in line for line in lines),
                        lines)

    def test_both_paths_failing_names_the_loader_in_the_log(self):
        from nazel import android
        lines = []

        class FakeLoader:
            def loadClass(self, name):
                raise LookupError("ClassNotFoundException: " + name)

            def __str__(self):
                return "PathClassLoader[DexPathList]"

        def fake_autoclass(name):
            raise RuntimeError("no")

        with mock.patch.object(android, "_loader", FakeLoader()), \
                mock.patch.object(android, "_app_classes", {}), \
                mock.patch.object(android, "_autoclass", fake_autoclass), \
                mock.patch.object(android, "log", lines.append):
            with self.assertRaises(LookupError):
                android.app_class("com.nazel.downloader.NativeDownloader")
        self.assertTrue(any("PathClassLoader[DexPathList]" in line for line in lines), lines)


class NotificationActionTest(TempHomeTest):
    """The notification's buttons are how a phone pauses or cancels a download."""

    def java(self):
        fake = FakeJava(True)
        patcher = mock.patch.dict(sys.modules, {"jnius": fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_activity_class", "_context", "_service", "_loader", "_main_thread"):
            reset = mock.patch.object(android, name, None)
            reset.start()
            self.addCleanup(reset.stop)
        cache = mock.patch.object(android, "_app_classes", {})
        cache.start()
        self.addCleanup(cache.stop)
        android.init()
        return fake

    def test_the_action_is_added_when_the_direct_call_is_refused(self):
        fake = self.java()
        builder = mock.MagicMock(name="builder")
        builder.addAction.side_effect = [Exception("No methods called addAction"), None]
        added = android._add_action(builder, 42, "إيقاف", mock.MagicMock(name="pending"))
        self.assertTrue(added)
        self.assertEqual(builder.addAction.call_count, 2)
        # the first attempt is the Notification.Action object, the second the three
        # arguments: both routes are tried before a button is given up on
        self.assertEqual(len(builder.addAction.call_args_list[0].args), 1)
        self.assertEqual(len(builder.addAction.call_args_list[1].args), 3)

    def test_the_direct_call_is_used_when_it_works(self):
        fake = self.java()
        builder = mock.MagicMock(name="builder")
        self.assertTrue(android._add_action(builder, 42, "إلغاء", mock.MagicMock(name="pending")))
        self.assertEqual(builder.addAction.call_count, 1)

    def test_a_refused_action_is_said_out_loud_and_does_not_raise(self):
        fake = self.java()
        builder = mock.MagicMock(name="builder")
        builder.addAction.side_effect = Exception("No methods called addAction")
        with mock.patch.object(android, "log") as said:
            self.assertFalse(android._add_action(builder, 42, "إيقاف", mock.MagicMock(name="pending")))
        self.assertTrue(any("unavailable" in str(call) for call in said.call_args_list))


class UiThreadTest(TempHomeTest):
    """A view touched from a Python thread is refused by Android, silently."""

    def java(self):
        fake = FakeJava(False)
        patcher = mock.patch.dict(sys.modules, {"jnius": fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_activity_class", "_context", "_service", "_loader", "_main_thread"):
            reset = mock.patch.object(android, name, None)
            reset.start()
            self.addCleanup(reset.stop)
        cache = mock.patch.object(android, "_app_classes", {})
        cache.start()
        self.addCleanup(cache.stop)
        android.init()
        return fake

    def test_the_call_still_happens_when_there_is_no_runnable_to_post(self):
        fake = self.java()          # this fake jnius has no PythonJavaClass
        done = []
        with mock.patch.object(android, "log") as said:
            self.assertFalse(android.on_ui_thread(lambda: done.append(1), "test call"))
        self.assertEqual(done, [1])
        self.assertTrue(any("no UI thread" in str(call) for call in said.call_args_list))

    def test_load_url_still_loads_the_page(self):
        fake = self.java()
        android.load_url("http://127.0.0.1:1/boot?t=x")
        fake.activity.loadUrl.assert_called_once_with("http://127.0.0.1:1/boot?t=x")
