"""Logging: stderr for logcat, and a rolling file the user can export in one tap.

Every line carries a timestamp and the thread it came from, so a report shows
which part of the app spoke. The file rolls at a fixed size and keeps one
previous generation, so it survives restarts without growing without bound.
"""
import sys
import threading
import time
import traceback

from . import config

LOG_NAME = "nazel.log"
PREVIOUS_NAME = "nazel.log.1"
MAX_LOG_BYTES = 512 * 1024
TAIL_LINES = 1500
_LOCK = threading.Lock()


def _stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _write(line):
    path = config.files_dir() / LOG_NAME
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            if path.is_file() and path.stat().st_size + len(line.encode("utf-8")) > MAX_LOG_BYTES:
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
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        pass


def log(text):
    line = "%s [%s] %s\n" % (_stamp(), threading.current_thread().name[:16], str(text).rstrip())
    try:
        sys.stderr.write(line)
        sys.stderr.flush()
    except (OSError, ValueError, AttributeError):
        pass
    _write(line)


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
    lines = ["jobs: %d" % len(jobs)]
    for job in jobs:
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
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
