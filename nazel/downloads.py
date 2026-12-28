"""Persistent index of files published by Nazel (not a scan cache)."""
import json
import threading
import time
import uuid

from . import files

STORE_FILE = "downloads.json"
_lock = threading.RLock()


def _read():
    try:
        value = json.loads(files.read_private(STORE_FILE) or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _write(items):
    files.write_private(STORE_FILE, json.dumps(items, ensure_ascii=False))


def list_downloads():
    with _lock:
        return [dict(item) for item in _read()]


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
        "state": "done", "percent": 100,
        "created_at": now, "updated_at": now,
        "error": "",
    }
    with _lock:
        items = _read()
        items.insert(0, record)
        _write(items)
    return dict(record)


def get(download_id):
    with _lock:
        return next((dict(x) for x in _read() if x.get("id") == str(download_id)), None)


def remove(download_id):
    with _lock:
        items = _read()
        kept = [x for x in items if x.get("id") != str(download_id)]
        if len(kept) == len(items):
            return False
        _write(kept)
        return True
