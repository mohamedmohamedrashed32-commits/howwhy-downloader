"""One transfer: the repair rules, the container sniffing and the naming.

Everything here is a pure decision about bytes and error text, with no queue and
no state, so it can be read and tested on its own. The engine calls into it.
"""
import logging
import re
import urllib.request
from pathlib import Path

from . import cookies as _cookies  # noqa: F401  (installs the safe redirect rule)
from .logs import log

PARTIAL_SUFFIXES = {".part", ".ytdl", ".tmp"}


class PauseRequested(Exception):
    pass


class CancelRequested(Exception):
    pass


ANSI = re.compile(r"\x1b\[[0-9;]*m")
DETAIL_LIMIT = 170


SIZE_TIMEOUT = 4
CONTENT_RANGE = re.compile(r"/(\d+)\s*$")


def probe_size(url, headers=None, timeout=SIZE_TIMEOUT):
    """The file's size from the server, or 0 when it will not say.

    A one-byte Range request, because plenty of media CDNs answer HEAD with no
    Content-Length at all and would leave the row saying the size is unknown.
    """
    if not url:
        return 0
    request = urllib.request.Request(str(url), headers=dict(headers or {}))
    request.add_header("Range", "bytes=0-0")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            match = CONTENT_RANGE.search(response.headers.get("Content-Range") or "")
            if match:
                return int(match.group(1))
            if getattr(response, "status", 200) == 206:
                return 0  # that length is the one byte asked for, not the file
            return int(response.headers.get("Content-Length") or 0)
    except Exception as error:
        log("size probe failed: %s" % (detail(error)[:120],))
        return 0


def detail(error):
    """The exception's own words, trimmed to something a screenshot can hold."""
    text = ANSI.sub("", str(error or ""))
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    chosen = next((line for line in lines if line.upper().startswith("ERROR:")), lines[-1])
    if chosen.upper().startswith("ERROR:"):
        chosen = chosen[len("ERROR:"):].strip()
    return chosen[:DETAIL_LIMIT]


# What a phone with no signal actually says. Python's is "[Errno -2] Name or
# service not known", Java's is "Unable to resolve host ...", and neither
# contains the word "dns", so the plain tokens missed every real case.
DNS_TOKENS = (
    "name or service not known", "nodename nor servname", "getaddrinfo",
    "name resolution", "no address associated", "unknown host",
    "unable to resolve host", "errno -2", "errno -3",
)


def short(error):
    """Arabic explanation plus the real cause; the raw trace stays in nazel.log.

    The cause is kept on purpose: a screenshot of the row has to say what broke,
    and a generic line hides exactly the thing that needs fixing.
    """
    cause = detail(error)
    raw = cause.lower()
    hint = ""
    if "429" in raw or "confirm you're not a bot" in raw or "sign in" in raw or "login" in raw:
        hint = "YouTube رفض الطلب. افتح الإعدادات والصق كوكيز حديثة."
    elif any(token in raw for token in DNS_TOKENS):
        hint = "مفيش اتصال بالإنترنت. راجع الشبكة وحاول تاني."
    elif any(token in raw for token in ("timed out", "timeout", "connection", "network", "temporary failure")):
        hint = "مشكلة في الاتصال بالإنترنت. راجع الشبكة وحاول تاني."
    elif "no space left" in raw or "enospc" in raw:
        hint = "مساحة الجهاز خلصت. امسح ملفات وحاول تاني."
    elif "javascript runtime" in raw or "js runtime" in raw:
        hint = "YouTube محتاج JavaScript runtime مش موجود في النسخة الحالية."
    elif "unknown url" in raw or "android.net.uri" in raw or "illegalargumentexception" in raw:
        hint = "الرابط المستلم مش صالح. انسخ رابط الفيديو وحاول تاني."
    if hint and cause:
        return "%s (%s)" % (hint, cause)
    if cause:
        return "حصل خطأ: " + cause
    return "حصل خطأ أثناء العملية. راجع الرابط وحاول تاني."


def check_control(control):
    if control.get("cancel"):
        raise CancelRequested()
    if control.get("pause"):
        raise PauseRequested()


def pretty_name(path, name):
    """Give the finished file the name the user saw on the page."""
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(name or "")).strip().lstrip(".")[:90]
    # File systems limit bytes, not characters: 90 emoji are over 255 bytes.
    clean = clean.encode("utf-8")[:180].decode("utf-8", "ignore").strip()
    if not clean:
        return path
    target, number = path.with_name(clean + path.suffix), 2
    while target.exists():
        target = path.with_name("%s (%d)%s" % (clean, number, path.suffix))
        number += 1
    path.replace(target)
    return target


def retryable(error):
    """A cut transfer is worth one more attempt; a refusal is not."""
    message = str(error).lower()
    return any(token in message for token in (
        "http error 403", "http error 404", "http error 416", "http error 429",
        "http 403", "http 404", "http 416", "http 429",
        "incompleteread", "connection reset", "connection aborted",
        "remote end closed", "timed out", "timeout", "unable to download",
        "incomplete read", "eof occurred", "broken pipe",
    ))


def expired_url(error):
    """True when the server refused the media URL itself, not the transfer."""
    text = str(error).lower()
    # Anchored on purpose: the raw exception text often contains the URL, so a
    # bare "403" would match a video id or a query string and turn an ordinary
    # retry into a full re-extraction.
    # Java's HttpURLConnection says "HTTP 403", yt-dlp says "HTTP Error 403":
    # both mean the media URL itself was refused, and both are checked.
    return any(token in text for token in
               ("http error 403", "http error 410", "http 403", "http 410",
                "403:", "410:", "forbidden", "unavailable for legal reasons"))


def sniff_container(head):
    """Name the container from its first bytes; "" when it is not media."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return ".mp4"
    if head[:4] == b"\x1aE\xdf\xa3":
        return ".webm"
    if len(head) > 376 and head[0] == 0x47 and head[188] == 0x47:
        return ".ts"
    if head[:4] == b"OggS":
        return ".ogg"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return ".mp3"
    if head[:4] == b"fLaC":
        return ".flac"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return ".wav"
    return ""


def ensure_media(path):
    """Keep whatever the site served, under its real container name.

    A stream that arrives as MPEG-TS or WebM is still a playable file, so it is
    saved as-is instead of being refused; only a file that is not media at all is
    rejected.
    """
    if path.stat().st_size < 1024:
        raise OSError("الملف المستلم صغير جدًا ومش فيديو صالح")
    with path.open("rb") as stream:
        head = stream.read(65536)
    detected = sniff_container(head)
    if not detected:
        raise OSError("الملف المستلم مش فيديو أو صوت صالح")
    suffix = path.suffix.lower()
    if detected == ".mp4" and suffix in (".mp4", ".m4a", ".mov"):
        return path
    if suffix == detected:
        return path
    target = path.with_suffix(detected)
    path.replace(target)
    return target
