"""Durable SQLite download-job records and restart reconciliation."""
import json
import threading
import time
import uuid

from . import db, formats
from .logs import log

STATES = {"queued", "running", "paused", "failed", "done", "cancelled"}
INTERRUPTED_ERROR = "اتوقف التطبيق؛ تقدر تكمل التحميل."
FIELDS = ("id", "url", "title", "format_id", "audio_format_id", "kind", "folder",
          "state", "bytes", "percent", "speed", "error", "published_uri",
          "created_at", "updated_at", "phase", "streams", "expected_size",
          "paused_for_network")

PERSIST_INTERVAL = 1.0


class JobStore:
    def __init__(self):
        self._lock = threading.RLock()
        self._jobs = {}
        self._dirty = set()
        self._last_write = 0.0
        self.load()

    def _row_to_job(self, row):
        try:
            streams = json.loads(row["streams"] or "{}")
            if not isinstance(streams, dict):
                streams = {}
        except (ValueError, TypeError):
            streams = {}
        job = {
            "id": row["id"],
            "url": row["url"],
            "title": formats.clean_title(row["title"]) or "نازل",
            "format_id": row["format_id"],
            "audio_format_id": row["audio_format_id"],
            "kind": row["kind"],
            "folder": row["folder"],
            "state": row["state"],
            "bytes": int(row["bytes"] or 0),
            "percent": int(row["percent"] or 0),
            "speed": int(row["speed"] or 0),
            "error": row["error"] or "",
            "published_uri": row["published_uri"] or "",
            "created_at": int(row["created_at"] or 0),
            "updated_at": int(row["updated_at"] or 0),
            "phase": row["phase"] or "queued",
            "streams": streams,
            "expected_size": int(row["expected_size"] or 0),
            "paused_for_network": bool(row["paused_for_network"]),
        }
        return job

    def _upsert_rows(self, jobs_list):
        if not jobs_list:
            return
        with db.lock():
            conn = db.get_conn()
            conn.executemany(
                """
                INSERT INTO jobs (
                    id, url, title, format_id, audio_format_id, kind, folder,
                    state, bytes, percent, speed, error, published_uri,
                    created_at, updated_at, phase, streams, expected_size, paused_for_network
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    url=excluded.url,
                    title=excluded.title,
                    format_id=excluded.format_id,
                    audio_format_id=excluded.audio_format_id,
                    kind=excluded.kind,
                    folder=excluded.folder,
                    state=excluded.state,
                    bytes=excluded.bytes,
                    percent=excluded.percent,
                    speed=excluded.speed,
                    error=excluded.error,
                    published_uri=excluded.published_uri,
                    updated_at=excluded.updated_at,
                    phase=excluded.phase,
                    streams=excluded.streams,
                    expected_size=excluded.expected_size,
                    paused_for_network=excluded.paused_for_network
                """,
                [
                    (
                        str(j["id"]),
                        str(j.get("url") or ""),
                        str(j.get("title") or "نازل"),
                        str(j.get("format_id") or ""),
                        str(j.get("audio_format_id") or ""),
                        str(j.get("kind") or "video"),
                        str(j.get("folder") or ""),
                        str(j.get("state") or "queued"),
                        int(j.get("bytes") or 0),
                        max(0, min(100, int(j.get("percent") or 0))),
                        max(0, int(j.get("speed") or 0)),
                        str(j.get("error") or ""),
                        str(j.get("published_uri") or ""),
                        int(j.get("created_at") or 0),
                        int(j.get("updated_at") or 0),
                        str(j.get("phase") or "queued"),
                        json.dumps(j.get("streams") or {}, ensure_ascii=False),
                        max(0, int(j.get("expected_size") or 0)),
                        1 if j.get("paused_for_network") else 0,
                    )
                    for j in jobs_list
                ],
            )
            conn.commit()

    def load(self):
        with self._lock:
            self._jobs = {}
            interrupted = []
            with db.lock():
                conn = db.get_conn()
                rows = conn.execute("SELECT * FROM jobs ORDER BY created_at ASC").fetchall()
            for row in rows:
                job = self._row_to_job(row)
                if job["state"] not in STATES:
                    continue
                if job["state"] == "running":
                    job["state"] = "paused"
                    job["error"] = INTERRUPTED_ERROR
                    interrupted.append(job)
                self._jobs[job["id"]] = job
            if interrupted:
                self._upsert_rows(interrupted)

    def _flush_dirty_locked(self, force=False):
        if not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._last_write < PERSIST_INTERVAL:
            return
        self._last_write = now
        to_write = [self._jobs[jid] for jid in list(self._dirty) if jid in self._jobs]
        self._dirty.clear()
        self._upsert_rows(to_write)

    def flush(self):
        with self._lock:
            self._flush_dirty_locked(force=True)

    def create(self, url, row, folder, title="", streams=None):
        now = int(time.time())
        job = {
            "id": uuid.uuid4().hex,
            "url": str(url),
            "title": str(title or "نازل"),
            "format_id": str(row.get("id", "")),
            "audio_format_id": str(row.get("audio_id", "")),
            "kind": str(row.get("kind", "video")),
            "folder": str(folder),
            "expected_size": int(row.get("size") or 0),
            "state": "queued",
            "bytes": 0,
            "percent": 0,
            "speed": 0,
            "error": "",
            "published_uri": "",
            "created_at": now,
            "updated_at": now,
            "phase": "queued",
            "streams": {str(k): dict(v) for k, v in (streams or {}).items() if v},
            "paused_for_network": False,
        }
        with self._lock:
            self._jobs[job["id"]] = job
            self._upsert_rows([job])
        return dict(job)

    def update(self, job_id, **changes):
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            if "state" in changes and changes["state"] not in STATES:
                raise ValueError("invalid job state")
            before = (job.get("state"), job.get("phase"))
            if "percent" in changes:
                changes["percent"] = max(0, min(100, int(changes["percent"] or 0)))
            if "speed" in changes:
                changes["speed"] = max(0, int(changes["speed"] or 0))
            job.update(changes)
            job["updated_at"] = int(time.time())
            self._dirty.add(job["id"])
            important = (
                before != (job.get("state"), job.get("phase"))
                or any(k in changes for k in ("error", "published_uri", "streams"))
            )
            self._flush_dirty_locked(force=important)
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
            return [
                dict(x)
                for x in sorted(self._jobs.values(), key=lambda item: item["created_at"])
            ]

    def prune(self, keep=50, days=7, now=None):
        moment = time.time() if now is None else now
        finished = ("done", "failed", "cancelled")
        with self._lock:
            over = sorted(
                (job for job in self._jobs.values() if job.get("state") in finished),
                key=lambda job: job.get("created_at") or 0,
                reverse=True,
            )
            dropped = []
            for index, job in enumerate(over):
                age = moment - (job.get("created_at") or 0)
                if index >= keep and age > days * 86400:
                    gone = self._jobs.pop(job["id"], None)
                    if gone is not None:
                        dropped.append(dict(gone))
            if dropped:
                with db.lock():
                    conn = db.get_conn()
                    conn.executemany(
                        "DELETE FROM jobs WHERE id = ?", [(j["id"],) for j in dropped]
                    )
                    conn.commit()
            return dropped

    def remove(self, job_id):
        with self._lock:
            if self._jobs.pop(str(job_id), None) is None:
                return False
            self._dirty.discard(str(job_id))
            with db.lock():
                conn = db.get_conn()
                conn.execute("DELETE FROM jobs WHERE id = ?", (str(job_id),))
                conn.commit()
            return True
