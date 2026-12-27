"""Startup and crash logging. A failure must be visible, never swallowed."""

import sys
import tempfile
import traceback
from pathlib import Path

from .config import CRASH_FILE, STARTUP_FILE
from .storage import paths


def log_line(text):
    """Write a startup or bind failure to stderr (logcat), Log and a file."""
    try:
        sys.stderr.write(text.rstrip() + "\n")
        sys.stderr.flush()
    except Exception:
        pass
    try:
        from jnius import autoclass

        autoclass("android.util.Log").e("HowWhyDownloader", text)
    except Exception:
        pass
    try:
        folder = paths.app_files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / STARTUP_FILE).open("a", encoding="utf-8") as handle:
            handle.write(text.rstrip() + "\n")
    except Exception:
        pass


def write_crash(text):
    """Save a traceback where the user can find it, next to the downloads.

    Two destinations, tried independently: the app files directory first, then a
    MediaStore copy under Download/HowWhyDownloader.
    """
    from .storage.publish import publish_download

    payload = text[-8000:]
    try:
        folder = paths.app_files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / CRASH_FILE).write_text(payload, encoding="utf-8")
    except Exception:
        pass
    try:
        staging = Path(tempfile.mkdtemp(dir=paths.stage_dir())) / CRASH_FILE
        staging.write_text(payload, encoding="utf-8")
        publish_download(staging)
    except Exception:
        pass


def report_crash(text):
    write_crash(text)
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        pass


def excepthook(kind, value, tb):
    report_crash("".join(traceback.format_exception(kind, value, tb)))
    sys.__excepthook__(kind, value, tb)
