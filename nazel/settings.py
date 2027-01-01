"""Small validated settings store shared by activity and service."""
import json
import threading

from . import files

FILE = "settings.json"
_LOCK = threading.RLock()
DEFAULTS = {"max_workers": 2, "download_folder": "Nazel"}
# What a FAT32/sdcardfs volume refuses, and what Android's file providers
# refuse: a name with one of these fails only after the whole download is done.
FORBIDDEN = '<>:"|?*'
MAX_PART = 40


def _clean_folder(value):
    value = str(value or "Nazel").strip().replace('\\', '/')
    parts = [part.strip() for part in value.split('/') if part.strip()]
    if not parts or any(part in ('.', '..') for part in parts):
        raise ValueError("اسم مجلد غير صالح")
    for part in parts:
        if any(ch in FORBIDDEN for ch in part) or any(ord(ch) < 32 for ch in part):
            raise ValueError("اسم المجلد فيه حرف مش مسموح: " + FORBIDDEN)
        if len(part) > MAX_PART:
            raise ValueError("اسم المجلد طويل جدا، خليه أقل من %d حرف" % MAX_PART)
    return '/'.join(parts)[:120]


def get():
    with _LOCK:
        try:
            data = json.loads(files.read_private(FILE) or "{}")
        except (ValueError, TypeError, OSError):
            data = {}
        if not isinstance(data, dict):
            # Valid JSON that is not an object (a list, a number) used to reach
            # data.get() and take the whole settings read down with it.
            data = {}
        workers = data.get("max_workers", DEFAULTS["max_workers"])
        try:
            workers = max(1, min(4, int(workers)))
        except (TypeError, ValueError):
            workers = DEFAULTS["max_workers"]
        try:
            folder = _clean_folder(data.get("download_folder", DEFAULTS["download_folder"]))
        except ValueError:
            folder = DEFAULTS["download_folder"]
        return {"max_workers": workers, "download_folder": folder}


def update(max_workers=None, download_folder=None):
    with _LOCK:
        current = get()
        if max_workers is not None:
            try:
                value = int(max_workers)
            except (TypeError, ValueError):
                raise ValueError("عدد التنزيلات لازم يكون من 1 إلى 4")
            if not 1 <= value <= 4:
                raise ValueError("عدد التنزيلات لازم يكون من 1 إلى 4")
            current["max_workers"] = value
        if download_folder is not None:
            current["download_folder"] = _clean_folder(download_folder)
        files.write_private(FILE, json.dumps(current, ensure_ascii=False))
        return current
