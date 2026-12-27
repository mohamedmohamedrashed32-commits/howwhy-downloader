"""Drive the real page against the real server in Chromium: both directions.

JavaScript to Python: a click posts /api/select and Python's state changes.
Python to JavaScript: the long-poll pushes that state back into the page.
Also checks the Cairo font loaded and the document is right-to-left, so Arabic
is shaped by the browser rather than assumed.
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
    {"id": "137", "label": "1080p  ·  MP4  ·  51.5 م.بايت", "short": "1080p مع دمج الصوت",
     "size": 54000000, "kind": "merge", "audio_id": "140"},
    {"id": "18", "label": "360p  ·  MP4  ·  8.6 م.بايت", "short": "360p مع صوت",
     "size": 9000000, "kind": "video", "audio_id": None},
]

main.STATE.update(busy=False, status="العنوان: تجربة", progress=42.0, rows=ROWS,
                  selected=0, url="https://example.com/watch", cookie_count=0,
                  cookie_status="مفيش كوكيز")
main.bump()

server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d/" % server.server_address[1]
page_url = base + "?t=" + main.TOKEN

try:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 400, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(page_url)
        page.wait_for_function("document.querySelectorAll('.format').length === 2", timeout=20000)
        check("page loaded and the pushed rows rendered", True)
        check("python to javascript push", "تجربة" in page.inner_text("#status"),
              page.inner_text("#status"))
        check("right to left document", page.evaluate("document.documentElement.dir") == "rtl")
        check("cairo font loaded", page.evaluate("document.fonts.check('15px Cairo')"))
        check("progress bar width follows state",
              page.evaluate("document.getElementById('bar').style.width") == "42%",
              page.evaluate("document.getElementById('bar').style.width"))

        page.click(".format:nth-child(2)")
        page.wait_for_function(
            "document.querySelectorAll('.format')[1].classList.contains('sel')", timeout=20000)
        check("javascript to python click reached the server", main.STATE["selected"] == 1,
              main.STATE["selected"])
        check("python pushed the new selection back",
              "360p" in page.inner_text("#status"), page.inner_text("#status"))
        check("no page errors", not errors, errors)
        browser.close()
finally:
    server.shutdown()

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
