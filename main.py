"""How & Why Downloader - Android app (python-for-android webview bootstrap).

The UI is an HTML page served by a stdlib HTTP server on 127.0.0.1:5000; the
Android WebView loads it. The page talks to Python with fetch() and Python
pushes state back through a long-poll that answers the moment state changes.
Worker threads never touch the page: they publish state and bump a counter,
and the long-poll drains it.

The port is bound before anything heavy is imported, so the WebView loader
never stalls waiting for yt-dlp.
"""
import html
import json
import logging
import mimetypes
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

# p4a's webview bootstrap blacklists wsgiref, so the local server is http.server
# on top of socketserver. Both are imported by name here: if either is missing
# from the build, this module fails at import instead of on the phone.
import http.server  # noqa: F401
import socketserver  # noqa: F401
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The WebView loader's port is baked in at build time (p4a.port), so this must
# match it. An uncommon port plus a token keeps other apps on the phone out of
# the loopback server without breaking the loader's own navigation.
PORT = int(os.environ.get("HOWWHY_PORT", "5391"))
COOKIE = "howwhy"
APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web" if (APP_DIR / "web" / "index.html").is_file() else APP_DIR
# The page the app serves. It is the only page in the tree.
PAGE_FILE = "ui/index.html"
IS_ANDROID = bool(os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE"))
platform = "android" if IS_ANDROID else "linux"

media_log = logging.getLogger("nazel.yt_dlp")
media_log.setLevel(logging.WARNING)


def ar(text):
    """Arabic needs no reshaping here: the WebView shapes and orders it."""
    return text


# ---------- shared state ----------
STATE = {
    "busy": False,
    "status": "",
    "status_bad": False,
    "active": None,
    "progress": 0.0,
    "title": "",
    "url": "",
    "rows": [],
    "selected": -1,
    "scanned_url": "",
    "cookie_count": 0,
    "cookie_status": "",
}
COND = threading.Condition()
VERSION = 0

# Startup diagnostics: every step is recorded here, written to startup.txt, and
# shown on the splash page, so a phone that never reaches the app still tells us
# where it stopped.
STARTUP = []
STARTUP_ERROR = [""]
READY = threading.Event()


def breadcrumb(step, detail=""):
    line = ("%s — %s" % (step, detail)) if detail else step
    STARTUP.append(line)
    log_line("startup: " + line)
    try:
        path = app_files_dir() / "startup.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def bump():
    global VERSION
    with COND:
        VERSION += 1
        COND.notify_all()


def public_row(row):
    """One row exactly as the page reads it."""
    return {"id": row["id"], "label": row["label"], "meta": row.get("meta", ""),
            "state": row.get("state", "idle"), "percent": row.get("percent", 0)}


def snapshot():
    with COND:
        data = dict(STATE)
        data["version"] = VERSION
        rows = [dict(row) for row in STATE["rows"]]
    data["video"] = [public_row(row) for row in rows if row["kind"] in ("video", "merge")]
    data["audio"] = [public_row(row) for row in rows if row["kind"] == "audio"]
    return data


def set_state(**changes):
    with COND:
        STATE.update(changes)
    bump()


_last_status = [""]


def say(text, bad=False):
    set_state(status=text, status_bad=bool(bad))
    if text != _last_status[0]:
        _last_status[0] = text
        journal({"event": "status", "text": text})


def set_progress(value):
    set_state(progress=float(value))


def set_row(row_id, **changes):
    """Update one row in place so the page paints its own state and percent."""
    with COND:
        for row in STATE["rows"]:
            if str(row["id"]) == str(row_id):
                row.update(changes)
                break
        else:
            return False
    bump()
    return True


# ---------- logging ----------
def log_line(text):
    """A startup or bind failure must be visible, not silent."""
    try:
        sys.stderr.write(text.rstrip() + "\n")
        sys.stderr.flush()
    except Exception:
        pass
    try:
        from jnius import autoclass

        autoclass("android.util.Log").e("HowWhyDownloader", text)
    except Exception:
        pass
    try:
        folder = app_files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "startup.txt").open("a", encoding="utf-8") as handle:
            handle.write(text.rstrip() + "\n")
    except Exception:
        pass


# ---------- crash reporting ----------
def write_crash(text):
    """Save a traceback where the user can find it, next to the downloads.

    Two destinations, tried independently: the app files directory first, then a
    MediaStore copy under Download/HowWhyDownloader. A failure in either one never
    skips the other.
    """
    payload = text[-8000:]
    try:
        folder = app_files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "crash.txt").write_text(payload, encoding="utf-8")
    except Exception:
        pass
    try:
        staging = Path(tempfile.mkdtemp(dir=stage_dir())) / "crash.txt"
        staging.write_text(payload, encoding="utf-8")
        publish_download(staging)
    except Exception:
        pass


def report_crash(text):
    write_crash(text)
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        pass


def excepthook(kind, value, tb):
    text = "".join(traceback.format_exception(kind, value, tb))
    STARTUP_ERROR[0] = text
    try:
        STARTUP.append(ar("خطأ: ") + ("%s: %s" % (getattr(kind, "__name__", kind), value))[:160])
    except Exception:
        pass
    report_crash(text)
    sys.__excepthook__(kind, value, tb)


def human_size(num):
    if not num:
        return "الحجم غير معروف"
    size = float(num)
    for unit in ("بايت", "ك.بايت", "م.بايت", "ج.بايت"):
        if size < 1024:
            return "%.1f %s" % (size, unit)
        size /= 1024
    return "%.1f ت.بايت" % size


def app_files_dir():
    """Where the app keeps cookies and staging files.

    On Android that is the app's private files directory. Anywhere else (Termux,
    a desktop run) it is ~/.howwhy-downloader, so nothing lands loose in $HOME.
    """
    if platform == "android":
        try:
            from android.storage import app_storage_path

            return Path(app_storage_path())
        except Exception:
            pass
    override = os.environ.get("HOWWHY_HOME")
    return Path(override) if override else Path.home() / ".howwhy-downloader"


def token_path():
    return app_files_dir() / "session.token"


def load_token():
    """One loopback secret shared by the activity and the service.

    It lives in the app's private files, so a restarted service and a reopened
    activity agree without either trusting the other's memory. The file is
    created once and reused.
    """
    path = token_path()
    try:
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 16:
            return value
    except OSError:
        pass
    value = secrets.token_urlsafe(24)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return value


def port_path():
    return app_files_dir() / "port.txt"


def write_port(port):
    try:
        path = port_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("%d\n" % port, encoding="utf-8")
    except OSError:
        pass


def read_port():
    try:
        return int(port_path().read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


TOKEN = load_token()


def journal_path():
    return app_files_dir() / "journal.jsonl"


def journal(event):
    """Append one line to the on-disk journal.

    The service process can be killed at any moment, so this file is the only
    state that survives it. It is written on events, never on every progress
    tick, so a download does not fsync itself to death.
    """
    try:
        path = journal_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except (OSError, TypeError, ValueError):
        pass


def replay_journal(limit=400):
    """Rebuild the page's state from the journal; the newest scan wins."""
    events = []
    try:
        with open(journal_path(), encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return False
    rows, url, title, status, interrupted = [], "", "", "", False
    for event in events[-limit:]:
        kind = event.get("event")
        if kind == "scan":
            rows = [dict(row) for row in event.get("rows") or []]
            url = event.get("url") or ""
            title = event.get("title") or ""
            status = event.get("status") or ""
        elif kind == "row" and rows:
            for row in rows:
                if str(row.get("id")) == str(event.get("id")):
                    row["state"] = event.get("state", row.get("state", "idle"))
                    row["percent"] = event.get("percent", row.get("percent", 0))
                    break
        elif kind == "status":
            status = event.get("text") or ""
    for row in rows:
        if row.get("state") == "active":
            row["state"] = "failed"
            row["percent"] = 0
            interrupted = True
    if interrupted:
        status = ar("التحميل اللي كان شغال اتقطع. جرّب تاني.")
    set_state(rows=rows, url=url, scanned_url=url, title=title, busy=False,
              active=None, status=status, progress=0.0, status_bad=interrupted)
    return bool(rows or url)


def stage_dir():
    """Work inside the app's own files directory so a long download survives."""
    folder = app_files_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


MERGE_VIDEO_MIME = "video/avc"
MERGE_AUDIO_MIME = "audio/mp4a-latm"
MAX_SAMPLE_BYTES = 16 * 1024 * 1024
SYNC_TOLERANCE_US = 250000


def mux_mp4_android(video, audio, output):
    """Remux H.264 video and AAC audio into one MP4 without decoding anything."""
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    Muxer = autoclass("android.media.MediaMuxer")
    MuxerFormat = autoclass("android.media.MediaMuxer$OutputFormat")
    BufferInfo = autoclass("android.media.MediaCodec$BufferInfo")
    Codec = autoclass("android.media.MediaCodec")
    ByteBuffer = autoclass("java.nio.ByteBuffer")
    expected = ((video, MERGE_VIDEO_MIME), (audio, MERGE_AUDIO_MIME))
    opened = []
    tracks = []
    muxer = None
    try:
        for filename, mime in expected:
            extractor = Extractor()
            opened.append(extractor)
            extractor.setDataSource(str(filename))
            index = next((i for i in range(extractor.getTrackCount())
                          if extractor.getTrackFormat(i).getString("mime") == mime), None)
            if index is None:
                raise OSError(ar("الملف مفيهوش تراك متوافق للدمج"))
            track_format = extractor.getTrackFormat(index)
            extractor.selectTrack(index)
            first = extractor.getSampleTime()
            if extractor.getSampleSize() <= 0 or first < 0:
                raise OSError(ar("التراك مفيهوش عينات صالحة"))
            hint = 0
            if track_format.containsKey("max-input-size"):
                hint = track_format.getInteger("max-input-size")
            tracks.append((extractor, track_format, mime, first, hint))

        capacity = max(1024 * 1024, max(track[4] for track in tracks))
        capacity = min(MAX_SAMPLE_BYTES, capacity)
        muxer = Muxer(str(output), MuxerFormat.MUXER_OUTPUT_MPEG_4)
        rotation = next((track[1].getInteger("rotation-degrees") for track in tracks
                         if track[2] == MERGE_VIDEO_MIME and track[1].containsKey("rotation-degrees")), 0)
        if rotation in (90, 180, 270):
            muxer.setOrientationHint(rotation)
        active = [(track[0], muxer.addTrack(track[1]), track[2]) for track in tracks]
        muxer.start()

        buffer = ByteBuffer.allocateDirect(capacity)
        sample = BufferInfo()
        counts = {index: 0 for _, index, _ in active}
        while active:
            position = min(range(len(active)), key=lambda k: active[k][0].getSampleTime())
            extractor, index, mime = active[position]
            pts = extractor.getSampleTime()
            size = extractor.getSampleSize()
            if pts < 0 or size < 0:
                active.pop(position)
                continue
            flags = extractor.getSampleFlags()
            if flags & (Extractor.SAMPLE_FLAG_ENCRYPTED | Extractor.SAMPLE_FLAG_PARTIAL_FRAME):
                raise OSError(ar("الملف فيه عينات مش مدعومة"))
            if size > MAX_SAMPLE_BYTES:
                raise OSError(ar("فيه عينة فيديو كبيرة جدا على الدمج"))
            if size > capacity:
                capacity = min(MAX_SAMPLE_BYTES, 1 << (size - 1).bit_length())
                buffer = ByteBuffer.allocateDirect(capacity)
            buffer.clear()
            if extractor.readSampleData(buffer, 0) != size:
                raise OSError(ar("مقدرتش أقرا عينة كاملة من الملف"))
            if size:
                sync = Codec.BUFFER_FLAG_KEY_FRAME if flags & Extractor.SAMPLE_FLAG_SYNC else 0
                if mime == MERGE_VIDEO_MIME and counts[index] == 0 and not sync:
                    raise OSError(ar("أول فريم فيديو مش key frame"))
                sample.set(0, size, pts, sync)
                muxer.writeSampleData(index, buffer, sample)
                counts[index] += 1
            if not extractor.advance():
                active.pop(position)
        if not all(counts.values()):
            raise OSError(ar("الدمج مطلعش صوت وفيديو"))
        muxer.stop()
        muxer.release()
        muxer = None
    finally:
        for item in opened + ([muxer] if muxer is not None else []):
            try:
                item.release()
            except Exception:
                pass

    if not Path(output).is_file() or Path(output).stat().st_size == 0:
        raise OSError(ar("الملف المدموج فاضي"))
    verify_merged_mp4(output, expected)


def verify_merged_mp4(path, expected):
    """Prove the merged file has both tracks, real samples and aligned starts."""
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    check = Extractor()
    firsts = {}
    try:
        check.setDataSource(str(path))
        for _, mime in expected:
            index = next((i for i in range(check.getTrackCount())
                          if check.getTrackFormat(i).getString("mime") == mime), None)
            if index is None:
                raise OSError(ar("الملف المدموج ناقص تراك"))
            check.selectTrack(index)
            first = check.getSampleTime()
            if first < 0 or check.getSampleSize() <= 0:
                raise OSError(ar("التراك المدموج فاضي"))
            firsts[mime] = first
            check.unselectTrack(index)
            check.seekTo(0, Extractor.SEEK_TO_PREVIOUS_SYNC)
    finally:
        check.release()
    drift = abs(firsts[MERGE_VIDEO_MIME] - firsts[MERGE_AUDIO_MIME])
    if drift > SYNC_TOLERANCE_US:
        raise OSError(ar("الصوت والفيديو مش متزامنين في الملف المدموج"))


def merge_available():
    """Merging needs Android's muxer, or ffmpeg when we are not on Android."""
    if IS_ANDROID:
        return True
    return shutil.which("ffmpeg") is not None


def merge_media(video, audio, output):
    """Join a video-only stream and an audio-only stream into one file."""
    if IS_ANDROID:
        return mux_mp4_android(video, audio, output)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise OSError(ar("محتاج ffmpeg عشان يدمج الصوت مع الفيديو"))
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-y", "-i", str(video), "-i", str(audio),
         "-c", "copy", "-movflags", "+faststart", str(output)],
        capture_output=True, text=True)
    if result.returncode != 0 or not Path(output).is_file() or Path(output).stat().st_size == 0:
        raise OSError(ar("الدمج فشل: ") + (result.stderr or "")[:120])
    return output


def compatible_merge_audio(formats):
    def bitrate(fmt):
        return fmt.get("abr") or fmt.get("tbr") or 0

    candidates = [fmt for fmt in formats
                  if fmt.get("format_id") and fmt.get("vcodec") == "none"
                  and fmt.get("ext") == "m4a" and not fmt.get("has_drm")
                  and (fmt.get("acodec") or "").lower().startswith(("mp4a.40.", "aac"))]
    return max(candidates, key=lambda f: (bitrate(f), f.get("asr") or 0), default=None)


MEDIA_MIME = {
    ".mp4": "video/mp4",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mov": "video/quicktime",
}


def build_rows(formats, allow_merge):
    """Two lists for the page: video that plays with sound, and audio on its own.

    A video row ends up as MP4 with sound: either a progressive MP4 that already
    carries its audio, or a video-only MP4 merged with the best M4A track. An
    audio row is one of those M4A tracks. A site that offers no MP4 at all falls
    back to the containers it does offer, so the page is never empty for a source
    that has media.
    """
    merge_audio = compatible_merge_audio(formats) if allow_merge else None
    video, audio, spare_video, spare_audio = [], [], [], []

    def row(fmt, kind, title, meta, size, audio_id=None):
        return {"id": fmt["format_id"], "label": title, "short": title,
                "meta": "%s  ·  %s" % (meta, ar(human_size(size))),
                "size": size or 0, "kind": kind, "audio_id": audio_id,
                "state": "idle", "percent": 0}

    for fmt in formats:
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        ext = (fmt.get("ext") or "").lower()
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        if (vcodec == "none" and acodec == "none") or ext in {"", "mhtml", "jpg", "png"}:
            continue
        if not fmt.get("format_id") or fmt.get("has_drm"):
            continue
        height = fmt.get("height")
        audio_ext = ext in {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
        if vcodec is None and acodec is None and ext in {
                "mp4", "webm", "mkv", "mov", "m4a", "mp3", "opus", "ogg", "oga",
                "aac", "wav", "flac"}:
            # A direct media link has no streams to choose between, but it is a
            # real file: offer it as a single row instead of hiding it.
            if ext == "m4a":
                audio.append(row(fmt, "audio", ar("صوت"), "M4A", size))
            elif audio_ext:
                spare_audio.append(row(fmt, "audio", ar("صوت"), ext.upper(), size))
            elif ext == "mp4":
                video.append(row(fmt, "video", ar("فيديو"), "MP4", size))
            else:
                spare_video.append(row(fmt, "video", ar("فيديو"), ext.upper(), size))
            continue
        if vcodec == "none" or (vcodec is None and audio_ext):
            title = ar("صوت")
            if fmt.get("abr"):
                title = "%s kbps  %s" % (fmt["abr"], title)
            if ext == "m4a":
                audio.append(row(fmt, "audio", title, "M4A", size))
            else:
                spare_audio.append(row(fmt, "audio", title, ext.upper(), size))
            continue
        if acodec == "none":
            # Video without sound is only offered when it can be merged into an
            # MP4 with an M4A track.
            if (ext != "mp4" or not merge_audio or not vcodec
                    or not vcodec.lower().startswith(("avc1", "avc3", "h264"))):
                continue
            total = (size or 0) + (merge_audio.get("filesize")
                                   or merge_audio.get("filesize_approx") or 0)
            video.append(row(fmt, "merge",
                             ("%dp  مع دمج الصوت" % height) if height else ar("فيديو  مع دمج الصوت"),
                             "MP4", total, merge_audio["format_id"]))
            continue
        if not acodec:
            continue
        title = ("%dp  مع صوت" % height) if height else ar("فيديو  مع صوت")
        if ext == "mp4":
            video.append(row(fmt, "video", title, "MP4", size))
        else:
            spare_video.append(row(fmt, "video", title, ext.upper(), size))

    if not video:
        video = spare_video
    if not audio:
        audio = spare_audio
    video.sort(key=lambda item: -(item["size"] or 0))
    audio.sort(key=lambda item: -(item["size"] or 0))
    return video + audio


def count_cookie_lines(text):
    """Count Netscape cookie rows in a cookies.txt body."""
    count = 0
    for line in (text or "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if len(line.split("\t")) >= 6:
            count += 1
    return count



def download_target():
    """The folder a finished download goes to when there is no MediaStore.

    Termux gives ~/storage/downloads once the user has run termux-setup-storage;
    otherwise fall back to ~/Downloads. The app's own subfolder is created inside.
    """
    shared = Path.home() / "storage" / "downloads"
    base = shared if shared.is_dir() else Path.home() / "Downloads"
    folder = base / "HowWhyDownloader"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def publish_download(source):
    if platform != "android":
        folder = download_target()
        candidate = folder / source.name
        n = 2
        while candidate.exists():
            candidate = folder / f"{source.stem} ({n}){source.suffix}"
            n += 1
        shutil.move(source, candidate)
        return "Downloads/HowWhyDownloader"

    # Downloads added by this app do not require broad storage permission on Android 11+.
    from jnius import autoclass

    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    resolver = activity.getContentResolver()
    values = autoclass("android.content.ContentValues")()
    Downloads = autoclass("android.provider.MediaStore$Downloads")
    values.put("_display_name", source.name)
    values.put("mime_type", MEDIA_MIME.get(source.suffix.lower())
                or mimetypes.guess_type(source.name)[0] or "application/octet-stream")
    values.put("relative_path", "Download/HowWhyDownloader/")
    values.put("is_pending", "1")
    uri = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise OSError("Android could not create a file in Downloads")
    try:
        descriptor = resolver.openFileDescriptor(uri, "w")
        if descriptor is None:
            raise OSError("Android could not open the Downloads file")
        with os.fdopen(descriptor.detachFd(), "wb") as output, source.open("rb") as input_file:
            shutil.copyfileobj(input_file, output)
        values.clear()
        values.put("is_pending", "0")
        if resolver.update(uri, values, None, None) != 1:
            raise OSError("Android could not finish publishing the download")
    except Exception:
        resolver.delete(uri, None, None)
        raise
    return "Downloads/HowWhyDownloader"




# ---------- cookies ----------
def cookie_path():
    return app_files_dir() / "cookies.txt"


def refresh_cookie_status():
    try:
        text = cookie_path().read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""
    count = count_cookie_lines(text)
    status = (ar("كوكيز محفوظة: ") + str(count)) if count else ar("مفيش كوكيز")
    set_state(cookie_count=count, cookie_status=status)
    return count


def save_cookies(text):
    """Store a cookies.txt body. The page posts text, never a file path."""
    if count_cookie_lines(text or "") <= 0:
        say(ar("مفيش كوكيز صالحة في النص"))
        return False
    path = cookie_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        say(ar("مش قادر أحفظ الكوكيز"))
        return False
    refresh_cookie_status()
    say(ar("الكوكيز اتسجلت، جرب تاني"))
    return True


def clear_cookies():
    try:
        cookie_path().unlink()
    except OSError:
        pass
    refresh_cookie_status()
    say(ar("الكوكيز اتمسحت"))
    return True


def ydl_options(**extra):
    opts = {
        "noplaylist": True,
        "quiet": True,
        "logger": media_log,
        "plugin_dirs": [],
        "no_warnings": True,
        "windowsfilenames": True,
    }
    cookie = cookie_path()
    if STATE["cookie_count"] and cookie.is_file():
        opts["cookiefile"] = str(cookie)
    opts.update(extra)
    return opts


# ---------- actions ----------
def start_scan(url):
    url = (url or "").strip()
    if STATE["busy"]:
        return False
    if not url.startswith(("http://", "https://")):
        say(ar("رابط غير صحيح"), bad=True)
        return False
    set_state(busy=True, status=ar("بيفحص الجودات..."), progress=0.0,
              rows=[], selected=-1, scanned_url="", title="", url=url)
    threading.Thread(target=_scan, args=(url,), daemon=True).start()
    return True


def _scan(url):
    try:
        import yt_dlp

        with yt_dlp.YoutubeDL(ydl_options(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as error:
        set_state(busy=False)
        if any(site in url.lower() for site in ("instagram.com", "facebook.com", "fb.watch")):
            say(ar("الموقع ده غالبا محتاج كوكيز. افتح كوكيز والصق الملف وجرب تاني"), bad=True)
        else:
            say(ar("فشل الفحص: ") + str(error)[:70], bad=True)
        return
    rows = build_rows(info.get("formats") or [], merge_available())
    title = str(info.get("title") or "")[:60]
    set_state(busy=False, rows=rows, selected=0 if rows else -1,
              scanned_url=url, title=title)
    say((ar("العنوان: ") + title[:40]) if rows else ar("مفيش جودات اتلاقت"))
    journal({"event": "scan", "url": url, "title": title, "rows": rows,
             "status": STATE["status"]})


def select_row(index):
    rows = STATE["rows"]
    try:
        index = int(index)
    except (TypeError, ValueError):
        return False
    if 0 <= index < len(rows):
        set_state(selected=index, status=rows[index]["short"])
        return True
    return False


def find_row(value):
    """The page posts a row id; an index still works for older callers."""
    rows = STATE["rows"]
    for index, row in enumerate(rows):
        if str(row["id"]) == str(value):
            return index
    try:
        index = int(value)
    except (TypeError, ValueError):
        return -1
    return index if 0 <= index < len(rows) else -1


def start_download(value):
    if STATE["busy"]:
        return False
    rows = STATE["rows"]
    if not rows:
        say(ar("اعمل فحص الاول"))
        return False
    index = find_row(value)
    if index < 0:
        say(ar("اختار جودة الاول"))
        return False
    url = STATE["url"]
    if STATE["scanned_url"] != url:
        say(ar("افحص الرابط الجديد الاول"))
        return False
    chosen = rows[index]
    set_state(busy=True, selected=index, progress=0.0, status=ar("بيتحمل..."),
              active=chosen["id"])
    set_row(chosen["id"], state="active", percent=0)
    journal({"event": "row", "id": chosen["id"], "state": "active", "percent": 0})
    threading.Thread(target=_download, args=(url, chosen), daemon=True).start()
    return True


def _download_one(url, format_id, folder, suffix, lo, hi, row_id=None):
    import yt_dlp

    folder.mkdir()
    opts = ydl_options(
        outtmpl=str(folder / ("%(title).70s [%(id)s] (" + suffix + ").%(ext)s")),
        format=lambda ctx: (fmt for fmt in ctx.get("formats", []) if fmt.get("format_id") == format_id),
        progress_hooks=[lambda data: _hook(data, lo, hi, row_id)],
    )
    with yt_dlp.YoutubeDL(opts) as ydl:
        result = ydl.download([url])
    outputs = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size > 0
               and p.suffix not in {".part", ".ytdl", ".tmp"}]
    if result != 0 or len(outputs) != 1:
        raise OSError("No complete media file was downloaded")
    return outputs[0]


def _download(url, chosen):
    row_id = chosen["id"]
    try:
        with tempfile.TemporaryDirectory(dir=stage_dir()) as staging:
            root = Path(staging)
            if chosen["kind"] == "merge":
                video = _download_one(url, chosen["id"], root / "video", "فيديو", 0, 65, row_id)
                audio = _download_one(url, chosen["audio_id"], root / "audio", "صوت", 65, 85, row_id)
                say(ar("بيدمج الفيديو والصوت..."))
                output = root / (video.stem.replace(" (فيديو)", "") + ".mp4")
                merge_media(video, audio, output)
            else:
                suffix = "صوت" if chosen["kind"] == "audio" else "فيديو"
                output = _download_one(url, chosen["id"], root / "media", suffix, 0, 92, row_id)
            set_progress(95)
            target = publish_download(output)
        set_progress(100)
        set_row(row_id, state="done", percent=100)
        journal({"event": "row", "id": row_id, "state": "done", "percent": 100})
        say(ar("تم التحميل في: ") + str(target))
    except Exception as error:
        set_progress(0)
        set_row(row_id, state="failed", percent=0)
        journal({"event": "row", "id": row_id, "state": "failed", "percent": 0})
        say(ar("فشل التحميل: ") + str(error)[:70], bad=True)
    finally:
        set_state(busy=False, active=None)


def _hook(data, lo, hi, row_id=None):
    if data.get("status") == "downloading":
        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        done = data.get("downloaded_bytes", 0)
        if total:
            value = lo + min(1.0, done / total) * (hi - lo)
            set_progress(value)
            if row_id is not None:
                set_row(row_id, percent=round(value))
    elif data.get("status") == "finished":
        set_progress(hi)
        if row_id is not None:
            set_row(row_id, percent=round(hi))


# ---------- HTTP layer ----------
STATIC = {"Cairo-Regular.ttf", "Cairo-Bold.ttf"}

SPLASH = """<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="2">
<title>نازل</title>
<style>html,body{margin:0;min-height:100%;background:#05060a;color:#f2f2f4;
font-family:system-ui,sans-serif;padding:16px 18px;font-size:15px;line-height:1.65}
h1{font-size:20px;margin:0 0 6px}p{margin:0 0 10px;opacity:.8}
ol{margin:0;padding-inline-start:24px}li{margin:3px 0;opacity:.9}
pre{white-space:pre-wrap;font-size:12px;background:rgba(255,255,255,.07);
padding:10px;border-radius:12px;margin-top:12px;color:#ffd0d0;direction:ltr;text-align:left}
.hint{opacity:.5;font-size:12px;margin-top:16px}</style></head>
<body><h1>نازل</h1><p>%s</p><ol>%s</ol>%s
<p class="hint">الشاشة دي بتتحدّث لوحدها. لو فضلت واقفة أكتر من دقيقة، صوّرها وابعتها.</p>
</body></html>"""


def startup_page():
    """The splash: what ran, what failed, and what to do about it."""
    items = "".join("<li>%s</li>" % html.escape(line) for line in STARTUP) or "<li>لسه مفيش خطوات</li>"
    error = STARTUP_ERROR[0]
    if error:
        head = ar("التطبيق وقف قبل ما يفتح الصفحة")
        block = "<pre>%s</pre>" % html.escape(error[-1500:])
    elif READY.is_set():
        head = ar("الصفحة جاهزة بس الويب فيو ماوصلش ليها. اقفل التطبيق وافتحه تاني.")
        block = ""
    else:
        head = ar("بيبدأ…")
        block = ""
    return SPLASH % (head, items, block)


class Handler(BaseHTTPRequestHandler):
    server_version = "HowWhyDownloader/2.0"
    protocol_version = "HTTP/1.1"

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        """Reject DNS-rebinding style requests that arrive under another name."""
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port)

    def _authorised(self):
        """Loopback is shared with every other app on the phone, so prove the caller.

        The page cannot read the cookie (it is HttpOnly), so the cookie is the
        only credential any route accepts. /boot is the single route that trades
        the token for it.
        """
        if not self._host_ok():
            return False
        cookies = self.headers.get("Cookie") or ""
        return (COOKIE + "=" + TOKEN) in [part.strip() for part in cookies.split(";")]

    def _json(self, payload, code=200):
        self._send(code, json.dumps(payload), "application/json")

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/boot":
            if not self._host_ok() or ("t=" + TOKEN) not in (
                    self.path.split("?", 1)[1] if "?" in self.path else "").split("&"):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            self.send_response(302)
            self.send_header("Set-Cookie", "%s=%s; Path=/; HttpOnly; SameSite=Strict" % (COOKIE, TOKEN))
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if path in ("/", "/index.html") and not self._authorised():
            return self._send(200, startup_page(), "text/html; charset=utf-8")
        if not self._authorised():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        if path in ("/", "/index.html"):
            try:
                page = (WEB_DIR / PAGE_FILE).read_text(encoding="utf-8")
                page = page.replace("__TOKEN__", TOKEN)
            except OSError as error:
                return self._send(500, "page missing: %s" % error, "text/plain; charset=utf-8")
            return self._send(200, page, "text/html; charset=utf-8")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if name not in STATIC:
                return self._send(404, "not found", "text/plain; charset=utf-8")
            try:
                data = (WEB_DIR / name).read_bytes()
            except OSError:
                return self._send(404, "not found", "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            return self._send(200, data, ctype)
        if path == "/api/state":
            return self._json(snapshot())
        if path == "/api/wait":
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            since, timeout = 0, 20.0
            for part in query.split("&"):
                if part.startswith("since="):
                    try:
                        since = int(part[6:])
                    except ValueError:
                        since = 0
                elif part.startswith("timeout="):
                    try:
                        timeout = min(30.0, max(1.0, float(part[8:])))
                    except ValueError:
                        pass
            deadline = time.time() + timeout
            with COND:
                while VERSION <= since and time.time() < deadline:
                    COND.wait(min(0.25, max(0.01, deadline - time.time())))
            return self._json(snapshot())
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        if not self._authorised():
            return self._send(403, "forbidden", "text/plain; charset=utf-8")
        path = self.path.split("?", 1)[0]
        payload = self._body()
        if path == "/api/scan":
            return self._json({"accepted": start_scan(payload.get("url", ""))})
        if path == "/api/select":
            return self._json({"selected": select_row(payload.get("index", -1))})
        if path == "/api/download":
            return self._json({"accepted": start_download(
                payload.get("id", payload.get("index", -1)))})
        if path == "/api/cookies":
            return self._json({"saved": save_cookies(payload.get("text") or "")})
        if path == "/api/cookies/clear":
            return self._json({"cleared": clear_cookies()})
        if path == "/api/js-error":
            detail = "JavaScript error in the page\n%s\n%s:%s\n%s" % (
                payload.get("message"), payload.get("source"), payload.get("line"),
                payload.get("stack"))
            report_crash(detail)
            return self._json({"logged": True})
        self._send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, *args):
        pass


def preload():
    """Import yt-dlp off the request path so the first scan is not slow."""
    try:
        import yt_dlp  # noqa: F401
    except Exception as error:
        report_crash("yt-dlp failed to import: %r\n" % (error,))


class OpenHandler(Handler):
    """Last resort on the loader's own port: the splash, and nothing else."""

    def _authorised(self):
        return False

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, startup_page(), "text/html; charset=utf-8")
        return self._send(403, "forbidden", "text/plain; charset=utf-8")


def start_servers():
    """Bind one random port on IPv4 and IPv6 loopback; return (port, servers).

    The loader pings "localhost" but loads "127.0.0.1", so both families have to
    answer or the app can sit on the loading screen forever.
    """
    try:
        v4 = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as error:
        log_line("port %d is busy (%r); taking any free port" % (PORT, error))
        v4 = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = v4.server_address[1]
    servers = [v4]
    try:
        class V6Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        servers.append(V6Server(("::1", port), Handler))
    except OSError as error:
        log_line("IPv6 loopback not bound: %r" % (error,))
    for server in servers:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return port, servers


def show_in_webview(url):
    """Hand the URL to the activity and send external links to the browser."""
    try:
        from jnius import autoclass

        try:
            activity.mOpenExternalLinksInBrowser = True
        except Exception as error:
            log_line("could not route external links to the browser: %r" % (error,))
        activity.loadUrl(url)
        return True
    except Exception as error:
        log_line("could not open the page in the WebView: %r" % (error,))
        return False


CHANNEL_ID = "nazel-service"
NOTIFICATION_ID = 1


def post_notification(text):
    """A visible, low-importance notification keeps the service process alive.

    p4a starts the service foreground on a channel it makes IMPORTANCE_NONE, so
    the notification it posts is invisible. This reposts ours on a low-importance
    channel, through the service instance itself.
    """
    try:
        from jnius import autoclass

        service = autoclass("org.kivy.android.PythonService").mService
        if service is None:
            return False
        Context = autoclass("android.content.Context")
        Manager = autoclass("android.app.NotificationManager")
        Channel = autoclass("android.app.NotificationChannel")
        Builder = autoclass("android.app.Notification$Builder")
        PendingIntent = autoclass("android.app.PendingIntent")
        Intent = autoclass("android.content.Intent")
        manager = service.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(
            Channel(CHANNEL_ID, ar("نازل"), Manager.IMPORTANCE_LOW))
        builder = Builder(service, CHANNEL_ID)
        builder.setContentTitle(ar("نازل"))
        builder.setContentText(text)
        builder.setSmallIcon(service.getApplicationInfo().icon)
        builder.setOngoing(True)
        builder.setOnlyAlertOnce(True)
        try:
            Class = autoclass("java.lang.Class")
            Intent = autoclass("android.content.Intent")
            PendingIntent = autoclass("android.app.PendingIntent")
            target = Class.forName("org.kivy.android.PythonActivity")
            flags = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
            builder.setContentIntent(
                PendingIntent.getActivity(service, 0, Intent(service, target), flags))
        except Exception as error:
            log_line("notification without a tap target: %r" % (error,))
        service.startForeground(NOTIFICATION_ID, builder.build())
        return True
    except Exception as error:
        log_line("could not post the service notification: %r" % (error,))
        return False


def run_service():
    """The service process: it owns the local server and the download engine.

    It is started only from the activity, it rebuilds what it shows from the
    journal, and it keeps running after the activity is gone.
    """
    sys.excepthook = excepthook
    replay_journal()
    refresh_cookie_status()
    post_notification(ar("بيحمل في الخلفية"))
    try:
        port, _servers = start_servers()
    except Exception:
        detail = "the service could not start the local server:\n" + traceback.format_exc()
        log_line(detail)
        write_crash(detail)
        sys.exit(1)
    write_port(port)
    log_line("service serving on 127.0.0.1:%d" % port)
    threading.Thread(target=preload, daemon=True).start()
    while True:
        time.sleep(3600)


def start_background_service():
    """Start the foreground service from the activity, and only from here."""
    try:
        from jnius import autoclass

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        service_class = autoclass(activity.getPackageName() + ".ServiceNazel")
        service_class.start(activity, "")
        return True
    except Exception as error:
        log_line("could not start the background service: %r" % (error,))
        return False


def ask_notification_permission():
    """Android 13+ hides the service notification until this is granted."""
    try:
        from android.permissions import Permission, request_permissions

        request_permissions([Permission.POST_NOTIFICATIONS])
    except Exception as error:
        log_line("notification permission not requested: %r" % (error,))


def wait_for_port(timeout=20.0):
    """Wait for the service to answer on loopback, and return its port."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        port = read_port()
        if port:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    return port
            except OSError:
                pass
        time.sleep(0.2)
    return 0


def main():
    """Diagnostic startup: no service, everything visible on the splash."""
    sys.excepthook = excepthook
    breadcrumb(ar("بدء التشغيل"))
    try:
        refresh_cookie_status()
        breadcrumb(ar("الكوكيز اتقرأت"))
    except Exception:
        breadcrumb(ar("قراءة الكوكيز فشلت"), traceback.format_exc().splitlines()[-1][:120])
    try:
        port, _servers = start_servers()
        breadcrumb(ar("السيرفر اشتغل على 127.0.0.1:%d" % port))
    except Exception:
        detail = traceback.format_exc()
        STARTUP_ERROR[0] = detail
        breadcrumb(ar("السيرفر فشل"), detail.splitlines()[-1][:120])
        write_crash(detail)
        while True:
            time.sleep(3600)
    write_port(port)
    threading.Thread(target=preload, daemon=True).start()
    breadcrumb(ar("yt-dlp بيحمّل في الخلفية"))
    READY.set()
    url = "http://127.0.0.1:%d/boot?t=%s" % (port, TOKEN)
    breadcrumb(ar("الصفحة جاهزة"))
    try:
        folder = app_files_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "url.txt").write_text(url + "\n", encoding="utf-8")
    except Exception:
        pass
    print(url, flush=True)
    if IS_ANDROID:
        if show_in_webview(url):
            breadcrumb(ar("الويب فيو اتحوّل للصفحة"))
        else:
            breadcrumb(ar("تحويل الويب فيو فشل"))
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
