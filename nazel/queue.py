"""The queue: what runs, when, and what the user can do to it.

One job at a time per worker, bounded by the saved setting, with pause, resume
and cancel honoured between chunks rather than at the end. All state lives in the
job store; the queue is built from the pieces it uses, so nothing in here reaches
back into the engine that wires it.
"""
import shutil
from pathlib import Path

from . import android, config, muxer, publish, settings
from .logs import log_exception
from .transfer import (CancelRequested, PauseRequested, check_control,
                       ensure_media, pretty_name, short as _short)


def safe_remove_folder(raw_folder):
    """Remove a job folder only when it is strictly inside files_dir()/jobs."""
    raw = str(raw_folder or "").strip()
    if not raw:
        return False
    try:
        base = (config.files_dir() / "jobs").resolve()
        folder = Path(raw).resolve()
    except OSError:
        return False
    if folder == base or base not in folder.parents:
        return False
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
        return True
    return False


class Queue:
    """Dispatch and progress aggregation, built from the pieces it uses.

    It gets the store, the lock, the view state, the pending list, the active
    set, the controls, and the engine's transfer pieces: start a worker, read the
    current scan flag, run one transfer, take the merge lock, refresh the
    notifications. Nothing here reaches into the engine itself; the rows it
    touches are read and written through the view state.
    """

    def __init__(self, store, state, lock, pending, active, controls,
                 start_job, aggregate, scanning, fetch, merge_lock, notify,
                 gate=None):
        self.store = store
        self.state = state
        self.lock = lock
        self.pending = pending
        self.active = active
        self.controls = controls
        self.start_job = start_job
        self.aggregate = aggregate
        self.scanning = scanning
        self.fetch = fetch
        self.merge_lock = merge_lock
        self.notify = notify
        self.gate = gate or (lambda: False)

    def find_row(self, job):
        """The visible row this job owns, or None once it is no longer shown."""
        if job.get("url") != self.state.url:
            return None
        row = self.state.find_row(job["format_id"])
        if row is None or row.get("job_id") != job.get("id"):
            return None
        return row

    def set_row(self, job, **changes):
        """Update a visible row only while it still belongs to this exact job."""
        if job.get("url") != self.state.url:
            return False
        row = self.state.find_row(job["format_id"])
        if row is None or row.get("job_id") != job.get("id"):
            return False
        self.state.set_row(job["format_id"], **changes)
        return True

    def dispatch_locked(self):
        if self.pending and self.gate():
            # The jobs stay queued: nothing is lost, and the next pump starts
            # them the moment the gate opens.
            self.state.update(progress=self.aggregate(),
                              busy=bool(self.scanning() or self.active or self.pending))
            return
        while self.pending and len(self.active) < settings.get()["max_workers"]:
            # A job resumed while its previous worker is still winding down waits
            # for that worker to leave; two on one folder would corrupt it.
            job_id = next((item for item in self.pending if item not in self.active), None)
            if job_id is None:
                break
            self.pending.remove(job_id)
            job = self.store.get(job_id)
            if not job or job["state"] not in ("queued", "paused"):
                continue
            self.active.add(job_id)
            # In place before "running" shows, so a pause always has a target.
            self.controls.setdefault(job_id, {"pause": False, "cancel": False})
            self.store.update(job_id, state="running", error="")
            self.set_row(self.store.get(job_id), state="active")
            self.start_job(job_id)
        self.state.update(progress=self.aggregate(),
                          busy=bool(self.scanning() or self.active or self.pending))

    def run_job(self, job_id):
        job = self.store.get(job_id)
        control = self.controls.setdefault(job_id, {"pause": False, "cancel": False})
        lock = None
        try:
            lock = android.acquire_wake_lock() if config.IS_ANDROID else None
            root = Path(job["folder"])
            root.mkdir(parents=True, exist_ok=True)
            self._check_space(job)
            row = self.find_row(job) or {
                "id": job["format_id"], "audio_id": job["audio_format_id"],
                "kind": job["kind"]}
            output = self.produce(job["url"], row, root, job_id, control,
                                  job.get("title") or "")
            check_control(control)
            self.store.update(job_id, percent=95)
            target, record = publish.publish(
                output, row["kind"], job.get("title") or "نازل",
                cancel_check=lambda: bool(control.get("cancel")))
            self.store.update(job_id, state="done", percent=100,
                              published_uri=record.get("uri", ""), error="")
            self.set_row(job, state="done", percent=100)
            safe_remove_folder(job.get("folder"))
            self.state.say("تم التحميل: " + publish.location_of(target))
        except PauseRequested:
            self.store.update(job_id, state="paused", error="متوقف مؤقتًا",
                              paused_for_network=False)
            self.set_row(job, state="paused")
            self.state.say("التحميل متوقف مؤقتًا")
        except CancelRequested:
            self.store.update(job_id, state="cancelled", percent=0, error="")
            self.set_row(job, state="cancelled", percent=0)
            safe_remove_folder(job.get("folder"))
            self.state.say("تم إلغاء التحميل")
        except Exception as error:
            log_exception("download failed", error)
            if is_transient_network_error(error):
                # Kept so the watcher can start it again by itself once the
                # network is back, instead of waiting for the user.
                self.store.update(job_id, state="paused", speed=0, error=_short(error),
                                  paused_for_network=True)
                self.set_row(job, state="paused")
                self.state.say("اتقطع الاتصال؛ التحميل محفوظ وتقدر تستكمله.", bad=True)
            else:
                self.store.update(job_id, state="failed", error=_short(error))
                self.set_row(job, state="failed")
                self.state.say("فشل التحميل: " + _short(error), bad=True)
        finally:
            android.release_wake_lock(lock)
            with self.lock:
                self.active.discard(job_id)
                # A resume or retry may already have installed new controls.
                if self.controls.get(job_id) is control:
                    self.controls.pop(job_id, None)
                self.dispatch_locked()
                self.state.update(progress=self.aggregate(),
                                  busy=bool(self.scanning() or self.active or self.pending))
                self.state.save()
            if config.IS_ANDROID:
                self.notify(finished=self.store.get(job_id))
            android.detach_thread()

    @staticmethod
    def _check_space(job):
        """Refuse a download the phone cannot hold, before it fills the disk.

        The row's size is an estimate, so the check asks for a fifth more; a
        transfer that would run out of space halfway leaves a partial that can
        never finish.
        """
        needed = int(job.get("expected_size") or 0)
        if not needed:
            return
        try:
            free = shutil.disk_usage(str(config.files_dir())).free
        except OSError:
            return
        # Bytes a resumed job already holds are not needed a second time.
        have = 0
        try:
            for item in Path(job.get("folder") or "-").rglob("*"):
                if item.is_file():
                    info = item.stat()
                    # Allocated blocks: a preallocated file is mostly holes.
                    have += min(info.st_size, getattr(info, "st_blocks", 0) * 512)
        except OSError:
            have = 0
        needed = max(0, needed - have)
        if free < needed * 1.2:
            raise OSError("المساحة مش كفاية: محتاج %.0f م.بايت والفاضي %.0f م.بايت"
                          % (needed / 1048576.0, free / 1048576.0))

    def pause(self, job_id):
        result = self.pause_locked(job_id)
        self.notify()
        return result

    def pause_locked(self, job_id):
        with self.lock:
            job = self.store.get(job_id)
            if not job or job["state"] not in ("queued", "running"):
                return False
            if job["state"] == "queued":
                self.pending[:] = [x for x in self.pending if x != job_id]
                self.store.update(job_id, state="paused", speed=0)
                self.set_row(job, state="paused")
                return True
            control = self.controls.get(job_id)
            if control is None:
                return False
            control["pause"] = True
            return True

    def resume(self, job_id):
        result = self.resume_locked(job_id)
        self.notify()
        return result

    def resume_locked(self, job_id):
        with self.lock:
            job = self.store.get(job_id)
            if not job:
                return False
            if job["state"] == "running":
                # A resume pressed right after a pause: the worker is still
                # running until the pause reaches it, so clearing the flag is
                # the resume. Without this the press was silently dropped.
                control = self.controls.get(job_id)
                if control is not None and control.get("pause"):
                    control["pause"] = False
                    self.state.say("التحميل رجع يكمل")
                    return True
                return False
            if job["state"] != "paused":
                return False
            self.controls[job_id] = {"pause": False, "cancel": False}
            self.store.update(job_id, state="queued", error="", paused_for_network=False)
            self.pending.append(job_id)
            self.set_row(job, state="queued")
            self.state.update(busy=True, status="تمت إضافة التحميل للاستكمال")
            self.dispatch_locked()
            return True

    def cancel(self, job_id):
        result = self.cancel_locked(job_id)
        self.notify()
        return result

    def cancel_locked(self, job_id):
        with self.lock:
            job = self.store.get(job_id)
            if not job or job["state"] in ("done", "cancelled"):
                return False
            if job_id in self.pending:
                self.pending.remove(job_id)
                self.store.update(job_id, state="cancelled", percent=0)
                self.set_row(job, state="cancelled", percent=0)
                safe_remove_folder(job.get("folder"))
                return True
            if job["state"] == "paused":
                self.store.update(job_id, state="cancelled", percent=0, error="")
                self.set_row(job, state="cancelled", percent=0)
                safe_remove_folder(job.get("folder"))
                return True
            control = self.controls.get(job_id)
            if control is None:
                return False
            control["cancel"] = True
            self.state.say("بيتم الإلغاء...", bad=False)
            return True

    def retry(self, job_id):
        result = self.retry_locked(job_id)
        self.notify()
        return result

    def retry_locked(self, job_id):
        """Run a failed or cancelled job again, keeping whatever it already has.

        The job still holds the URLs it was created with, so a retry needs no
        new scan, and its folder still holds the .part that makes it a resume.
        """
        with self.lock:
            job = self.store.get(job_id)
            if not job or job["state"] not in ("failed", "cancelled"):
                return False
            self.controls[job_id] = {"pause": False, "cancel": False}
            # A kept folder means kept bytes, so the bar starts where they are.
            percent = (int(job.get("percent") or 0)
                       if job["state"] == "failed" and Path(str(job.get("folder") or "-")).is_dir()
                       else 0)
            self.store.update(job_id, state="queued", percent=percent, speed=0, error="")
            self.set_row(job, state="queued", percent=percent)
            if job_id not in self.pending:
                self.pending.append(job_id)
            self.state.update(busy=True, status="بيتم إعادة التحميل...")
            self.dispatch_locked()
            return True

    def clear(self, job_id):
        result = self.clear_locked(job_id)
        self.notify()
        return result

    def clear_locked(self, job_id):
        """Forget a job that is over, so its row leaves the screen."""
        with self.lock:
            job = self.store.get(job_id)
            if not job or job["state"] not in ("failed", "cancelled"):
                return False
            self.store.remove(job_id)
            self.pending[:] = [item for item in self.pending if item != job_id]
            safe_remove_folder(job.get("folder"))
            return True

    def cancel_all(self):
        """Cancel queued and active transfers, used by the notification action."""
        with self.lock:
            if not (self.active or self.pending):
                return
            for job_id in list(self.pending):
                job = self.store.get(job_id)
                if job:
                    self.store.update(job_id, state="cancelled", percent=0)
                    self.set_row(job, state="cancelled", percent=0)
                    safe_remove_folder(job.get("folder"))
            self.pending.clear()
            for job_id in list(self.active):
                control = self.controls.get(job_id)
                if control is not None:
                    control["cancel"] = True
            self.state.say("بيتم إلغاء التنزيلات...", bad=False)
        self.notify()

    def list_jobs(self):
        return self.store.list()

    def produce(self, url, row, root, job_id=None, control=None, name=""):
        if row["kind"] != "merge":
            if job_id:
                self.store.update(job_id, phase="downloading")
            suffix = "صوت" if row["kind"] == "audio" else "فيديو"
            produced = self.fetch(url, row["id"], root / "media", suffix,
                                  job_id, 0, 92, control)
            return pretty_name(produced, name)
        video = self.fetch(url, row["id"], root / "video", "فيديو",
                           job_id, 0, 75, control)
        check_control(control or {})
        audio = self.fetch(url, row["audio_id"], root / "audio", "صوت",
                           job_id, 75, 90, control)
        check_control(control or {})
        if job_id:
            self.store.update(job_id, phase="finalizing")
        self.state.say("بيكمّل الملف...")
        if config.IS_ANDROID:
            self.notify()
        output = root / (video.stem.removesuffix(" (فيديو)") + ".mp4")
        with self.merge_lock:
            check_control(control or {})
            muxer.merge(video, audio, output,
                        control_check=lambda: check_control(control or {}))
        check_control(control or {})
        output = ensure_media(output)
        if job_id:
            self.store.update(job_id, phase="complete")
        return pretty_name(output, name)


def is_transient_network_error(error):
    """Network interruptions are resumable; permanent extraction errors are not."""
    message = str(error).lower()
    return any(token in message for token in (
        "timed out", "timeout", "connection", "network", "dns",
        "temporary failure", "name resolution", "unreachable", "broken pipe",
        # A phone with no signal says "Name or service not known" or "Unable to
        # resolve host", never the word "dns": without these a lost connection
        # failed the job instead of pausing it with its bytes.
        "name or service not known", "nodename nor servname", "getaddrinfo",
        "no address associated", "unknown host", "unable to resolve host",
        "errno -2", "errno -3",
        # A body that stopped short is a cut connection, not a bad link: the
        # job pauses with its .part instead of failing and losing the bytes.
        "incomplete",
        # The native downloader says it in Arabic, and its words are the only
        # thing the row gets: "the network cut the download", "the file did not
        # come down whole". Whole phrases, never a bare word: «كامل» on its own
        # also sits in the muxer's "could not read a whole sample", which no
        # retry can fix, and «ناقص» in the hint for a page that needs cookies.
        "قطعت التحميل", "مانزلش كامل", "نزل ناقص",
        # Java's own wordings: the exception class with no sentence after it,
        # a connect that never opened (no word "connection" in it), a route
        # the phone does not have, and a server that timed out on purpose.
        "unknownhost", "unable to resolve", "failed to connect", "could not connect",
        "no route to host", "error 408", "http 408",
    ))
