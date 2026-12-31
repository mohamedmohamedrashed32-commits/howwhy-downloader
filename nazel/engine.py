"""Media scanning and a durable, bounded download queue."""
import logging
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import android, config, cookies, downloads, formats, jobs, muxer, native, sites, storage, settings
from .logs import log, log_exception

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
PARTIAL_SUFFIXES = {".part", ".ytdl", ".tmp"}
media_log = logging.getLogger("nazel.yt_dlp")


class PauseRequested(Exception):
    pass


class CancelRequested(Exception):
    pass


def extract_url(text):
    """Extract one safe HTTP(S) URL from plain text at the app boundary."""
    match = URL_IN_TEXT.search(str(text or ""))
    if not match:
        return ""
    candidate = match.group(0).rstrip(".,!?،؛:)]}»\'\"")
    try:
        parsed = urlsplit(candidate)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return ""
        # Accessing port also validates malformed bracket/port syntax.
        _ = parsed.port
    except ValueError:
        return ""
    return candidate


def clean_staging():
    """Legacy cleanup only; durable job folders are deliberately untouched."""
    shutil.rmtree(config.files_dir() / "staging", ignore_errors=True)


def preload():
    try:
        import yt_dlp  # noqa: F401
    except Exception as error:
        log("yt-dlp failed to import: %r" % (error,))


ANSI = re.compile(r"\x1b\[[0-9;]*m")
DETAIL_LIMIT = 170


def _detail(error):
    """The exception's own words, trimmed to something a screenshot can hold."""
    text = ANSI.sub("", str(error or ""))
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    chosen = next((line for line in lines if line.upper().startswith("ERROR:")), lines[-1])
    if chosen.upper().startswith("ERROR:"):
        chosen = chosen[len("ERROR:"):].strip()
    return chosen[:DETAIL_LIMIT]


def _short(error):
    """Arabic explanation plus the real cause; the raw trace stays in nazel.log.

    The cause is kept on purpose: a screenshot of the row has to say what broke,
    and a generic line hides exactly the thing that needs fixing.
    """
    detail = _detail(error)
    raw = detail.lower()
    hint = ""
    if "429" in raw or "confirm you're not a bot" in raw or "sign in" in raw or "login" in raw:
        hint = "YouTube رفض الطلب. افتح الإعدادات والصق كوكيز حديثة."
    elif any(token in raw for token in ("timed out", "timeout", "connection", "network", "dns", "temporary failure")):
        hint = "مشكلة في الاتصال بالإنترنت. راجع الشبكة وحاول تاني."
    elif "no space left" in raw or "enospc" in raw:
        hint = "مساحة الجهاز خلصت. امسح ملفات وحاول تاني."
    elif "javascript runtime" in raw or "js runtime" in raw:
        hint = "YouTube محتاج JavaScript runtime مش موجود في النسخة الحالية."
    elif "unknown url" in raw or "android.net.uri" in raw or "illegalargumentexception" in raw:
        hint = "الرابط المستلم مش صالح. انسخ رابط الفيديو وحاول تاني."
    if hint and detail:
        return "%s (%s)" % (hint, detail)
    if detail:
        return "حصل خطأ: " + detail
    return "حصل خطأ أثناء العملية. راجع الرابط وحاول تاني."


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
        self._scan_epoch = 0
        self._extract_lock = threading.Lock()
        self._direct = {}  # format id -> {"url", "ext", "headers"} from the fallback path
        self._plain = {}   # format id -> {"url", "headers"} for a direct http(s) stream
        self._share_lock = threading.Lock()
        self._shares = {}
        (config.files_dir() / "staging").mkdir(parents=True, exist_ok=True)
        self._reconcile_rows()
        # Only jobs interrupted by process death are auto-resumed. A deliberate
        # pause or a network failure remains paused until the user resumes it.
        self._queue.extend(
            job["id"] for job in self.job_store.list()
            if job["state"] == "paused" and job.get("error") == jobs.INTERRUPTED_ERROR
        )
        if self._queue:
            self._dispatch_locked()

    @property
    def scan_running(self):
        with self._lock:
            return self._scan_running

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
            # A phone link stalls: a two-second socket timeout with no retries
            # turned an ordinary hiccup into a failed download.
            "socket_timeout": 20, "retries": 3, "fragment_retries": 10,
            "concurrent_fragment_downloads": 2, "continuedl": True,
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

    def set_url(self, text):
        """Synchronise the URL field; a non-empty URL starts a fresh scan."""
        url = extract_url(str(text or ""))
        if not str(text or "").strip():
            with self._lock:
                self._scan_epoch += 1
                self._scan_running = False
                self.state.update(url="", title="", rows=[], progress=0.0,
                                  status="", status_bad=False, scan_running=False,
                                  busy=bool(self._active or self._queue))
                self.state.save()
            return True
        return self.scan(url)

    def scan(self, text):
        url = extract_url(str(text or ""))
        if not url:
            self.state.say("الرابط غير صالح. استخدم رابط يبدأ بـ http أو https.", bad=True)
            return False
        with self._lock:
            if self._scan_running and self.state.url == url:
                return False
            # A changed URL supersedes the old scan. Its generation token makes
            # the older worker's eventual result a no-op.
            self._scan_epoch += 1
            epoch = self._scan_epoch
            self._scan_running = True
            self.state.update(url=url, title="", rows=[], progress=0.0,
                              status="بيفحص الجودات...", status_bad=False,
                              scan_running=True, busy=True)
        self._start(self._scan, url, epoch)
        return True

    def _extract(self, url):
        """The site's info dict and the page's two lists.

        A site module that knows how to read the page itself answers first; only
        what it declines, or fails at, reaches yt-dlp.
        """
        quick = sites.extract(url)
        if quick and quick.get("formats"):
            info = {"id": quick.get("id") or "", "title": quick.get("title") or "",
                    "formats": quick["formats"]}
            for fmt in quick["formats"]:
                if fmt.get("url") and formats.direct(fmt):
                    self._plain[str(fmt["format_id"])] = {
                        "url": fmt["url"], "headers": fmt.get("http_headers") or {},
                        "id": info["id"], "ext": fmt.get("ext") or "mp4",
                        "via": "native"}
            duration = int(info.get("duration") or 0)
            log("site module handled %s" % url)
            return info, formats.build_rows(info["formats"], muxer.available(), duration)
        import yt_dlp
        with yt_dlp.YoutubeDL(self.options(url, skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        entries = info.get("entries")
        if entries is not None:
            info = next((e for e in entries if e), {})
        found = info.get("formats") or ([info] if info.get("url") else [])
        for fmt in found:
            if not fmt.get("format_id") or not fmt.get("url"):
                continue
            if not formats.direct(fmt):
                continue
            self._plain[str(fmt["format_id"])] = {
                "url": fmt["url"], "headers": fmt.get("http_headers") or {},
                "id": info.get("id") or "", "ext": fmt.get("ext") or "mp4",
                "via": "native"}
        duration = int(info.get("duration") or 0)
        return info, formats.build_rows(found, muxer.available(), duration)

    def _extract_fallback(self, url):
        """Second extraction path; the module is imported only when it is used."""
        from . import fallback
        info = fallback.search(url)
        for fmt in info.get("formats") or []:
            self._direct[str(fmt["format_id"])] = {
                "url": fmt["url"], "ext": fmt["ext"], "id": info.get("id") or "",
                "headers": fmt.get("http_headers") or fallback.HEADERS,
                "via": "fallback",
            }
        duration = int(info.get("duration") or 0)
        return info, formats.build_rows(info.get("formats") or [], muxer.available(), duration)

    def _scan(self, url, epoch):
        started = time.monotonic()
        found = False
        try:
            try:
                with self._extract_lock:
                    info, rows = self._extract(url)
            except Exception as error:
                log_exception("scan failed", error)
                try:
                    info, rows = self._extract_fallback(url)
                except Exception as second:
                    log("fallback scan failed: %r" % (second,))
                    with self._lock:
                        current = epoch == self._scan_epoch
                    if current:
                        self.state.say(sites.failure_hint(url, error)
                                       or "فشل الفحص: " + _short(error), bad=True)
                    return
                log("fallback scan used for %s" % url)
            title = formats.clean_title(info.get("title"))[:60]
            found = True
        finally:
            with self._lock:
                current = epoch == self._scan_epoch
                if current:
                    self._scan_running = False
                busy = bool(self._scan_running or self._active or self._queue)
            log("milestone scan-done %.3f took=%.3f current=%s"
                % (time.monotonic(), time.monotonic() - started, current))
            if current:
                if found and rows:
                    self.state.update(rows=rows, title=title,
                                      status="العنوان: " + title[:40],
                                      scan_running=False, busy=busy)
                    self._reconcile_rows()
                elif found:
                    self.state.say("مفيش جودات اتلاقت", bad=True)
                    self.state.update(scan_running=False, busy=busy)
                else:
                    self.state.update(scan_running=False, busy=busy)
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
            self._clear_failed(self.state.url, row["id"])
            job = self._enqueue(row, self.state.url, self.state.title)
            self.state.set_row(row["id"], state="queued", percent=0, job_id=job["id"])
            self.state.update(busy=True, progress=self._aggregate_locked(),
                              status="في قائمة التحميل...")
            self.state.save()
            self._dispatch_locked()
        self.sync_notifications()
        return True

    def _clear_failed(self, url, format_id):
        """A failed retry is a new attempt; discard only that attempt's partials."""
        for previous in self.job_store.list():
            if (previous["url"] == url and
                    previous["format_id"] == str(format_id) and previous["state"] == "failed"):
                shutil.rmtree(Path(previous["folder"]), ignore_errors=True)

    def _enqueue(self, row, url, title):
        """Create a durable job for one row and put it on the queue. Caller locks."""
        folder = config.files_dir() / "jobs" / "pending"
        job = self.job_store.create(url, row, folder, title)
        folder = config.files_dir() / "jobs" / job["id"]
        stream = (self._plain.get(str(row.get("id")))
                  or self._direct.get(str(row.get("id"))))
        changes = {"folder": str(folder)}
        if stream:
            # The URL and headers live in memory only during a scan; without this
            # a restart would send the job down the yt-dlp path under a different
            # name and orphan the .part it had already written.
            changes["stream"] = dict(stream)
        job = self.job_store.update(job["id"], **changes)
        self._controls[job["id"]] = {"pause": False, "cancel": False}
        self._queue.append(job["id"])
        return job

    # ----- share sessions: one extraction per incoming share, never the page's
    def share_start(self, text):
        url = extract_url(str(text or ""))
        session = {
            "id": uuid.uuid4().hex, "url": url,
            "status": "scanning" if url else "failed",
            "title": "", "thumbnail": "", "duration": 0,
            "video": [], "audio": [],
            "error": "" if url else "الرابط المستلم مش صالح. انسخ رابط الفيديو وحاول تاني.",
            "job_id": "", "existing": None, "created_at": time.time(),
        }
        with self._share_lock:
            self._prune_shares()
            self._shares[session["id"]] = session
        if url:
            self._start(self._share_extract, session["id"], url)
        return dict(session)

    def share_get(self, session_id):
        with self._share_lock:
            session = self._shares.get(str(session_id))
            return dict(session) if session else None

    def share_pick(self, session_id, row_id):
        with self._share_lock:
            session = self._shares.get(str(session_id))
            if session is None:
                return {"accepted": False, "error": "انتهت الجلسة. جرّب المشاركة تاني."}
            if session["status"] != "ready":
                return {"accepted": False, "error": "الفحص لسه ما خلصش."}
            row = next((r for r in session["video"] + session["audio"]
                        if r["id"] == str(row_id)), None)
            if row is None:
                return {"accepted": False, "error": "الجودة دي مش متاحة."}
            url, title = session["url"], session["title"]
        existing = self._existing_download(url, row["id"])
        if existing:
            return {"accepted": False, "existing": existing,
                    "error": "الملف ده موجود عندك بالفعل."}
        with self._lock:
            self._clear_failed(url, row["id"])
            job = self._enqueue(row, url, title)
            self._dispatch_locked()
        self.sync_notifications()
        with self._share_lock:
            session = self._shares.get(str(session_id))
            if session is not None:
                session["status"] = "started"
                session["job_id"] = job["id"]
        return {"accepted": True, "job_id": job["id"]}

    def _existing_download(self, url, format_id):
        for job in self.job_store.list():
            if (job.get("url") == url and job.get("format_id") == str(format_id)
                    and job.get("state") == "done"):
                return {"job_id": job["id"], "uri": job.get("published_uri", "")}
        return None

    def _fail_share(self, session_id, url, error):
        with self._share_lock:
            session = self._shares.get(session_id)
            if session is not None:
                session.update(status="failed",
                               error=sites.failure_hint(url, error) or _short(error))

    def _share_extract(self, session_id, url):
        try:
            with self._extract_lock:
                info, rows = self._extract(url)
        except Exception as error:
            log("share scan failed: %r" % (error,))
            try:
                info, rows = self._extract_fallback(url)
            except Exception as second:
                log("fallback share scan failed: %r" % (second,))
                self._fail_share(session_id, url, error)
                return
        with self._share_lock:
            session = self._shares.get(session_id)
            if session is None:
                return
            session.update(
                title=formats.clean_title(info.get("title"))[:120],
                thumbnail=str(info.get("thumbnail") or ""),
                duration=int(info.get("duration") or 0),
                video=[r for r in rows if r["kind"] != "audio"],
                audio=[r for r in rows if r["kind"] == "audio"],
            )
            if rows:
                session["status"] = "ready"
            else:
                session.update(status="failed", error="مفيش جودات اتلاقت للرابط ده.")

    def _prune_shares(self, ttl=600):
        now = time.time()
        for key in [k for k, v in self._shares.items() if now - v["created_at"] > ttl]:
            self._shares.pop(key, None)

    def _dispatch_locked(self):
        while self._queue and len(self._active) < settings.get()["max_workers"]:
            job_id = self._queue.pop(0)
            job = self.job_store.get(job_id)
            if not job or job["state"] not in ("queued", "paused"):
                continue
            self._active.add(job_id)
            self.job_store.update(job_id, state="running", error="")
            queued_job = self.job_store.get(job_id)
            self._set_job_row(queued_job, state="active")
            thread = threading.Thread(target=self._run_job, args=(job_id,), daemon=True)
            self.worker = thread
            thread.start()
        self.state.update(progress=self._aggregate_locked(),
                          busy=bool(self._scan_running or self._active or self._queue))

    def _aggregate_locked(self):
        jobs_now = [self.job_store.get(i) for i in self._active]
        jobs_now = [j for j in jobs_now if j]
        return (sum(int(j["percent"] or 0) for j in jobs_now) / len(jobs_now)
                if jobs_now else 0.0)

    def sync_notifications(self, finished=None):
        """Rebuild one notification per queued, running or paused job."""
        if not config.IS_ANDROID:
            return
        try:
            pending = [job for job in self.job_store.list()
                       if job.get("state") in ("queued", "running", "paused")]
            android.sync_job_notifications(pending, finished)
        except Exception as error:
            log("notification sync failed: %r" % (error,))

    def _find_row_for_job(self, job):
        if job.get("url") != self.state.url:
            return None
        row = self.state.find_row(job["format_id"])
        if row is None or row.get("job_id") != job.get("id"):
            return None
        return row

    def _set_job_row(self, job, **changes):
        """Update a visible row only while it still belongs to this exact job."""
        if job.get("url") != self.state.url:
            return False
        row = self.state.find_row(job["format_id"])
        if row is None or row.get("job_id") != job.get("id"):
            return False
        self.state.set_row(job["format_id"], **changes)
        return True

    @staticmethod
    def _is_transient_network_error(error):
        """Network interruptions are resumable; permanent extraction errors are not."""
        message = str(error).lower()
        return any(token in message for token in (
            "timed out", "timeout", "connection", "network", "dns",
            "temporary failure", "name resolution", "unreachable", "broken pipe",
        ))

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
            output = self._produce(job["url"], row, root, job_id, control,
                                   job.get("title") or "")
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
            record = downloads.add(job.get("title") or "نازل", target, row["kind"])
            self.job_store.update(job_id, state="done", percent=100,
                                  published_uri=record.get("uri", ""), error="")
            self._set_job_row(job, state="done", percent=100)
            shutil.rmtree(root, ignore_errors=True)
            self.state.say("تم التحميل: " + str(target.get("location", target.get("display_name", "Downloads/Nazel"))))
        except PauseRequested:
            self.job_store.update(job_id, state="paused", error="متوقف مؤقتًا")
            self._set_job_row(job, state="paused")
            self.state.say("التحميل متوقف مؤقتًا")
        except CancelRequested:
            self.job_store.update(job_id, state="cancelled", percent=0, error="")
            self._set_job_row(job, state="cancelled", percent=0)
            shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            self.state.say("تم إلغاء التحميل")
        except Exception as error:
            log_exception("download failed", error)
            if self._is_transient_network_error(error):
                self.job_store.update(job_id, state="paused", speed=0, error=_short(error))
                self._set_job_row(job, state="paused")
                self.state.say("اتقطع الاتصال؛ التحميل محفوظ وتقدر تستكمله.", bad=True)
            else:
                self.job_store.update(job_id, state="failed", error=_short(error))
                self._set_job_row(job, state="failed")
                self.state.say("فشل التحميل: " + _short(error), bad=True)
        finally:
            android.release_wake_lock(lock)
            with self._lock:
                self._active.discard(job_id)
                self._controls.pop(job_id, None)
                self._dispatch_locked()
                self.state.update(progress=self._aggregate_locked(),
                                  busy=bool(self._scan_running or self._active or self._queue))
                self.state.save()
            if config.IS_ANDROID:
                self.sync_notifications(finished=self.job_store.get(job_id))
            android.detach_thread()

    def pause(self, job_id):
        result = self._pause_locked(job_id)
        self.sync_notifications()
        return result

    def _pause_locked(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] not in ("queued", "running"):
                return False
            if job["state"] == "queued":
                self._queue = [x for x in self._queue if x != job_id]
                self.job_store.update(job_id, state="paused", speed=0)
                self._set_job_row(job, state="paused")
                return True
            control = self._controls.get(job_id)
            if control is None:
                return False
            control["pause"] = True
            return True

    def resume(self, job_id):
        result = self._resume_locked(job_id)
        self.sync_notifications()
        return result

    def _resume_locked(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] != "paused":
                return False
            control = {"pause": False, "cancel": False}
            self._controls[job_id] = control
            self.job_store.update(job_id, state="queued", error="")
            self._queue.append(job_id)
            self._set_job_row(job, state="queued")
            self.state.update(busy=True, status="تمت إضافة التحميل للاستكمال")
            self._dispatch_locked()
            return True

    def cancel(self, job_id):
        result = self._cancel_locked(job_id)
        self.sync_notifications()
        return result

    def _cancel_locked(self, job_id):
        with self._lock:
            job = self.job_store.get(job_id)
            if not job or job["state"] in ("done", "cancelled"):
                return False
            if job_id in self._queue:
                self._queue.remove(job_id)
                self.job_store.update(job_id, state="cancelled", percent=0)
                self._set_job_row(job, state="cancelled", percent=0)
                shutil.rmtree(Path(job["folder"]), ignore_errors=True)
                return True
            if job["state"] == "paused":
                self.job_store.update(job_id, state="cancelled", percent=0, error="")
                self._set_job_row(job, state="cancelled", percent=0)
                shutil.rmtree(Path(job["folder"]), ignore_errors=True)
                return True
            control = self._controls.get(job_id)
            if control is None:
                return False
            control["cancel"] = True
            self.state.say("بيتم الإلغاء...", bad=False)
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
                    self._set_job_row(job, state="cancelled", percent=0)
                    shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            self._queue.clear()
            for job_id in list(self._active):
                control = self._controls.get(job_id)
                if control is not None:
                    control["cancel"] = True
            if had_work:
                self.state.say("بيتم إلغاء التنزيلات...", bad=False)
        self.sync_notifications()

    def list_jobs(self):
        return self.job_store.list()

    @staticmethod
    def _check_control(control):
        if control.get("cancel"):
            raise CancelRequested()
        if control.get("pause"):
            raise PauseRequested()

    @staticmethod
    def _pretty_name(path, name):
        """Give the finished file the name the user saw on the page."""
        clean = re.sub(r'[\\/:*?"<>|]+', " ", str(name or "")).strip()[:90]
        if not clean:
            return path
        target, number = path.with_name(clean + path.suffix), 2
        while target.exists():
            target = path.with_name("%s (%d)%s" % (clean, number, path.suffix))
            number += 1
        path.replace(target)
        return target

    @staticmethod
    def _retryable(error):
        """A cut transfer is worth one more attempt; a refusal is not."""
        message = str(error).lower()
        return any(token in message for token in (
            "http error 403", "http error 404", "http error 416", "http error 429",
            "incompleteread", "connection reset", "connection aborted",
            "remote end closed", "timed out", "timeout", "unable to download",
            "incomplete read", "eof occurred", "broken pipe",
        ))

    def _fetch(self, url, format_id, folder, suffix, job_id, low, high, control):
        """One transfer, with one repair attempt when it is worth it.

        A cut connection is retried against the same URL because the URL is still
        good. An expired media URL is not: those are refused with 403/410 and the
        same URL will keep being refused, so the page is read again first and the
        fresh URL is written back into the job.
        """
        try:
            return self.fetch(url, format_id, folder, suffix, job_id, low, high, control)
        except (PauseRequested, CancelRequested):
            raise
        except Exception as error:
            if self._expired_url(error):
                log("media URL refused; reading the page again: %r" % (error,))
                if self._refresh_stream(url, format_id, job_id):
                    return self.fetch(url, format_id, folder, suffix, job_id, low,
                                      high, control)
                # The page did not give a fresh URL; the ordinary repair still
                # applies, because a 403 can also be a transient refusal.
            if not self._retryable(error):
                raise
            log("retrying the transfer once after: %r" % (error,))
            if job_id:
                self.job_store.update(job_id, phase="retrying")
            return self.fetch(url, format_id, folder, suffix, job_id, low, high, control)

    @staticmethod
    def _expired_url(error):
        """True when the server refused the media URL itself, not the transfer."""
        text = str(error).lower()
        return any(token in text for token in
                   ("http 403", "403:", "http 410", "410:", "forbidden", "expired"))

    def _refresh_stream(self, url, format_id, job_id=None):
        """Read the page again and keep the fresh URL for this format.

        Returns False when the page no longer offers that format, which is a
        real failure rather than something to retry.
        """
        try:
            with self._extract_lock:
                self._extract(url)
        except Exception as error:
            log_exception("re-extraction failed", error)
            return False
        stream = (self._plain.get(str(format_id)) or self._direct.get(str(format_id)))
        if not stream:
            log("re-extraction did not offer format %s any more" % format_id)
            return False
        if job_id:
            self.job_store.update(job_id, stream=dict(stream), phase="downloading")
        return True

    def _produce(self, url, row, root, job_id=None, control=None, name=""):
        if row["kind"] != "merge":
            if job_id:
                self.job_store.update(job_id, phase="downloading")
            suffix = "صوت" if row["kind"] == "audio" else "فيديو"
            produced = self._fetch(url, row["id"], root / "media", suffix,
                                   job_id, 0, 92, control)
            return self._pretty_name(produced, name)
        video = self._fetch(url, row["id"], root / "video", "فيديو",
                            job_id, 0, 75, control)
        self._check_control(control or {})
        audio = self._fetch(url, row["audio_id"], root / "audio", "صوت",
                            job_id, 75, 90, control)
        self._check_control(control or {})
        if job_id:
            self.job_store.update(job_id, phase="finalizing")
        self.state.say("بيكمّل الملف...")
        if config.IS_ANDROID:
            self.sync_notifications()
        output = root / (video.stem.removesuffix(" (فيديو)") + ".mp4")
        with self._merge_lock:
            self._check_control(control or {})
            muxer.merge(video, audio, output, control_check=lambda: self._check_control(control or {}))
        self._check_control(control or {})
        output = self._ensure_media(output)
        if job_id:
            self.job_store.update(job_id, phase="complete")
        return self._pretty_name(output, name)

    def fetch(self, url, format_id, folder, suffix, job_id, low, high, control=None):
        # yt-dlp is imported only where it is actually used: a format the native
        # transfer or a site module can take never needs it.
        folder.mkdir(parents=True, exist_ok=True)
        best = [low]
        last_notification = [0.0]
        sample = {"time": 0.0, "bytes": 0, "speed": 0.0}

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
            report(int(data.get("downloaded_bytes") or 0), fraction)

        def report(downloaded, fraction):
            """One progress update, shared by both download paths."""
            if fraction is not None:
                best[0] = max(best[0], low + min(1.0, fraction) * (high - low))
            now = time.monotonic()
            if not sample["time"]:
                sample["time"], sample["bytes"] = now, downloaded
            elif now - sample["time"] >= 0.5:
                instant = max(0.0, (downloaded - sample["bytes"]) / (now - sample["time"]))
                sample["speed"] = (instant if not sample["speed"]
                                   else sample["speed"] * 0.6 + instant * 0.4)
                sample["time"], sample["bytes"] = now, downloaded
            if job_id:
                self.job_store.update(job_id, percent=int(best[0]),
                                      bytes=downloaded, speed=int(sample["speed"]))
                job = self.job_store.get(job_id)
                self._set_job_row(job, percent=int(best[0]))
                with self._lock:
                    self.state.update(progress=self._aggregate_locked())
            else:
                self.state.set_progress(format_id, best[0])
            if config.IS_ANDROID and (now - last_notification[0] >= 1.0 or fraction == 1.0):
                last_notification[0] = now
                self.sync_notifications()

        stream = (self._plain.get(str(format_id)) or self._direct.get(str(format_id)))
        if stream is None and job_id:
            record = self.job_store.get(job_id) or {}
            stream = record.get("stream") or None
        plain = stream if (stream or {}).get("via", "native") == "native" else None
        if plain and native.available():
            from . import native as native_transfer
            target = folder / ("%s (%s)%s" % (plain.get("id") or "media", format_id, plain.get("ext") or "mp4"))
            state_path = None
            if job_id:
                state_path = config.files_dir() / "jobs" / ("%s.parts" % job_id)
            try:
                native_transfer.download(
                    plain["url"], target, plain.get("headers"),
                    progress=lambda done, total: report(
                        done, (done / total) if total and total > 0 else None),
                    control=control, state_path=state_path)
            except OSError:
                # A pause or cancel is not a failure: let the queue classify it.
                self._check_control(control or {})
                raise
            return self._ensure_media(target)

        direct = self._direct.get(str(format_id))
        if direct is None and (stream or {}).get("via") == "fallback":
            direct = stream
        if direct:
            target = folder / ("%s (%s)%s" % (direct.get("id") or "media", format_id, direct["ext"]))
            from . import fallback
            fallback.download(
                direct["url"], target, direct.get("headers"),
                progress=lambda done, total: (
                    self._check_control(control or {}),
                    report(done, (done / total) if total else None)))
            return self._ensure_media(target)

        def select(context):
            return (f for f in context.get("formats", [])
                    if str(f.get("format_id")) == str(format_id))

        # The file name must not depend on the page title: a title that changes
        # between attempts (view counters, live streams) would make yt-dlp miss
        # the existing .part file and start the transfer over.
        import yt_dlp

        template = "%(id).40B [" + str(format_id) + "] (" + suffix + ").%(ext)s"
        opts = self.options(url, outtmpl=str(folder / template), format=select,
                            progress_hooks=[progress])
        with yt_dlp.YoutubeDL(opts) as ydl:
            code = ydl.download([url])
        outputs = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size >= 1024
                   and p.suffix.lower() not in PARTIAL_SUFFIXES]
        if len(outputs) != 1:
            raise OSError("الملف مانزلش كامل أو حجمه غير صالح")
        if code != 0:
            # yt-dlp returns non-zero when it wanted a remuxer we do not ship.
            # The bytes are on disk and valid, so keep the file.
            log("yt-dlp exited %s but left one file; keeping it" % code)
        return self._ensure_media(outputs[0])

    @staticmethod
    def sniff_container(head):
        """Name the container from its first bytes; "" when it is not media."""
        if len(head) >= 12 and head[4:8] == b"ftyp":
            return ".mp4"
        if head[:4] == b"\x1aE\xdf\xa3":
            return ".webm"
        if len(head) > 376 and head[0] == 0x47 and head[188] == 0x47:
            return ".ts"
        if head[:4] == b"OggS":
            return ".ogg"
        if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
            return ".mp3"
        if head[:4] == b"fLaC":
            return ".flac"
        if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            return ".wav"
        return ""

    @classmethod
    def _ensure_media(cls, path):
        """Keep whatever the site served, under its real container name.

        A stream that arrives as MPEG-TS or WebM is still a playable file, so it
        is saved as-is instead of being refused; only a file that is not media
        at all is rejected.
        """
        if path.stat().st_size < 1024:
            raise OSError("الملف المستلم صغير جدًا ومش فيديو صالح")
        with path.open("rb") as stream:
            head = stream.read(65536)
        detected = cls.sniff_container(head)
        if not detected:
            raise OSError("الملف المستلم مش فيديو أو صوت صالح")
        suffix = path.suffix.lower()
        if detected == ".mp4" and suffix in (".mp4", ".m4a", ".mov"):
            return path
        if suffix == detected:
            return path
        target = path.with_suffix(detected)
        path.replace(target)
        return target
