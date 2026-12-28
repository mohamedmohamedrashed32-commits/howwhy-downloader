"""Checks for the Termux/desktop mode: no Android modules, sane fallbacks."""
import os
import sys
import tempfile
from pathlib import Path

home = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(home)
os.environ.pop("HOWWHY_HOME", None)
sys.path.insert(0, os.environ.get("APP_DIR", str(Path(__file__).resolve().parents[1])))

import main  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + str(detail)))
    if not ok:
        failures.append(name)


check("not treated as android", main.IS_ANDROID is False)
check("web dir is used when present",
      (main.WEB_DIR.name == "web") or (main.WEB_DIR == main.APP_DIR), main.WEB_DIR)
check("page is reachable from the app dir", (main.APP_DIR / main.PAGE_FILE).is_file(),
      main.APP_DIR / main.PAGE_FILE)

check("files dir is under home", main.app_files_dir() == home / ".howwhy-downloader",
      main.app_files_dir())
check("cookies path follows it", main.cookie_path() == home / ".howwhy-downloader" / "cookies.txt")

target = main.download_target()
check("downloads fall back to ~/Downloads", target == home / "Downloads" / "HowWhyDownloader", target)
check("downloads folder is created", target.is_dir())

staged = Path(tempfile.mkdtemp()) / "clip.mp4"
staged.write_bytes(b"x" * 32)
where = main.publish_download(staged)
check("publish moves the file", (home / "Downloads" / "HowWhyDownloader" / "clip.mp4").is_file())
check("publish reports the folder", where.endswith("Downloads/HowWhyDownloader"), where)
check("source is gone after publish", not staged.exists())

shared = home / "storage" / "downloads"
shared.mkdir(parents=True)
check("termux shared storage wins when it exists",
      main.download_target() == shared / "HowWhyDownloader", main.download_target())

os.environ["HOWWHY_HOME"] = str(home / "custom")
check("HOWWHY_HOME overrides the files dir", main.app_files_dir() == home / "custom")

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
