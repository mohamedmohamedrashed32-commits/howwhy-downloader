"""TikTok: the universal data block on the page carries the playable address."""

import json
import re
from .. import cookies

DOMAINS = ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")
FAILURE_HINT = "تيك توك بيرفض الطلبات من غير كوكيز أحيانا. جرّب تاني، ولو كرر الصق كوكيز."
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 20

DATA_BLOCK = re.compile(
    r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)


def _get(url):
    from urllib.request import Request, urlopen
    request = Request(url, headers=cookies.with_cookies(HEADERS, url))
    with urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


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


def formats_from_html(html):
    """The play addresses the page's universal data block offers."""
    match = DATA_BLOCK.search(html)
    if match is None:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    item = _walk(data, ("itemInfo",)) or {}
    info = (item.get("itemInfo") or {}).get("itemStruct") or {}
    video = info.get("video") or {}
    candidates = []
    if video.get("playAddr"):
        candidates.append((video["playAddr"], int(video.get("height") or 0), 0))
    for entry in video.get("bitrateInfo") or []:
        entry = entry or {}
        address = (entry.get("PlayAddr") or {}).get("UrlList") or []
        gear = entry.get("GearName") or ""
        height = 0
        if "720" in gear:
            height = 720
        elif "1080" in gear:
            height = 1080
        elif "540" in gear:
            height = 540
        bitrate = int(entry.get("Bitrate") or 0)
        for url in address:
            candidates.append((url, height, bitrate))
    formats = []
    seen = set()
    for url, height, bitrate in candidates:
        if not str(url).startswith("http") or url in seen:
            continue
        seen.add(url)
        label = "%dp" % height if height else ("%dkbps" % (bitrate // 1000) if bitrate else "sd")
        formats.append({
            "format_id": "tiktok-%s-%d" % (label, len(formats) + 1),
            "ext": "mp4", "url": url, "http_headers": dict(HEADERS),
            "vcodec": "h264", "acodec": "aac",
            "height": height, "tbr": (bitrate / 1000.0) if bitrate else None,
            "protocol": "https",
        })
    return formats


def extract(url, opener=None):
    opener = opener or _get
    try:
        html = opener(url)
    except Exception:
        return None
    formats = formats_from_html(html)
    if not formats:
        return None
    title, duration = "", 0
    match = DATA_BLOCK.search(html)
    if match:
        try:
            data = json.loads(match.group(1))
        except ValueError:
            data = {}
        item = _walk(data, ("itemInfo",)) or {}
        info = (item.get("itemInfo") or {}).get("itemStruct") or {}
        title = " ".join(str(info.get("desc") or "").split())[:120]
        duration = int(((info.get("video") or {}).get("duration")) or 0)
    return {"id": "", "title": title, "duration": duration, "formats": formats}
