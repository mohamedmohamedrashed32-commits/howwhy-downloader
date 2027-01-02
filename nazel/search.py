"""Search inside the app: a query becomes links the user can pick from.

The results come from yt-dlp's own search extractor, so the app searches the
same source it downloads from, and a picked result goes through exactly the same
scan and download path as a pasted link.
"""
from . import extract
from .logs import MediaLogger, log, log_exception

MAX_RESULTS = 12


def _clean(entry):
    url = str(entry.get("webpage_url") or entry.get("url") or "")
    if not url.startswith("http"):
        return None
    title = " ".join(str(entry.get("title") or "").split())[:120]
    if not title:
        return None
    return {
        "url": url,
        "title": title,
        "channel": " ".join(str(entry.get("channel") or entry.get("uploader") or "").split())[:60],
        "duration": int(entry.get("duration") or 0),
        "thumbnail": str(entry.get("thumbnail") or ""),
    }


def results(query, limit=MAX_RESULTS, options=None):
    """Search results for `query`, best first; [] when nothing came back, raises on failure."""
    text = " ".join(str(query or "").split())
    if not text:
        return []
    import yt_dlp

    opts = dict(options or {})
    opts.update({"quiet": True, "no_warnings": True, "noprogress": True,
                 "logger": MediaLogger(),
                 "extract_flat": True, "skip_download": True, "no_color": True,
                 "socket_timeout": 20, "retries": 3})
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info("ytsearch%d:%s" % (max(1, min(limit, MAX_RESULTS)), text),
                                    download=False)
    except Exception as error:
        log_exception("search failed", error)
        # A failure is not "no results": the route turns it into a message.
        raise
    entries = (info or {}).get("entries") or []
    found = []
    for entry in entries:
        item = _clean(entry or {})
        if item is not None:
            found.append(item)
    log("search: %d results for %r" % (len(found), text[:40]))
    return found
