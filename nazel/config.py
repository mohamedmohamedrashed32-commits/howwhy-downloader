"""Constants and paths. Nothing here touches Java, so any thread may use it."""
import os
from pathlib import Path

# p4a bakes this port into the build (p4a.port in buildozer.spec).
PORT = int(os.environ.get("HOWWHY_PORT", "5391"))
COOKIE = "howwhy"
APP_DIR = Path(__file__).resolve().parent.parent
UI_DIR = APP_DIR / "ui"
DOWNLOAD_FOLDER = "HowWhyDownloader"
IS_ANDROID = bool(os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_PRIVATE"))


def files_dir():
    """Private folder shared by the activity and the service.

    p4a exports ANDROID_PRIVATE (the app's getFilesDir) in both processes, so
    both agree on it without asking Java.
    """
    private = os.environ.get("ANDROID_PRIVATE")
    if private:
        return Path(private)
    override = os.environ.get("HOWWHY_HOME")
    return Path(override) if override else Path.home() / ".howwhy-downloader"
