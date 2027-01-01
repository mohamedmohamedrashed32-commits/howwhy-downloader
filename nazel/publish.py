"""Publishing: one finished file becomes one entry the user can open.

The transfer hands over a file inside the job folder; this turns it into a
Downloads entry through storage, registers it in the downloads registry, and
undoes that if the user cancelled while it was happening. Nothing here knows
about formats, extraction or progress.
"""
from pathlib import Path

from . import android, config, downloads, storage
from .logs import log
from .transfer import CancelRequested


def publish(output, kind, title, cancel_check=None):
    """Move `output` into Downloads and register it. Returns (target, record)."""
    target = storage.publish(output, kind)
    if cancel_check is not None and cancel_check():
        # The user cancelled while the file was being published: the entry has
        # to go as well, or the Downloads screen shows a file they refused.
        if config.IS_ANDROID:
            android.delete_content_uri(target.get("uri", ""))
        else:
            Path(target.get("path", "")).unlink(missing_ok=True)
        log("publish undone: cancelled during the copy")
        raise CancelRequested()
    record = downloads.add(str(title or "نازل"), target, kind)
    return target, record


def location_of(target):
    """What to tell the user: the folder and name, never a raw filesystem path."""
    return str(target.get("location") or target.get("display_name") or "Downloads/Nazel")
