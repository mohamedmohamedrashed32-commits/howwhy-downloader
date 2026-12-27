"""Desktop checks for the cookie control and the yt-dlp options it feeds."""
import os, sys, tempfile
from pathlib import Path

os.environ.setdefault("KIVY_NO_ARGS", "1")
os.environ.setdefault("KIVY_NO_CONSOLELOG", "1")
sys.path.insert(0, os.environ.get("APP_DIR", str(Path(__file__).resolve().parents[1])))

import main  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + str(detail)))
    if not ok:
        failures.append(name)


tmp = Path(tempfile.mkdtemp())
main.app_files_dir = lambda: tmp

VALID = "# Netscape HTTP Cookie File\n.facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t123\n.facebook.com\tTRUE\t/\tFALSE\t0\tdatr\t456\n"
JUNK = "this is not a cookie file\njust some words\n"

check("junk is rejected", main.count_cookie_lines(JUNK) == 0)
check("valid rows counted", main.count_cookie_lines(VALID) == 2)

app = main.DownloaderApp()
root = app.build()
check("ui built with cookie field", root is not None and "cookie_text" in root.ids)
check("starts with no cookies", app.cookie_count == 0 and "مفيش" in app.cookie_status, app.cookie_status)

check("junk save refused", app.save_cookies(JUNK) is False)
check("nothing written for junk", not app.cookie_path().exists())

check("valid save works", app.save_cookies(VALID) is True)
check("file stored", app.cookie_path().is_file())
check("count updated", app.cookie_count == 2, app.cookie_count)
check("status shows count", "2" in app.cookie_status, app.cookie_status)

opts = app.ydl_options()
check("cookiefile passed to yt-dlp", opts.get("cookiefile") == str(app.cookie_path()), opts.get("cookiefile"))

app.clear_cookies()
check("clear removes file", not app.cookie_path().exists())
check("clear resets status", app.cookie_count == 0 and "مفيش" in app.cookie_status, app.cookie_status)
check("no cookiefile after clear", "cookiefile" not in app.ydl_options())

app.cookie_open = False
app.toggle_cookies()
check("cookie panel toggles open", app.cookie_open is True)
app.toggle_cookies()
check("cookie panel toggles closed", app.cookie_open is False)

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
