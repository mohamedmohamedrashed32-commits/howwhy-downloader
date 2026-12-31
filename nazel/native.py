"""Native byte transfer: Java moves the bytes, Python only watches the counters.

The extractor still runs in Python (yt-dlp decides what the qualities are), but
the transfer itself is the platform's own HTTP stack: a ranged resume, and four
parallel range connections for a large file. Python polls twice a second for the
job row, the notification and the pause/cancel buttons, so nothing in the hot
path crosses the bridge per chunk.
"""
import threading
import time

from . import config
from .logs import log

POLL_SECONDS = 0.2
USER_AGENT = ("Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")


def available():
    return bool(config.IS_ANDROID)


def _autoclass(name):
    from jnius import autoclass

    return autoclass(name)


def download(url, target, headers=None, progress=None, control=None):
    """Download `url` into `target` with the native transfer.

    `progress(downloaded, total)` is called while it runs, `control` is the same
    {"pause": bool, "cancel": bool} dict the queue already uses.
    """
    from jnius import PythonJavaClass, java_method  # noqa: F401  (imported for side effects)

    Downloader = _autoclass("com.nazel.downloader.NativeDownloader")
    job = Downloader()
    headers = headers or {}
    user_agent = headers.get("User-Agent") or headers.get("user-agent") or USER_AGENT
    referer = headers.get("Referer") or headers.get("referer") or ""
    outcome = {"ok": False, "error": ""}

    def run():
        try:
            outcome["ok"] = bool(job.start(str(url), str(target), user_agent, referer))
        except Exception as error:  # pragma: no cover - bridge failure
            outcome["error"] = "%s: %s" % (type(error).__name__, error)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    while worker.is_alive():
        control = control or {}
        if control.get("cancel"):
            job.cancel()
        elif control.get("pause"):
            job.pause()
        else:
            job.resume()
        if progress is not None:
            try:
                progress(int(job.bytes()), int(job.total()))
            except Exception as error:
                log("native progress callback failed: %r" % (error,))
        time.sleep(POLL_SECONDS)
    worker.join()

    if outcome["error"]:
        raise OSError(outcome["error"])
    if control and control.get("cancel"):
        raise OSError("اتلغى التحميل")
    if control and control.get("pause"):
        raise OSError("اتوقف مؤقتًا")
    if not outcome["ok"]:
        message = ""
        try:
            message = str(job.error() or "")
        except Exception:
            message = ""
        raise OSError(message or "التحميل ماكملش")
    if progress is not None:
        try:
            progress(int(job.bytes()), int(job.total()))
        except Exception:
            pass
    return target
