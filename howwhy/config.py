"""Constants and platform facts. Nothing here imports another howwhy module."""

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
UI_DIR = APP_DIR / "ui" if (APP_DIR / "ui" / "index.html").is_file() else APP_DIR

# The WebView loader's port is baked in at build time (p4a.port), so this must
# match it. An uncommon port plus a token keeps other apps on the phone out of
# the loopback server without breaking the loader's own navigation.
PORT = int(os.environ.get("HOWWHY_PORT", "5391"))
LOADER_PORT = PORT

IS_ANDROID = bool(os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE"))
PLATFORM = "android" if IS_ANDROID else "linux"

COOKIE_NAME = "howwhy"
URL_FILE = "url.txt"        # the service writes the boot URL here for the activity
COOKIE_FILE = "cookies.txt"
CRASH_FILE = "crash.txt"
STARTUP_FILE = "startup.txt"
JOURNAL_FILE = "jobs.json"

YOUTUBE_BOT_HINT = ("instagram.com", "facebook.com", "fb.watch")
