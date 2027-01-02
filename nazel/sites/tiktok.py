"""TikTok: the universal data block on the page carries the playable address.

Captures ephemeral session cookies from the page response automatically so CDN
downloads succeed without requiring the user to paste manual cookies.
"""

import http.cookiejar
import json
import re
from urllib.request import HTTPCookieProcessor, Request, build_opener

from .. import cookies

DOMAINS = ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")
FAILURE_HINT = "تيك توك رفض الطلب مؤقتاً. جرّب إعادة المحاولة بعد ثوانٍ."
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.tiktok.com/",
    "Origin": "https://www.tiktok.com",
}
TIMEOUT = 15
MAX_PAGE_BYTES = 3 * 1024 * 1024

DATA_BLOCK = re.compile(
    r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)


def _fetch_with_cookies(url):
    """Fetch page HTML and return (html, cookie_header) using a fresh session jar."""
    jar = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    request = Request(url, headers=cookies.with_cookies(HEADERS, url))
    with opener.open(request, timeout=TIMEOUT) as response:
        html = response.read(MAX_PAGE_BYTES).decode("utf-8", "replace")
    session_cookies = "; ".join("%s=%s" % (c.name, c.value) for c in jar)
    existing = cookies.with_cookies({}, url).get("Cookie", "")
    if existing and session_cookies:
        combined = existing + "; " + session_cookies
    else:
        combined = session_cookies or existing
    return html, combined


def _get(url):
    html, _ = _fetch_with_cookies(url)
    return html


def _walk(node, keys):
    """Depth-first search for the first dict that has every key."""
    if isinstance(node, dict):
        if all(key in node for key in keys):
            return node
        for value in node.values():
            found = _walk(value, keys)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _walk(item, keys)
            if found is not None:
                return found
    return None


def _item_struct(html):
    """The video's own record from the page's universal data block, or {}."""
    match = DATA_BLOCK.search(html)
    if match is None:
        return {}
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return {}
    item = _walk(data, ("itemInfo",)) or {}
    return (item.get("itemInfo") or {}).get("itemStruct") or {}


def formats_from_html(html, cookie_header=""):
    """The play addresses the page's universal data block offers."""
    return _formats(_item_struct(html), cookie_header=cookie_header)


def _formats(info, cookie_header=""):
    video = info.get("video") or {}
    candidates = []
    if video.get("playAddr"):
        candidates.append((video["playAddr"], int(video.get("height") or 0), 0))
    for entry in video.get("bitrateInfo") or []:
        entry = entry or {}
        address = (entry.get("PlayAddr") or {}).get("UrlList") or []
        gear = entry.get("GearName") or ""
        height = 0
        if "1080" in gear:
            height = 1080
        elif "720" in gear:
            height = 720
        elif "540" in gear:
            height = 540
        bitrate = int(entry.get("Bitrate") or 0)
        for url in address:
            candidates.append((url, height, bitrate))
    media_headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Referer": "https://www.tiktok.com/",
        "Origin": "https://www.tiktok.com",
        "Accept": "*/*",
        "Accept-Language": HEADERS["Accept-Language"],
    }
    if cookie_header:
        media_headers["Cookie"] = cookie_header
    formats = []
    seen = set()
    for url, height, bitrate in candidates:
        if not str(url).startswith("http") or url in seen:
            continue
        seen.add(url)
        label = "%dp" % height if height else ("%dkbps" % (bitrate // 1000) if bitrate else "sd")
        formats.append({
            "format_id": "tiktok-%s-%d" % (label, len(formats) + 1),
            "ext": "mp4", "url": url, "http_headers": dict(media_headers),
            "vcodec": "h264", "acodec": "aac",
            "height": height, "tbr": (bitrate / 1000.0) if bitrate else None,
            "protocol": "https",
        })
    return formats


def extract(url, opener=None):
    cookie_header = ""
    try:
        if opener is None:
            html, cookie_header = _fetch_with_cookies(url)
        else:
            html = opener(url)
    except Exception:
        return None
    info = _item_struct(html)
    formats = _formats(info, cookie_header=cookie_header)
    if not formats:
        return None
    title = " ".join(str(info.get("desc") or "").split())[:120]
    duration = int(((info.get("video") or {}).get("duration")) or 0)
    return {"id": str(info.get("id") or ""), "title": title, "duration": duration, "formats": formats}
