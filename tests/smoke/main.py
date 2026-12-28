"""Nazel smoke build: prove the patched bootstrap launches and the handshake works.

Nothing else is in here on purpose: no yt-dlp, no ffmpeg, no MediaStore, no
cookies, no quality list. Its only job is to show, on the phone, that the app
launches on Android 14+, that loadUrl from Python lands on the page, that the
cookie handshake survives a reload, and that back backgrounds the app.

Auth is one HttpOnly SameSite=Strict cookie, set by /boot and required on every
route including the API: the page's JavaScript cannot read an HttpOnly cookie,
so there is no token header anywhere. /boot is idempotent, so a reload does not
burn the token.
"""

import json
import os
import secrets
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = secrets.token_urlsafe(24)
COOKIE = "nazelsmoke"
STATE = {"version": 1, "hits": 0}
LOCK = threading.Condition()
READY = threading.Event()
PORT = 0

PAGE = """<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nazel smoke</title>
<style>
  html,body{margin:0;height:100%;background:#05060a;color:#f2f2f4;
    font-family:system-ui,sans-serif;display:flex;align-items:center;justify-content:center}
  .card{background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);
    border-radius:24px;padding:26px 30px;text-align:center;min-width:240px}
  h1{margin:0 0 10px;font-size:24px}
  p{margin:0;opacity:.65;font-size:14px;line-height:1.7}
</style></head>
<body>
  <div class="card">
    <h1>نازل</h1>
    <p id="s">بيتحقق…</p>
    <p style="margin-top:10px;opacity:.45;font-size:12px">اضغط في أي مكان</p>
  </div>
<script>
history.replaceState(null, "", "/");
var last = 0;
function tick() {
  fetch("/api/state", {cache: "no-store"})
    .then(function (r) { return r.json(); })
    .then(function (d) {
      last = d.version;
      document.getElementById("s").textContent = "السيرفر شغال · نقرات " + d.hits;
    })
    .catch(function () {
      document.getElementById("s").textContent = "مفيش اتصال بالسيرفر، بيحاول تاني";
    })
    .then(function () { setTimeout(tick, 1000); });
}
document.body.addEventListener("click", function () {
  fetch("/api/hit", {method: "POST"}).catch(function () {});
});
tick();
</script></body></html>"""


def log(text):
    try:
        sys.stderr.write(text.rstrip() + "\n")
        sys.stderr.flush()
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "nazelsmoke/0.1"
    protocol_version = "HTTP/1.1"

    def _send(self, code, body, ctype, extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port)

    def _has_cookie(self):
        cookies = self.headers.get("Cookie") or ""
        return (COOKIE + "=" + TOKEN) in [part.strip() for part in cookies.split(";")]

    def _authorised(self):
        return self._host_ok() and self._has_cookie()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/boot":
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            if not self._host_ok() or ("t=" + TOKEN) not in query.split("&"):
                return self._send(401, "unauthorised", "text/plain; charset=utf-8")
            # Idempotent: a reload re-sets the same cookie instead of burning it.
            return self._send(303, "", "text/plain; charset=utf-8",
                              {"Set-Cookie": "%s=%s; Path=/; HttpOnly; SameSite=Strict"
                                             % (COOKIE, TOKEN), "Location": "/"})
        if not self._authorised():
            return self._send(401, "unauthorised", "text/plain; charset=utf-8")
        if path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if path == "/api/state":
            with LOCK:
                body = json.dumps(dict(STATE))
            return self._send(200, body, "application/json")
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        if not self._authorised():
            return self._send(401, "unauthorised", "text/plain; charset=utf-8")
        if self.path.split("?", 1)[0] == "/api/hit":
            with LOCK:
                STATE["hits"] += 1
                STATE["version"] += 1
            return self._send(200, json.dumps(dict(STATE)), "application/json")
        self._send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, *args):
        pass  # nothing about a request reaches logcat


class Runnable:
    """A java.lang.Runnable that runs a Python callable on the UI thread."""

    def __new__(cls, fn):
        from jnius import PythonJavaClass, java_method

        class _Runnable(PythonJavaClass):
            __javainterfaces__ = ["java/lang/Runnable"]
            __javacontext__ = "app"

            def __init__(self, func):
                super().__init__()
                self.func = func

            @java_method("()V")
            def run(self):
                self.func()

        return _Runnable(fn)


def open_page(url):
    from jnius import autoclass

    activity = autoclass("org.kivy.android.PythonActivity").mActivity

    def go():
        try:
            activity.mWebView.loadUrl(url)
        except Exception:
            autoclass("org.kivy.android.PythonActivity").loadUrl(url)

    activity.runOnUiThread(Runnable(go))
    log("navigating to %s" % url)


def main():
    global PORT
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except Exception:
        log("bind failed:\n" + traceback.format_exc())
        sys.exit(1)
    PORT = server.server_address[1]
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    READY.set()
    log("smoke server listening on 127.0.0.1:%d" % PORT)
    url = "http://127.0.0.1:%d/boot?t=%s" % (PORT, TOKEN)
    if READY.wait(10):
        try:
            open_page(url)
        except Exception:
            log("could not navigate:\n" + traceback.format_exc())
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
