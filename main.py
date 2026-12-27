"""How & Why Downloader - Android app (Kivy + yt-dlp).
Dark glass UI. Same job as the Termux script: scan qualities with sizes, then
download video or audio into the phone's Download folder.
"""
import logging
import mimetypes
import os
import shutil
import sys
import tempfile
import traceback
import threading
from pathlib import Path

os.environ.setdefault("KIVY_NO_ARGS", "1")
os.environ.setdefault("YTDLP_NO_PLUGINS", "1")

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.metrics import dp
from kivy.lang import Builder
from kivy.properties import (
    BooleanProperty,
    ListProperty,
    NumericProperty,
    StringProperty,
)
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.base import ExceptionHandler, ExceptionManager
from kivy.utils import platform

# ---------- Arabic shaping ----------
try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    def ar(text):
        try:
            return get_display(arabic_reshaper.reshape(text))
        except Exception:
            return text

except Exception:  # pragma: no cover

    def ar(text):
        return text


media_log = logging.getLogger("nazel.yt_dlp")
media_log.setLevel(logging.WARNING)


KV = """
#:import dp kivy.metrics.dp

<GlassButton>:
    background_normal: ''
    background_color: 0, 0, 0, 0
    color: 1, 1, 1, 0.94
    font_name: app.font_regular
    font_size: '15sp'
    canvas.before:
        Color:
            rgba: self.fill
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(18)]
        Color:
            rgba: self.border
        Line:
            rounded_rectangle: self.x, self.y, self.width, self.height, dp(18)
            width: dp(1)
        Color:
            rgba: 1, 1, 1, 0.06
        RoundedRectangle:
            pos: self.x + dp(2), self.top - dp(9)
            size: self.width - dp(4), dp(7)
            radius: [dp(16), dp(16), 0, 0]

<GlassCard@BoxLayout>:
    canvas.before:
        Color:
            rgba: 1, 1, 1, 0.05
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(22)]
        Color:
            rgba: 1, 1, 1, 0.13
        Line:
            rounded_rectangle: self.x, self.y, self.width, self.height, dp(22)
            width: dp(1)
        Color:
            rgba: 1, 1, 1, 0.07
        RoundedRectangle:
            pos: self.x + dp(2), self.top - dp(10)
            size: self.width - dp(4), dp(8)
            radius: [dp(20), dp(20), 0, 0]

<GlassBar>:
    canvas:
        Color:
            rgba: 1, 1, 1, 0.09
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(6)]
        Color:
            rgba: 0.35, 0.78, 1, 0.95
        RoundedRectangle:
            pos: self.pos
            size: self.width * (self.value / 100.0), self.height
            radius: [dp(6)]

BoxLayout:
    orientation: 'vertical'
    padding: dp(16), dp(18), dp(16), dp(14)
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: 0.027, 0.031, 0.043, 1
        Rectangle:
            pos: self.pos
            size: self.size
        Color:
            rgba: 0.12, 0.42, 0.85, 0.20
        Ellipse:
            pos: self.x - dp(120), self.top - dp(260)
            size: dp(340), dp(340)
        Color:
            rgba: 0.35, 0.18, 0.65, 0.16
        Ellipse:
            pos: self.right - dp(200), self.y - dp(160)
            size: dp(330), dp(330)

    Label:
        text: 'How & Why Downloader'
        size_hint_y: None
        height: dp(34)
        color: 1, 1, 1, 1
        font_name: app.font_bold
        font_size: '21sp'
        halign: 'center'

    Label:
        text: app.subtitle
        size_hint_y: None
        height: dp(20)
        color: 1, 1, 1, 0.45
        font_name: app.font_regular
        font_size: '12sp'

    GlassCard:
        size_hint_y: None
        height: dp(58)
        padding: dp(14), dp(4)
        TextInput:
            id: url
            hint_text: app.hint_url
            background_color: 0, 0, 0, 0
            foreground_color: 1, 1, 1, 0.95
            hint_text_color: 1, 1, 1, 0.35
            cursor_color: 0.35, 0.78, 1, 1
            font_name: app.font_regular
            font_size: '15sp'
            multiline: False
            halign: 'right' if not self.text else 'left'
            padding: dp(4), dp(14)

    BoxLayout:
        size_hint_y: None
        height: dp(50)
        spacing: dp(10)
        GlassButton:
            text: app.btn_scan
            tone: 'normal'
            on_release: app.scan()
        GlassButton:
            text: app.btn_download
            tone: 'accent'
            on_release: app.download()

    BoxLayout:
        size_hint_y: None
        height: dp(42)
        spacing: dp(10)
        GlassButton:
            text: app.btn_cookies
            tone: 'normal'
            on_release: app.toggle_cookies()
        Label:
            text: app.cookie_status
            color: 1, 1, 1, 0.5
            font_name: app.font_regular
            font_size: '11sp'
            halign: 'right'
            valign: 'middle'
            text_size: self.width, None

    BoxLayout:
        orientation: 'vertical'
        size_hint_y: None
        height: dp(216) if app.cookie_open else 0
        opacity: 1 if app.cookie_open else 0
        disabled: not app.cookie_open
        spacing: dp(8)
        Label:
            text: app.cookie_hint
            size_hint_y: None
            height: dp(18)
            color: 1, 1, 1, 0.45
            font_name: app.font_regular
            font_size: '10sp'
            text_size: self.width, None
            halign: 'right'
        GlassCard:
            padding: dp(10), dp(6)
            TextInput:
                id: cookie_text
                hint_text: app.hint_cookies
                multiline: True
                font_name: app.font_regular
                font_size: '10sp'
                background_color: 0, 0, 0, 0
                foreground_color: 1, 1, 1, 0.9
                hint_text_color: 1, 1, 1, 0.3
                cursor_color: 0.35, 0.78, 1, 1
        BoxLayout:
            size_hint_y: None
            height: dp(42)
            spacing: dp(8)
            GlassButton:
                text: app.btn_cookie_save
                tone: 'accent'
                on_release: app.save_cookies()
            GlassButton:
                text: app.btn_cookie_pick
                tone: 'normal'
                on_release: app.pick_cookie_file()
            GlassButton:
                text: app.btn_cookie_clear
                tone: 'normal'
                on_release: app.clear_cookies()

    Label:
        text: app.status
        size_hint_y: None
        height: dp(24)
        color: 1, 1, 1, 0.62
        font_name: app.font_regular
        font_size: '12sp'
        shorten: True
        text_size: self.width, None
        halign: 'center'

    GlassBar:
        value: app.progress
        size_hint_y: None
        height: dp(7)

    ScrollView:
        do_scroll_x: False
        bar_width: dp(3)
        GridLayout:
            id: formats
            cols: 1
            size_hint_y: None
            height: self.minimum_height
            spacing: dp(8)
"""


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
    if platform == "android":
        try:
            from android.storage import app_storage_path

            return Path(app_storage_path())
        except Exception:
            pass
    return Path.home()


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
    """List the qualities we can actually finish on this device."""
    rows = []
    audio = compatible_merge_audio(formats) if allow_merge else None
    for fmt in formats:
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        ext = (fmt.get("ext") or "").lower()
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        if (vcodec == "none" and acodec == "none") or ext in {"", "mhtml", "jpg", "png"}:
            continue
        if not fmt.get("format_id") or fmt.get("has_drm"):
            continue
        audio_ext = ext in {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
        if vcodec == "none" or (vcodec is None and audio_ext):
            kind = "audio"
            short = ar("صوت")
            if fmt.get("abr"):
                short = f"{fmt['abr']} kbps  {short}"
        else:
            kind = "video"
            if acodec == "none":
                # Video without sound is only offered when we can merge a track into it.
                if (not audio or ext != "mp4" or not vcodec
                        or not vcodec.lower().startswith(("avc1", "avc3", "h264"))):
                    continue
                kind = "merge"
                size = (size or 0) + (audio.get("filesize") or audio.get("filesize_approx") or 0)
                short = ar("مع دمج الصوت")
            elif not acodec:
                continue
            else:
                short = ar("مع صوت")
            if fmt.get("height"):
                short = f"{fmt['height']}p  {short}"
        label = f"{short}  ·  {ext.upper()}  ·  {ar(human_size(size))}"
        rows.append({"id": fmt["format_id"], "label": label, "short": short, "size": size or 0,
                     "kind": kind, "audio_id": audio["format_id"] if kind == "merge" else None})
    rows.sort(key=lambda r: (r["kind"] == "audio", -r["size"]))
    return rows


def count_cookie_lines(text):
    """Count Netscape cookie rows in a cookies.txt body."""
    count = 0
    for line in (text or "").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if len(line.split("\t")) >= 6:
            count += 1
    return count


def write_crash(text):
    """Save a traceback where the user can find it, next to the downloads.

    Two destinations, tried independently: the app files directory first, then a
    MediaStore copy under Download/HowWhyDownloader. A failure in either one never
    skips the other, so a traceback that cannot be published is still on disk.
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
    """Write the traceback, send it to stderr, then let it through untouched.

    Never swallows: the caller re-raises so p4a shows its own dialog with the
    traceback on screen, which is the only signal left if the file write fails.
    """
    write_crash(text)
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except Exception:
        pass


class CrashHandler(ExceptionHandler):
    def handle_exception(self, inst):
        report_crash("".join(traceback.format_exception(type(inst), inst, inst.__traceback__)))
        return ExceptionManager.RAISE


def publish_download(source):
    if platform != "android":
        folder = Path.home() / "Downloads" / "HowWhyDownloader"
        folder.mkdir(parents=True, exist_ok=True)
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


class GlassButton(Button):
    tone = StringProperty("normal")
    fill = ListProperty([1, 1, 1, 0.07])
    border = ListProperty([1, 1, 1, 0.15])

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.bind(tone=self._refresh)
        self._refresh()

    def _refresh(self, *_):
        if self.tone == "accent":
            self.fill = [0.22, 0.58, 1.0, 0.30]
            self.border = [0.42, 0.78, 1.0, 0.55]
        elif self.tone == "selected":
            self.fill = [0.22, 0.58, 1.0, 0.24]
            self.border = [0.42, 0.78, 1.0, 0.60]
        else:
            self.fill = [1, 1, 1, 0.06]
            self.border = [1, 1, 1, 0.14]


class GlassBar(BoxLayout):
    value = NumericProperty(0)


class DownloaderApp(App):
    status = StringProperty("")
    progress = NumericProperty(0)
    rows = ListProperty([])
    selected = NumericProperty(-1)
    busy = False
    scanned_url = ""

    subtitle = StringProperty("")
    hint_url = StringProperty("")
    btn_scan = StringProperty("")
    btn_download = StringProperty("")
    btn_cookies = StringProperty("")
    btn_cookie_save = StringProperty("")
    btn_cookie_pick = StringProperty("")
    btn_cookie_clear = StringProperty("")
    hint_cookies = StringProperty("")
    cookie_hint = StringProperty("")
    cookie_status = StringProperty("")
    cookie_open = BooleanProperty(False)
    cookie_count = 0
    _cookie_request = 4711
    font_regular = StringProperty("DejaVuSans.ttf")
    font_bold = StringProperty("Cairo-Bold.ttf")

    def build(self):
        self.title = "How & Why Downloader"
        base = Path(__file__).parent
        for name, file in (("Cairo", "Cairo-Regular.ttf"), ("CairoBold", "Cairo-Bold.ttf")):
            try:
                LabelBase.register(name=name, fn_regular=str(base / file))
            except Exception:
                pass
        if (base / "Cairo-Bold.ttf").exists():
            self.font_bold = str(base / "Cairo-Bold.ttf")
        if (base / "DejaVuSans.ttf").exists():
            self.font_regular = str(base / "DejaVuSans.ttf")
        self.subtitle = ar("محمل فيديو وصوت")
        self.hint_url = ar("الصق رابط الفيديو هنا")
        self.btn_scan = ar("افحص الجودات")
        self.btn_download = ar("تحميل")
        self.btn_cookies = ar("كوكيز")
        self.btn_cookie_save = ar("حفظ")
        self.btn_cookie_pick = ar("اختار ملف")
        self.btn_cookie_clear = ar("مسح")
        self.hint_cookies = ar("الصق محتوى ملف cookies.txt هنا")
        self.cookie_hint = ar("انستجرام وفيس بوك محتاجين كوكيز، يوتيوب وتيك توك مش محتاجين")
        self.refresh_cookie_status()
        self.status = ar("جاهز")
        self.root_widget = Builder.load_string(KV)
        return self.root_widget

    # ---------- helpers ----------
    def say(self, text):
        Clock.schedule_once(lambda *_: setattr(self, "status", text), 0)

    def set_progress(self, value):
        Clock.schedule_once(lambda *_: setattr(self, "progress", value), 0)

    def ydl_options(self, **extra):
        opts = {
            "noplaylist": True,
            "quiet": True,
            "logger": media_log,
            "plugin_dirs": [],
            "no_warnings": True,
            "windowsfilenames": True,
        }
        cookie = self.cookie_path()
        if self.cookie_count and cookie.is_file():
            opts["cookiefile"] = str(cookie)
        opts.update(extra)
        return opts

    # ---------- cookies ----------
    def cookie_path(self):
        return app_files_dir() / "cookies.txt"

    def refresh_cookie_status(self):
        try:
            text = self.cookie_path().read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        self.cookie_count = count_cookie_lines(text)
        if self.cookie_count:
            self.cookie_status = ar("كوكيز محفوظة: ") + str(self.cookie_count)
        else:
            self.cookie_status = ar("مفيش كوكيز")

    def toggle_cookies(self):
        self.cookie_open = not self.cookie_open

    def save_cookies(self, text=None):
        if text is None:
            text = self.root_widget.ids.cookie_text.text if self.root_widget is not None else ""
        if count_cookie_lines(text) <= 0:
            self.say(ar("مفيش كوكيز صالحة في النص"))
            return False
        path = self.cookie_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError:
            self.say(ar("مش قادر أحفظ الكوكيز"))
            return False
        self.refresh_cookie_status()
        self.say(ar("الكوكيز اتسجلت، جرب تاني"))
        return True

    def clear_cookies(self):
        try:
            self.cookie_path().unlink()
        except OSError:
            pass
        if self.root_widget is not None:
            self.root_widget.ids.cookie_text.text = ""
        self.refresh_cookie_status()
        self.say(ar("الكوكيز اتمسحت"))

    def pick_cookie_file(self):
        if platform != "android":
            self.say(ar("اختيار الملف على الموبايل بس"))
            return
        try:
            from android import activity as android_activity
            from jnius import autoclass

            Intent = autoclass("android.content.Intent")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            intent = Intent(Intent.ACTION_GET_CONTENT)
            intent.setType("text/*")
            intent.addCategory(Intent.CATEGORY_OPENABLE)
            android_activity.bind(on_activity_result=self._on_cookie_result)
            PythonActivity.mActivity.startActivityForResult(intent, self._cookie_request)
            self.say(ar("اختار ملف الكوكيز"))
        except Exception:
            self.say(ar("مقدرتش أفتح الملفات، الصق المحتوى بدل كده"))

    def _on_cookie_result(self, request, result, intent):
        if request != self._cookie_request:
            return
        try:
            from android import activity as android_activity

            android_activity.unbind(on_activity_result=self._on_cookie_result)
        except Exception:
            pass
        if result != -1 or intent is None:
            self.say(ar("مفيش ملف اتختار"))
            return
        try:
            from jnius import autoclass

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            stream = activity.getContentResolver().openInputStream(intent.getData())
            reader = autoclass("java.io.BufferedReader")(autoclass("java.io.InputStreamReader")(stream))
            lines = []
            while True:
                line = reader.readLine()
                if line is None:
                    break
                lines.append(line)
            reader.close()
            stream.close()
            text = "\n".join(lines)
        except Exception:
            self.say(ar("مقدرتش أقرا الملف، الصق المحتوى بدل كده"))
            return
        if self.root_widget is not None:
            self.root_widget.ids.cookie_text.text = text
        self.save_cookies(text)

    def render_rows(self):
        box = self.root_widget.ids.formats
        box.clear_widgets()
        for index, row in enumerate(self.rows):
            btn = GlassButton(
                text=row["label"],
                size_hint_y=None,
                height=dp(50),
                halign="right",
                valign="middle",
                tone="selected" if index == self.selected else "normal",
            )
            btn.bind(on_release=lambda inst, i=index: self.pick(i))
            box.add_widget(btn)

    def pick(self, index):
        self.selected = index
        self.render_rows()
        self.say(self.rows[index]["short"])

    # ---------- actions ----------
    def scan(self):
        if self.busy:
            return
        url = self.root_widget.ids.url.text.strip()
        if not url.startswith(("http://", "https://")):
            self.say(ar("رابط غير صحيح"))
            return
        self.busy = True
        self.scanned_url = ""
        self.selected = -1
        self.rows = []
        self.render_rows()
        self.say(ar("بيفحص الجودات..."))
        self.progress = 0
        threading.Thread(target=self._scan, args=(url,), daemon=True).start()

    def _scan(self, url):
        try:
            import yt_dlp

            with yt_dlp.YoutubeDL(self.ydl_options(skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as error:
            self.busy = False
            if any(site in url.lower() for site in ("instagram.com", "facebook.com", "fb.watch")):
                self.say(ar("الموقع ده غالبا محتاج كوكيز. افتح كوكيز والصق الملف وجرب تاني"))
            else:
                self.say(ar("فشل الفحص: ") + str(error)[:70])
            return

        rows = build_rows(info.get("formats") or [], platform == "android")
        self.scanned_url = url
        self.rows = rows
        self.selected = 0 if rows else -1
        self.busy = False
        if rows:
            self.say(ar("العنوان: " + str(info.get("title", ""))[:40]))
        else:
            self.say(ar("مفيش جودات اتلاقت"))
        Clock.schedule_once(lambda *_: self.render_rows(), 0)

    def download(self):
        if self.busy:
            return
        if not self.rows:
            self.say(ar("اعمل فحص الاول"))
            return
        if self.selected < 0:
            self.say(ar("اختار جودة الاول"))
            return
        url = self.root_widget.ids.url.text.strip()
        if self.scanned_url != url:
            self.say(ar("افحص الرابط الجديد الاول"))
            return
        chosen = self.rows[self.selected]
        self.busy = True
        self.progress = 0
        self.say(ar("بيتحمل..."))
        threading.Thread(target=self._download, args=(url, chosen), daemon=True).start()

    def _download_one(self, url, format_id, folder, suffix, lo, hi):
        import yt_dlp

        folder.mkdir()
        opts = self.ydl_options(
            outtmpl=str(folder / ("%(title).70s [%(id)s] (" + suffix + ").%(ext)s")),
            format=lambda ctx: (fmt for fmt in ctx.get("formats", []) if fmt.get("format_id") == format_id),
            progress_hooks=[lambda data: self._hook(data, lo, hi)],
        )
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = ydl.download([url])
        outputs = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size > 0
                   and p.suffix not in {".part", ".ytdl", ".tmp"}]
        if result != 0 or len(outputs) != 1:
            raise OSError("No complete media file was downloaded")
        return outputs[0]

    def _download(self, url, chosen):
        try:
            with tempfile.TemporaryDirectory(dir=stage_dir()) as staging:
                root = Path(staging)
                if chosen["kind"] == "merge":
                    video = self._download_one(url, chosen["id"], root / "video", "فيديو", 0, 65)
                    audio = self._download_one(url, chosen["audio_id"], root / "audio", "صوت", 65, 85)
                    self.say(ar("بيدمج الفيديو والصوت..."))
                    output = root / (video.stem.replace(" (فيديو)", "") + ".mp4")
                    mux_mp4_android(video, audio, output)
                else:
                    suffix = "صوت" if chosen["kind"] == "audio" else "فيديو"
                    output = self._download_one(url, chosen["id"], root / "media", suffix, 0, 92)
                self.set_progress(95)
                target = publish_download(output)
            self.set_progress(100)
            self.say(ar("تم التحميل في: ") + str(target))
        except Exception as error:
            self.set_progress(0)
            self.say(ar("فشل التحميل: ") + str(error)[:70])
        finally:
            self.busy = False

    def _hook(self, data, lo, hi):
        if data.get("status") == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes", 0)
            if total:
                self.set_progress(lo + min(1.0, done / total) * (hi - lo))
        elif data.get("status") == "finished":
            self.set_progress(hi)


def excepthook(kind, value, tb):
    report_crash("".join(traceback.format_exception(kind, value, tb)))
    sys.__excepthook__(kind, value, tb)


def main():
    ExceptionManager.add_handler(CrashHandler())
    sys.excepthook = excepthook
    try:
        DownloaderApp().run()
    except BaseException:
        report_crash(traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
