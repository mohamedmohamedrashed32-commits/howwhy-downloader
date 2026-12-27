"""Drive the real page against the real server in Chromium: both directions.

JavaScript to Python: tapping a row's button posts /api/download with that row's
id, and Python receives it. Python to JavaScript: the long-poll pushes state back
into the page, including a row's own state and percent. Also checks the Cairo font
loaded and the document is right-to-left, so Arabic is shaped by the browser
rather than assumed.
"""
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.environ.get("APP_DIR", str(Path(__file__).resolve().parents[1])))

import main  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + str(detail)))
    if not ok:
        failures.append(name)


ROWS = [
    {"id": "137", "label": "1080p  مع دمج الصوت", "short": "1080p  مع دمج الصوت",
     "meta": "MP4  ·  51.5 م.بايت", "size": 54000000, "kind": "merge", "audio_id": "140",
     "state": "idle", "percent": 0},
    {"id": "18", "label": "360p  مع صوت", "short": "360p  مع صوت",
     "meta": "MP4  ·  8.6 م.بايت", "size": 9000000, "kind": "video", "audio_id": None,
     "state": "idle", "percent": 0},
    {"id": "140", "label": "129 kbps  صوت", "short": "129 kbps  صوت",
     "meta": "M4A  ·  3.8 م.بايت", "size": 4000000, "kind": "audio", "audio_id": None,
     "state": "idle", "percent": 0},
]

main.STATE.update(busy=False, status="العنوان: تجربة", status_bad=False, progress=42.0,
                  rows=ROWS, selected=0, url="https://example.com/watch",
                  scanned_url="https://example.com/watch", cookie_count=0,
                  cookie_status="مفيش كوكيز", active=None)
main.bump()

seen = {}


def fake_start_download(value):
    seen["id"] = value
    return True


main.start_download = fake_start_download

server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d/" % server.server_address[1]

try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 400, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(base + "boot?t=" + main.TOKEN)  # the real entry point, it sets the cookie
        page.wait_for_function(
            "document.querySelectorAll('#video .item').length === 2"
            " && document.querySelectorAll('#audio .item').length === 1", timeout=20000)
        check("page loaded and the pushed rows rendered in both lists", True)
        check("python to javascript push", "تجربة" in page.inner_text("#status"),
              page.inner_text("#status"))
        check("counters follow the lists",
              page.inner_text("#count-video") == "2" and page.inner_text("#count-audio") == "1",
              (page.inner_text("#count-video"), page.inner_text("#count-audio")))
        check("the merged row says so on its title line",
              "دمج" in page.inner_text("#video .item:nth-child(1) .title"),
              page.inner_text("#video .item:nth-child(1) .title"))
        check("right to left document", page.evaluate("document.documentElement.dir") == "rtl")
        page.evaluate("document.fonts.ready.then(() => true)")
        check("cairo font loaded", page.evaluate("document.fonts.check('15px Cairo')"))
        check("progress bar width follows state",
              page.evaluate("document.getElementById('bar').style.width") == "42%",
              page.evaluate("document.getElementById('bar').style.width"))

        page.click("#video .item:nth-child(1) .go")
        for _ in range(50):
            if seen.get("id"):
                break
            time.sleep(0.1)
        check("javascript to python click sent the row id", seen.get("id") == "137", seen)

        ROWS[0]["state"] = "active"
        ROWS[0]["percent"] = 37
        main.bump()
        page.wait_for_function(
            "document.querySelector('#video .item:nth-child(1) .go')"
            ".textContent.trim() === '37%'", timeout=20000)
        check("python pushed the row's own percent", True)

        ROWS[0]["state"] = "done"
        ROWS[0]["percent"] = 100
        main.bump()
        page.wait_for_function(
            "document.querySelector('#video .item:nth-child(1) .go')"
            ".textContent.trim() === 'تم'", timeout=20000)
        check("a finished row says done", True)
        check("no page errors", not errors, errors)
        browser.close()
finally:
    server.shutdown()

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
