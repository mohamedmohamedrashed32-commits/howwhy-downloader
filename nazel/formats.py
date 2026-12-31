"""Turn yt-dlp's format list into the two lists the page shows. Pure functions."""

AUDIO_EXTS = {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
DIRECT_EXTS = AUDIO_EXTS | {"mp4", "webm", "mkv", "mov"}
SKIPPED_EXTS = {"", "mhtml", "jpg", "png"}
H264 = ("avc1", "avc3", "h264")
AAC = ("mp4a.40.", "aac")


def human_size(num):
    if not num:
        return "الحجم غير معروف"
    size = float(num)
    for unit in ("بايت", "ك.بايت", "م.بايت", "ج.بايت"):
        if size < 1024:
            return "%.1f %s" % (size, unit)
        size /= 1024
    return "%.1f ت.بايت" % size


def size_of(fmt):
    return fmt.get("filesize") or fmt.get("filesize_approx") or 0


def merge_audio_track(formats):
    """The best AAC/M4A track: the only audio Android's muxer is given."""
    candidates = [
        f for f in formats
        if f.get("format_id") and f.get("vcodec") == "none" and f.get("ext") == "m4a"
        and not f.get("has_drm") and (f.get("acodec") or "").lower().startswith(AAC)
    ]
    return max(candidates, default=None,
               key=lambda f: (f.get("abr") or f.get("tbr") or 0, f.get("asr") or 0))


def _row(fmt, kind, label, size, audio_id=None):
    ext = fmt["ext"].lower()
    return {"id": str(fmt["format_id"]), "label": label, "kind": kind,
            "meta": "%s  ·  %s" % (ext.upper(), human_size(size)),
            "size": size, "audio_id": audio_id,
            "height": fmt.get("height") or 0, "abr": fmt.get("abr") or 0,
            "state": "idle", "percent": 0}


def _classify(fmt, merge_audio):
    """Return (row, preferred) for one usable format, else None.

    `preferred` marks MP4 video and M4A audio; other containers are only shown
    when a site offers nothing preferred.
    """
    ext = (fmt.get("ext") or "").lower()
    vcodec, acodec = fmt.get("vcodec"), fmt.get("acodec")
    if not fmt.get("format_id") or fmt.get("has_drm") or ext in SKIPPED_EXTS:
        return None
    if vcodec == "none" and acodec == "none":
        return None
    unknown = vcodec is None and acodec is None  # e.g. a direct media link
    if unknown and ext not in DIRECT_EXTS:
        return None

    size, height = size_of(fmt), fmt.get("height")
    if vcodec == "none" or (vcodec is None and ext in AUDIO_EXTS):
        abr = fmt.get("abr")
        label = "%d kbps  صوت" % round(abr) if abr else "صوت"
        return _row(fmt, "audio", label, size), ext == "m4a"

    if acodec == "none":
        # Some progressive sources (notably Instagram) report an unknown video
        # codec. Keep the direct playable stream instead of dropping every row.
        if ext == "mp4" and vcodec in (None, "", "unknown"):
            label = "%dp  فيديو" % height if height else "فيديو"
            return _row(fmt, "video", label, size), True
        if ext != "mp4" or not merge_audio or not (vcodec or "").lower().startswith(H264):
            return None
        label = "%dp  فيديو" % height if height else "فيديو"
        total = size + size_of(merge_audio) if size else 0
        return _row(fmt, "merge", label, total, str(merge_audio["format_id"])), True

    if not unknown and not acodec:
        return None
    if height:
        label = "%dp  مع صوت" % height
    else:
        label = "فيديو" if unknown else "فيديو  مع صوت"
    return _row(fmt, "video", label, size), ext == "mp4"


MAX_VIDEO_ROWS = 8
MAX_AUDIO_ROWS = 4
SWEET_SPOT_HEIGHT = 1080


def _dedupe(rows):
    """Drop near-duplicates, keeping the biggest file of each real quality."""
    seen, kept = set(), []
    for row in rows:
        key = (row.get("height") or 0, row["meta"].split("·")[0].strip())
        if key in seen:
            continue
        seen.add(key)
        kept.append(row)
    return kept


def _recommended(rows):
    """The best balance: closest to 1080p, the higher one on a tie."""
    if not rows:
        return None
    return max(rows, key=lambda r: (-abs((r.get("height") or 0) - SWEET_SPOT_HEIGHT),
                                    r.get("height") or 0, r.get("size") or 0))


def build_rows(formats, allow_merge):
    """Video rows (always with sound) first, then audio rows."""
    merge_audio = merge_audio_track(formats) if allow_merge else None
    buckets = {(kind, best): [] for kind in ("video", "audio") for best in (True, False)}
    seen = set()
    for fmt in formats:
        result = _classify(fmt, merge_audio)
        if result is None or result[0]["id"] in seen:
            continue
        row, preferred = result
        seen.add(row["id"])
        buckets["audio" if row["kind"] == "audio" else "video", preferred].append(row)

    video = _dedupe(buckets["video", True] or buckets["video", False])
    audio = _dedupe(buckets["audio", True] or buckets["audio", False])
    video.sort(key=lambda r: (r["height"], r["size"]), reverse=True)
    audio.sort(key=lambda r: (r["abr"], r["size"]), reverse=True)
    video, audio = video[:MAX_VIDEO_ROWS], audio[:MAX_AUDIO_ROWS]
    best = _recommended(video)
    if best is not None:
        best["recommended"] = True
        video = [best] + [row for row in video if row is not best]
    return video + audio
