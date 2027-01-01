"""Durable download-job records and restart reconciliation."""
import json
import threading
import time
import uuid

from . import files, formats
from .logs import log

STORE_FILE = "jobs.json"
STATES = {"queued", "running", "paused", "failed", "done", "cancelled"}
INTERRUPTED_ERROR = "اتوقف التطبيق؛ تقدر تكمل التحميل."
FIELDS = ("id", "url", "title", "format_id", "audio_format_id", "kind", "folder",
          "state", "bytes", "percent", "speed", "error", "published_uri",
          "created_at", "updated_at", "phase", "streams", "expected_size",
          "paused_for_network")


PERSIST_INTERVAL = 2.0


class JobStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._jobs = {}
        self._dirty = False
        self._last_write = 0.0
        self.load()

    def load(self):
        try:
            raw = json.loads(files.read_private(STORE_FILE) or "[]")
            if not isinstance(raw, list):
                raw = []
        except (ValueError, TypeError):
            raw = []
        with self._lock:
            self._jobs = {}
            for item in raw:
                # phase, title and stream may be absent in an older record; the
                # rest identify the job and must be there.
                required = tuple(k for k in FIELDS
                                 if k not in ("phase", "title", "streams", "expected_size",
                                              "paused_for_network"))
                if not isinstance(item, dict) or not all(k in item for k in required):
                    continue
                job = {k: item.get(k) for k in FIELDS}
                if not isinstance(job.get("streams"), dict):
                    job["streams"] = {}
                # Records from before the streams map kept one stream and knew
                # which format it belonged to; carry it over as a map of one.
                legacy = item.get("stream")
                if isinstance(legacy, dict) and legacy and not job["streams"]:
                    job["streams"] = {str(job.get("format_id") or ""): legacy}
                job["phase"] = job.get("phase") or "queued"
                job["speed"] = int(job.get("speed") or 0)
                # Titles saved by older builds still carry the page counters.
                job["title"] = formats.clean_title(job.get("title")) or "نازل"
                if job["state"] not in STATES:
                    continue
                # A process death cannot leave a live worker. Keep its partials.
                if job["state"] == "running":
                    job["state"] = "paused"
                    job["error"] = INTERRUPTED_ERROR
                self._jobs[job["id"]] = job
            self._write_locked()

    def _write_locked(self, force=True):
        """Save the store: always on a real change, at most every two seconds on progress.

        Every progress callback used to rewrite the whole file, so a running
        download wrote it several times a second. A crash can now lose two
        seconds of a percentage, which the segment state on disk already covers.
        """
        now = time.monotonic()
        if not force and now - self._last_write < PERSIST_INTERVAL:
            self._dirty = True
            return
        self._last_write = now
        self._dirty = False
        files.write_private(STORE_FILE,
                            json.dumps(list(self._jobs.values()), ensure_ascii=False))

    def flush(self):
        """Write now, for a caller that is about to stop or hand the file over."""
        with self._lock:
            if self._dirty:
                self._write_locked(force=True)

    def create(self, url, row, folder, title="", streams=None):
        now = int(time.time())
        job = {
            "id": uuid.uuid4().hex, "url": str(url), "title": str(title or "نازل"),
            "format_id": str(row.get("id", "")),
            "audio_format_id": str(row.get("audio_id", "")),
            "kind": str(row.get("kind", "video")), "folder": str(folder),
            "expected_size": int(row.get("size") or 0),
            "state": "queued", "bytes": 0, "percent": 0, "speed": 0,
            "error": "", "published_uri": "", "created_at": now,
            "updated_at": now, "phase": "queued",
        }
        if streams:
            # The URL and headers the scan found, per format id, kept with the job.
            # A format id alone is not an identity: "137" is 1080p on every video,
            # so a job that read the scan's dictionaries later could take another
            # video's URL. The job carries its own.
            job["streams"] = {str(k): dict(v) for k, v in streams.items() if v}
        with self._lock:
            self._jobs[job["id"]] = job
            self._write_locked()
        return dict(job)

    def update(self, job_id, **changes):
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            if "state" in changes and changes["state"] not in STATES:
                raise ValueError("invalid job state")
            before = (job.get("state"), job.get("phase"))
            job.update(changes)
            job["updated_at"] = int(time.time())
            # Progress alone can wait; a state, phase or error change cannot.
            self._write_locked(force=before != (job.get("state"), job.get("phase"))
                               or any(key in changes for key in
                                      ("error", "published_uri", "streams")))
            after = (job.get("state"), job.get("phase"))
            if before != after:
                log("job %s: %s/%s -> %s/%s" % (job_id, before[0], before[1], after[0], after[1]))
            return dict(job)

    def get(self, job_id):
        with self._lock:
            item = self._jobs.get(str(job_id))
            return dict(item) if item else None

    def list(self):
        with self._lock:
            return [dict(x) for x in sorted(self._jobs.values(),
                    key=lambda item: item["created_at"])]

    def prune(self, keep=50, days=7, now=None):
        """Forget finished jobs: the newest `keep`, and anything younger than `days`.

        The store grew with every download for the life of the install, and each
        record carries its streams. A job that is over and old is a row nobody
        can act on.
        """
        moment = time.time() if now is None else now
        finished = ("done", "failed", "cancelled")
        with self._lock:
            over = sorted((job for job in self._jobs.values() if job.get("state") in finished),
                          key=lambda job: job.get("created_at") or 0, reverse=True)
            drop = []
            for index, job in enumerate(over):
                age = moment - (job.get("created_at") or 0)
                if index >= keep and age > days * 86400:
                    drop.append(job)
            dropped = []
            for job in drop:
                gone = self._jobs.pop(job["id"], None)
                if gone is not None:
                    dropped.append(dict(gone))
            if dropped:
                self._write_locked()
            # The jobs themselves, not their ids: the caller has to delete their
            # folders, and an id it can no longer look up reads as Path("").
            return dropped

    def remove(self, job_id):
        with self._lock:
            if self._jobs.pop(str(job_id), None) is None:
                return False
            self._write_locked()
            return True
