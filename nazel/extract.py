"""Extraction: turn a page into the formats the user can pick.

Fast path: a site module that reads the page itself returns immediately without
paying the cost of a full yt-dlp scan. yt-dlp runs only when no site module
handles the URL or the module returned no formats; fallback runs last.
Size probes run in parallel with a tight timeout so rows appear fast.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import cookies as cookie_jar, formats, muxer, settings, sites
from .logs import MediaLogger, log
from .transfer import probe_size

media_log = MediaLogger()

_RUNTIME_LOGGED = [False]
MAX_SIZE_PROBES = 6
PROBE_TIMEOUT = 2.5


def js_runtime():
    """The bundled JS runtime for YouTube's challenges, or ""."""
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
        "socket_timeout": 15, "retries": 3, "fragment_retries": 10,
        "concurrent_fragment_downloads": 4, "continuedl": True,
    }
    if engine.state.cookie_count and cookie_jar.path().is_file():
        opts["cookiefile"] = str(cookie_jar.path())
    runtime = js_runtime()
    if runtime:
        opts["js_runtimes"] = {"quickjs": {"path": runtime}}
    if not _RUNTIME_LOGGED[0]:
        _RUNTIME_LOGGED[0] = True
        log("js runtime: %s" % (("quickjs at " + runtime) if runtime
                                else "none, yt-dlp default path"))
    opts.update(sites.ydl_options(url))
    opts.update(extra)
    return opts


def _probe_row_size(engine, url, row):
    size = 0
    for key in ("id", "audio_id"):
        format_id = str(row.get(key) or "")
        if not format_id:
            continue
        stream = ((engine._by_url.get(str(url or "")) or {}).get(format_id)
                  or engine._plain.get(format_id) or engine._direct.get(format_id))
        if not stream or not stream.get("url"):
            continue
        size += probe_size(stream.get("url"), stream.get("headers"), timeout=PROBE_TIMEOUT)
    return size


def fill_sizes(engine, rows, url=""):
    """Probe missing file sizes in parallel with a short timeout."""
    targets = [row for row in rows if not row.get("size")][:MAX_SIZE_PROBES]
    if not targets:
        return rows
    with ThreadPoolExecutor(max_workers=min(len(targets), MAX_SIZE_PROBES)) as pool:
        future_map = {pool.submit(_probe_row_size, engine, url, row): row for row in targets}
        for future in as_completed(future_map, timeout=PROBE_TIMEOUT + 1.5):
            row = future_map[future]
            try:
                size = future.result()
            except Exception:
                size = 0
            if size:
                row["size"] = size
                row["meta"] = "%s  ·  %s" % ((row.get("ext") or "").upper(),
                                             formats.human_size(size))
    return rows


def _register_streams(engine, url, info_id, fmts):
    for fmt in fmts:
        if not fmt.get("format_id"):
            continue
        key = str(fmt.get("url") or "")
        if key and formats.direct(fmt):
            headers = dict(fmt.get("http_headers") or {})
            if "Cookie" not in headers and "cookie" not in headers:
                headers = cookie_jar.with_cookies(headers, fmt["url"])
            stream = {
                "url": fmt["url"],
                "headers": headers,
                "id": info_id or "",
                "ext": fmt.get("ext") or "mp4",
                "via": "native",
            }
            engine._plain[str(fmt["format_id"])] = stream
            engine._by_url.setdefault(url, {})[str(fmt["format_id"])] = dict(stream)


def page(engine, url):
    """Extract formats using the fast site module first; fall back to yt-dlp only if needed."""
    quick = sites.extract(url) or {}
    module_formats = [f for f in (quick.get("formats") or []) if f.get("format_id")]

    if module_formats:
        info_id = quick.get("id") or ""
        _register_streams(engine, url, info_id, module_formats)
        log("fast site module answered %s with %d format(s); skipping yt-dlp"
            % (url, len(module_formats)))
        result = {
            "id": info_id,
            "title": quick.get("title") or "",
            "duration": int(quick.get("duration") or 0),
            "formats": module_formats,
        }
        rows = formats.build_rows(module_formats, muxer.available(), result["duration"],
                                  settings.get()["default_quality"])
        return result, rows

    info, failed = None, None
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL(options(engine, url, skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        entries = (info or {}).get("entries")
        if entries is not None:
            info = next((e for e in entries if e), {})
    except Exception as error:
        failed = error
        log("yt-dlp scan failed for %s: %r" % (url, error))
    info = info or {}
    found = [f for f in list(info.get("formats") or ([info] if info.get("url") else []))
             if f.get("format_id")]
    if not found:
        if failed is not None:
            raise failed
        raise OSError("مفيش جودات اتلاقت للرابط ده")
    info_id = info.get("id") or ""
    _register_streams(engine, url, info_id, found)
    result = {
        "id": info_id,
        "title": info.get("title") or "",
        "duration": int(info.get("duration") or 0),
        "formats": found,
    }
    rows = formats.build_rows(found, muxer.available(), result["duration"],
                              settings.get()["default_quality"])
    return result, rows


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
    """Read the page again and keep the fresh URL for this format."""
    try:
        with engine._url_lock(url):
            engine._by_url.pop(str(url or ""), None)
            try:
                engine._extract(url)
            except Exception as error:
                log("re-extraction failed: %r" % (error,))
                engine._extract_fallback(url)
    except Exception as error:
        log("re-extraction failed completely: %r" % (error,))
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


def fill_sizes_async(engine, url, rows, epoch):
    """Populate missing row sizes in the background without blocking scan display."""
    import threading

    def _worker():
        try:
            updated = fill_sizes(engine, [dict(r) for r in rows], url)
            with engine._lock:
                if epoch != engine._scan_epoch or engine.state.url != url:
                    return
                for row in updated:
                    if row.get("size"):
                        engine.state.set_row(row["id"], size=row["size"], meta=row["meta"])
        except Exception as err:
            log("async size probe failed: %r" % (err,))

    threading.Thread(target=_worker, daemon=True).start()
