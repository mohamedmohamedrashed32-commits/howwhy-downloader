"""Media scanning, extraction and transfer; the queue itself is nazel/queue.py."""
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import android, config, cookies, downloads, extract, formats, jobs, muxer, native, publish, queue, sites, settings
from .logs import MediaLogger, log, log_exception
from .transfer import (CancelRequested, PauseRequested, check_control,
                       detail as _detail, ensure_media, expired_url, pretty_name,
                       retryable, short as _short, sniff_container)

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
PARTIAL_SUFFIXES = {".part", ".ytdl", ".tmp"}
media_log = MediaLogger()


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


def safe_thumbnail(value):
    """A page chooses this URL and the WebView fetches it: public https only."""
    url = str(value or "")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").lower()
        if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
            return ""
    except ValueError:
        return ""
    # No bare names, local zones or IP literals (in any notation).
    last = host.rsplit(".", 1)[-1]
    if ("." not in host or ":" in host or last in ("local", "localhost", "internal", "lan")
            or not last[:1].isalpha()):
        return ""
    return url


def clean_staging():
    """Legacy cleanup only; durable job folders are deliberately untouched."""
    shutil.rmtree(config.files_dir() / "staging", ignore_errors=True)


def preload():
    try:
        import yt_dlp  # noqa: F401
    except Exception as error:
        log("yt-dlp failed to import: %r" % (error,))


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

        # The runner gets the pieces it uses, not the engine: the store, the lock,
        # the view state, the queue it drains, the controls it reads, and three
        # callables that belong to the engine.
        self.runner = queue.Queue(
            store=self.job_store, state=self.state, lock=self._lock,
            pending=self._queue, active=self._active, controls=self._controls,
            start_job=self._start_worker, aggregate=self._aggregate_from_active,
            scanning=lambda: self._scan_running, fetch=self._fetch,
            merge_lock=self._merge_lock, notify=self.sync_notifications,
            gate=self._network_gate)

        self._scan_running = False
        self._scan_epoch = 0
        self._extract_lock = threading.Lock()
        self._url_locks = {}
        self._url_locks_guard = threading.Lock()
        self._direct = {}  # format id -> {"url", "ext", "headers"} from the fallback path
        self._plain = {}   # format id -> {"url", "headers"} for a direct http(s) stream
        # url -> {format id -> stream}: a format id repeats across videos, so the
        # only safe way to read one back is to say which page it came from.
        self._by_url = {}
        self._share_lock = threading.Lock()
        self._shares = {}
        (config.files_dir() / "staging").mkdir(parents=True, exist_ok=True)
        self._reconcile_rows()
        # Jobs still waiting their turn, and jobs interrupted by process death,
        # go back in line (oldest first). A deliberate pause or a network failure
        # remains paused until the user resumes it.
        self._queue.extend(
            job["id"] for job in self.job_store.list()
            if job["state"] == "queued"
            or (job["state"] == "paused" and job.get("error") == jobs.INTERRUPTED_ERROR)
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


    def _url_lock(self, url):
        key = str(url or "")
        with self._url_locks_guard:
            lock = self._url_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._url_locks[key] = lock
            return lock

    def options(self, url, **extra):
        return extract.options(self, url, **extra)

    def _extract(self, url):
        return extract.page(self, url)

    def _extract_fallback(self, url):
        return extract.fallback(self, url)

    def _refresh_stream(self, url, format_id, job_id=None):
        return extract.refresh(self, url, format_id, job_id)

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

    def _scan(self, url, epoch):
        started = time.monotonic()
        found = False
        try:
            try:
                with self._url_lock(url):
                    info, rows = self._extract(url)
            except Exception as error:
                log_exception("scan failed", error)
                try:
                    with self._url_lock(url):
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
                # The rows and the title go in under the same lock as the flag:
                # a reader that sees scan_running False must also see the result.
                if current:
                    self._scan_running = False
                    changes = {"scan_running": False,
                               "busy": bool(self._active or self._queue)}
                    if found and rows:
                        changes.update(rows=rows, title=title,
                                       status="العنوان: " + title[:40])
                    self.state.update(**changes)
                busy = bool(self._scan_running or self._active or self._queue)
            log("milestone scan-done %.3f took=%.3f current=%s"
                % (time.monotonic(), time.monotonic() - started, current))
            if current:
                if found and rows:
                    self._reconcile_rows()
                    extract.fill_sizes_async(self, url, rows, epoch)
                elif found:
                    self.state.say("مفيش جودات اتلاقت", bad=True)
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
            # An existing job may already be running: show what it is really doing.
            running = job["state"] == "running"
            self.state.set_row(row["id"], state="active" if running else "queued",
                               percent=int(job.get("percent") or 0), job_id=job["id"])
            self.state.update(busy=True, progress=self._aggregate_locked(),
                              status="في قائمة التحميل...")
            self.state.save()
            self._dispatch_locked()
        self.sync_notifications()
        return True

    def _clear_failed(self, url, format_id):
        """Reuse existing failed job partials for resume instead of wiping downloaded bytes."""
        for previous in self.job_store.list():
            if (previous["url"] == url and
                    previous["format_id"] == str(format_id) and previous["state"] == "failed"):
                folder = Path(str(previous.get("folder") or "-"))
                has_part = folder.is_dir() and any(folder.rglob("*.part"))
                if has_part:
                    self.job_store.update(previous["id"], state="paused", error="")
                else:
                    queue.safe_remove_folder(previous.get("folder"))
                    self.job_store.remove(previous["id"])

    def _streams_for(self, row, url=""):
        """The streams this row needs, captured now, keyed by format id.

        Read at enqueue time on purpose: the scan's dictionaries hold whatever the
        last scan found, and a format id repeats across videos, so a job that
        looked them up later could take another video's URL. Both halves of a
        merge are captured, because the audio request needs its own.
        """
        streams = {}
        from_page = self._by_url.get(str(url or "")) or {}
        for key in ("id", "audio_id"):
            format_id = str(row.get(key) or "")
            if not format_id:
                continue
            stream = (from_page.get(format_id) or self._plain.get(format_id)
                      or self._direct.get(format_id))
            if stream:
                streams[format_id] = dict(stream)
        return streams

    def _live_job(self, url, format_id):
        """The job that is already handling this exact row, if there is one."""
        for job in self.job_store.list():
            if (job.get("url") == url and str(job.get("format_id")) == str(format_id)
                    and job.get("state") in ("queued", "running", "paused")):
                return job
        return None

    def _enqueue(self, row, url, title):
        """Create a durable job for one row and put it on the queue. Caller locks."""
        existing = self._live_job(url, row.get("id"))
        if existing is not None:
            # A second tap on the same quality is the same download, not a
            # second copy of it on disk. A paused one is picked up again, or the
            # tap would report a start that never happens.
            if existing["state"] == "paused":
                self._controls[existing["id"]] = {"pause": False, "cancel": False}
                existing = self.job_store.update(existing["id"], state="queued", error="",
                                                 paused_for_network=False)
                if existing["id"] not in self._queue:
                    self._queue.append(existing["id"])
            return existing
        folder = config.files_dir() / "jobs" / "pending"
        job = self.job_store.create(url, row, folder, title,
                                    streams=self._streams_for(row, url))
        folder = config.files_dir() / "jobs" / job["id"]
        job = self.job_store.update(job["id"], folder=str(folder))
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
        records = None
        for job in self.job_store.list():
            if (job.get("url") == url and job.get("format_id") == str(format_id)
                    and job.get("state") == "done"):
                uri = job.get("published_uri", "")
                # A file the user has since deleted must not block a new download.
                if records is None:
                    records = {item.get("uri"): item for item in downloads.list_downloads()}
                record = records.get(uri)
                if record is None or self._file_gone(record):
                    continue
                return {"job_id": job["id"], "uri": uri}
        return None

    @staticmethod
    def _file_gone(record):
        if config.IS_ANDROID:
            return android.content_uri_exists(record.get("uri", "")) is False
        return not Path(record.get("path", "")).is_file()

    def _fail_share(self, session_id, url, error):
        with self._share_lock:
            session = self._shares.get(session_id)
            if session is not None:
                session.update(status="failed",
                               error=sites.failure_hint(url, error) or _short(error))

    def _share_extract(self, session_id, url):
        try:
            with self._url_lock(url):
                info, rows = self._extract(url)
        except Exception as error:
            log("share scan failed: %r" % (error,))
            try:
                with self._url_lock(url):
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
                thumbnail=safe_thumbnail(info.get("thumbnail")),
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

    def sync_notifications(self, finished=None):
        """Rebuild one notification per queued, running or paused job."""
        if not config.IS_ANDROID:
            return
        if finished and str(finished.get("state") or "") in ("paused", "queued", "running"):
            # A paused job is still pending: it belongs in the list, where its
            # notification carries the resume button, not in the finished slot
            # whose notification has no actions at all.
            finished = None
        try:
            pending = [job for job in self.job_store.list()
                       if job.get("state") in ("queued", "running", "paused")]
            android.sync_job_notifications(pending, finished)
        except Exception as error:
            log("notification sync failed: %r" % (error,))

    _check_control = staticmethod(check_control)
    _pretty_name = staticmethod(pretty_name)
    _retryable = staticmethod(retryable)
    _expired_url = staticmethod(expired_url)
    sniff_container = staticmethod(sniff_container)
    _ensure_media = staticmethod(ensure_media)

    def _network_gate(self):
        """True when a queued download may not start right now.

        Wi-Fi only is a setting, so a download waits for Wi-Fi instead of eating
        the user's data. A lookup that cannot answer does not block anything.
        """
        try:
            if not settings.get()["wifi_only"]:
                return False
        except Exception as error:
            log("settings read failed for the network gate: %r" % (error,))
            return False
        return android.on_wifi() is False

    def clear_temp(self):
        """Delete what is finished with: staging, and the folders of old jobs.

        The partial files of a job that is still queued, running or paused are
        never touched, so this cannot lose a download in progress.
        """
        removed = 0
        staging = config.files_dir() / "staging"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
            removed += 1
        # Only inside the jobs folder, and only a folder this app made: an empty
        # or odd "folder" used to resolve to the current directory, and the
        # current directory on Android is the app's own code.
        base = (config.files_dir() / "jobs").resolve()
        for job in self.job_store.prune():
            raw = str(job.get("folder") or "")
            if not raw:
                continue
            folder = Path(raw).resolve()
            if folder == base or base not in folder.parents:
                continue
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        return removed

    def enforce_network_gate(self):
        """Wi-Fi only is not just a rule for starting: when Wi-Fi goes, running work pauses.

        Pausing keeps the .part, so the download continues from where it stopped
        once Wi-Fi is back; without this it kept spending mobile data.
        """
        try:
            if not settings.get()["wifi_only"]:
                return 0
        except Exception as error:
            log("settings read failed for the network gate: %r" % (error,))
            return 0
        if android.on_wifi() is not False:
            return 0
        paused = 0
        for job in self.job_store.list():
            if job.get("state") != "running":
                continue
            try:
                if self.pause(job["id"]):
                    paused += 1
            except Exception as error:
                log("pause for the network gate failed: %r" % (error,))
        if paused:
            log("Wi-Fi only: paused %d running download(s)" % paused)
        return paused

    NETWORK_RESUME_BACKOFF_SECONDS = 30.0

    def resume_after_network(self, now=None):
        """Start one download the network cut, once the network is back.

        One at a time, and only after a wait: the attempt is its own probe, so a
        network that is still down costs one failed connection, not a loop.
        """
        if android.online() is not True:
            return 0
        moment = time.time() if now is None else now
        waiting = [job for job in self.job_store.list()
                   if job.get("state") == "paused" and job.get("paused_for_network")]
        waiting.sort(key=lambda job: job.get("updated_at") or 0)
        for job in waiting:
            if moment - (job.get("updated_at") or 0) < self.NETWORK_RESUME_BACKOFF_SECONDS:
                continue
            try:
                if self.resume(job["id"]):
                    log("network is back: resuming %s" % job["id"])
                    return 1
            except Exception as error:
                log("resume after the network failed: %r" % (error,))
        return 0

    def pump_gate(self):
        """Let a job that was waiting for Wi-Fi start now that it is back."""
        with self._lock:
            self._dispatch_locked()

    def _start_worker(self, job_id):
        """Start one worker thread for a job the runner has just marked running."""
        thread = threading.Thread(target=self._run_job, args=(job_id,), daemon=True)
        self.worker = thread
        thread.start()

    def _aggregate_from_active(self):
        """Average progress of the jobs running right now."""
        running = [self.job_store.get(item) for item in self._active]
        running = [job for job in running if job]
        return (sum(int(job["percent"] or 0) for job in running) / len(running)
                if running else 0.0)

    # ----- the queue, reached through the engine
    # The server, the notification receiver and the tests all drive the queue
    # through the engine, so these stay as one-line delegations. The queue never
    # calls back into them; it holds what it needs directly.
    def _dispatch_locked(self):
        return self.runner.dispatch_locked()

    def _aggregate_locked(self):
        return self._aggregate_from_active()

    def _find_row_for_job(self, job):
        return self.runner.find_row(job)

    def _set_job_row(self, job, **changes):
        return self.runner.set_row(job, **changes)

    @staticmethod
    def _is_transient_network_error(error):
        return queue.is_transient_network_error(error)

    def _run_job(self, job_id):
        return self.runner.run_job(job_id)

    def pause(self, job_id):
        return self.runner.pause(job_id)

    def _pause_locked(self, job_id):
        return self.runner.pause_locked(job_id)

    def resume(self, job_id):
        return self.runner.resume(job_id)

    def _resume_locked(self, job_id):
        return self.runner.resume_locked(job_id)

    def retry(self, job_id):
        return self.runner.retry(job_id)

    def clear(self, job_id):
        return self.runner.clear(job_id)

    def cancel(self, job_id):
        return self.runner.cancel(job_id)

    def _cancel_locked(self, job_id):
        return self.runner.cancel_locked(job_id)

    def cancel_all(self):
        return self.runner.cancel_all()

    def list_jobs(self):
        return self.runner.list_jobs()

    def _produce(self, url, row, root, job_id=None, control=None, name=""):
        return self.runner.produce(url, row, root, job_id, control, name)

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

        stream = None
        if job_id:
            # Only the job: its map is the one that belongs to this download.
            record = self.job_store.get(job_id) or {}
            stream = (record.get("streams") or {}).get(str(format_id))
            if stream is None:
                legacy = record.get("stream")
                if isinstance(legacy, dict) and str(record.get("format_id")) == str(format_id):
                    stream = legacy
        if stream is None and not job_id:
            stream = (self._plain.get(str(format_id))
                      or self._direct.get(str(format_id)))
        plain = stream if (stream or {}).get("via", "native") == "native" else None
        if plain and native.available():
            from . import native as native_transfer
            ext = str(plain.get("ext") or "mp4").lstrip(".")
            target = folder / ("%s (%s).%s" % (plain.get("id") or "media", format_id, ext))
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
            ext = str(direct.get("ext") or "mp4").lstrip(".")
            target = folder / ("%s (%s).%s" % (direct.get("id") or "media", format_id, ext))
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
