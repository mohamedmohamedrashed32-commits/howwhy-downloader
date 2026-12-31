"""Open a published download so the page's own player can stream it."""
import os
from pathlib import Path

from . import android, config


def open_stream(record):
    """Return (readable file object, size in bytes) or raise OSError."""
    if config.IS_ANDROID:
        descriptor = android.open_download_stream(record.get("uri", ""))
        size = os.fstat(descriptor).st_size
        return os.fdopen(descriptor, "rb"), size
    path = Path(record.get("path", ""))
    if not path.is_file():
        raise OSError("الملف مش موجود")
    return path.open("rb"), path.stat().st_size
