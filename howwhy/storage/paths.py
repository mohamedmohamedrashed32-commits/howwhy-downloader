"""Filesystem locations. Every other module asks here, never Path.home()."""

import os
from pathlib import Path

from ..config import COOKIE_FILE, IS_ANDROID


def app_files_dir():
    """Where the app keeps cookies, staging files and the journal.

    On Android that is the app's private files directory. Anywhere else (Termux,
    a desktop run) it is ~/.howwhy-downloader, so nothing lands loose in $HOME.
    """
    if IS_ANDROID:
        try:
            from android.storage import app_storage_path

            return Path(app_storage_path())
        except Exception:
            pass
    override = os.environ.get("HOWWHY_HOME")
    return Path(override) if override else Path.home() / ".howwhy-downloader"


def stage_dir():
    """Work inside the app's own files directory so a long download survives."""
    folder = app_files_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


def cookie_path():
    return app_files_dir() / COOKIE_FILE


def download_target():
    """The folder a finished download goes to when there is no MediaStore.

    Termux gives ~/storage/downloads once the user has run termux-setup-storage;
    otherwise fall back to ~/Downloads. The app's own subfolder is created inside.
    """
    shared = Path.home() / "storage" / "downloads"
    base = shared if shared.is_dir() else Path.home() / "Downloads"
    folder = base / "HowWhyDownloader"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
