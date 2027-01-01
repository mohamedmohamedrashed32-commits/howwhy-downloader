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
          "created_at", "updated_at", "phase", "stream")


class JobStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._jobs = {}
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
                                 if k not in ("phase", "title", "stream"))
                if not isinstance(item, dict) or not all(k in item for k in required):
                    continue
                job = {k: item.get(k) for k in FIELDS}
                if not isinstance(job.get("stream"), dict):
                    job.pop("stream", None)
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

    def _write_locked(self):
        files.write_private(STORE_FILE,
                            json.dumps(list(self._jobs.values()), ensure_ascii=False))

    def create(self, url, row, folder, title="", stream=None):
        now = int(time.time())
        job = {
            "id": uuid.uuid4().hex, "url": str(url), "title": str(title or "نازل"),
            "format_id": str(row.get("id", "")),
            "audio_format_id": str(row.get("audio_id", "")),
            "kind": str(row.get("kind", "video")), "folder": str(folder),
            "state": "queued", "bytes": 0, "percent": 0, "speed": 0,
            "error": "", "published_uri": "", "created_at": now,
            "updated_at": now, "phase": "queued",
        }
        if stream:
            # The URL and headers the scan found, kept with the job so a restart
            # can still transfer it instead of falling back to another path.
            job["stream"] = dict(stream)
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
            self._write_locked()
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

    def remove(self, job_id):
        with self._lock:
            if self._jobs.pop(str(job_id), None) is None:
                return False
            self._write_locked()
            return True
