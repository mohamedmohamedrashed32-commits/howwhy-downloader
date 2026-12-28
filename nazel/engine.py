"""Media scanning and a durable, bounded download queue."""
import logging
import re
import shutil
import threading
import time
from pathlib import Path

from . import android, config, cookies, downloads, formats, jobs, muxer, sites, storage
from .logs import log

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
PARTIAL_SUFFIXES = {".part", ".ytdl", ".tmp"}
MAX_WORKERS = 2
media_log = logging.getLogger("nazel.yt_dlp")


class PauseRequested(Exception):
    pass


class CancelRequested(Exception):
    pass


def extract_url(text):
    match = URL_IN_TEXT.search(text or "")
    return match.group(0).rstrip(".,!?،؛:)]}»\'\"") if match else ""


def clean_staging():
    """Legacy cleanup only; durable job folders are deliberately untouched."""
    shutil.rmtree(config.files_dir() / "staging", ignore_errors=True)


def preload():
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
        self.worker = None  # compatibility for existing diagnostics/tests
        self.job_store = jobs.JobStore()
        self._lock = threading.RLock()
        self._merge_lock = threading.Lock()
        self._queue = []
        self._active = set()
        self._controls = {}
        self._scan_running = False
        (config.files_dir() / "staging").mkdir(parents=True, exist_ok=True)
        self._reconcile_rows()

    def _reconcile_rows(self):
        """Reflect persisted jobs into current scan rows when IDs still match."""
        by_format = {}
        for job in self.job_store.list():
            if job.get("url") != self.state.url:
                continue
            by_format.setdefault(job["format_id"], []).append(job)
        with self.state._changed:
            for row in self.state.rows:
                candidates = by_format.get(str(row.get("id")), [])
                if candidates:
                    job = candidates[-1]
                    if job["state"] in ("queued", "running", "paused", "failed", "done", "cancelled"):
                        row["state"] = "queued" if job["state"] == "queued" else ("active" if job["state"] == "running" else job["state"])
                        row["percent"] = int(job["percent"] or 0)
                        row["job_id"] = job["id"]
            self.state._bump()

    def options(self, url, **extra):
        opts = {
            "noplaylist": True, "playlist_items": "1", "quiet": True,
            "no_warnings": True, "noprogress": True, "no_color": True,
            "logger": media_log, "plugin_dirs": [], "windowsfilenames": True,
            "socket_timeout": 20, "retries": 5, "fragment_retries": 5,
            "concurrent_fragment_downloads": 4, "continuedl": True,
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

    def scan(self, text):
        url = extract_url(text)
        if not url:
            if not self.state.busy:
                self.state.say("رابط غير صحيح", bad=True)
            return False
        if not self.state.claim(url=url, title="", rows=[], progress=0.0,
                                status="بيفحص الجودات...", status_bad=False):
            return False
        with self._lock:
            self._scan_running = True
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
                self._reconcile_rows()
            else:
                self.state.say("مفيش جودات اتلاقت", bad=True)
        finally:
            with self._lock:
                self._scan_running = False
                busy = bool(self._active or self._queue)
            self.state.update(busy=busy)
            self.state.save()

    def download(self, row_id):
        row = self.state.find_row(row_id)
        if row is None:
            if not self.state.busy:
                self.state.say("اعمل فحص الاول", bad=True)
            return False
        with self._lock:
            if self._scan_running:
                self.state.say("استنى الفحص يخلص", bad=True)
                return False
            # A failed retry is a new attempt; discard only that failed attempt's
            # private partial folder, never any already-published media.
            for previous in self.job_store.list():
                if previous["format_id"] == str(row_id) and previous["state"] == "failed":
                    shutil.rmtree(Path(previous["folder"]), ignore_errors=True)
            folder = config.files_dir() / "jobs" / "pending"
            job = self.job_store.create(self.state.url, row, folder)
            folder = config.files_dir() / "jobs" / job["id"]
            job = self.job_store.update(job["id"], folder=str(folder))
            self._controls[job["id"]] = {"pause": False, "cancel": False}
            self._queue.append(job["id"])
            self.state.set_row(row["id"], state="queued", percent=0, job_id=job["id"])
            self.state.update(busy=True, progress=self._aggregate_locked(),
                              status="في قائمة التحميل...")
            self.state.save()
            self._dispatch_locked()
        return True

    def _dispatch_locked(self):
        while self._queue and len(self._active) < MAX_WORKERS:
            job_id = self._queue.pop(0)
            job = self.job_store.get(job_id)
            if not job or job["state"] not in ("queued", "paused"):
                continue
            self._active.add(job_id)
            self.job_store.update(job_id, state="running", error="")
            queued_job = self.job_store.get(job_id)
            self.state.set_row(queued_job["format_id"], state="active")
            thread = threading.Thread(target=self._run_job, args=(job_id,), daemon=True)
            self.worker = thread
            thread.start()

    def _aggregate_locked(self):
        jobs_now = [self.job_store.get(i) for i in self._active]
        jobs_now = [j for j in jobs_now if j]
        return (sum(int(j["percent"] or 0) for j in jobs_now) / len(jobs_now)
                if jobs_now else 0.0)

    def _find_row_for_job(self, job):
        row = self.state.find_row(job["format_id"])
        if row is None:
            return None
        return row

    def _run_job(self, job_id):
        job = self.job_store.get(job_id)
        control = self._controls.setdefault(job_id, {"pause": False, "cancel": False})
        lock = None
        try:
            lock = android.acquire_wake_lock() if config.IS_ANDROID else None
            root = Path(job["folder"])
            root.mkdir(parents=True, exist_ok=True)
            row = self._find_row_for_job(job) or {
                "id": job["format_id"], "audio_id": job["audio_format_id"],
                "kind": job["kind"]}
            output = self._produce(job["url"], row, root, job_id, control)
            self._check_control(control)
            self.job_store.update(job_id, percent=95)
            target = storage.publish(output, row["kind"])
            try:
                if control.get("cancel"):
                    if config.IS_ANDROID:
                        android.delete_content_uri(target.get("uri", ""))
                    else:
                        Path(target.get("path", "")).unlink(missing_ok=True)
                    raise CancelRequested()
            except CancelRequested:
                raise
            record = downloads.add(self.state.title, target, row["kind"])
            self.job_store.update(job_id, state="done", percent=100,
                                  published_uri=record.get("uri", ""), error="")
            self.state.set_row(job["format_id"], state="done", percent=100)
            shutil.rmtree(root, ignore_errors=True)
            self.state.say("تم التحميل: " + str(target.get("location", target.get("display_name", "Downloads/Nazel"))))
        except PauseRequested:
            self.job_store.update(job_id, state="paused", error="متوقف مؤقتًا")
            self.state.set_row(job["format_id"], state="paused")
            self.state.say("التحميل متوقف مؤقتًا")
        except CancelRequested:
            self.job_store.update(job_id, state="cancelled", percent=0, error="")
            self.state.set_row(job["format_id"], state="cancelled", percent=0)
            shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            self.state.say("تم إلغاء التحميل")
        except Exception as error:
            log("download failed: %r" % (error,))
            self.job_store.update(job_id, state="failed", error=_short(error))
            self.state.set_row(job["format_id"], state="failed")
            self.state.say("فشل التحميل: " + _short(error), bad=True)
        finally:
            android.release_wake_lock(lock)
            with self._lock:
                self._active.discard(job_id)
                self._controls.pop(job_id, None)
                self.state.update(progress=self._aggregate_locked(),
                                  busy=bool(self._scan_running or self._active or self._queue))
                self._dispatch_locked()
                self.state.save()
                remaining = bool(self._active or self._queue)
                aggregate = self._aggregate_locked()
            if config.IS_ANDROID:
                if remaining:
                    android.update_notification("بيتحمل... %d%%" % int(aggregate), aggregate)
                else:
                    final_job = self.job_store.get(job_id) or {}
                    final_text = {"done": "تم التحميل", "failed": "فشل التحميل",
                                  "cancelled": "تم الإلغاء", "paused": "متوقف مؤقتًا"}.get(
                                      final_job.get("state"), "جاهز للتحميل")
                    android.update_notification(final_text, 100 if final_job.get("state") == "done" else None,
                                                finished=True)
            android.detach_thread()

    def pause(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] not in ("queued", "running"):
                return False
            if job.get("phase") == "merging":
                return False
            if job["state"] == "queued":
                self._queue = [x for x in self._queue if x != job_id]
                self.job_store.update(job_id, state="paused")
                self.state.set_row(job["format_id"], state="paused")
                return True
            control = self._controls.get(job_id)
            if control is None:
                return False
            control["pause"] = True
            return True

    def resume(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] != "paused":
                return False
            control = {"pause": False, "cancel": False}
            self._controls[job_id] = control
            self.job_store.update(job_id, state="queued", error="")
            self._queue.append(job_id)
            self.state.set_row(job["format_id"], state="queued")
            self.state.update(busy=True, status="تمت إضافة التحميل للاستكمال")
            self._dispatch_locked()
            return True

    def cancel(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] in ("done", "cancelled"):
                return False
            if job_id in self._queue:
                self._queue.remove(job_id)
                self.job_store.update(job_id, state="cancelled", percent=0)
                self.state.set_row(job["format_id"], state="cancelled", percent=0)
                shutil.rmtree(Path(job["folder"]), ignore_errors=True)
                return True
            if job["state"] == "paused":
                self.job_store.update(job_id, state="cancelled", percent=0, error="")
                self.state.set_row(job["format_id"], state="cancelled", percent=0)
                shutil.rmtree(Path(job["folder"]), ignore_errors=True)
                return True
            control = self._controls.get(job_id)
            if control is None:
                return False
            control["cancel"] = True
            return True

    def cancel_all(self):
        """Cancel queued and active transfers, used by the notification action."""
        with self._lock:
            had_work = bool(self._active or self._queue)
            if not had_work:
                return
            for job_id in list(self._queue):
                job = self.job_store.get(job_id)
                if job:
                    self.job_store.update(job_id, state="cancelled", percent=0)
                    self.state.set_row(job["format_id"], state="cancelled", percent=0)
                    shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            self._queue.clear()
            for job_id in list(self._active):
                control = self._controls.get(job_id)
                if control is not None:
                    control["cancel"] = True
            no_active = not self._active
        if no_active and had_work and config.IS_ANDROID:
            android.update_notification("تم الإلغاء", finished=True)

    def list_jobs(self):
        return self.job_store.list()

    @staticmethod
    def _check_control(control):
        if control.get("cancel"):
            raise CancelRequested()
        if control.get("pause"):
            raise PauseRequested()

    def _produce(self, url, row, root, job_id=None, control=None):
        if row["kind"] != "merge":
            if job_id:
                self.job_store.update(job_id, phase="downloading")
            suffix = "صوت" if row["kind"] == "audio" else "فيديو"
            return self.fetch(url, row["id"], root / "media", suffix,
                              job_id, 0, 92, control)
        video = self.fetch(url, row["id"], root / "video", "فيديو",
                           job_id, 0, 75, control)
        self._check_control(control or {})
        audio = self.fetch(url, row["audio_id"], root / "audio", "صوت",
                           job_id, 75, 90, control)
        self._check_control(control or {})
        if job_id:
            self.job_store.update(job_id, phase="merging")
        self.state.say("بيدمج الفيديو والصوت...")
        if config.IS_ANDROID:
            with self._lock:
                aggregate = self._aggregate_locked()
            android.update_notification("بيدمج الفيديو والصوت...", aggregate)
        output = root / (video.stem.removesuffix(" (فيديو)") + ".mp4")
        with self._merge_lock:
            self._check_control(control or {})
            muxer.merge(video, audio, output)
        self._check_control(control or {})
        if job_id:
            self.job_store.update(job_id, phase="complete")
        return output

    def fetch(self, url, format_id, folder, suffix, job_id, low, high, control=None):
        import yt_dlp
        folder.mkdir(parents=True, exist_ok=True)
        best = [low]
        last_notification = [0.0]

        def progress(data):
            self._check_control(control or {})
            fraction = None
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            if data.get("status") == "finished":
                fraction = 1.0
            elif total:
                fraction = (data.get("downloaded_bytes") or 0) / total
            elif data.get("fragment_count"):
                fraction = (data.get("fragment_index") or 0) / data["fragment_count"]
            if fraction is not None:
                best[0] = max(best[0], low + min(1.0, fraction) * (high - low))
                if job_id:
                    self.job_store.update(job_id, percent=int(best[0]),
                                          bytes=int(data.get("downloaded_bytes") or 0))
                    job = self.job_store.get(job_id)
                    self.state.set_row(job["format_id"], percent=int(best[0]))
                    with self._lock:
                        self.state.update(progress=self._aggregate_locked())
                else:
                    self.state.set_progress(format_id, best[0])
                if config.IS_ANDROID:
                    now = time.monotonic()
                    if now - last_notification[0] >= 1.0 or fraction >= 1.0:
                        last_notification[0] = now
                        with self._lock:
                            aggregate = self._aggregate_locked()
                        android.update_notification("بيتحمل... %d%%" % int(aggregate), aggregate)

        def select(context):
            return (f for f in context.get("formats", [])
                    if str(f.get("format_id")) == str(format_id))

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
