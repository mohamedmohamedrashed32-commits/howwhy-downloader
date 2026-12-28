"""Logging to stderr, which p4a forwards to logcat, and to a small local file."""
import sys

from . import config

LOG_NAME = "nazel.log"
MAX_LOG_BYTES = 256 * 1024


def log(text):
    line = str(text).rstrip() + "\n"
    try:
        sys.stderr.write(line)
        sys.stderr.flush()
    except (OSError, ValueError, AttributeError):
        pass
    try:
        path = config.files_dir() / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a"
        if path.is_file() and path.stat().st_size > MAX_LOG_BYTES:
            mode = "w"
        with path.open(mode, encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass
