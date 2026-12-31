"""Facebook: the page JSON carries the MP4 URLs, no JavaScript needed.

The HTML a phone gets contains the video's own fields as JSON: playable_url,
playable_url_quality_hd, and the browser_native_hd_url / browser_native_sd_url
pair. Those are plain MP4 links, so a Facebook video can be taken without a JS
runtime - unlike YouTube, whose URLs are behind a challenge.
"""
import json
import re

DOMAINS = ("facebook.com", "fb.watch", "fb.com")
FAILURE_HINT = "فيسبوك غالبا محتاج كوكيز. افتح كوكيز والصق الملف وجرب تاني"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 20

QUALITY_KEYS = (
    ("browser_native_hd_url", "hd"),
    ("playable_url_quality_hd", "hd"),
    ("browser_native_sd_url", "sd"),
    ("playable_url", "sd"),
    ("hd_src", "hd"),
    ("sd_src", "sd"),
)


def _get(url):
    from urllib.request import Request, urlopen
    request = Request(url, headers=HEADERS)
    with urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


def _unquote(raw):
    """The page escapes these URLs as JSON strings."""
    try:
        return json.loads('"%s"' % raw)
    except ValueError:
        return raw.replace("\\/", "/")


def formats_from_html(html):
    """Every distinct MP4 the page offers, best first, in page order."""
    found = []
    seen = set()
    for key, quality in QUALITY_KEYS:
        pattern = re.compile(r'"%s"\s*:\s*"([^"]+)"' % re.escape(key))
        for match in pattern.finditer(html):
            url = _unquote(match.group(1))
            if not url.startswith("http") or url in seen:
                continue
            seen.add(url)
            found.append({
                "format_id": "facebook-%s-%d" % (quality, len(found) + 1),
                "ext": "mp4", "url": url, "http_headers": dict(HEADERS),
                "vcodec": "h264", "acodec": "aac",
                "height": 720 if quality == "hd" else 360,
                "protocol": "https",
            })
    return found


def extract(url, opener=None):
    opener = opener or _get
    try:
        html = opener(url)
    except Exception:
        return None
    formats = formats_from_html(html)
    if not formats:
        return None
    title = ""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    if match:
        title = " ".join(match.group(1).split())[:120]
    return {"id": "", "title": title, "formats": formats}
