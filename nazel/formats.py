"""Turn yt-dlp's format list into the two lists the page shows.

Pure functions apart from the one line build_rows writes when it hides a
format: a thin quality list has to be able to explain itself in the log.
"""
import re

from .logs import log

AUDIO_EXTS = {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
DIRECT_EXTS = AUDIO_EXTS | {"mp4", "webm", "mkv", "mov"}
SKIPPED_EXTS = {"", "mhtml", "jpg", "png"}
H264 = ("avc1", "avc3", "h264")
AAC = ("mp4a.40.", "aac")
# Segment streams need a remuxer we deliberately do not ship, so a direct file
# of the same quality is always worth more than an HLS/DASH one.
SEGMENT_PROTOCOLS = ("m3u8", "http_dash_segments", "dash", "mhtml")
SEGMENT_SUFFIXES = (".m3u8", ".mpd")
VIEWS_NOISE = re.compile(
    r"(?i)\s*[|•]\s*[^|•]*(views?|reactions?|plays?|likes?|مشاهدات|مشاهدة|تفاعلات|تفاعل|إعجاب)[^|•]*$")


def direct(fmt):
    """True when the format downloads as one plain file over http(s).

    A playlist URL is not a file even when the site calls its protocol https:
    the app's own transfer would save the playlist itself as the video.
    """
    protocol = str(fmt.get("protocol") or "").lower()
    if any(protocol.startswith(item) for item in SEGMENT_PROTOCOLS):
        return False
    url = str(fmt.get("url") or "").split("?", 1)[0].lower()
    return not url.endswith(SEGMENT_SUFFIXES)


def clean_title(raw):
    """Drop the counters sites append to a page title, keep the real name."""
    text = " ".join(str(raw or "").split())
    for _ in range(3):
        trimmed = VIEWS_NOISE.sub("", text).strip()
        if trimmed == text:
            break
        text = trimmed
    return text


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
        and direct(f)
    ]
    return max(candidates, default=None,
               key=lambda f: (f.get("abr") or f.get("tbr") or 0, f.get("asr") or 0))


def estimate_size(fmt, duration):
    """Approximate bytes from the bitrate when the site reports no size."""
    rate = fmt.get("tbr") or 0
    if not rate:
        rate = (fmt.get("vbr") or 0) + (fmt.get("abr") or 0)
    if not rate or not duration:
        return 0
    return int(float(rate) * 1000 / 8 * float(duration))


def _row(fmt, kind, label, size, audio_id=None):
    ext = (fmt.get("ext") or "mp4").lower()
    return {"id": str(fmt["format_id"]), "label": label, "kind": kind,
            "meta": "%s  ·  %s" % (ext.upper(), human_size(size)),
            "size": size, "audio_id": audio_id, "ext": ext,
            "direct": direct(fmt),
            "height": fmt.get("height") or 0, "abr": fmt.get("abr") or 0,
            "state": "idle", "percent": 0}


def _classify(fmt, merge_audio, duration=0):
    """Return (row, preferred) for one usable format, else (None, reason).

    `preferred` marks a direct MP4 video or M4A audio: the same quality in a
    container the device plays with no help. Everything else is still offered
    when it is the only way to that quality, and the log says what was left out.
    """
    ext = (fmt.get("ext") or "").lower()
    vcodec, acodec = fmt.get("vcodec"), fmt.get("acodec")
    if not fmt.get("format_id"):
        return None, "no format id"
    if fmt.get("has_drm"):
        return None, "DRM"
    if ext in SKIPPED_EXTS or (vcodec == "none" and acodec == "none"):
        return None, "not media"
    unknown = vcodec is None and acodec is None  # e.g. a direct media link
    if unknown and ext not in DIRECT_EXTS:
        return None, "container we cannot play"

    size, height = size_of(fmt) or estimate_size(fmt, duration), fmt.get("height")
    if vcodec == "none" or (vcodec is None and ext in AUDIO_EXTS):
        abr = fmt.get("abr")
        label = "%d kbps  صوت" % round(abr) if abr else "صوت"
        return _row(fmt, "audio", label, size), ext == "m4a" and direct(fmt)

    if acodec == "none":
        # Some progressive sources (notably Instagram) report an unknown video
        # codec. Keep the direct playable stream instead of dropping every row.
        if ext == "mp4" and vcodec in (None, "", "unknown"):
            label = "%dp  فيديو" % height if height else "فيديو"
            return _row(fmt, "video", label, size), True
        if (ext != "mp4" or not direct(fmt) or not merge_audio
                or not (vcodec or "").lower().startswith(H264)):
            return None, "video-only with nothing to join it to"
        label = "%dp  فيديو" % height if height else "فيديو"
        audio_size = size_of(merge_audio) or estimate_size(merge_audio, duration)
        total = size + audio_size if size else 0
        return _row(fmt, "merge", label, total, str(merge_audio["format_id"])), True

    if not unknown and not acodec:
        return None, "no codec the device knows"
    if height:
        label = "%dp  مع صوت" % height
    else:
        label = "فيديو" if unknown else "فيديو  مع صوت"
    return _row(fmt, "video", label, size), ext == "mp4" and direct(fmt)


MAX_VIDEO_ROWS = 8
MAX_AUDIO_ROWS = 4
SWEET_SPOT_HEIGHT = 1080


def _dedupe(rows):
    """Drop near-duplicates, keeping the biggest file of each real quality."""
    kept, position = [], {}
    for row in rows:
        key = (row.get("height") or 0, row["meta"].split("·")[0].strip())
        if key in position:
            index = position[key]
            if (row.get("size") or 0) > (kept[index].get("size") or 0):
                kept[index] = row
            continue
        position[key] = len(kept)
        kept.append(row)
    return kept


def _video_rank(row):
    """At one quality: a direct MP4 file first, then an MP4 join, then the rest."""
    ext = (row.get("ext") or "").lower()
    return (bool(row.get("direct")), ext == "mp4", row["kind"] != "merge",
            row.get("size") or 0)


def _one_per_quality(rows):
    """One row per real quality, so a 1080p in another container is not hidden.

    The quality is the height; a row with no height is its own quality per
    container, because there is nothing better to tell them apart.
    """
    kept, order = {}, []
    for row in rows:
        height = row.get("height") or 0
        key = height if height else ("container", row.get("ext") or "")
        current = kept.get(key)
        if current is None:
            kept[key] = row
            order.append(key)
        elif _video_rank(row) > _video_rank(current):
            kept[key] = row
    return [kept[key] for key in order]


def _recommended(rows, quality="best"):
    """The row the page badges: the user's own default, or the best balance.

    "best" keeps the rule the app has always used: closest to 1080p, the higher
    one on a tie. "highest", a height, and "lowest" are the other choices.
    """
    if not rows:
        return None
    if quality == "lowest":
        return min(rows, key=lambda r: (r.get("height") or 0, r.get("size") or 0))
    if quality == "highest":
        return max(rows, key=lambda r: (r.get("height") or 0, r.get("size") or 0))
    if quality == "best":
        target = SWEET_SPOT_HEIGHT
    else:
        try:
            target = int(quality)
        except (TypeError, ValueError):
            target = SWEET_SPOT_HEIGHT
    return max(rows, key=lambda r: (-abs((r.get("height") or 0) - target),
                                    r.get("height") or 0, r.get("size") or 0))


def build_rows(formats, allow_merge, duration=0, quality="best"):
    """Video rows (always with sound) first, then audio rows."""
    merge_audio = merge_audio_track(formats) if allow_merge else None
    video_rows, audio_rows, seen, hidden = [], [], set(), {}
    for fmt in formats:
        row, preferred = _classify(fmt, merge_audio, duration)
        if row is None:
            hidden[preferred] = hidden.get(preferred, 0) + 1
            continue
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        if row["kind"] == "audio":
            audio_rows.append((row, preferred))
        else:
            video_rows.append(row)

    # A video row in a container we would not pick first is still worth more
    # than no row at that quality: the transfer path hands anything that is not
    # a plain file to yt-dlp, which does read playlists.
    video = _one_per_quality(video_rows)
    preferred_audio = [row for row, preferred in audio_rows if preferred]
    audio = _dedupe(preferred_audio or [row for row, _ in audio_rows])
    video.sort(key=lambda r: (r["height"], r["size"]), reverse=True)
    audio.sort(key=lambda r: (r["abr"], r["size"]), reverse=True)
    video, audio = video[:MAX_VIDEO_ROWS], audio[:MAX_AUDIO_ROWS]
    if hidden:
        log("formats: %d row(s) shown, %d hidden (%s)" % (
            len(video) + len(audio),
            sum(hidden.values()),
            ", ".join("%s: %d" % item for item in sorted(hidden.items()))))
    best = _recommended(video, quality)
    if best is not None:
        best["recommended"] = True
        video = [best] + [row for row in video if row is not best]
    return video + audio
