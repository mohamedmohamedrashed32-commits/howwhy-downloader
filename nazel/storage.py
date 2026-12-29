"""Publishing a finished file: MediaStore on Android, a folder everywhere else."""
import shutil
from pathlib import Path

from . import android, config, settings


def download_target(kind="video", folder_name=None):
    """Termux shared storage when set up, else ~/Downloads."""
    shared = Path.home() / "storage" / "downloads"
    base = shared if shared.is_dir() else Path.home() / "Downloads"
    folder = base / (folder_name or config.DOWNLOAD_FOLDER) / ("Audio" if kind == "audio" else "Video")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def publish(source, kind="video"):
    """Deliver `source` to the user and return the folder shown to them."""
    if config.IS_ANDROID:
        published = android.save_to_downloads(source, kind, settings.get()["download_folder"])
        published["size"] = source.stat().st_size
        published["path"] = ""
        return published
    folder = download_target(kind, settings.get()["download_folder"])
    candidate, number = folder / source.name, 2
    while candidate.exists():
        candidate = folder / ("%s (%d)%s" % (source.stem, number, source.suffix))
        number += 1
    shutil.move(str(source), str(candidate))
    return {"uri": candidate.resolve().as_uri(), "path": str(candidate.resolve()),
            "display_name": candidate.name, "size": candidate.stat().st_size,
            "location": "Downloads/" + settings.get()["download_folder"] +
                        ("/Audio" if kind == "audio" else "/Video")}
