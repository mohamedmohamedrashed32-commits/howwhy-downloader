"""Lightweight SQLite local database (WAL mode) with automatic JSON migration."""
import json
import sqlite3
import threading
import time
from pathlib import Path

from . import config, files

DB_NAME = "nazel.db"
_lock = threading.RLock()
_conn = None
_conn_path = None


def _db_path():
    folder = config.files_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / DB_NAME


def get_conn():
    """Return a thread-safe WAL-enabled SQLite connection, recreating if files_dir changes."""
    global _conn, _conn_path
    target = str(_db_path())
    with _lock:
        if _conn is not None and _conn_path == target:
            return _conn
        if _conn is not None:
            try:
                _conn.close()
            except sqlite3.Error:
                pass
        conn = sqlite3.connect(target, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        _init_schema(conn)
        _conn = conn
        _conn_path = target
        return _conn


def _init_schema(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'نازل',
            format_id TEXT NOT NULL DEFAULT '',
            audio_format_id TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'video',
            folder TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'queued',
            bytes INTEGER NOT NULL DEFAULT 0,
            percent INTEGER NOT NULL DEFAULT 0,
            speed INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            published_uri TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL DEFAULT 0,
            phase TEXT NOT NULL DEFAULT 'queued',
            streams TEXT NOT NULL DEFAULT '{}',
            expected_size INTEGER NOT NULL DEFAULT 0,
            paused_for_network INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);
        CREATE INDEX IF NOT EXISTS idx_jobs_url ON jobs(url);
        CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at);

        CREATE TABLE IF NOT EXISTS downloads (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT 'نازل',
            file_name TEXT NOT NULL DEFAULT '',
            uri TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            mime TEXT NOT NULL DEFAULT 'application/octet-stream',
            size INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL DEFAULT 'video',
            state TEXT NOT NULL DEFAULT 'done',
            percent INTEGER NOT NULL DEFAULT 100,
            created_at INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_downloads_uri ON downloads(uri);

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    conn.commit()
    _migrate_legacy_json(conn)


def _migrate_legacy_json(conn):
    """One-time migration from legacy jobs.json and downloads.json."""
    row = conn.execute("SELECT value FROM meta WHERE key='migrated_json'").fetchone()
    if row and row["value"] == "1":
        return

    try:
        raw_jobs = json.loads(files.read_private("jobs.json") or "[]")
        if isinstance(raw_jobs, list):
            for item in raw_jobs:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                streams = item.get("streams")
                if not isinstance(streams, dict):
                    legacy = item.get("stream")
                    streams = {str(item.get("format_id") or ""): legacy} if isinstance(legacy, dict) and legacy else {}
                conn.execute(
                    """
                    INSERT OR IGNORE INTO jobs (
                        id, url, title, format_id, audio_format_id, kind, folder,
                        state, bytes, percent, speed, error, published_uri,
                        created_at, updated_at, phase, streams, expected_size, paused_for_network
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(item.get("id")),
                        str(item.get("url") or ""),
                        str(item.get("title") or "نازل"),
                        str(item.get("format_id") or ""),
                        str(item.get("audio_format_id") or ""),
                        str(item.get("kind") or "video"),
                        str(item.get("folder") or ""),
                        str(item.get("state") or "paused"),
                        int(item.get("bytes") or 0),
                        int(item.get("percent") or 0),
                        int(item.get("speed") or 0),
                        str(item.get("error") or ""),
                        str(item.get("published_uri") or ""),
                        int(item.get("created_at") or time.time()),
                        int(item.get("updated_at") or time.time()),
                        str(item.get("phase") or "queued"),
                        json.dumps(streams, ensure_ascii=False),
                        int(item.get("expected_size") or 0),
                        1 if item.get("paused_for_network") else 0,
                    ),
                )
    except (ValueError, TypeError, OSError, sqlite3.Error):
        pass

    try:
        raw_dl = json.loads(files.read_private("downloads.json") or "[]")
        if isinstance(raw_dl, list):
            for item in raw_dl:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT OR IGNORE INTO downloads (
                        id, title, file_name, uri, path, mime, size, kind,
                        state, percent, created_at, updated_at, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(item.get("id")),
                        str(item.get("title") or "نازل"),
                        str(item.get("file_name") or ""),
                        str(item.get("uri") or ""),
                        str(item.get("path") or ""),
                        str(item.get("mime") or "application/octet-stream"),
                        int(item.get("size") or 0),
                        "audio" if item.get("kind") == "audio" else "video",
                        "done",
                        100,
                        int(item.get("created_at") or time.time()),
                        int(item.get("updated_at") or time.time()),
                        str(item.get("error") or ""),
                    ),
                )
    except (ValueError, TypeError, OSError, sqlite3.Error):
        pass

    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('migrated_json', '1')")
    conn.commit()


def lock():
    return _lock


def close():
    global _conn, _conn_path
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            except sqlite3.Error:
                pass
            _conn = None
            _conn_path = None
