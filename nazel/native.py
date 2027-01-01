"""Native byte transfer: Java moves the bytes, Python only watches the counters.

The extractor still runs in Python (yt-dlp decides what the qualities are), but
the transfer itself is the platform's own HTTP stack: a ranged resume, and four
parallel range connections for a large file. Python polls twice a second for the
job row, the notification and the pause/cancel buttons, so nothing in the hot
path crosses the bridge per chunk.
"""
import threading
import time

from . import android, config
from .transfer import CancelRequested, PauseRequested
from .logs import log, log_exception

POLL_SECONDS = 0.2
USER_AGENT = ("Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")


def available():
    return bool(config.IS_ANDROID)


def download(url, target, headers=None, progress=None, control=None, state_path=None):
    """Download `url` into `target` with the native transfer.

    `progress(downloaded, total)` is called while it runs, `control` is the same
    {"pause": bool, "cancel": bool} dict the queue already uses.
    """
    try:
        # Through the app's own loader, because this runs on a queue worker and
        # JNI's plain FindClass cannot see classes.dex from there.
        job = android.app_instance("com.nazel.downloader.NativeDownloader")
    except Exception as error:
        log_exception("native downloader class unavailable", error)
        raise OSError("%s: %s" % (type(error).__name__, error))
    headers = headers or {}
    user_agent = headers.get("User-Agent") or headers.get("user-agent") or USER_AGENT
    referer = headers.get("Referer") or headers.get("referer") or ""
    # The page's own cookies: the native transfer asked the server for the same
    # bytes the page would have, and without them a login-only host answers 403.
    cookie = headers.get("Cookie") or headers.get("cookie") or ""
    outcome = {"ok": False, "error": ""}

    def run():
        try:
            outcome["ok"] = bool(job.start(str(url), str(target), user_agent, referer,
                                           cookie, str(state_path or "")))
        except Exception as error:  # pragma: no cover - bridge failure
            outcome["error"] = "%s: %s" % (type(error).__name__, error)
        finally:
            # This thread touched Java; ART aborts the process if it exits attached.
            android.detach_thread()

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
        raise CancelRequested()
    if control and control.get("pause"):
        raise PauseRequested()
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
