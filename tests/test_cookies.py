"""Desktop checks for the cookie control, the yt-dlp options and the HTTP API."""
import json
import os
import sys
import tempfile
import threading
import http.cookiejar
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.environ.get("APP_DIR", str(Path(__file__).resolve().parents[1])))

import main  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + str(detail)))
    if not ok:
        failures.append(name)


tmp = Path(tempfile.mkdtemp())
main.app_files_dir = lambda: tmp

VALID = ("# Netscape HTTP Cookie File\n"
         ".facebook.com\tTRUE\t/\tTRUE\t0\tc_user\t123\n"
         ".facebook.com\tTRUE\t/\tFALSE\t0\tdatr\t456\n")
JUNK = "this is not a cookie file\njust some words\n"

check("junk is rejected", main.count_cookie_lines(JUNK) == 0)
check("valid rows counted", main.count_cookie_lines(VALID) == 2)

main.refresh_cookie_status()
check("starts with no cookies", main.STATE["cookie_count"] == 0 and "مفيش" in main.STATE["cookie_status"])

check("junk save refused", main.save_cookies(JUNK) is False)
check("nothing written for junk", not main.cookie_path().exists())

check("valid save works", main.save_cookies(VALID) is True)
check("file stored", main.cookie_path().is_file())
check("count updated", main.STATE["cookie_count"] == 2, main.STATE["cookie_count"])
check("status shows count", "2" in main.STATE["cookie_status"], main.STATE["cookie_status"])
check("cookiefile passed to yt-dlp",
      main.ydl_options().get("cookiefile") == str(main.cookie_path()),
      main.ydl_options().get("cookiefile"))

main.clear_cookies()
check("clear removes file", not main.cookie_path().exists())
check("clear resets count", main.STATE["cookie_count"] == 0)
check("no cookiefile after clear", "cookiefile" not in main.ydl_options())

# ---- the HTTP layer the page actually talks to ----
server = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
server.daemon_threads = True
threading.Thread(target=server.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % server.server_address[1]


def post(path, payload):
    request = urllib.request.Request(base + path, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json",
                                              "Cookie": main.COOKIE + "=" + main.TOKEN})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode())


def get(path, token=True):
    headers = {"Cookie": main.COOKIE + "=" + main.TOKEN} if token else {}
    request = urllib.request.Request(base + path, headers=headers)
    return urllib.request.urlopen(request, timeout=10)


with get("/", token=False) as response:
    splash = response.read().decode()

check("an unauthenticated / is only the splash",
      "بيبدأ" in splash and "فحص الجودات" not in splash)

jar = http.cookiejar.CookieJar()
browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
with browser.open(base + "/boot?t=" + main.TOKEN, timeout=10) as response:
    page = response.read().decode()
check("boot hands over the page", "لسه مفيش جودات" in page and "Cairo-Regular.ttf" in page)
check("boot set the cookie", any(c.name == main.COOKIE and c.value == main.TOKEN for c in jar))
check("the page carries no token", main.TOKEN not in page)
check("the page has both lists", 'id="video"' in page and 'id="audio"' in page)
try:
    get("/static/Cairo-Regular.ttf", token=False)
    refused = False
except urllib.error.HTTPError as error:
    refused = error.code == 403
check("a static file without the cookie is refused", refused)
try:
    urllib.request.urlopen(urllib.request.Request(
        base + "/api/state", headers={"X-HowWhy-Token": main.TOKEN}), timeout=10)
    header_refused = False
except urllib.error.HTTPError as error:
    header_refused = error.code == 403
check("the token header is not a credential", header_refused)
try:
    urllib.request.urlopen(urllib.request.Request(
        base + "/api/state?t=" + main.TOKEN), timeout=10)
    query_refused = False
except urllib.error.HTTPError as error:
    query_refused = error.code == 403
check("a token in the query is not a credential either", query_refused)
try:
    urllib.request.urlopen(urllib.request.Request(
        base + "/api/state", headers={"Host": "evil.example"}), timeout=10)
    host_refused = False
except urllib.error.HTTPError as error:
    host_refused = error.code == 403
check("a foreign Host header is refused", host_refused)
check("page carries the bridge", "/api/wait" in page and "/api/js-error" in page)

check("cookies endpoint saves", post("/api/cookies", {"text": VALID}).get("saved") is True)
check("cookie file written by the endpoint", main.cookie_path().is_file())
check("cookies endpoint clears", post("/api/cookies/clear", {}).get("cleared") is True)

check("bad url refused", post("/api/scan", {"url": "nope"}).get("accepted") is False)
check("select with no rows refused", post("/api/select", {"index": 0}).get("selected") is False)
check("download with no rows refused", post("/api/download", {"index": 0}).get("accepted") is False)

state = json.loads(get("/api/wait?since=0&timeout=1").read())
check("state has the fields the page renders",
      {"busy", "status", "progress", "rows", "selected", "cookie_status"} <= set(state), sorted(state))
check("state carries a version", isinstance(state.get("version"), int), state.get("version"))

server.shutdown()

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
