"""Small helpers for the private files the two processes share."""
import os
import secrets
import tempfile

from . import config


def write_private(name, text):
    """Replace a private file atomically; a killed process never leaves half."""
    folder = config.files_dir()
    folder.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, folder / name)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_private(name):
    try:
        return (config.files_dir() / name).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def load_token():
    """The loopback secret: created once, then reused by both processes."""
    value = read_private("session.token").strip()
    if len(value) >= 16:
        return value
    value = secrets.token_urlsafe(24)
    write_private("session.token", value + "\n")
    return value
