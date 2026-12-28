"""Publishing a finished file: MediaStore on Android, a folder everywhere else."""
import shutil
from pathlib import Path

from . import android, config


def download_target():
    """Termux shared storage when set up, else ~/Downloads."""
    shared = Path.home() / "storage" / "downloads"
    base = shared if shared.is_dir() else Path.home() / "Downloads"
    folder = base / config.DOWNLOAD_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def publish(source):
    """Deliver `source` to the user and return the folder shown to them."""
    if config.IS_ANDROID:
        android.save_to_downloads(source)
    else:
        folder = download_target()
        candidate, number = folder / source.name, 2
        while candidate.exists():
            candidate = folder / ("%s (%d)%s" % (source.stem, number, source.suffix))
            number += 1
        shutil.move(str(source), str(candidate))
    return "Downloads/" + config.DOWNLOAD_FOLDER
