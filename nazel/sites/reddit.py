"""Reddit: a post's own .json view carries the video URL, no page scraping.

Reddit serves video and audio as separate DASH streams, and yt-dlp is good at
that; this module exists for the case that matters more here - the direct MP4
that Reddit itself publishes as `fallback_url`, which needs no extraction at
all and can go straight to the native transfer.
"""

import json
from urllib.request import Request, urlopen
from .. import cookies

DOMAINS = ("reddit.com", "redd.it", "v.redd.it")
FAILURE_HINT = "ريديت أحيانا بيقفل البوست على الزوار. جرّب تفتح اللينك في المتصفح الأول."
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept": "application/json",
}
TIMEOUT = 15
MAX_PAGE_BYTES = 3 * 1024 * 1024


def json_url(url):
    """The .json view of the same post, or "" when the link is not a post."""
    text = str(url or "").split("?")[0].split("#")[0].rstrip("/")
    if "reddit.com" not in text and "redd.it" not in text:
        return ""
    if not text.endswith(".json"):
        text += ".json"
    return text


def _get(url):
    request = Request(url, headers=cookies.with_cookies(HEADERS, url))
    with urlopen(request, timeout=TIMEOUT) as response:
        return response.read(MAX_PAGE_BYTES).decode("utf-8", "replace")


def _post(payload):
    """The first submission in a listing, whichever shape Reddit answered with."""
    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            children = (item.get("data") or {}).get("children")
            if children:
                for child in children:
                    data = child.get("data") or {}
                    if data.get("id"):
                        return data
    if isinstance(payload, dict):
        children = (payload.get("data") or {}).get("children")
        if children:
            return (children[0].get("data") or {})
        if payload.get("id"):
            return payload
    return {}


def extract(url, opener=None):
    """Return {id, title, formats} for a post with a direct MP4, else None."""
    target = json_url(url)
    if not target:
        return None
    opener = opener or _get
    try:
        payload = json.loads(opener(target))
    except Exception:
        return None
    post = _post(payload)
    if not post:
        return None
    media = post.get("secure_media") or post.get("media") or {}
    video = (media or {}).get("reddit_video") or {}
    source = video.get("fallback_url") or ""
    if not source:
        return None
    if not video.get("is_gif"):
        # Reddit's fallback_url is the video track on its own; the sound lives in
        # a separate DASH stream. Taking it here would save a silent video, so
        # leave the post to yt-dlp, which fetches both and joins them.
        return None
    height = int(video.get("height") or 0)
    label = "%dp" % height if height else "sd"
    formats = [{
        "format_id": "reddit-%s" % label,
        "ext": "mp4" if source.split("?")[0].endswith(".mp4") else "m3u8",
        "url": source,
        "http_headers": dict(HEADERS),
        "vcodec": "h264", "acodec": "aac",
        "height": height,
        "filesize": video.get("size"),
        "protocol": "https",
    }]
    return {"id": str(post.get("id") or ""), "title": str(post.get("title") or ""),
            "duration": int(video.get("duration") or 0), "formats": formats}
