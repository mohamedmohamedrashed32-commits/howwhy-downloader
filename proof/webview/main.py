"""Smallest possible python-for-android webview app that proves the bridge.

One stdlib HTTP server on 127.0.0.1:5000 serves the page and answers two
directions of traffic:

  * the page POSTs /api/ping and reads the JSON reply  (JavaScript -> Python)
  * the page long-polls /api/wait?since=N and Python answers the moment its
    state changes, so state reaches the page without a fixed poll delay
    (Python -> JavaScript)

No Flask, no Kivy, no SDL: nothing here is Android-specific, so the same file
runs under desktop python3 for the browser test and on the device under the
webview bootstrap.
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("WVDEMO_PORT", "5000"))
STATE = {"ticks": 0, "pings": 0}
LOCK = threading.Condition()

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WebView bridge proof</title>
<style>
  body { background:#0b0b0d; color:#f2f2f4; font-family:system-ui,sans-serif; margin:0; padding:24px; }
  .card { background:rgba(255,255,255,.06); border:1px solid rgba(255,255,255,.12);
          border-radius:18px; padding:18px; margin-bottom:14px; }
  button { background:#3a7afe; color:#fff; border:0; border-radius:12px; padding:12px 18px; font-size:16px; }
  .k { color:#9aa0aa; font-size:13px; text-transform:uppercase; letter-spacing:.08em; }
  .v { font-size:18px; margin-top:6px; }
</style></head>
<body>
  <div class="card">
    <div class="k">JavaScript to Python</div>
    <button id="ping">Send ping</button>
    <div class="v" id="reply">no reply yet</div>
  </div>
  <div class="card">
    <div class="k">Python to JavaScript</div>
    <div class="v" id="ticks">waiting</div>
  </div>
<script>
  document.getElementById('ping').onclick = async () => {
    try {
      const r = await fetch('/api/ping', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({at: Date.now()})});
      const j = await r.json();
      document.getElementById('reply').textContent = j.echo;
    } catch (e) {
      document.getElementById('reply').textContent = 'fetch failed: ' + e;
    }
  };

  let seen = 0;
  async function pull() {
    try {
      const r = await fetch('/api/wait?since=' + seen, {cache:'no-store'});
      const j = await r.json();
      if (j.ticks !== undefined) {
        seen = j.ticks;
        document.getElementById('ticks').textContent =
          'python pushed ticks=' + j.ticks + ' pings=' + j.pings;
      }
    } catch (e) { /* keep trying */ }
    setTimeout(pull, 50);
  }
  pull();
</script>
</body></html>
"""


def snapshot():
    return dict(STATE)


class Handler(BaseHTTPRequestHandler):
    server_version = "wvproof/0.1"

    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if self.path == "/api/state":
            return self._send(200, json.dumps(snapshot()), "application/json")
        if self.path.startswith("/api/wait"):
            since = 0
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            for part in query.split("&"):
                if part.startswith("since="):
                    try:
                        since = int(part[6:])
                    except ValueError:
                        since = 0
            deadline = time.time() + 20
            with LOCK:
                while STATE["ticks"] <= since and time.time() < deadline:
                    LOCK.wait(0.2)
                body = json.dumps(snapshot())
            return self._send(200, body, "application/json")
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if self.path == "/api/ping":
            try:
                payload = json.loads(raw or b"{}")
            except Exception:
                payload = {}
            with LOCK:
                STATE["pings"] += 1
                LOCK.notify_all()
            echo = "python answered at %s, saw at=%s" % (
                time.strftime("%H:%M:%S"), payload.get("at"))
            return self._send(200, json.dumps({"echo": echo}), "application/json")
        self._send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, *args):
        pass


def ticker():
    while True:
        time.sleep(1)
        with LOCK:
            STATE["ticks"] += 1
            LOCK.notify_all()


def main():
    threading.Thread(target=ticker, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    sys.stderr.write("wvproof serving on 127.0.0.1:%d\n" % PORT)
    sys.stderr.flush()
    server.serve_forever()


if __name__ == "__main__":
    main()
