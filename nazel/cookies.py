"""The optional cookies.txt the user pastes for sites that want a login."""
import os
import time
from urllib.parse import urlsplit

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


def header_for(url):
    """The Cookie header this URL earns from the pasted jar, or "".

    Matched by domain, so a media file served from another host gets nothing:
    a session cookie is not something to hand to a CDN.
    """
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""
    if not host:
        return ""
    try:
        text = files.read_private(COOKIE_FILE) or ""
    except OSError:
        return ""
    now = time.time()
    pairs = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("# ") or line.startswith("#Netscape"):
            continue
        fields = line.strip("\r\n").split("\t")
        if len(fields) < 7:
            continue
        domain, _, _, _secure, expires, name, value = fields[:7]
        domain = domain.replace("#HttpOnly_", "").lstrip(".").lower()
        if not domain or not (host == domain or host.endswith("." + domain)):
            continue
        if expires.strip().isdigit() and int(expires) and int(expires) < now:
            continue
        pairs.append("%s=%s" % (name, value))
    return "; ".join(pairs)


def with_cookies(headers, url):
    """These headers plus the jar's cookies for that URL, when it has any."""
    merged = dict(headers or {})
    cookie = header_for(url)
    if cookie:
        merged["Cookie"] = cookie
    return merged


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
