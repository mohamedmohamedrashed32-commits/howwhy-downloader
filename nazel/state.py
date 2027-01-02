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

    def _take_pending_screen(self):
        """Read it once. A screen request is an event, not a state.

        It used to be handed out with every snapshot, so the page navigated to
        that screen again on every push and the user could not leave it.
        """
        screen = self.pending_screen
        self.pending_screen = ""
        return screen

    def snapshot(self):
        with self._changed:
            video, audio = [], []
            for row in self.rows:
                target = audio if row["kind"] == "audio" else video
                item = {name: row[name] for name in ROW_FIELDS}
                item["recommended"] = bool(row.get("recommended"))
                item["job_id"] = row.get("job_id") or ""
                target.append(item)
            return {
                "version": self.version, "busy": self.busy, "scan_running": self.scan_running, "status": self.status,
                "status_bad": self.status_bad, "progress": self.progress,
                "url": self.url, "title": self.title,
                "cookie_count": self.cookie_count, "cookie_status": self.cookie_status,
                "pending_screen": self._take_pending_screen(),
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
        """Come back with a clean scan screen; only the interruption notice stays.

        A saved scan belongs to a page that no longer exists after a restart:
        showing its title and qualities again invites starting a download on a
        list the app has not re-checked. Paused jobs live in the job store and
        are resumed from the downloads screen instead.
        """
        try:
            data = json.loads(files.read_private(STATE_FILE))
            rows = [dict(row) for row in data["rows"]]
            for row in rows:
                if not all(name in row for name in ROW_FIELDS + ("kind",)):
                    return False
        except (ValueError, KeyError, TypeError):
            return False
        interrupted = bool(data.get("busy")) or any(row["state"] == "active" for row in rows)
        self.update(rows=[], url="", title="",
                    status=INTERRUPTED if interrupted else "",
                    status_bad=interrupted, busy=False, progress=0.0)
        return True
