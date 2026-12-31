"""The state the page shows: thread safe, versioned and saved across restarts."""
import json
import threading

from . import files

STATE_FILE = "state.json"
ROW_FIELDS = ("id", "label", "meta", "state", "percent")
INTERRUPTED = "التحميل اللي كان شغال اتقطع؛ تقدر تستكمله من نفس المكان."


class State:
    def __init__(self):
        self._changed = threading.Condition()
        self.version = 0
        self.busy = False
        self.scan_running = False
        self.status = ""
        self.status_bad = False
        self.progress = 0.0
        self.url = ""
        self.title = ""
        self.rows = []
        self.cookie_count = 0
        self.cookie_status = ""
        self.pending_screen = ""

    def _bump(self):
        self.version += 1
        self._changed.notify_all()

    def update(self, **changes):
        with self._changed:
            for name, value in changes.items():
                if not hasattr(self, name):
                    raise AttributeError("unknown state field: " + name)
                setattr(self, name, value)
            self._bump()

    def say(self, text, bad=False):
        self.update(status=text, status_bad=bad)

    def claim(self, **changes):
        """Atomically mark the app busy. False when another job already runs."""
        with self._changed:
            if self.busy:
                return False
            self.update(busy=True, **changes)
            return True

    def find_row(self, row_id):
        with self._changed:
            for row in self.rows:
                if row["id"] == str(row_id):
                    return dict(row)
        return None

    def set_row(self, row_id, **changes):
        """Change one row; the version moves only when something differs."""
        with self._changed:
            for row in self.rows:
                if row["id"] == str(row_id):
                    if any(row.get(k) != v for k, v in changes.items()):
                        row.update(changes)
                        self._bump()
                    return

    def set_progress(self, row_id, percent):
        with self._changed:
            percent = int(percent)
            self.set_row(row_id, percent=percent)
            if percent != int(self.progress):
                self.update(progress=percent)

    def snapshot(self):
        with self._changed:
            video, audio = [], []
            for row in self.rows:
                target = audio if row["kind"] == "audio" else video
                item = {name: row[name] for name in ROW_FIELDS}
                item["recommended"] = bool(row.get("recommended"))
                target.append(item)
            return {
                "version": self.version, "busy": self.busy, "scan_running": self.scan_running, "status": self.status,
                "status_bad": self.status_bad, "progress": self.progress,
                "url": self.url, "title": self.title,
                "cookie_count": self.cookie_count, "cookie_status": self.cookie_status,
                "pending_screen": self.pending_screen,
                "video": video, "audio": audio,
            }

    def wait(self, since, timeout):
        """Block until the version differs from `since`, then snapshot.

        "Differs", not "greater": after a service restart the version starts
        again from zero while the page still holds a larger number.
        """
        with self._changed:
            self._changed.wait_for(lambda: self.version != since, timeout)
            return self.snapshot()

    # ----- persistence: written on transitions only, never per progress tick
    def save(self):
        with self._changed:
            data = {"url": self.url, "title": self.title, "rows": self.rows,
                    "status": self.status, "busy": self.busy}
            try:
                files.write_private(STATE_FILE, json.dumps(data, ensure_ascii=False))
            except OSError:
                pass

    def restore(self):
        try:
            data = json.loads(files.read_private(STATE_FILE))
            rows = [dict(row) for row in data["rows"]]
            for row in rows:
                if not all(name in row for name in ROW_FIELDS + ("kind",)):
                    return False
        except (ValueError, KeyError, TypeError):
            return False
        interrupted = bool(data.get("busy"))
        for row in rows:
            if row["state"] == "active":
                row.update(state="failed", percent=0)
                interrupted = True
        self.update(rows=rows, url=data.get("url", ""), title=data.get("title", ""),
                    status=INTERRUPTED if interrupted else data.get("status", ""),
                    status_bad=interrupted, busy=False, progress=0.0)
        return True
