"""Extraction: turn a page into the formats the user can pick.

A site module that can read the page itself answers first (nazel/sites), then
yt-dlp, then the second implementation in nazel/fallback. Nothing here writes a
file or knows about the queue: the engine owns both.
"""
import yt_dlp

from . import cookies as cookie_jar, formats, muxer, settings, sites
from .logs import MediaLogger, log, log_exception
from .transfer import probe_size

media_log = MediaLogger()

_RUNTIME_LOGGED = [False]
MAX_SIZE_PROBES = 6


def js_runtime():
    """The bundled JS runtime for YouTube's challenges, or "".

    Nothing about the YouTube path depends on this: when it is absent, refused or
    too slow, yt-dlp runs exactly as it does today, and the log says which path
    was taken.
    """
    from . import android, config
    if not config.IS_ANDROID:
        return ""
    try:
        return android.js_runtime_path()
    except Exception as error:
        log("js runtime lookup failed: %r" % (error,))
        return ""


def options(engine, url, **extra):
    opts = {
        "noplaylist": True, "playlist_items": "1", "quiet": True,
        "no_warnings": True, "noprogress": True, "no_color": True,
        "logger": media_log, "plugin_dirs": [], "windowsfilenames": True,
        # A phone link stalls: a two-second socket timeout with no retries
        # turned an ordinary hiccup into a failed download.
        "socket_timeout": 20, "retries": 3, "fragment_retries": 10,
        "concurrent_fragment_downloads": 2, "continuedl": True,
    }
    if engine.state.cookie_count and cookie_jar.path().is_file():
        opts["cookiefile"] = str(cookie_jar.path())
    runtime = js_runtime()
    if runtime:
        # yt-dlp wants a dict of {runtime: {config}}: a plain "quickjs:/path"
        # string raises ValueError at construction, which took every yt-dlp scan
        # down to the fallback path without saying so.
        opts["js_runtimes"] = {"quickjs": {"path": runtime}}
    if not _RUNTIME_LOGGED[0]:
        _RUNTIME_LOGGED[0] = True
        log("js runtime: %s" % (("quickjs at " + runtime) if runtime
                                else "none, yt-dlp default path"))
    opts.update(sites.ydl_options(url))
    opts.update(extra)
    return opts


def fill_sizes(engine, rows, url=""):
    """Ask the server for the size of a row that has none.

    A row with no size tells the user nothing before a download that may take
    minutes, and the page rarely says. One byte per row answers it; the budget
    keeps a slow host from holding up the whole scan.
    """
    probed = 0
    for row in rows:
        if row.get("size") or probed >= MAX_SIZE_PROBES:
            continue
        size = 0
        for key in ("id", "audio_id"):
            format_id = str(row.get(key) or "")
            if not format_id:
                continue
            stream = ((engine._by_url.get(str(url or "")) or {}).get(format_id)
                      or engine._plain.get(format_id) or engine._direct.get(format_id))
            if not stream or not stream.get("url"):
                continue
            probed += 1
            size += probe_size(stream.get("url"), stream.get("headers"))
        if size:
            row["size"] = size
            row["meta"] = "%s  ·  %s" % ((row.get("ext") or "").upper(),
                                         formats.human_size(size))
    return rows


def page(engine, url):
    """The site's info dict and the page's two lists.

    A site module that knows how to read the page answers first, but its answer
    no longer ends the scan: a module that finds one link used to hide every
    format yt-dlp could see on the same page. Both sets are merged, and a
    yt-dlp failure is written down instead of being swallowed, because it is
    usually the reason a list looks thin.
    """
    quick = sites.extract(url) or {}
    module_formats = [f for f in (quick.get("formats") or []) if f.get("format_id")]
    info, failed = None, None
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL(options(engine, url, skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        entries = (info or {}).get("entries")
        if entries is not None:
            info = next((e for e in entries if e), {})
    except Exception as error:  # a module result may still be enough
        failed = error
        log("yt-dlp scan failed for %s: %r" % (url, error))
    info = info or {}
    found = list(info.get("formats") or ([info] if info.get("url") else []))

    merged, seen = [], set()
    for fmt in module_formats + found:
        if not fmt.get("format_id"):
            continue
        key = str(fmt.get("url") or "")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        merged.append(fmt)
        if key and formats.direct(fmt):
            stream = {
                "url": fmt["url"],
                "headers": cookie_jar.with_cookies(fmt.get("http_headers"), fmt["url"]),
                "id": info.get("id") or quick.get("id") or "",
                "ext": fmt.get("ext") or "mp4", "via": "native"}
            engine._plain[str(fmt["format_id"])] = stream
            # Kept per page as well: the flat map holds whatever the last scan
            # found, and a format id repeats across videos.
            engine._by_url.setdefault(url, {})[str(fmt["format_id"])] = dict(stream)

    if not merged:
        if failed is not None:
            raise failed
        raise OSError("مفيش جودات اتلاقت للرابط ده")
    if module_formats:
        log("site module answered %s with %d format(s); %d in total"
            % (url, len(module_formats), len(merged)))
    result = {
        "id": info.get("id") or quick.get("id") or "",
        "title": info.get("title") or quick.get("title") or "",
        "duration": int(info.get("duration") or quick.get("duration") or 0),
        "formats": merged,
    }
    rows = formats.build_rows(merged, muxer.available(), result["duration"],
                              settings.get()["default_quality"])
    return result, fill_sizes(engine, rows, url)


def fallback(engine, url):
    """Second extraction path; the module is imported only when it is used."""
    from . import fallback
    info = fallback.search(url)
    for fmt in info.get("formats") or []:
        stream = {
            "url": fmt["url"], "ext": fmt["ext"], "id": info.get("id") or "",
            "headers": fmt.get("http_headers") or fallback.HEADERS,
            "via": "fallback",
        }
        engine._direct[str(fmt["format_id"])] = stream
        engine._by_url.setdefault(url, {})[str(fmt["format_id"])] = dict(stream)
    duration = int(info.get("duration") or 0)
    return info, formats.build_rows(info.get("formats") or [], muxer.available(), duration,
                                    settings.get()["default_quality"])


def refresh(engine, url, format_id, job_id=None):
    """Read the page again and keep the fresh URL for this format.

    Returns False when the page no longer offers that format, which is a
    real failure rather than something to retry.
    """
    try:
        with engine._extract_lock:
            engine._by_url.pop(str(url or ""), None)
            try:
                engine._extract(url)
            except Exception as error:
                # A link only the second path can read is refreshed by it too.
                log("re-extraction with yt-dlp failed: %r" % (error,))
                engine._extract_fallback(url)
    except Exception as error:
        log_exception("re-extraction failed", error)
        return False
    from_page = engine._by_url.get(str(url or "")) or {}
    stream = (from_page.get(str(format_id))
              or engine._plain.get(str(format_id))
              or engine._direct.get(str(format_id)))
    if not stream:
        log("re-extraction did not offer format %s any more" % format_id)
        return False
    if job_id:
        job = engine.job_store.get(job_id) or {}
        streams = dict(job.get("streams") or {})
        streams[str(format_id)] = dict(stream)
        engine.job_store.update(job_id, streams=streams, phase="downloading")
    return True
