"""How & Why Downloader - Android app (Kivy + yt-dlp).
Dark glass UI. Same job as the Termux script: scan qualities with sizes, then
download video or audio into the phone's Download folder.
"""
import logging
import mimetypes
import os
import shutil
import tempfile
import threading
from pathlib import Path

os.environ.setdefault("KIVY_NO_ARGS", "1")

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.metrics import dp
from kivy.lang import Builder
from kivy.properties import (
    ListProperty,
    NumericProperty,
    StringProperty,
)
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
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
    values.put("mime_type", mimetypes.guess_type(source.name)[0] or "application/octet-stream")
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
        resolver.update(uri, values, None, None)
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
        opts.update(extra)
        return opts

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
            self.say(ar("فشل الفحص: ") + str(error)[:70])
            return

        rows = []
        for fmt in info.get("formats") or []:
            size = fmt.get("filesize") or fmt.get("filesize_approx")
            ext = (fmt.get("ext") or "").lower()
            vcodec = fmt.get("vcodec")
            acodec = fmt.get("acodec")
            if (vcodec == "none" and acodec == "none") or ext in {"", "mhtml", "jpg", "png"}:
                continue
            if not fmt.get("format_id"):
                continue
            audio_ext = ext in {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
            if vcodec == "none" or (vcodec is None and audio_ext):
                kind = "audio"
                short = ar("صوت")
                if fmt.get("abr"):
                    short = f"{fmt['abr']} kbps  {short}"
            else:
                kind = "video_only" if acodec == "none" else "video"
                track = ("بدون صوت" if kind == "video_only" else "مع صوت") if acodec else "فيديو"
                short = ar(track)
                if fmt.get("height"):
                    short = f"{fmt['height']}p  {short}"
            label = f"{short}  ·  {ext.upper()}  ·  {ar(human_size(size))}"
            rows.append({"id": fmt["format_id"], "label": label, "short": short, "size": size or 0, "kind": kind})
        rows.sort(key=lambda r: ({"video": 0, "audio": 1, "video_only": 2}[r["kind"]], -r["size"]))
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

    def _download(self, url, chosen):
        try:
            import yt_dlp

            suffix = {"audio": "صوت", "video": "فيديو", "video_only": "فيديو بدون صوت"}[chosen["kind"]]
            with tempfile.TemporaryDirectory(dir=app_files_dir()) as staging:
                opts = self.ydl_options(
                    outtmpl=str(Path(staging) / ("%(title).70s [%(id)s] (" + suffix + ").%(ext)s")),
                    format=chosen["id"],
                    progress_hooks=[self._hook],
                )
                with yt_dlp.YoutubeDL(opts) as ydl:
                    result = ydl.download([url])
                outputs = [path for path in Path(staging).iterdir() if path.is_file() and path.stat().st_size > 0]
                if result != 0 or len(outputs) != 1:
                    raise OSError("No complete media file was downloaded")
                target = publish_download(outputs[0])
            self.busy = False
            self.set_progress(100)
            self.say(ar("تم التحميل في: ") + str(target))
        except Exception as error:
            self.busy = False
            self.say(ar("فشل التحميل: ") + str(error)[:70])

    def _hook(self, data):
        if data.get("status") == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes", 0)
            if total:
                self.set_progress(done * 100.0 / total)
        elif data.get("status") == "finished":
            self.set_progress(100)
            self.say(ar("بيجهز الملف..."))


if __name__ == "__main__":
    DownloaderApp().run()
