"""The queue: what runs, when, and what the user can do to it.

One job at a time per worker, bounded by the saved setting, with pause, resume
and cancel honoured between chunks rather than at the end. All state lives in the
job store; these functions take the engine because it owns the store, the lock
and the view state.
"""
import shutil
import threading
from pathlib import Path

from . import android, config, muxer, publish, settings
from .logs import log, log_exception
from .transfer import CancelRequested, PauseRequested, short as _short


class Queue:
    """Dispatch and progress aggregation, built from the pieces it uses.

    It gets the store, the lock, the view state, the pending list, the active
    set, the controls, and two callables that belong to the engine: start a
    worker, and read the current scan flag. Nothing here reaches into the engine
    itself; the rows it touches are read and written through the view state.
    """

    def __init__(self, store, state, lock, pending, active, controls,
                 start_job, aggregate, scanning):
        self.store = store
        self.state = state
        self.lock = lock
        self.pending = pending
        self.active = active
        self.controls = controls
        self.start_job = start_job
        self.aggregate = aggregate
        self.scanning = scanning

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
        while self.pending and len(self.active) < settings.get()["max_workers"]:
            job_id = self.pending.pop(0)
            job = self.store.get(job_id)
            if not job or job["state"] not in ("queued", "paused"):
                continue
            self.active.add(job_id)
            self.store.update(job_id, state="running", error="")
            self.set_row(self.store.get(job_id), state="active")
            self.start_job(job_id)
        self.state.update(progress=self.aggregate(),
                          busy=bool(self.scanning() or self.active or self.pending))

def is_transient_network_error(error):
    """Network interruptions are resumable; permanent extraction errors are not."""
    message = str(error).lower()
    return any(token in message for token in (
        "timed out", "timeout", "connection", "network", "dns",
        "temporary failure", "name resolution", "unreachable", "broken pipe",
    ))


def run_job(engine, job_id):
    job = engine.job_store.get(job_id)
    control = engine._controls.setdefault(job_id, {"pause": False, "cancel": False})
    lock = None
    try:
        lock = android.acquire_wake_lock() if config.IS_ANDROID else None
        root = Path(job["folder"])
        root.mkdir(parents=True, exist_ok=True)
        row = engine._find_row_for_job(job) or {
            "id": job["format_id"], "audio_id": job["audio_format_id"],
            "kind": job["kind"]}
        output = engine._produce(job["url"], row, root, job_id, control,
                               job.get("title") or "")
        engine._check_control(control)
        engine.job_store.update(job_id, percent=95)
        target, record = publish.publish(
            output, row["kind"], job.get("title") or "نازل",
            cancel_check=lambda: bool(control.get("cancel")))
        engine.job_store.update(job_id, state="done", percent=100,
                              published_uri=record.get("uri", ""), error="")
        engine._set_job_row(job, state="done", percent=100)
        shutil.rmtree(root, ignore_errors=True)
        engine.state.say("تم التحميل: " + publish.location_of(target))
    except PauseRequested:
        engine.job_store.update(job_id, state="paused", error="متوقف مؤقتًا")
        engine._set_job_row(job, state="paused")
        engine.state.say("التحميل متوقف مؤقتًا")
    except CancelRequested:
        engine.job_store.update(job_id, state="cancelled", percent=0, error="")
        engine._set_job_row(job, state="cancelled", percent=0)
        shutil.rmtree(Path(job["folder"]), ignore_errors=True)
        engine.state.say("تم إلغاء التحميل")
    except Exception as error:
        log_exception("download failed", error)
        if engine._is_transient_network_error(error):
            engine.job_store.update(job_id, state="paused", speed=0, error=_short(error))
            engine._set_job_row(job, state="paused")
            engine.state.say("اتقطع الاتصال؛ التحميل محفوظ وتقدر تستكمله.", bad=True)
        else:
            engine.job_store.update(job_id, state="failed", error=_short(error))
            engine._set_job_row(job, state="failed")
            engine.state.say("فشل التحميل: " + _short(error), bad=True)
    finally:
        android.release_wake_lock(lock)
        with engine._lock:
            engine._active.discard(job_id)
            engine._controls.pop(job_id, None)
            engine._dispatch_locked()
            engine.state.update(progress=engine._aggregate_locked(),
                              busy=bool(engine._scan_running or engine._active or engine._queue))
            engine.state.save()
        if config.IS_ANDROID:
            engine.sync_notifications(finished=engine.job_store.get(job_id))
        android.detach_thread()


def pause(engine, job_id):
    result = engine._pause_locked(job_id)
    engine.sync_notifications()
    return result


def pause_locked(engine, job_id):
    with engine._lock:
        job = engine.job_store.get(job_id)
        if not job or job["state"] not in ("queued", "running"):
            return False
        if job["state"] == "queued":
            engine._queue = [x for x in engine._queue if x != job_id]
            engine.job_store.update(job_id, state="paused", speed=0)
            engine._set_job_row(job, state="paused")
            return True
        control = engine._controls.get(job_id)
        if control is None:
            return False
        control["pause"] = True
        return True


def resume(engine, job_id):
    result = engine._resume_locked(job_id)
    engine.sync_notifications()
    return result


def resume_locked(engine, job_id):
    with engine._lock:
        job = engine.job_store.get(job_id)
        if not job or job["state"] != "paused":
            return False
        control = {"pause": False, "cancel": False}
        engine._controls[job_id] = control
        engine.job_store.update(job_id, state="queued", error="")
        engine._queue.append(job_id)
        engine._set_job_row(job, state="queued")
        engine.state.update(busy=True, status="تمت إضافة التحميل للاستكمال")
        engine._dispatch_locked()
        return True


def cancel(engine, job_id):
    result = engine._cancel_locked(job_id)
    engine.sync_notifications()
    return result


def cancel_locked(engine, job_id):
    with engine._lock:
        job = engine.job_store.get(job_id)
        if not job or job["state"] in ("done", "cancelled"):
            return False
        if job_id in engine._queue:
            engine._queue.remove(job_id)
            engine.job_store.update(job_id, state="cancelled", percent=0)
            engine._set_job_row(job, state="cancelled", percent=0)
            shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            return True
        if job["state"] == "paused":
            engine.job_store.update(job_id, state="cancelled", percent=0, error="")
            engine._set_job_row(job, state="cancelled", percent=0)
            shutil.rmtree(Path(job["folder"]), ignore_errors=True)
            return True
        control = engine._controls.get(job_id)
        if control is None:
            return False
        control["cancel"] = True
        engine.state.say("بيتم الإلغاء...", bad=False)
        return True


def cancel_all(engine):
    """Cancel queued and active transfers, used by the notification action."""
    with engine._lock:
        had_work = bool(engine._active or engine._queue)
        if not had_work:
            return
        for job_id in list(engine._queue):
            job = engine.job_store.get(job_id)
            if job:
                engine.job_store.update(job_id, state="cancelled", percent=0)
                engine._set_job_row(job, state="cancelled", percent=0)
                shutil.rmtree(Path(job["folder"]), ignore_errors=True)
        engine._queue.clear()
        for job_id in list(engine._active):
            control = engine._controls.get(job_id)
            if control is not None:
                control["cancel"] = True
        if had_work:
            engine.state.say("بيتم إلغاء التنزيلات...", bad=False)
    engine.sync_notifications()


def list_jobs(engine):
    return engine.job_store.list()


def produce(engine, url, row, root, job_id=None, control=None, name=""):
    if row["kind"] != "merge":
        if job_id:
            engine.job_store.update(job_id, phase="downloading")
        suffix = "صوت" if row["kind"] == "audio" else "فيديو"
        produced = engine._fetch(url, row["id"], root / "media", suffix,
                               job_id, 0, 92, control)
        return engine._pretty_name(produced, name)
    video = engine._fetch(url, row["id"], root / "video", "فيديو",
                        job_id, 0, 75, control)
    engine._check_control(control or {})
    audio = engine._fetch(url, row["audio_id"], root / "audio", "صوت",
                        job_id, 75, 90, control)
    engine._check_control(control or {})
    if job_id:
        engine.job_store.update(job_id, phase="finalizing")
    engine.state.say("بيكمّل الملف...")
    if config.IS_ANDROID:
        engine.sync_notifications()
    output = root / (video.stem.removesuffix(" (فيديو)") + ".mp4")
    with engine._merge_lock:
        engine._check_control(control or {})
        muxer.merge(video, audio, output, control_check=lambda: engine._check_control(control or {}))
    engine._check_control(control or {})
    output = engine._ensure_media(output)
    if job_id:
        engine.job_store.update(job_id, phase="complete")
    return engine._pretty_name(output, name)
