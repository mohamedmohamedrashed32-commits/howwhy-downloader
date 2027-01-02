"""Persistent SQLite index of files published by Nazel."""
import time
import uuid

from . import db

_FIELDS = ("id", "title", "file_name", "uri", "path", "mime", "size",
           "kind", "state", "percent", "created_at", "updated_at", "error")


def _row_to_dict(row):
    if row is None:
        return None
    return {k: row[k] for k in _FIELDS}


def list_downloads():
    with db.lock():
        conn = db.get_conn()
        rows = conn.execute(
            "SELECT * FROM downloads ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        return [_row_to_dict(r) for r in rows]


def add(title, published, kind):
    """Persist the canonical published identity returned by storage.publish."""
    now = int(time.time())
    record = {
        "id": uuid.uuid4().hex,
        "title": str(title or published.get("display_name") or "نازل"),
        "file_name": str(published.get("display_name") or ""),
        "uri": str(published.get("uri") or ""),
        "path": str(published.get("path") or ""),
        "mime": str(published.get("mime") or "application/octet-stream"),
        "size": int(published.get("size") or 0),
        "kind": "audio" if kind == "audio" else "video",
        "state": "done",
        "percent": 100,
        "created_at": now,
        "updated_at": now,
        "error": "",
    }
    with db.lock():
        conn = db.get_conn()
        conn.execute(
            """
            INSERT INTO downloads (
                id, title, file_name, uri, path, mime, size, kind,
                state, percent, created_at, updated_at, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(record[k] for k in _FIELDS),
        )
        conn.commit()
    return dict(record)


def get(download_id):
    with db.lock():
        conn = db.get_conn()
        row = conn.execute(
            "SELECT * FROM downloads WHERE id = ?", (str(download_id),)
        ).fetchone()
        return _row_to_dict(row)


def remove(download_id):
    with db.lock():
        conn = db.get_conn()
        cur = conn.execute("DELETE FROM downloads WHERE id = ?", (str(download_id),))
        conn.commit()
        return cur.rowcount > 0
