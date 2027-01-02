"""The optional cookies.txt the user pastes for sites that want a login."""
import os
import time
import urllib.error
import urllib.request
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
        parsed = urlsplit(str(url or ""))
        host = (parsed.hostname or "").lower()
        scheme = (parsed.scheme or "").lower()
        req_path = parsed.path or "/"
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
        stripped = line.strip("\r\n ")
        if not stripped or (stripped.startswith("#") and not stripped.startswith("#HttpOnly_")):
            continue
        fields = line.strip("\r\n").split("\t")
        if len(fields) < 7:
            continue
        domain, subdomains, cookie_path, secure, expires, name, value = fields[:7]
        domain = domain.replace("#HttpOnly_", "").lstrip(".").lower()
        # Field 2 says whether sub-domains get it; FALSE is a host-only cookie.
        wide = subdomains.strip().upper() == "TRUE"
        if not domain or not (host == domain or (wide and host.endswith("." + domain))):
            continue
        if secure.strip().upper() == "TRUE" and scheme != "https":
            continue
        cookie_path = cookie_path.strip() or "/"
        # "/foo" covers "/foo" and "/foo/x", never "/foobar" (RFC 6265 5.1.4).
        if not (req_path == cookie_path
                or req_path.startswith(cookie_path.rstrip("/") + "/")):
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


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    """urllib copies every header to the next hop; a login must not travel so."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if old.scheme.lower() == "https" and new.scheme.lower() != "https":
            raise urllib.error.HTTPError(
                req.full_url, code, "redirect from https to http refused", headers, fp)
        made = super().redirect_request(req, fp, code, msg, headers, newurl)
        if made is not None and (old.hostname or "") != (new.hostname or ""):
            made.remove_header("Cookie")
            made.remove_header("Authorization")
            # The new host gets only what the jar itself says is its own.
            cookie = header_for(newurl)
            if cookie:
                made.add_header("Cookie", cookie)
        return made


# Every urlopen in the app (pages, sizes, the fallback transfer) goes through it.
urllib.request.install_opener(urllib.request.build_opener(SafeRedirect()))
