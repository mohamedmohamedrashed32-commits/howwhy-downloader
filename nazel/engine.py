"""Scanning and downloading: one job at a time, on a worker thread."""
import logging
import re
import shutil
import tempfile
import threading
from pathlib import Path

from . import android, config, cookies, formats, muxer, sites, storage
from .logs import log

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
PARTIAL_SUFFIXES = {".part", ".ytdl", ".tmp"}
STAGING = "staging"

media_log = logging.getLogger("nazel.yt_dlp")


def extract_url(text):
    """Share sheets often paste a sentence around the link; keep the link."""
    match = URL_IN_TEXT.search(text or "")
    return match.group(0) if match else ""


def clean_staging():
    """Remove partial files left by a process that was killed mid-download."""
    shutil.rmtree(config.files_dir() / STAGING, ignore_errors=True)


def preload():
    """Import yt-dlp before the first scan needs it."""
    try:
        import yt_dlp  # noqa: F401
    except Exception as error:
        log("yt-dlp failed to import: %r" % (error,))


def _short(error):
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(error))
    return text.removeprefix("ERROR: ")[:90]


class Engine:
    def __init__(self, state):
        self.state = state
        self.worker = None

    def options(self, url, **extra):
        opts = {
            "noplaylist": True,
            "playlist_items": "1",  # a post with several videos gives the first
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "no_color": True,
            "logger": media_log,
            "plugin_dirs": [],
            "windowsfilenames": True,
            "socket_timeout": 20,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
        }
        if self.state.cookie_count and cookies.path().is_file():
            opts["cookiefile"] = str(cookies.path())
        opts.update(sites.ydl_options(url))
        opts.update(extra)
        return opts

    def _start(self, target, *args):
        def run():
            try:
                target(*args)
            finally:
                android.detach_thread()

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    # ----- scan
    def scan(self, text):
        url = extract_url(text)
        if not url:
            if not self.state.busy:
                self.state.say("رابط غير صحيح", bad=True)
            return False
        if not self.state.claim(url=url, title="", rows=[], progress=0.0,
                                status="بيفحص الجودات...", status_bad=False):
            return False
        self._start(self._scan, url)
        return True

    def _scan(self, url):
        try:
            import yt_dlp

            with yt_dlp.YoutubeDL(self.options(url, skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
            entries = info.get("entries")
            if entries is not None:
                info = next((e for e in entries if e), {})
            found = info.get("formats") or ([info] if info.get("url") else [])
            rows = formats.build_rows(found, muxer.available())
            title = str(info.get("title") or "")[:60]
        except Exception as error:
            log("scan failed: %r" % (error,))
            self.state.say(sites.failure_hint(url) or "فشل الفحص: " + _short(error), bad=True)
        else:
            if rows:
                self.state.update(rows=rows, title=title, status="العنوان: " + title[:40])
            else:
                self.state.say("مفيش جودات اتلاقت", bad=True)
        finally:
            self.state.update(busy=False)
            self.state.save()

    # ----- download
    def download(self, row_id):
        row = self.state.find_row(row_id)
        if row is None:
            if not self.state.busy:
                self.state.say("اعمل فحص الاول", bad=True)
            return False
        if not self.state.claim(progress=0.0, status="بيتحمل...", status_bad=False):
            return False
        self.state.set_row(row["id"], state="active", percent=0)
        self.state.save()
        self._start(self._download, self.state.url, row)
        return True

    def _download(self, url, row):
        lock = None
        try:
            lock = android.acquire_wake_lock() if config.IS_ANDROID else None
            staging = config.files_dir() / STAGING
            staging.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=staging) as folder:
                output = self._produce(url, row, Path(folder))
                self.state.set_progress(row["id"], 95)
                target = storage.publish(output)
        except Exception as error:
            log("download failed: %r" % (error,))
            self.state.set_row(row["id"], state="failed", percent=0)
            self.state.update(progress=0.0)
            self.state.say("فشل التحميل: " + _short(error), bad=True)
        else:
            self.state.set_row(row["id"], state="done", percent=100)
            self.state.update(progress=100)
            self.state.say("تم التحميل في: " + target)
        finally:
            android.release_wake_lock(lock)
            self.state.update(busy=False)
            self.state.save()

    def _produce(self, url, row, root):
        """Download what a row needs and return the single finished file."""
        if row["kind"] != "merge":
            suffix = "صوت" if row["kind"] == "audio" else "فيديو"
            return self.fetch(url, row["id"], root / "media", suffix, row["id"], 0, 92)
        video = self.fetch(url, row["id"], root / "video", "فيديو", row["id"], 0, 75)
        audio = self.fetch(url, row["audio_id"], root / "audio", "صوت", row["id"], 75, 90)
        self.state.say("بيدمج الفيديو والصوت...")
        output = root / (video.stem.removesuffix(" (فيديو)") + ".mp4")
        muxer.merge(video, audio, output)
        return output

    def fetch(self, url, format_id, folder, suffix, row_id, low, high):
        """Download exactly one format into `folder`, mapping progress to low..high."""
        import yt_dlp

        folder.mkdir()
        best = [low]

        def progress(data):
            fraction = None
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            if data.get("status") == "finished":
                fraction = 1.0
            elif total:
                fraction = (data.get("downloaded_bytes") or 0) / total
            elif data.get("fragment_count"):
                fraction = (data.get("fragment_index") or 0) / data["fragment_count"]
            if fraction is not None:
                # estimates move around: never let the bar go backwards
                best[0] = max(best[0], low + min(1.0, fraction) * (high - low))
                self.state.set_progress(row_id, best[0])

        def select(context):
            return (f for f in context.get("formats", []) if str(f.get("format_id")) == format_id)

        # .100B limits BYTES: Arabic and emoji titles overflow a character limit
        template = "%(title).100B [%(id).40B] (" + suffix + ").%(ext)s"
        opts = self.options(url, outtmpl=str(folder / template), format=select,
                            progress_hooks=[progress])
        with yt_dlp.YoutubeDL(opts) as ydl:
            code = ydl.download([url])
        outputs = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size > 0
                   and p.suffix not in PARTIAL_SUFFIXES]
        if code != 0 or len(outputs) != 1:
            raise OSError("الملف مانزلش كامل")
        return outputs[0]
