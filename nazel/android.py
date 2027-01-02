"""Every call into Java lives here (the muxer aside).

Class lookup is the rule that shapes this file. pyjnius asks JNI for a class by
name, and JNI answers from the class loader of the thread doing the asking: a
thread Python started is attached with the system loader, which cannot see the
app's own classes (classes.dex), so `com.nazel.downloader.*` and `org.kivy.*`
fail there with ClassNotFoundException. init() runs on the main thread and keeps
the app's own loader; app_instance() resolves app classes through it from any
thread. Anything that also has to run on the main thread for Android's sake
(startActivity, the share sheet) goes through run_on_main().
"""
import hashlib
import mimetypes
import os
import queue as _queue
import shutil
import threading
import time
from urllib.parse import quote

from . import config
from .logs import log

# 0xFF09090B as Java sees it: ColorDrawable's constructor takes an int, and a
# Python int above 2**31 - 1 matches no overload at all.
OBSIDIAN = 0xFF09090B - 2 ** 32
CHANNEL_ID = "nazel-service"
NOTIFICATION_ID = 1  # p4a gives the first declared service this id
WAKE_LOCK_MS = 60 * 60 * 1000
# Renewed well before the lease runs out: a download can last longer than an
# hour, and the lock silently goes away with the screen off if nobody renews it.
WAKE_LOCK_RENEW_MS = 50 * 60 * 1000
MIME = {".mp4": "video/mp4", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
        ".webm": "video/webm", ".mkv": "video/x-matroska", ".opus": "audio/ogg",
        ".ogg": "audio/ogg", ".aac": "audio/aac", ".mov": "video/quicktime",
        ".ts": "video/mp2t", ".m2ts": "video/mp2t", ".flac": "audio/flac",
        ".wav": "audio/wav", ".3gp": "video/3gpp"}

_activity_class = None
_context = None
_service = None
_loader = None
_main_thread = None
_main_calls = _queue.Queue()
_main_wake = threading.Event()
_app_classes = {}
_wake_lock = None
_wake_lock_refs = 0
_wake_lock_at = 0.0
_wake_lock_guard = threading.RLock()
_notification_guard = threading.RLock()


def _autoclass(name):
    from jnius import autoclass

    return autoclass(name)


def init():
    """Call once, on the main Python thread, in the activity and the service."""
    global _activity_class, _context, _service, _loader, _main_thread
    _main_thread = threading.get_ident()
    _activity_class = _autoclass("org.kivy.android.PythonActivity")
    _service = _autoclass("org.kivy.android.PythonService").mService
    _context = _service or _activity_class.mActivity
    if _context is None:
        raise RuntimeError("no Android context in this process")
    # The only place the app's own loader can be had: this thread was started by
    # the app, so its lookup already sees classes.dex.
    _loader = _context.getClassLoader()
    # Resolve one app class here, once, and say so in the log. It answers from
    # the phone without a computer: resolved here and failing later means the
    # thread or the loader; failing here means the class is not in the APK.
    try:
        app_class("com.nazel.downloader.NativeDownloader")
        log("app class probe: resolved on the main thread")
        app_class("com.nazel.downloader.MediaPublisher")
    except Exception as error:
        log("app class probe: NOT resolvable on the main thread: %r (loader %s)"
            % (error, _loader_note()))


def app_class(name):
    """The app's own Class object, resolved once, usable from any thread.

    `autoclass` would fail here on a worker thread (see the module docstring).
    Asking the app's loader for the class works everywhere, and once resolved the
    object is a plain reference: no FindClass and no loadClass afterwards.
    """
    if _loader is None:
        raise RuntimeError("android.init() has not run")
    name = str(name)
    resolved = _app_classes.get(name)
    if resolved is None:
        resolved = _resolve_class(name)
        _app_classes[name] = resolved
    return resolved


def _loader_note():
    """What the loader says it is, for the log: the next report has to carry the reason."""
    try:
        return str(_loader)
    except Exception as error:   # pragma: no cover - a loader that cannot describe itself
        return "unprintable loader (%r)" % (error,)


def _resolve_class(name):
    """The app's own Class object, asked for the ways that can work, loudest last.

    The phone taught this one twice: Class.forName(name, True, loader) could not be
    matched by pyjnius at all, and then the loader's loadClass threw
    ClassNotFoundException for a class that is in classes5.dex. Both failures are
    logged with the loader's own description, because a truncated line on a
    screenshot cost the user two installs.
    """
    if _loader is None:
        raise RuntimeError("android.init() has not run")
    try:
        return _autoclass(name)          # p4a's own path, the one every app uses
    except Exception as error:
        log("app class: autoclass failed for %s: %r (loader %s)" % (name, error, _loader_note()))
    try:
        return _loader.loadClass(name)
    except Exception as error:
        log("app class: the app loader also failed for %s: %r (loader %s)"
            % (name, error, _loader_note()))
        raise


def app_instance(name):
    """A new instance of an app-owned Java class, from any thread.

    autoclass gives a Python class that is instantiated by calling it; a Class
    object from the loader is instantiated with newInstance. Both shapes arrive
    here, so both are handled rather than assumed.
    """
    made = app_class(name)
    try:
        return made()
    except TypeError as error:
        # Two shapes arrive here, so say which one failed and why before trying
        # the other: a bare "TypeError" told nobody anything.
        log("app_instance(%s): made() said %r, trying newInstance" % (name, error))
        return made.newInstance()


def run_on_main(call, timeout=8.0):
    """Run a Java call on the main thread and return what it returns.

    The page's buttons arrive on an HTTP thread. The share sheet and
    startActivity belong on the main thread, and a class lookup there is the one
    that cannot go wrong, so every user-facing Java action comes through here.

    A main thread that does not answer is not a reason to fail the button: the
    call runs on the calling thread instead. startActivity and notify do not
    strictly need the UI thread, so inline is a slower worst case rather than a
    dead button. The claim flag keeps the two from ever both running it, which
    would open the share sheet twice.
    """
    if _main_thread == threading.get_ident() or _main_thread is None:
        return call()
    finished = threading.Event()
    guard = threading.Lock()
    claimed = [False]
    box = {}

    def invoke():
        with guard:
            if claimed[0]:
                return
            claimed[0] = True
        try:
            box["value"] = call()
        except BaseException as error:  # handed back to the calling thread
            box["error"] = error
        finally:
            finished.set()

    _main_calls.put(invoke)
    _main_wake.set()
    if not finished.wait(timeout):
        with guard:
            mine = not claimed[0]
            if mine:
                claimed[0] = True
        if mine:
            log("main thread did not answer in %.0fs; running the call here" % timeout)
            return call()
        # The pump claimed it at the last moment. Give it the same time again,
        # and if it still has not finished, say so: returning None here would
        # hand the caller a silent empty answer for a call that may have run.
        if not finished.wait(timeout):
            log("main thread took the call and did not finish within %.0fs" % (timeout * 2))
            raise OSError("main thread took the call and did not finish")
    if "error" in box:
        raise box["error"]
    if "value" not in box:
        raise OSError("the main thread returned nothing for the call")
    return box["value"]


def pump_main():
    """Run the calls waiting for the main thread. Called by the main loop."""
    while True:
        try:
            call = _main_calls.get_nowait()
        except _queue.Empty:
            return
        call()


def wait_for_main_call(timeout=0.5):
    """Sleep until a main-thread call is waiting, or the timeout passes.

    The main loop used to wake fifty times a second for a call that almost never
    comes. A caller that wants the main thread sets this, so the loop answers at
    once when there is work and sleeps when there is none.
    """
    _main_wake.wait(timeout)
    _main_wake.clear()


def detach_thread():
    """A Python thread that used Java must detach before it exits, or ART aborts."""
    if config.IS_ANDROID:
        try:
            from jnius import detach

            detach()
        except Exception as error:
            log("jnius detach failed: %r" % (error,))


# ----- activity process
_ui_calls = []   # a Runnable must outlive the call that posts it


def on_ui_thread(call, label=""):
    """Run `call` on the activity's UI thread; inline when there is no Java to ask.

    Android refuses a view touch from any other thread, and it says so only in the
    log: `CalledFromWrongThreadException: Only the original thread that created a
    view hierarchy can touch its views`. That is how the dark background was
    silently lost and the app could flash white while the page loaded.
    """
    activity = getattr(_activity_class, "mActivity", None)
    try:
        from jnius import PythonJavaClass, java_method

        class _Call(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"

            @java_method("()V")
            def run(self):
                try:
                    call()
                except Exception as error:   # a lost background is not a lost download
                    log("%s failed on the UI thread: %r" % (label or "ui call", error))

        posted = _Call()
        _ui_calls.append(posted)
        del _ui_calls[:-8]
        activity.runOnUiThread(posted)
        return True
    except Exception as error:
        log("%s: no UI thread to ask (%r); running it here" % (label or "ui call", error))
        call()
        return False


def _paint_dark():
    """The obsidian window and WebView background, so no white frame shows."""
    _activity_class.mActivity.getWindow().setBackgroundDrawable(
        _autoclass("android.graphics.drawable.ColorDrawable")(OBSIDIAN))
    if _activity_class.mWebView is not None:
        # setBackgroundColor(int) takes a signed 32-bit int: 0xFF09090B is
        # 4278782219, which pyjnius boxes as a long and cannot match (I)V, so
        # the call failed with "No methods called setBackgroundColor". The same
        # colour as a signed int is what the method accepts.
        _activity_class.mWebView.setBackgroundColor(0xFF09090B - 0x100000000)


def load_url(url):
    _activity_class.mOpenExternalLinksInBrowser = True
    on_ui_thread(_paint_dark, "dark background")
    _activity_class.loadUrl(url)  # posts to the UI thread itself


def show_error(text):
    """Put a startup failure on screen instead of leaving the splash forever."""
    body = text[-4000:].replace("&", "&amp;").replace("<", "&lt;")
    page = ("<meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<body style='background:#07080b;color:#f2f2f4;font:14px sans-serif'>"
            "<h3>التطبيق مقدرش يفتح</h3><p>صوّر الشاشة دي وابعتها:</p>"
            "<pre dir='ltr' style='white-space:pre-wrap'>%s</pre>" % body)
    load_url("data:text/html;charset=utf-8," + quote(page))


def show_splash():
    """Paint the same obsidian download mark used by the Android presplash."""
    page = ("<meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<body style='margin:0;background:#050506;display:grid;place-items:center;height:100vh'>"
            "<svg width='176' height='176' viewBox='0 0 224 224' xmlns='http://www.w3.org/2000/svg'>"
            "<rect x='18' y='18' width='188' height='188' rx='48' fill='#18181c' stroke='#46464e'/>"
            "<g fill='none' stroke='#f5f5f7' stroke-width='12' stroke-linecap='round' stroke-linejoin='round'>"
            "<path d='M112 54v94m-40-38 40 40 40-40M62 170h100'/></g></svg></body>")
    try:
        from urllib.parse import quote
        activity = _autoclass("org.kivy.android.PythonActivity")
        activity.mOpenExternalLinksInBrowser = True
        activity.loadUrl("data:text/html;charset=utf-8," + quote(page))
    except Exception as error:
        log("splash failed: %r" % (error,))


def ask_notification_permission():
    try:
        from android.permissions import Permission, request_permissions

        request_permissions([Permission.POST_NOTIFICATIONS])
    except Exception as error:
        log("notification permission not requested: %r" % (error,))


def start_service():
    try:
        service = _autoclass(_context.getPackageName() + ".ServiceNazel")
        service.start(_context, "")
        return True
    except Exception as error:
        log("could not start the background service: %r" % (error,))
        return False


# ----- service process
def _java_string(text):
    """A java.lang.String, for a parameter Java declares as CharSequence.

    pyjnius matches an overload by the types it can see: a Python str reaches a
    `String` parameter and was refused for `CharSequence` on the emulator, which is
    why the notification's buttons never appeared there.
    """
    return _autoclass("java.lang.String")(str(text))


def _add_action(builder, icon, title, pending):
    """Put one button on a notification, by both routes Android offers.

    The direct addAction(int, CharSequence, PendingIntent) threw "No methods called
    addAction ... matching your arguments" on the emulator, once every half second
    for the whole transfer, so the notification carried no pause and no cancel. The
    Notification.Action form is tried first and the direct call second; whichever
    works is logged, so the next run's log says what this device accepted.
    """
    icon = int(icon)
    reasons = []
    try:
        Action = _autoclass("android.app.Notification$Action")
        Icon = _autoclass("android.graphics.drawable.Icon")
        host = _service or _context
        builder.addAction(Action.Builder(
            Icon.createWithResource(host, icon), _java_string(title), pending).build())
        log("notification action %r: added as a Notification.Action" % (title,))
        return True
    except Exception as error:
        reasons.append("Action.Builder: %r" % (error,))
    try:
        builder.addAction(icon, _java_string(title), pending)
        log("notification action %r: added directly" % (title,))
        return True
    except Exception as error:
        reasons.append("addAction: %r" % (error,))
    log("notification action %r unavailable: %s" % (title, " | ".join(reasons)))
    return False


def _add_cancel_action(builder):
    """Attach the service-safe cancel broadcast to a notification."""
    try:
        Intent = _autoclass("android.content.Intent")
        PendingIntent = _autoclass("android.app.PendingIntent")
        context = _service
        intent = Intent("com.nazel.downloader.CANCEL_DOWNLOADS")
        intent.setClassName(str(context.getPackageName()),
                            str(context.getPackageName()) + ".CancelDownloadReceiver")
        pending = PendingIntent.getBroadcast(
            context, 71, intent,
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)
        _add_action(builder, _service.getApplicationInfo().icon, "إلغاء", pending)
    except Exception as error:
        log("notification cancel action unavailable: %r" % (error,))


def _add_launch_intent(builder):
    try:
        PendingIntent = _autoclass("android.app.PendingIntent")
        launch = _service.getPackageManager().getLaunchIntentForPackage(
            _service.getPackageName())
        if launch is not None:
            builder.setContentIntent(PendingIntent.getActivity(
                _service, 0, launch,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
    except Exception as error:
        log("notification launch intent unavailable: %r" % (error,))


def post_notification(text):
    """Replace p4a's invisible notification with a visible, silent one.

    Only meaningful on the main thread: it loads framework classes and keeps the
    service in the foreground.
    """
    if _service is None:
        return
    try:
        Context = _autoclass("android.content.Context")
        Manager = _autoclass("android.app.NotificationManager")
        Channel = _autoclass("android.app.NotificationChannel")
        Builder = _autoclass("android.app.Notification$Builder")
        manager = _service.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(
            Channel(CHANNEL_ID, "نازل", Manager.IMPORTANCE_LOW))
        builder = Builder(_service, CHANNEL_ID)
        builder.setContentTitle("نازل")
        builder.setContentText(text)
        builder.setSmallIcon(_service.getApplicationInfo().icon)
        builder.setOngoing(True)
        builder.setOnlyAlertOnce(True)
        _add_cancel_action(builder)
        # max 0 hides the bar; max 100 at 0 drew a frozen 0% bar on the idle row.
        builder.setProgress(0, 0, False)
        _add_launch_intent(builder)
        _service.startForeground(NOTIFICATION_ID, builder.build())
    except Exception as error:
        log("could not post the service notification: %r" % (error,))


def update_notification(text, percent=None, finished=False):
    """Silently update the service notification; never let this affect a job."""
    if _service is None:
        return
    try:
        Context = _autoclass("android.content.Context")
        Manager = _autoclass("android.app.NotificationManager")
        Builder = _autoclass("android.app.Notification$Builder")
        manager = _service.getSystemService(Context.NOTIFICATION_SERVICE)
        builder = Builder(_service or _context, CHANNEL_ID)
        builder.setContentTitle("نازل")
        builder.setContentText(str(text))
        builder.setSmallIcon((_service or _context).getApplicationInfo().icon)
        builder.setOnlyAlertOnce(True)
        if not finished:
            _add_cancel_action(builder)
        _add_launch_intent(builder)
        builder.setOngoing(not finished)
        if percent is None:
            builder.setProgress(0, 0, False)
        else:
            value = max(0, min(100, int(percent)))
            builder.setProgress(100, value, False)
        manager.notify(NOTIFICATION_ID, builder.build())
    except Exception as error:
        log("notification update failed: %r" % (error,))


# ----- one notification per download
JOB_NOTIFICATION_BASE = 1000
JOB_NOTIFICATION_SLOTS = 900
# A finished notification is the only trace of a download that finished while
# the user was not looking, so it stays until they dismiss it. The cap keeps a
# long session from turning into a column of them.
FINISHED_KEEP_COUNT = 10
JOB_ACTION = "com.nazel.downloader.JOB_ACTION"
_posted_ids = set()
_finished_ids = {}
_foreground_id = [NOTIFICATION_ID]
_id_by_job = {}
_job_by_id = {}


def _job_notification_id(job_id):
    """A stable notification id per job, with no two live jobs sharing one.

    Six hex digits folded into 100000 collided: one download's notification
    silently replaced another's, and the cancel button under it acted on the
    job that happened to own the number.
    """
    key = str(job_id or "")
    existing = _id_by_job.get(key)
    if existing is not None:
        return existing
    try:
        candidate = JOB_NOTIFICATION_BASE + 1 + (int(key[:6], 16) % JOB_NOTIFICATION_SLOTS)
    except (TypeError, ValueError):
        candidate = JOB_NOTIFICATION_BASE + 1
    limit = JOB_NOTIFICATION_BASE + JOB_NOTIFICATION_SLOTS
    for _ in range(JOB_NOTIFICATION_SLOTS):
        if _job_by_id.get(candidate, key) == key:
            break
        candidate = JOB_NOTIFICATION_BASE + 1 if candidate >= limit else candidate + 1
    if len(_id_by_job) > 300:
        for old in list(_id_by_job)[:100]:
            _job_by_id.pop(_id_by_job.pop(old), None)
    _id_by_job[key] = candidate
    _job_by_id[candidate] = key
    return candidate


def _size_text(value):
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if size <= 0:
        return ""
    for unit in ("بايت", "ك.بايت", "م.بايت"):
        if size < 1024:
            return "%.1f %s" % (size, unit)
        size /= 1024
    return "%.1f ج.بايت" % size


def _job_action_pending(job_id, command, offset):
    Intent = _autoclass("android.content.Intent")
    PendingIntent = _autoclass("android.app.PendingIntent")
    intent = Intent(JOB_ACTION)
    host = _service or _context
    intent.setClassName(str(host.getPackageName()),
                        str(host.getPackageName()) + ".CancelDownloadReceiver")
    intent.putExtra("job_id", str(job_id))
    intent.putExtra("command", str(command))
    # Room for every action of one job between it and the next job's ids.
    return PendingIntent.getBroadcast(
        host, _job_notification_id(job_id) * 10 + offset, intent,
        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT)


def _job_notification(job):
    """One determinate notification for a queued, running or paused job."""
    Builder = _autoclass("android.app.Notification$Builder")
    builder = Builder(_service or _context, CHANNEL_ID)
    state = str(job.get("state") or "queued")
    percent = max(0, min(100, int(job.get("percent") or 0)))
    if state == "queued":
        headline = "في قائمة الانتظار"
    elif state == "paused":
        headline = "متوقف مؤقتًا %d%%" % percent
    else:
        headline = "بيتحمل... %d%%" % percent
    parts = [headline]
    speed = _size_text(job.get("speed"))
    if speed:
        parts.append(speed + "/ث")
    size = _size_text(job.get("bytes"))
    if size:
        parts.append(size)
    builder.setContentTitle(str(job.get("title") or "نازل")[:60])
    builder.setContentText(" · ".join(parts))
    builder.setSubText("%d%%" % percent)
    builder.setSmallIcon((_service or _context).getApplicationInfo().icon)
    builder.setOnlyAlertOnce(True)
    builder.setOngoing(True)
    icon = (_service or _context).getApplicationInfo().icon
    if state == "paused":
        _add_action(builder, icon, "استكمال", _job_action_pending(job["id"], "resume", 1))
    else:
        _add_action(builder, icon, "إيقاف", _job_action_pending(job["id"], "pause", 2))
    _add_action(builder, icon, "إلغاء", _job_action_pending(job["id"], "cancel", 3))
    builder.setProgress(100, percent, False)
    _add_launch_intent(builder)
    return builder


def _finished_notification(job):
    Builder = _autoclass("android.app.Notification$Builder")
    builder = Builder(_service or _context, CHANNEL_ID)
    text = {"done": "تم التحميل", "failed": "فشل التحميل",
            "cancelled": "تم الإلغاء", "paused": "متوقف مؤقتًا"}.get(
                str(job.get("state")), "جاهز")
    builder.setContentTitle(str(job.get("title") or "نازل")[:60])
    builder.setContentText(text)
    builder.setSubText("%d%%" % max(0, min(100, int(job.get("percent") or 0))))
    builder.setSmallIcon((_service or _context).getApplicationInfo().icon)
    builder.setOnlyAlertOnce(True)
    builder.setOngoing(False)
    builder.setAutoCancel(True)
    builder.setProgress(0, 0, False)
    _add_launch_intent(builder)
    return builder


def _idle_notification():
    Builder = _autoclass("android.app.Notification$Builder")
    builder = Builder(_service or _context, CHANNEL_ID)
    builder.setContentTitle("نازل")
    builder.setContentText("جاهز للتحميل")
    builder.setSmallIcon((_service or _context).getApplicationInfo().icon)
    builder.setOngoing(True)
    builder.setOnlyAlertOnce(True)
    builder.setProgress(0, 0, False)
    _add_launch_intent(builder)
    return builder


def sync_job_notifications(jobs, finished=None):
    """One notification per job, with the service kept foreground on one of them."""
    host = _service or _context
    if host is None:
        return
    # The queue, the watcher and a retry can all call this, and every one of them
    # rewrites the posted and finished sets: without the lock two runs interleave
    # and one cancels a notification the other just put up.
    with _notification_guard:
        _sync_job_notifications_locked(host, jobs, finished)


def _sync_job_notifications_locked(host, jobs, finished=None):
    try:
        Context = _autoclass("android.content.Context")
        Manager = _autoclass("android.app.NotificationManager")
        Channel = _autoclass("android.app.NotificationChannel")
        manager = host.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(
            Channel(CHANNEL_ID, "نازل", Manager.IMPORTANCE_LOW))
        current = set()
        built_by_id = {}
        for job in jobs:
            if not job.get("id"):
                continue
            notification_id = _job_notification_id(job["id"])
            current.add(notification_id)
            built = _job_notification(job).build()
            built_by_id[notification_id] = built
            manager.notify(notification_id, built)
        if jobs:
            first = jobs[0]
            foreground = _job_notification_id(first["id"])
            if _service is not None and _foreground_id[0] != foreground:
                _service.startForeground(foreground, built_by_id.get(foreground) or _job_notification(first).build())
        else:
            foreground = NOTIFICATION_ID
            if _service is not None and _foreground_id[0] != foreground:
                _service.startForeground(foreground, _idle_notification().build())
        finished_id = None
        if finished and finished.get("id"):
            finished_id = _job_notification_id(finished["id"])
            manager.notify(finished_id, _finished_notification(finished).build())
            _finished_ids[finished_id] = time.monotonic()
        # A job that came back (a retry, a resume) is not finished any more.
        for back in [key for key in _finished_ids if key in current]:
            _finished_ids.pop(back, None)
        # A long session would otherwise leave a column of finished notifications.
        while len(_finished_ids) > FINISHED_KEEP_COUNT:
            oldest = min(_finished_ids, key=_finished_ids.get)
            _finished_ids.pop(oldest, None)
            manager.cancel(oldest)
        for stale in list(_posted_ids):
            if stale in current or stale in (finished_id, foreground):
                continue
            if stale in _finished_ids:
                continue
            manager.cancel(stale)
        _posted_ids.clear()
        _posted_ids.update(current)
        _posted_ids.update(_finished_ids)
        previous = _foreground_id[0]
        if (previous != foreground and previous not in current
                and previous not in _finished_ids and previous != finished_id):
            manager.cancel(previous)
        _foreground_id[0] = foreground
    except Exception as error:
        log("job notification sync failed: %r" % (error,))


# ----- either process, any thread
class _WakeLease:
    def __init__(self):
        self.released = False


def on_wifi():
    """True on Wi-Fi, False on anything else, None when it cannot be told.

    None is not False on purpose: a setting that pauses downloads must not pause
    them because a lookup failed.
    """
    host = _service or _context
    if not config.IS_ANDROID or host is None:
        return None
    try:
        Context = _autoclass("android.content.Context")
        NetworkCapabilities = _autoclass("android.net.NetworkCapabilities")
        manager = host.getSystemService(Context.CONNECTIVITY_SERVICE)
        network = manager.getActiveNetwork()
        if network is None:
            return False
        capabilities = manager.getNetworkCapabilities(network)
        if capabilities is None:
            return None
        return bool(capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))
    except Exception as error:
        log("network type lookup failed: %r" % (error,))
        return None


def online():
    """True with a network that says it reaches the internet, False without one, None if unsure.

    The difference matters: a download paused by a dropped connection can start
    again by itself when this says True, and must not be restarted on a guess.
    """
    host = _service or _context
    if not config.IS_ANDROID or host is None:
        return None
    try:
        Context = _autoclass("android.content.Context")
        NetworkCapabilities = _autoclass("android.net.NetworkCapabilities")
        manager = host.getSystemService(Context.CONNECTIVITY_SERVICE)
        network = manager.getActiveNetwork()
        if network is None:
            return False
        capabilities = manager.getNetworkCapabilities(network)
        if capabilities is None:
            return None
        return bool(capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET))
    except Exception as error:
        log("network lookup failed: %r" % (error,))
        return None


def acquire_wake_lock():
    """Hold one shared partial wake lock while at least one job is running."""
    global _wake_lock, _wake_lock_refs, _wake_lock_at
    if _context is None:
        return None
    try:
        with _wake_lock_guard:
            if _wake_lock is None or not _wake_lock.isHeld():
                Context = _autoclass("android.content.Context")
                PowerManager = _autoclass("android.os.PowerManager")
                power = _context.getSystemService(Context.POWER_SERVICE)
                _wake_lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nazel:downloads")
                _wake_lock.acquire(WAKE_LOCK_MS)
                _wake_lock_at = time.monotonic()
            _wake_lock_refs += 1
            return _WakeLease()
    except Exception as error:
        log("no wake lock: %r" % (error,))
        return None


def renew_wake_lock(now=None):
    """Take the wake lock again before its lease runs out.

    Android drops a wake lock when its timeout passes, and a long download with
    the screen off then loses the CPU in the middle. Renewing on the watcher tick
    keeps one lease alive for the whole transfer, and nothing is renewed once no
    job holds it.
    """
    global _wake_lock, _wake_lock_at
    moment = time.monotonic() if now is None else now
    try:
        with _wake_lock_guard:
            if _wake_lock is None or _wake_lock_refs <= 0:
                return False
            if moment - _wake_lock_at < WAKE_LOCK_RENEW_MS / 1000.0:
                return False
            try:
                if _wake_lock.isHeld():
                    _wake_lock.release()
                _wake_lock.acquire(WAKE_LOCK_MS)
                _wake_lock_at = moment
                log("wake lock renewed")
                return True
            except Exception as error:
                log("wake lock renew failed: %r" % (error,))
                return False
    except Exception as error:
        log("wake lock renew failed: %r" % (error,))
        return False


def release_wake_lock(lease):
    global _wake_lock, _wake_lock_refs
    try:
        if lease is None:
            return
        with _wake_lock_guard:
            if lease.released:
                return
            lease.released = True
            _wake_lock_refs = max(0, _wake_lock_refs - 1)
            if _wake_lock_refs == 0 and _wake_lock is not None:
                if _wake_lock.isHeld():
                    _wake_lock.release()
                _wake_lock = None
                _wake_lock_at = 0.0
    except Exception as error:
        log("wake lock release failed: %r" % (error,))



def _parcelable(value):
    """Say out loud that this object is a Parcelable, not a String."""
    from jnius import cast

    return cast("android.os.Parcelable", value)


def _java_text(text):
    """A real java.lang.String, for a parameter that is declared CharSequence.

    A Python str reaches pyjnius as a str, and a static method such as
    Intent.createChooser does not convert it, so the call finds no overload.
    """
    return _autoclass("java.lang.String")(str(text))


def share_content_uri(uri, mime="*/*", label=""):
    """Share a MediaStore item without exposing a filesystem path.

    `label` is what the chooser prints next to the item. Left empty, Android falls
    back to the uri object itself, and what it printed was the Python repr of the
    parcelable proxy: "Uri jself=<LocalRef obj=...>>". The file's own name is the
    only thing worth showing there.
    """
    if _context is None:
        raise OSError("Android context is not ready")
    Intent = _autoclass("android.content.Intent")
    Uri = _autoclass("android.net.Uri")
    Intent_ = Intent
    ClipData = _autoclass("android.content.ClipData")
    parsed = Uri.parse(str(uri))
    intent = Intent_(Intent_.ACTION_SEND)
    intent.setType(str(mime or "*/*"))
    # putExtra(String, Uri) picks the (String, String) overload and throws
    # "Invalid instance of 'android/net/Uri' passed for a 'java/lang/String'",
    # which is what broke the share sheet and the log export on the phone.
    intent.putExtra(Intent_.EXTRA_STREAM, _parcelable(parsed))
    intent.addFlags(Intent_.FLAG_GRANT_READ_URI_PERMISSION)
    # newRawUri(CharSequence, Uri) wants the Uri itself. The Parcelable cast that
    # putExtra above needs made this call throw on the phone and in the emulator:
    # TypeError("Invalid instance of 'android/os/Parcelable' passed for a
    # 'android/net/Uri'"), which the endpoint reported as "the file is missing".
    # The label stays a Python string: newRawUri has one overload, and cast()
    # refuses a str ("Cannot convert str to jnius.JavaClass").
    intent.setClipData(ClipData.newRawUri(_java_text(label or ""), parsed))
    # createChooser is static, and a static call with a Python str does not match
    # (Intent, CharSequence): "No static methods called createChooser in
    # android/content/Intent matching your arguments, requested: (<Intent>, '...')".
    # A java.lang.String object does match, so the title is built as one.
    chooser = Intent_.createChooser(intent, _java_text("مشاركة الملف"))
    chooser.addFlags(Intent_.FLAG_ACTIVITY_NEW_TASK)
    chooser.addFlags(Intent_.FLAG_GRANT_READ_URI_PERMISSION)
    (_service or _context).startActivity(chooser)


def get_shared_text():
    """Read ACTION_SEND text/plain from the activity's launch intent."""
    if _activity_class is None or _activity_class.mActivity is None:
        return ""
    try:
        Intent = _autoclass("android.content.Intent")
        intent = _activity_class.mActivity.getIntent()
        if intent is None or intent.getAction() != Intent.ACTION_SEND:
            return ""
        value = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)
        if value is None:
            value = intent.getStringExtra(Intent.EXTRA_TEXT)
        return str(value or "")
    except Exception as error:
        log("could not read shared text: %r" % (error,))
        return ""



def _uri_text(value):
    """A uri as the string Android itself would print.

    str() on a pyjnius Uri gives the Python repr - "<android.net.Uri at 0x...
    jclass=android/net/Uri jself=...>" - and that string is not a uri. It was
    being stored in the download record, so the cleanup delete after a finished
    transfer threw IllegalArgumentException: Unknown URL and the job ended
    "failed" over a complete file, and the share sheet was handed the same
    garbage. toString() is what the record needs.
    """
    if value is None:
        return ""
    return str(value.toString() if hasattr(value, "toString") else value)


def clipboard_text():
    """The clipboard's text, read only when the user taps paste."""
    host = _service or _context
    if host is None:
        return ""
    Context = _autoclass("android.content.Context")
    clip = host.getSystemService(Context.CLIPBOARD_SERVICE).getPrimaryClip()
    if clip is None or clip.getItemCount() == 0:
        return ""
    value = clip.getItemAt(0).coerceToText(host)
    return "" if value is None else str(value.toString() if hasattr(value, "toString") else value)


def get_launch_screen():
    """The screen the share sheet asked the app to open, if any."""
    if _activity_class is None or _activity_class.mActivity is None:
        return ""
    try:
        intent = _activity_class.mActivity.getIntent()
        if intent is None:
            return ""
        return str(intent.getStringExtra("nazel_screen") or "")
    except Exception as error:
        log("could not read the launch screen: %r" % (error,))
        return ""


def is_activity_not_found(error):
    """Recognise Android's missing-handler exception without leaking Java text."""
    text = str(error).lower()
    return "activitynotfoundexception" in text or "no activity found" in text


def save_to_downloads(source, kind="video", folder="Nazel"):
    """Copy a finished file into Download/ through MediaStore (no permission)."""
    if _context is None:
        raise OSError("Android context is not ready")
    ContentValues = _autoclass("android.content.ContentValues")
    Downloads = _autoclass("android.provider.MediaStore$Downloads")
    resolver = _context.getContentResolver()
    values = ContentValues()
    sub = {"audio": "Audio", "log": "Logs"}.get(str(kind), "Video")
    relative_path = "Download/%s/%s/" % (
        str(folder or config.DOWNLOAD_FOLDER).strip("/"), sub)
    display_name = source.name
    # MediaStore can contain duplicate display names; choose a free name before
    # inserting so the app never relies on provider-specific collision policy.
    cursor = None
    try:
        cursor = resolver.query(Downloads.EXTERNAL_CONTENT_URI, ["_display_name"],
                                "relative_path = ?", [relative_path], None)
        existing = set()
        if cursor is not None and cursor.moveToFirst():
            count = max(0, int(cursor.getCount()))
            for index in range(count):
                existing.add(str(cursor.getString(0)))
                if index + 1 < count:
                    cursor.moveToNext()
        stem, suffix, number = source.stem, source.suffix, 2
        while display_name in existing:
            display_name = "%s (%d)%s" % (stem, number, suffix)
            number += 1
    except Exception as error:
        log("MediaStore duplicate-name lookup failed: %r" % (error,))
        display_name = source.name
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass
    values.put("_display_name", display_name)
    values.put("mime_type", MIME.get(source.suffix.lower())
               or mimetypes.guess_type(source.name)[0] or "application/octet-stream")
    values.put("relative_path", relative_path)
    # Deliberately no is_pending column in Python: on device PyJNIus cannot match
    # ContentValues.put(String, Integer) cleanly. We flush + fsync before closing
    # and verify the exact byte count written.
    uri = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise OSError("Android could not create a file in Downloads")
    try:
        # Hidden from other apps until the bytes are written and read back.
        publisher = _media_publisher()
        pending = publisher is not None and _set_pending(publisher, resolver, uri, True)
        descriptor = resolver.openFileDescriptor(uri, "w")
        if descriptor is None:
            raise OSError("Android could not open the Downloads file")
        written = 0
        digest = hashlib.sha256()
        expected = source.stat().st_size
        with os.fdopen(descriptor.detachFd(), "wb") as target, source.open("rb") as stream:
            while True:
                block = stream.read(1024 * 1024)
                if not block:
                    break
                target.write(block)
                digest.update(block)
                written += len(block)
            target.flush()
            try:
                os.fsync(target.fileno())
            except OSError:
                pass
        if written != expected:
            raise OSError("Android did not write the whole file to Downloads")
        _verify_published(resolver, uri, expected, digest.digest())
        if pending and not _set_pending(publisher, resolver, uri, False):
            raise OSError("Android could not make the Downloads file visible")
        resolved_name = display_name
        try:
            cursor = resolver.query(uri, None, None, None, None)
            if cursor is not None:
                try:
                    if cursor.moveToFirst():
                        index = int(cursor.getColumnIndex("_display_name"))
                        if index >= 0:
                            resolved_name = str(cursor.getString(index))
                finally:
                    cursor.close()
        except Exception as error:
            # A display-name lookup is advisory; a completed MediaStore write wins.
            log("could not resolve MediaStore display name: %r" % (error,))
        return {"uri": _uri_text(uri), "display_name": resolved_name,
                "mime": MIME.get(source.suffix.lower()) or
                        mimetypes.guess_type(source.name)[0] or "application/octet-stream"}
    except Exception:
        resolver.delete(uri, None, None)
        raise


def _media_publisher():
    """The Java helper for IS_PENDING, which needs an Integer PyJNIus cannot pass."""
    try:
        return app_instance("com.nazel.downloader.MediaPublisher")
    except Exception as error:
        log("pending flag unavailable: %r" % (error,))
        return None


def _set_pending(publisher, resolver, uri, pending):
    try:
        return int(publisher.setPending(resolver, uri, bool(pending))) > 0
    except Exception as error:
        log("could not set the pending flag to %s: %r" % (pending, error))
        return False


def _verify_published(resolver, uri, expected, digest):
    """Read the saved entry back: "written" is not proof of what was stored."""
    descriptor = resolver.openFileDescriptor(uri, "r")
    if descriptor is None:
        raise OSError("Android could not reopen the Downloads file")
    size, check = 0, hashlib.sha256()
    with os.fdopen(descriptor.detachFd(), "rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            check.update(block)
    if size != expected or check.digest() != digest:
        log("published file differs: %d of %d bytes" % (size, expected))
        raise OSError("الملف اللي اتحفظ في التنزيلات مش مطابق للأصل")


class NoPlayer(Exception):
    """Nothing on this device can show the file, said before starting anything."""


def open_content_uri(uri, mime="*/*"):
    """Start the viewer for a published file, and refuse when there is none.

    startActivity returns happily when the intent was merely dropped (a
    background start, a package that filters the type away), so "no exception"
    was being reported to the page as "opened". Resolving first is the only way
    to know that something is actually there to open it.
    """
    if _context is None:
        raise OSError("Android context is not ready")
    Intent = _autoclass("android.content.Intent")
    Uri = _autoclass("android.net.Uri")
    intent = Intent(Intent.ACTION_VIEW)
    intent.setDataAndType(Uri.parse(str(uri)), str(mime or "*/*"))
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    if not resolves_to_a_viewer(intent):
        raise NoPlayer("مفيش مشغل على الموبايل يشغل النوع ده. جرّب مشاركته.")
    _context.startActivity(intent)
    return True


def resolves_to_a_viewer(intent):
    """True when the system names an activity that would take this intent.

    A None answer means nothing would open it. An exception means the question
    could not be asked, which must not be turned into a refusal.
    """
    try:
        PackageManager = _autoclass("android.content.pm.PackageManager")
        resolved = _context.getPackageManager().resolveActivity(
            intent, PackageManager.MATCH_DEFAULT_ONLY)
        return resolved is not None
    except Exception as error:
        log("could not resolve a viewer: %r" % (error,))
        return True


def open_download_stream(uri):
    """A readable descriptor for a published MediaStore file."""
    if _context is None:
        raise OSError("Android context is not ready")
    Uri = _autoclass("android.net.Uri")
    descriptor = _context.getContentResolver().openFileDescriptor(Uri.parse(str(uri)), "r")
    if descriptor is None:
        raise OSError("مش قادر أفتح الملف")
    return int(descriptor.detachFd())


def content_uri_exists(uri):
    """True/False when the provider answered, None when we could not ask."""
    if _context is None:
        return None
    try:
        Uri = _autoclass("android.net.Uri")
        cursor = _context.getContentResolver().query(Uri.parse(str(uri)), None, None, None, None)
        if cursor is None:
            return None
        try:
            return bool(cursor.moveToFirst())
        finally:
            cursor.close()
    except Exception as error:
        log("MediaStore existence check failed: %r" % (error,))
        return None


def request_delete(uri, record_id):
    """Ask the system to delete a row this install does not own.

    The answer cannot come back here: only an Activity can start the system's
    confirmation and receive its result, so DeleteActivity does that and writes
    "ok", "cancelled" or "failed" to the app's private folder, where
    app.apply_delete_results picks it up. The record must survive until then.
    """
    if _context is None:
        raise OSError("Android context is not ready")
    Intent = _autoclass("android.content.Intent")
    # By name, not by Class: setClassName takes the string, so this path does not
    # depend on resolving an app class from a worker thread at all.
    intent = Intent()
    intent.setClassName(_context, "com.nazel.downloader.DeleteActivity")
    intent.putExtra("uri", _uri_text(uri))
    intent.putExtra("id", str(record_id))
    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    _context.startActivity(intent)
    return True


def delete_content_uri(uri, record_id=""):
    """Delete one published file.

    Returns "deleted" when the row is gone, "requested" when Android has put its
    own confirmation in front of the user (a row this install no longer owns,
    which happens after a reinstall), and raises when neither was possible. The
    caller must not drop its record on "requested": the file is still there until
    the user answers, and the answer arrives as a file, not as a return value.
    """
    if _context is None:
        raise OSError("Android context is not ready")
    Uri = _autoclass("android.net.Uri")
    Downloads = _autoclass("android.provider.MediaStore$Downloads")
    resolver = _context.getContentResolver()
    parsed = Uri.parse(str(uri))
    try:
        deleted = resolver.delete(parsed, None, None)
    except Exception as error:
        log("direct delete refused: %r" % (error,))
        if record_id and request_delete(uri, record_id):
            return "requested"
        raise
    if int(deleted) == 0:
        raise OSError("الملف مش موجود أو اتمسح من خارج التطبيق")
    return "deleted"


def device_summary():
    """A few lines about the phone, for a report."""
    lines = []
    try:
        Build = _autoclass("android.os.Build")
        version = _autoclass("android.os.Build$VERSION")
        lines.append("device: %s %s" % (Build.MANUFACTURER, Build.MODEL))
        lines.append("android: %s (sdk %s)" % (version.RELEASE, version.SDK_INT))
    except Exception as error:
        lines.append("device: unavailable (%r)" % (error,))
    import platform
    import sys
    lines.append("python: %s" % sys.version.split()[0])
    lines.append("machine: %s" % platform.machine())
    return lines


def play_media(uri, mime="*/*", title=""):
    """Play a published file in the app's own player activity.

    Returns True when the platform player was started. It does not fall back on
    its own: the caller decides whether an external player is the next step, so
    the choice is visible in one place instead of hidden here.
    """
    if _context is None:
        raise OSError("Android context is not ready")
    Intent = _autoclass("android.content.Intent")
    Uri = _autoclass("android.net.Uri")
    intent = Intent()
    intent.setClassName(str(_context.getPackageName()),
                        "com.nazel.downloader.PlayerActivity")
    intent.setDataAndType(Uri.parse(str(uri)), str(mime or "*/*"))
    intent.putExtra("title", str(title or ""))
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    _context.startActivity(intent)
    return True


def js_runtime_path():
    """The bundled QuickJS binary, or "" when this build did not carry one.

    yt-dlp runs its challenge solver in an external process; inside the APK the
    only executable place is the native library directory, so the binary ships as
    libqjs.so and is run from there.
    """
    if _context is None:
        return ""
    try:
        folder = str(_context.getApplicationInfo().nativeLibraryDir)
    except Exception as error:
        log("native library dir unavailable: %r" % (error,))
        return ""
    import os
    path = os.path.join(folder, "libqjs.so")
    return path if os.path.isfile(path) else ""


def report_fully_drawn():
    """Tell the system the first real frame is up, so TTFD is measurable.

    Called once, after the page has asked for its first state: boot.html is only
    the shell, so the useful launch number is time-to-fully-drawn, not the
    Displayed line the system logs when the activity first appears.
    """
    if _activity_class is None:
        return False
    try:
        activity = _activity_class.mActivity
        if activity is None:
            return False
        activity.reportFullyDrawn()
        return True
    except Exception as error:
        log("reportFullyDrawn failed: %r" % (error,))
        return False
