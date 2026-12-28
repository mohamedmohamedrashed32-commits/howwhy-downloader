"""The optional cookies.txt the user pastes for sites that want a login."""
import os

from . import config, files

COOKIE_FILE = "cookies.txt"


def path():
    return config.files_dir() / COOKIE_FILE


def count(text):
    """Count Netscape cookie rows. "#HttpOnly_" lines are cookies, not comments."""
    total = 0
    for line in (text or "").splitlines():
        line = line.strip("\r\n ")
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        if len(line.split("\t")) >= 7:
            total += 1
    return total


def refresh(state):
    total = count(files.read_private(COOKIE_FILE))
    status = "كوكيز محفوظة: %d" % total if total else "مفيش كوكيز"
    state.update(cookie_count=total, cookie_status=status)
    return total


def save(state, text):
    text = (text or "").replace("\r\n", "\n")
    if not count(text):
        state.say("مفيش كوكيز صالحة في النص", bad=True)
        return False
    if not text.startswith(("# Netscape", "# HTTP Cookie File")):
        text = "# Netscape HTTP Cookie File\n" + text  # yt-dlp requires the header
    try:
        files.write_private(COOKIE_FILE, text.rstrip("\n") + "\n")
        os.chmod(path(), 0o600)
    except OSError:
        state.say("مش قادر أحفظ الكوكيز", bad=True)
        return False
    refresh(state)
    state.say("الكوكيز اتسجلت، جرب تاني")
    return True


def clear(state):
    try:
        path().unlink(missing_ok=True)
    except OSError:
        state.say("مش قادر أمسح الكوكيز", bad=True)
        return False
    refresh(state)
    state.say("الكوكيز اتمسحت")
    return True
