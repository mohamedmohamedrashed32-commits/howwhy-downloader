"""Logging: stderr for logcat, and a rolling file the user can export in one tap.

Every line carries a timestamp and the thread it came from, so a report shows
which part of the app spoke. The file rolls at a fixed size and keeps one
previous generation, so it survives restarts without growing without bound.
"""
import re
import sys
import threading
import time
import traceback

try:  # Android has fcntl; the import guard keeps the module portable for tests.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

from . import config

LOG_NAME = "nazel.log"
PREVIOUS_NAME = "nazel.log.1"
LOCK_NAME = "nazel.log.lock"
MAX_LOG_BYTES = 512 * 1024
TAIL_LINES = 1500
REPORT_KEEP = 3
JOBS_IN_REPORT = 20
_LOCK = threading.Lock()

# A signed media URL carries sig, token and the caller's IP in its query string.
# The log is exportable and shareable, so the query goes and the path stays.
URL_QUERY = re.compile(r"(https?://[^\s?]+)\?\S+", re.IGNORECASE)
# A video id names the thing that failed and carries nothing secret, so it
# is the one query value kept: everything else in a query can be a signature.
VIDEO_ID = re.compile(r"[?&]v=([A-Za-z0-9_-]{6,20})(?![A-Za-z0-9_-])")


def _redact_url(match):
    video = VIDEO_ID.search(match.group(0))
    return match.group(1) + ("?v=" + video.group(1) if video else "?…")


def redact(text):
    return URL_QUERY.sub(_redact_url, str(text))


def _stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _rotate(path, incoming_bytes):
    if not path.is_file() or path.stat().st_size + incoming_bytes <= MAX_LOG_BYTES:
        return
    previous = path.with_name(PREVIOUS_NAME)
    try:
        if previous.exists():
            previous.unlink()
        path.replace(previous)
    except OSError:
        try:
            path.unlink()
        except OSError:
            pass


def _cross_process_lock(directory):
    """One writer at a time across the activity and service processes.

    The thread lock only orders threads inside one interpreter; both processes
    append to the same file, so rotation in one could drop the other's lines.
    """
    if fcntl is None:
        return None
    try:
        guard = (directory / LOCK_NAME).open("a")
    except OSError:
        return None
    try:
        fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
    except OSError:
        guard.close()
        return None
    return guard


def _release(guard):
    if guard is None:
        return
    try:
        fcntl.flock(guard.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        guard.close()
    except OSError:
        pass


def _write(line):
    path = config.files_dir() / LOG_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            guard = _cross_process_lock(path.parent)
            try:
                _rotate(path, len(line.encode("utf-8")))
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            finally:
                _release(guard)
    except OSError:
        pass


def log(text):
    line = "%s [%s] %s\n" % (_stamp(), threading.current_thread().name[:16],
                             redact(text).rstrip())
    try:
        sys.stderr.write(line)
        sys.stderr.flush()
    except (OSError, ValueError, AttributeError):
        pass
    _write(line)


class MediaLogger:
    """yt-dlp's logger.

    A bare logging.Logger has no handler here, so every yt-dlp warning and error
    was dropped instead of reaching the file, and those are the messages that say
    why a page gave back a thin format list. Progress chatter stays out.
    """

    def _emit(self, label, message, args):
        try:
            text = (message % args) if args else str(message)
        except (TypeError, ValueError):
            text = "%s %s" % (message, args)
        log("%s: %s" % (label, text))

    def debug(self, message, *args, **kwargs):
        pass

    def info(self, message, *args, **kwargs):
        pass

    def warning(self, message, *args, **kwargs):
        self._emit("yt-dlp warning", message, args)

    def error(self, message, *args, **kwargs):
        self._emit("yt-dlp error", message, args)

    def critical(self, message, *args, **kwargs):
        self._emit("yt-dlp error", message, args)


def log_exception(text, error=None):
    """Log a failure together with its traceback."""
    if error is None:
        detail = traceback.format_exc()
    else:
        detail = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    log("%s\n%s" % (str(text).rstrip(), detail.rstrip()))


def tail(limit=TAIL_LINES):
    """The newest lines, previous generation first, capped for a report."""
    lines = []
    for name in (PREVIOUS_NAME, LOG_NAME):
        try:
            text = (config.files_dir() / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines.extend(text.splitlines())
    return lines[-limit:]


def _settings_lines():
    try:
        from . import settings
        values = settings.get()
        cookies_on = "yes" if (config.files_dir() / "cookies.txt").is_file() else "no"
        return ["max_workers: %s" % values.get("max_workers"),
                "download_folder: %s" % values.get("download_folder"),
                "cookies: %s" % cookies_on]
    except Exception as error:
        return ["settings: unavailable (%r)" % (error,)]


def _job_lines(engine):
    if engine is None:
        return ["jobs: none"]
    try:
        jobs = engine.job_store.list()
    except Exception as error:
        return ["jobs: unavailable (%r)" % (error,)]
    if not jobs:
        return ["jobs: none"]
    shown = jobs[-JOBS_IN_REPORT:]
    lines = ["jobs: %d (newest %d shown)" % (len(jobs), len(shown))]
    for job in shown:
        lines.append("  %s %s/%s %s%% %sB %s %s" % (
            job.get("id"), job.get("state"), job.get("phase"),
            job.get("percent"), job.get("bytes"),
            job.get("format_id") or "", str(job.get("url") or "")[:120]))
        error = str(job.get("error") or "").strip()
        if error:
            lines.append("    error: %s" % error[:400])
    return lines


def export_bundle(engine=None, extra=None):
    """Write one text file with what is needed to diagnose a failure."""
    from . import __version__

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    lines = ["Nazel %s - report %s" % (__version__, stamp), "=" * 46]
    try:
        from . import android
        lines.extend(android.device_summary())
    except Exception as error:
        lines.append("device: unavailable (%r)" % (error,))
    try:
        import yt_dlp
        lines.append("yt-dlp: %s" % getattr(yt_dlp.version, "__version__", "?"))
    except Exception as error:
        lines.append("yt-dlp: unavailable (%r)" % (error,))
    lines.extend(_settings_lines())
    lines.extend(_job_lines(engine))
    if extra:
        lines.extend(str(item) for item in extra)
    lines.append("-" * 46)
    lines.append("log:")
    lines.extend(tail())
    path = config.files_dir() / ("nazel-report-%s.txt" % stamp)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The report is what gets shared, so the job URLs in it are redacted too.
    path.write_text(redact("\n".join(lines)) + "\n", encoding="utf-8")
    _prune_reports(path.parent)
    return path


def clear():
    """Empty the log, its previous generation and every exported report."""
    folder = config.files_dir()
    removed = 0
    for name in (LOG_NAME, PREVIOUS_NAME):
        try:
            (folder / name).unlink()
            removed += 1
        except OSError:
            pass
    for path in folder.glob("nazel-report-*.txt"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _prune_reports(directory, keep=REPORT_KEEP):
    """Every export used to stay on the phone forever; keep the newest few."""
    try:
        paths = sorted(directory.glob("nazel-report-*.txt"))
    except OSError:
        return
    for old in paths[:-keep] if len(paths) > keep else []:
        try:
            old.unlink()
        except OSError:
            pass
