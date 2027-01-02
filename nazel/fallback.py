"""A second, dependency-free extraction path, used only when yt-dlp fails.

Nothing here is imported at startup: the module is loaded the first time a scan
or a download actually needs it, so it costs no launch time and no APK bytes
beyond its own text.

The path is deliberately simple. It reads the page the user pasted, pulls the
video URLs the page itself advertises (Open Graph, JSON-LD, a plain <video>
tag), and downloads one of them directly with a ranged HTTP request. That
covers pages yt-dlp's extractors refuse or have not caught up with, and it
gives the queue a real resumable transfer instead of a second failure.
"""
import hashlib
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from . import cookies
from .logs import log
from .transfer import probe_size

USER_AGENT = ("Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")
MAX_PAGE_BYTES = 3 * 1024 * 1024
TIMEOUT = 10
CHUNK = 64 * 1024
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "ar,en;q=0.8",
           # A gzipped body would make a complete file look short, and the size
           # we compare against is the identity length.
           "Accept-Encoding": "identity"}

TITLE = re.compile(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']{1,300})', re.I)
TITLE_ALT = re.compile(r"<title[^>]*>([^<]{1,300})</title>", re.I)
VIDEO_TAGS = (
    re.compile(r'<meta[^>]+property=["\']og:video(?::secure_url|:url)?["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r'"contentUrl"\s*:\s*"([^"]+)"', re.I),
    re.compile(r'<video[^>]+src=["\']([^"\']+)', re.I),
    re.compile(r'<source[^>]+src=["\']([^"\']+)', re.I),
    # TikTok and Instagram carry their streams in page JSON.
    re.compile(r'"(?:playAddr|downloadAddr)"\s*:\s*"([^"]+)"'),
    # Facebook names the same thing differently in its own page JSON.
    re.compile(r'"(?:playable_url|playable_url_quality_hd|browser_native_hd_url|browser_native_sd_url)"\s*:\s*"([^"]+)"'),
    re.compile(r'"(?:hd_src|sd_src)"\s*:\s*"([^"]+)"'),
)
CONTAINERS = (
    # A playlist is not a file: the app has no segment downloader on this path,
    # so it must not be offered as a video the transfer could only fetch as text.
    (".m3u8", "m3u8"), (".mpd", "mpd"),
    (".mp4", "mp4"), (".m4v", "mp4"), (".webm", "webm"),
    (".mkv", "mkv"), (".mov", "mov"), (".m4a", "m4a"), (".mp3", "mp3"),
    (".ogg", "ogg"), (".opus", "opus"), (".aac", "aac"), (".ts", "ts"),
)


def _unescape(value):
    return (value.replace("\\/", "/").replace("\\u0026", "&")
                 .replace("&amp;", "&").strip())


def _container(url):
    path = url.split("?", 1)[0].lower()
    for suffix, name in CONTAINERS:
        if path.endswith(suffix):
            return name
    return "mp4"


def fetch_page(url, timeout=TIMEOUT):
    request = urllib.request.Request(url, headers=cookies.with_cookies(HEADERS, url))
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(MAX_PAGE_BYTES)
        charset = response.headers.get_content_charset() or "utf-8"
    return body.decode(charset, "replace")


def candidates(page):
    """Every media URL the page advertises, de-duplicated, in page order."""
    found, seen = [], set()
    for pattern in VIDEO_TAGS:
        for match in pattern.finditer(page):
            url = _unescape(match.group(1))
            if not url.lower().startswith(("http://", "https://")):
                continue
            if url in seen:
                continue
            seen.add(url)
            found.append(url)
    return found


def head_size(url, timeout=TIMEOUT):
    """The file's size, from a one-byte range request rather than HEAD.

    HEAD is what this used to do, and plenty of media CDNs answer it with no
    Content-Length, so the row said the size was unknown for a file whose size
    the server would have given for one byte.
    """
    return probe_size(url, HEADERS, timeout)


def search(url, timeout=TIMEOUT):
    """Return an info dict shaped like yt-dlp's, or raise when nothing is found."""
    page = fetch_page(url, timeout)
    match = TITLE.search(page) or TITLE_ALT.search(page)
    title = _unescape(match.group(1)) if match else ""
    formats, seen, playlists = [], set(), 0
    for candidate in candidates(page):
        format_id = "direct-" + hashlib.sha1(candidate.encode("utf-8")).hexdigest()[:10]
        if format_id in seen:
            continue
        seen.add(format_id)
        if _container(candidate) in ("m3u8", "mpd"):
            playlists += 1
            continue
        formats.append({
            "format_id": format_id,
            "ext": _container(candidate),
            "protocol": "https",
            "url": candidate,
            "vcodec": None,
            "acodec": None,
            "height": 0,
            "filesize": head_size(candidate, timeout),
            "http_headers": cookies.with_cookies(HEADERS, candidate),
        })
    if playlists:
        log("fallback: %d playlist URL(s) skipped, no segment downloader here" % playlists)
    if not formats:
        raise OSError("مفيش ملف فيديو ظاهر في الصفحة دي")
    return {"id": hashlib.sha1(url.encode("utf-8")).hexdigest()[:11], "title": title,
            "formats": formats, "extractor": "fallback", "duration": 0}


def download(url, target, headers=None, progress=None, timeout=TIMEOUT):
    """Fetch one media URL into `target`, resuming a leftover .part file."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    request = urllib.request.Request(url, headers=cookies.with_cookies(headers or HEADERS, url))
    if start:
        request.add_header("Range", "bytes=%d-" % start)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        if error.code == 416 and start:
            # The .part already holds the whole file and never got renamed, so a
            # range past its end can never be satisfied: start again from nothing
            # instead of failing this and every later attempt.
            try:
                part.unlink()
            except OSError:
                pass
            return download(url, target, headers, progress, timeout)
        raise
    with response:
        resumed = bool(start and getattr(response, "status", 200) == 206)
        range_total = 0
        if resumed:
            content_range = response.headers.get("Content-Range") or ""
            match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range.strip(), re.I)
            if match:
                range_start = int(match.group(1))
                if range_start != start:
                    raise OSError("السيرفر رجّع نطاق غلط عند الاستكمال")
                if match.group(3) != "*":
                    range_total = int(match.group(3))
            else:
                # Part of the file with no range to place it: writing it from
                # zero would publish a file with its beginning missing.
                part.unlink(missing_ok=True)
                raise OSError("السيرفر رجّع نطاق غلط عند الاستكمال")
        if not resumed:
            start = 0
        content_length = response.headers.get("Content-Length")
        if range_total:
            total = range_total
        elif content_length:
            total = int(content_length) + start
        else:
            total = 0
        chunked = "chunked" in (response.headers.get("Transfer-Encoding") or "").lower()
        if not total and not chunked:
            # Without a length or chunk framing, a cut connection looks exactly
            # like the end of the file; ask for the size separately.
            total = probe_size(url, headers or HEADERS, timeout)
            if not total:
                raise OSError("السيرفر ماقالش حجم الملف، فمقدرتش أتأكد إنه كامل")
        done = start
        with part.open("ab" if resumed else "wb") as stream:
            while True:
                block = response.read(CHUNK)
                if not block:
                    break
                stream.write(block)
                done += len(block)
                if progress is not None:
                    progress(done, total)
    if total and done < total:
        # The server promised `total` and closed early. The .part stays so the
        # next attempt resumes instead of starting over, and the caller sees a
        # failure rather than a short file published as a finished download.
        raise OSError("الملف نزل ناقص (%d من %d بايت) ومحفوظ عشان تكمّل" % (done, total))
    part.replace(target)
    return target
