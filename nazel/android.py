"""Every call into Java lives here (the muxer aside).

pyjnius can only find the app's own classes (org.kivy.*, our service) from the
main Python thread. init() is called there once and keeps what worker threads
need later; framework classes (android.*) can be loaded from any thread.
"""
import mimetypes
import os
import shutil
from urllib.parse import quote

from . import config
from .logs import log

CHANNEL_ID = "nazel-service"
NOTIFICATION_ID = 1  # p4a gives the first declared service this id
WAKE_LOCK_MS = 60 * 60 * 1000
MIME = {".mp4": "video/mp4", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
        ".webm": "video/webm", ".mkv": "video/x-matroska", ".opus": "audio/ogg",
        ".ogg": "audio/ogg", ".aac": "audio/aac", ".mov": "video/quicktime"}

_activity_class = None
_context = None
_service = None


def _autoclass(name):
    from jnius import autoclass

    return autoclass(name)


def init():
    """Call once, on the main Python thread, in the activity and the service."""
    global _activity_class, _context, _service
    _activity_class = _autoclass("org.kivy.android.PythonActivity")
    _service = _autoclass("org.kivy.android.PythonService").mService
    _context = _service or _activity_class.mActivity
    if _context is None:
        raise RuntimeError("no Android context in this process")


def detach_thread():
    """A Python thread that used Java must detach before it exits, or ART aborts."""
    if config.IS_ANDROID:
        try:
            from jnius import detach

            detach()
        except Exception as error:
            log("jnius detach failed: %r" % (error,))


# ----- activity process
def load_url(url):
    _activity_class.mOpenExternalLinksInBrowser = True
    _activity_class.loadUrl(url)  # posts to the UI thread itself


def show_error(text):
    """Put a startup failure on screen instead of leaving the splash forever."""
    body = text[-4000:].replace("&", "&amp;").replace("<", "&lt;")
    page = ("<meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            "<body style='background:#07080b;color:#f2f2f4;font:14px sans-serif'>"
            "<h3>التطبيق مقدرش يفتح</h3><p>صوّر الشاشة دي وابعتها:</p>"
            "<pre dir='ltr' style='white-space:pre-wrap'>%s</pre>" % body)
    load_url("data:text/html;charset=utf-8," + quote(page))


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
        PendingIntent = _autoclass("android.app.PendingIntent")
        manager = _service.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(
            Channel(CHANNEL_ID, "نازل", Manager.IMPORTANCE_LOW))
        builder = Builder(_service, CHANNEL_ID)
        builder.setContentTitle("نازل")
        builder.setContentText(text)
        builder.setSmallIcon(_service.getApplicationInfo().icon)
        builder.setOngoing(True)
        launch = _service.getPackageManager().getLaunchIntentForPackage(
            _service.getPackageName())
        builder.setContentIntent(PendingIntent.getActivity(
            _service, 0, launch,
            PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT))
        _service.startForeground(NOTIFICATION_ID, builder.build())
    except Exception as error:
        log("could not post the service notification: %r" % (error,))


# ----- either process, any thread
def acquire_wake_lock():
    """Keep the CPU on while a download runs with the screen off."""
    if _context is None:
        return None
    try:
        Context = _autoclass("android.content.Context")
        PowerManager = _autoclass("android.os.PowerManager")
        power = _context.getSystemService(Context.POWER_SERVICE)
        lock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "nazel:download")
        lock.acquire(WAKE_LOCK_MS)
        return lock
    except Exception as error:
        log("no wake lock: %r" % (error,))
        return None


def release_wake_lock(lock):
    try:
        if lock is not None and lock.isHeld():
            lock.release()
    except Exception as error:
        log("wake lock release failed: %r" % (error,))


def save_to_downloads(source):
    """Copy a finished file into Download/ through MediaStore (no permission)."""
    if _context is None:
        raise OSError("Android context is not ready")
    ContentValues = _autoclass("android.content.ContentValues")
    Downloads = _autoclass("android.provider.MediaStore$Downloads")
    resolver = _context.getContentResolver()
    values = ContentValues()
    values.put("_display_name", source.name)
    values.put("mime_type", MIME.get(source.suffix.lower())
               or mimetypes.guess_type(source.name)[0] or "application/octet-stream")
    values.put("relative_path", "Download/%s/" % config.DOWNLOAD_FOLDER)
    values.put("is_pending", "1")
    uri = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise OSError("Android could not create a file in Downloads")
    try:
        descriptor = resolver.openFileDescriptor(uri, "w")
        if descriptor is None:
            raise OSError("Android could not open the Downloads file")
        with os.fdopen(descriptor.detachFd(), "wb") as target, source.open("rb") as stream:
            shutil.copyfileobj(stream, target, 1024 * 1024)
        values.clear()
        values.put("is_pending", "0")
        if resolver.update(uri, values, None, None) != 1:
            raise OSError("Android could not finish publishing the download")
    except Exception:
        resolver.delete(uri, None, None)
        raise
