"""The loopback HTTP server between the page and the engine.

Loopback is shared with every app on the phone, so each request must name this
server in Host and carry the session cookie. /boot alone trades the token for
the cookie; the page's JavaScript never sees either.
"""
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import config, cookies, downloads, android, logs, media, settings
from .logs import log, log_exception

MAX_BODY = 1024 * 1024


def _reason(error):
    """The class of a failure, for the one line the page shows.

    A Java class name here is the point: it names the step that broke without
    asking the user to read a stack trace.
    """
    lines = str(error).strip().splitlines()
    head = lines[0] if lines else ""
    head = head.replace("JVM exception occurred: ", "").strip()
    return head[:120] or type(error).__name__
TEXT = "text/plain; charset=utf-8"
FONT = "font/ttf"
# an allow-list: a request path is never turned into a file path
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/Cairo-Regular.ttf": ("fonts/Cairo-Regular.ttf", FONT),
    "/static/Cairo-Bold.ttf": ("fonts/Cairo-Bold.ttf", FONT),
    "/static/NotoKufiArabic-Regular.ttf": ("fonts/NotoKufiArabic-Regular.ttf", FONT),
    "/static/NotoKufiArabic-Bold.ttf": ("fonts/NotoKufiArabic-Bold.ttf", FONT),
    "/share.html": ("share.html", "text/html; charset=utf-8"),
    "/share.js": ("share.js", "text/javascript; charset=utf-8"),
}


def _ytdlp_version():
    """The bundled extractor's version, so a report can name it."""
    try:
        import yt_dlp
        return str(getattr(yt_dlp.version, "__version__", "") or "")
    except Exception:
        return ""


class Handler(BaseHTTPRequestHandler):
    server_version = "Nazel"
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args):
        pass  # request lines carry the token on /boot

    def _send(self, code, body, content_type=TEXT, headers=()):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control",
                         "max-age=86400" if content_type == FONT else "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload):
        self._send(200, json.dumps(payload), "application/json")

    def _refuse(self, code=403, message="forbidden"):
        self.close_connection = True  # an unread body must not reach the next request
        self._send(code, message, headers=(("Connection", "close"),))

    def _host_ok(self):
        port = self.server.server_address[1]
        return (self.headers.get("Host") or "").lower() in (
            "127.0.0.1:%d" % port, "localhost:%d" % port)

    def _same(self, value):
        return secrets.compare_digest(value.encode("utf-8", "replace"),
                                      self.server.token.encode())

    def _authorised(self):
        if not self._host_ok():
            return False
        prefix = config.COOKIE + "="
        parts = (self.headers.get("Cookie") or "").split(";")
        return any(self._same(p.strip()[len(prefix):])
                   for p in parts if p.strip().startswith(prefix))

    def _consume_pending_share(self):
        screen = self._take_file("pending-screen.txt").strip()
        if screen in ("download", "downloads", "settings"):
            self.server.engine.state.update(pending_screen=screen)
        # Preserve the handoff while another scan/download owns the legacy
        # single scan slot. It will be consumed on the next long-poll turn.
        if self.server.engine.scan_running:
            return
        shared_text = self._take_file("pending-share.txt")
        if shared_text:
            self.server.engine.scan(shared_text)

    @staticmethod
    def _take_file(name):
        """Read a handoff file once.

        It is renamed away before it is read, so a write that lands meanwhile
        creates a new file instead of being erased, and only one thread wins.
        """
        source = config.files_dir() / name
        taken = source.with_name("%s.%d.taken" % (name, threading.get_ident()))
        try:
            os.replace(source, taken)
        except OSError:
            return ""
        try:
            return taken.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
        finally:
            try:
                taken.unlink()
            except OSError:
                pass

    def do_GET(self):
        try:
            self._get()
        finally:
            self._detach()

    def do_POST(self):
        try:
            self._post()
        finally:
            self._detach()

    @staticmethod
    def _detach():
        """This handler runs on its own thread; Java must be detached on exit."""
        if config.IS_ANDROID:
            android.detach_thread()

    def _get(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/boot":
            if not (self._host_ok() and self._same(query.get("t", [""])[0])):
                return self._refuse()
            cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict" % (
                config.COOKIE, self.server.token)
            return self._send(302, b"", headers=(("Set-Cookie", cookie), ("Location", "/")))
        if url.path == "/share":
            # Same one-time token handshake as /boot, then the sheet page itself.
            if not (self._host_ok() and self._same(query.get("t", [""])[0])):
                return self._refuse()
            cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict" % (
                config.COOKIE, self.server.token)
            try:
                page = (config.UI_DIR / "share.html").read_bytes()
            except OSError as error:
                log("share page missing: %r" % (error,))
                return self._send(500, "asset missing")
            return self._send(200, page, "text/html; charset=utf-8",
                              headers=(("Set-Cookie", cookie),))
        if not self._authorised():
            return self._refuse()
        state = self.server.engine.state
        if url.path == "/api/state":
            self._consume_pending_share()
            if not getattr(self.server, "first_state_seen", False):
                self.server.first_state_seen = True
                self.server.first_state.set()
                log("milestone first-api-state %.3f" % time.monotonic())
                # The page has its data: that is the first frame the user can
                # actually use, so it is the number worth reporting.
                if android.report_fully_drawn():
                    log("milestone fully-drawn %.3f" % time.monotonic())
            return self._json(state.snapshot())
        if url.path == "/api/share":
            session = self.server.engine.share_get(query.get("id", [""])[0])
            if session is None:
                return self._json({"error": "انتهت الجلسة"})
            return self._json(session)
        if url.path == "/api/jobs":
            return self._json({"jobs": state_engine_jobs(self.server.engine)})
        if url.path == "/api/settings":
            values = settings.get()
            values["ytdlp_version"] = _ytdlp_version()
            return self._json(values)
        if url.path == "/api/media":
            return self._stream_media(query.get("id", [""])[0])
        if url.path == "/api/downloads":
            records = downloads.list_downloads()
            for record in records:
                if config.IS_ANDROID:
                    # Only a positive "gone" answer marks a file missing; a failed
                    # probe must never disable the row's buttons.
                    record["missing"] = android.content_uri_exists(record.get("uri", "")) is False
                else:
                    from pathlib import Path
                    record["missing"] = not Path(record.get("path", "")).is_file()
            return self._json({"downloads": records})
        if url.path == "/api/wait":
            self._consume_pending_share()
            try:
                since = int(query.get("since", ["-1"])[0])
                timeout = float(query.get("timeout", ["20"])[0])
            except ValueError:
                return self._refuse(400, "bad request")
            return self._json(state.wait(since, min(30.0, max(0.0, timeout))))
        asset = ASSETS.get("/" if url.path == "/index.html" else url.path)
        if asset is None:
            return self._send(404, "not found")

        try:
            data = (config.UI_DIR / asset[0]).read_bytes()
        except OSError as error:
            log("asset missing: %r" % (error,))
            return self._send(500, "asset missing")
        return self._send(200, data, asset[1])

    def play_download(self, payload):
        """Play in the platform player, and only fall back when it cannot."""
        record = downloads.get(str(payload.get("id", "")))
        if record is None:
            return self._json({"played": False, "error": "الملف مش موجود في السجل"})
        if not config.IS_ANDROID:
            return self._json({"played": False, "error": "المشغل الداخلي متاح على أندرويد فقط"})
        try:
            if android.content_uri_exists(record.get("uri", "")) is False:
                raise OSError("الملف اتمسح من خارج التطبيق")
            android.run_on_main(lambda: android.play_media(
                record.get("uri", ""), record.get("mime", "*/*"),
                record.get("title", "")))
            return self._json({"played": True})
        except Exception as error:
            log_exception("platform player failed", error)
            try:
                android.open_content_uri(record.get("uri", ""), record.get("mime", "*/*"))
                return self._json({"played": False, "opened_external": True,
                                   "error": "المشغل الداخلي مش قادر يفتح الملف؛ فتحته بمشغل خارجي."})
            except Exception as second:
                log_exception("external player failed", second)
                return self._json({"played": False,
                                   "error": "مقدرتش أفتح الملف بأي مشغل."})

    def export_logs(self):
        """Write the diagnostic report and hand it to the Android share sheet.

        The report text always comes back in the response, sharing or not, so the
        page can put it on screen. A diagnostic whose only copy sits in a file on
        the phone cannot diagnose the phone: the first export failure we shipped
        was invisible for exactly that reason.
        """
        report = ""
        try:
            from . import logs as logbook
            bundle = logbook.export_bundle(getattr(self.server, "engine", None))
            report = bundle.read_text(encoding="utf-8", errors="replace")
            if not config.IS_ANDROID:
                log("log export: wrote %s" % bundle)
                return self._json({"shared": False, "path": str(bundle),
                                   "report": report,
                                   "error": "المشاركة متاحة على أندرويد فقط"})
            # On the main thread: the share sheet belongs there, and a class
            # lookup from this HTTP thread is the one that cannot see the app.
            saved = android.run_on_main(
                lambda: android.save_to_downloads(bundle, kind="log"))
            android.run_on_main(lambda: android.share_content_uri(
                saved.get("uri", ""), saved.get("mime") or "text/plain",
                saved.get("display_name", "")))
            log("log export: shared %s" % saved.get("display_name"))
            return self._json({"shared": True, "name": saved.get("display_name", ""),
                               "report": report})
        except Exception as error:
            log_exception("log export failed", error)
            return self._json({"shared": False, "report": report,
                               "error": "مشاركة السجل فشلت (%s)." % _reason(error)})

    def _stream_media(self, download_id):
        """Range-aware stream of one published file for the page's player."""
        record = downloads.get(str(download_id))
        if record is None:
            return self._send(404, "not found")
        try:
            stream, size = media.open_stream(record)
        except OSError as error:
            log("media open failed: %r" % (error,))
            return self._send(404, "not found")
        try:
            start, end, partial = 0, size - 1, False
            match = re.match(r"bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip(),
                             re.I)
            if match and (match.group(1) or match.group(2)):
                first, last = match.group(1), match.group(2)
                if first:
                    start = int(first)
                    # A player that asks for more than the file has must not be
                    # told a length the file cannot deliver: it would wait for
                    # bytes that never come and freeze on the last frame.
                    end = min(int(last) if last else size - 1, size - 1)
                else:
                    start = max(0, size - int(last))
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, start + MAX_STREAM_BYTES - 1)
                partial = True
            length = max(0, end - start + 1)
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", record.get("mime") or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if partial:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            stream.seek(start)
            remaining = length
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    # The player seeked or closed; that is not a failure.
                    self.close_connection = True
                    return
                remaining -= len(chunk)
        finally:
            stream.close()

    def _body(self):
        """The JSON object posted by the page, or None when it is not one."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                return None
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, RecursionError):
            return None
        return payload if isinstance(payload, dict) else None

    def _post(self):
        if not self._authorised():
            return self._refuse()
        payload = self._body()
        if payload is None:
            return self._refuse(400, "bad request")
        engine = self.server.engine
        path = urlsplit(self.path).path
        if path == "/api/url":
            value = str(payload.get("url", ""))
            if not value.strip():
                return self._json({"accepted": engine.set_url("")})
            return self._json({"accepted": engine.set_url(value)})
        if path == "/api/share/start":
            session = engine.share_start(str(payload.get("url", "")))
            return self._json({"id": session["id"], "status": session["status"],
                               "error": session["error"]})
        if path == "/api/share/pick":
            return self._json(engine.share_pick(str(payload.get("id", "")),
                                                str(payload.get("row", ""))))
        if path == "/api/scan":
            return self._json({"accepted": engine.scan(str(payload.get("url", "")))})
        if path == "/api/settings":
            try:
                result = settings.update(payload.get("max_workers"),
                                         payload.get("download_folder"),
                                         payload.get("default_quality"),
                                         payload.get("wifi_only"))
                # A raised limit is meant to start the queued jobs now, not
                # when the next download finishes.
                with engine._lock:
                    engine._dispatch_locked()
                result["ytdlp_version"] = _ytdlp_version()
                return self._json({"saved": True, "settings": result})
            except ValueError as error:
                return self._json({"saved": False, "error": str(error)})
        if path == "/api/download":
            return self._json({"accepted": engine.download(str(payload.get("id", "")))})
        if path == "/api/jobs/pause":
            return self._json({"accepted": engine.pause(str(payload.get("id", "")))})
        if path == "/api/jobs/resume":
            return self._json({"accepted": engine.resume(str(payload.get("id", "")))})
        if path == "/api/jobs/cancel":
            return self._json({"accepted": engine.cancel(str(payload.get("id", "")))})
        if path == "/api/maintenance/clear":
            try:
                removed = logs.clear()
            except Exception as error:
                log("log clear failed: %r" % (error,))
                removed = 0
            return self._json({"cleared": True, "files": removed,
                               "temp": engine.clear_temp()})
        if path == "/api/jobs/retry":
            return self._json({"accepted": engine.retry(str(payload.get("id", "")))})
        if path == "/api/jobs/clear":
            return self._json({"cleared": engine.clear(str(payload.get("id", "")))})
        if path == "/api/cookies":
            return self._json({"saved": cookies.save(engine.state, str(payload.get("text", "")))})
        if path == "/api/cookies/clear":
            return self._json({"cleared": cookies.clear(engine.state)})
        if path in ("/api/downloads/open", "/api/downloads/play", "/api/downloads/share",
                    "/api/downloads/delete"):
            # Diagnostics: shows whether a tap reached the service at all.
            log("downloads request %s" % path.rsplit("/", 1)[1])
        if path == "/api/downloads/play":
            return self.play_download(payload)
        if path == "/api/downloads/open":
            record = downloads.get(str(payload.get("id", "")))
            if record is None:
                return self._json({"opened": False, "error": "الملف مش موجود في السجل"})
            try:
                if config.IS_ANDROID:
                    # Only a positive "gone" answer blocks the tap; a failed
                    # probe must not turn into a false "the file is missing".
                    if android.content_uri_exists(record.get("uri", "")) is False:
                        raise OSError("الملف اتمسح من خارج التطبيق")
                    try:
                        android.run_on_main(lambda: android.open_content_uri(
                            record.get("uri", ""), record.get("mime", "*/*")))
                    except Exception as open_error:
                        if getattr(android, "NoPlayer", None) and isinstance(
                                open_error, android.NoPlayer):
                            return self._json({"opened": False, "error": str(open_error)})
                        if android.is_activity_not_found(open_error):
                            android.run_on_main(lambda: android.share_content_uri(
                                record.get("uri", ""), record.get("mime", "*/*"),
                                record.get("file_name", "")))
                            return self._json({"opened": False, "shared": True,
                                               "error": "مفيش مشغل مناسب؛ فتحت قائمة المشاركة"})
                        raise
                else:
                    import webbrowser
                    from pathlib import Path
                    target = Path(record.get("path", ""))
                    if not target.is_file():
                        raise OSError("الملف اتمسح من خارج التطبيق")
                    webbrowser.open(target.resolve().as_uri())
                log("downloads open: no exception")
                return self._json({"opened": True})
            except Exception as error:
                log("open download failed: %r" % (error,))
                message = ("الملف مش موجود أو اتمسح من خارج التطبيق."
                           if "مش موجود" in str(error) or "اتمسح" in str(error)
                           else "مقدرتش أفتح الملف. جرّب مشاركته مع مشغل تاني.")
                return self._json({"opened": False, "error": message})
        if path == "/api/downloads/share":
            record = downloads.get(str(payload.get("id", "")))
            if record is None:
                return self._json({"shared": False, "error": "الملف مش موجود في السجل"})
            try:
                if config.IS_ANDROID:
                    if android.run_on_main(
                            lambda: android.content_uri_exists(record.get("uri", ""))) is False:
                        raise OSError("الملف اتمسح من خارج التطبيق")
                    android.run_on_main(lambda: android.share_content_uri(
                        record.get("uri", ""), record.get("mime", "*/*"),
                        record.get("file_name", "")))
                else:
                    return self._json({"shared": False, "error": "المشاركة متاحة على أندرويد فقط"})
                log("downloads share: no exception")
                return self._json({"shared": True})
            except Exception as error:
                log("share download failed: %r" % (error,))
                return self._json({"shared": False, "error": "الملف مش موجود أو مقدرتش أشارك الملف."})
        if path == "/api/downloads/delete":
            record = downloads.get(str(payload.get("id", "")))
            if record is None:
                return self._json({"deleted": False, "error": "الملف مش موجود في السجل"})
            if payload.get("keep_file"):
                downloads.remove(record["id"])
                log("downloads delete: record only")
                return self._json({"deleted": True, "kept_file": True})
            try:
                if config.IS_ANDROID:
                    if android.run_on_main(
                            lambda: android.content_uri_exists(record.get("uri", ""))) is not False:
                        outcome = android.run_on_main(
                            lambda: android.delete_content_uri(
                                record.get("uri", ""), record["id"]))
                        if outcome == "requested":
                            # Android is asking the user to confirm. The file is
                            # still there, so the row stays until they answer.
                            log("downloads delete: the system asked the user")
                            return self._json({"deleted": False, "kept_file": True,
                                               "error": "أندرويد محتاج تأكيد المسح. وافق على الرسالة "
                                                        "اللي ظهرت، وبعدها امسح السجل."})
                else:
                    from pathlib import Path
                    target = Path(record.get("path", ""))
                    if target.is_file():
                        target.unlink()
                downloads.remove(record["id"])
                log("downloads delete: done")
                return self._json({"deleted": True})
            except Exception as error:
                log("delete download failed: %r" % (error,))
                message = str(error)
                if "مش موجود" in message or "اتمسح" in message:
                    # The file is already gone; the row must still be removable.
                    downloads.remove(record["id"])
                    return self._json({"deleted": True, "file_missing": True,
                                       "error": "الملف كان مش موجود؛ اتمسح السجل."})
                # A refusal is not a deletion: say so and keep the row, rather
                # than telling the user the file is gone when it is not.
                return self._json({"deleted": False, "kept_file": True,
                                   "error": "مقدرتش أمسح الملف من التطبيق (%s)." % _reason(error)})
        if path == "/api/clipboard":
            if not config.IS_ANDROID:
                return self._json({"text": ""})
            try:
                return self._json({"text": android.run_on_main(android.clipboard_text)})
            except Exception as error:
                log("clipboard read failed: %r" % (error,))
                return self._json({"text": "", "error": "مقدرتش أقرا الحافظة"})
        if path == "/api/search":
            query = str(payload.get("query", ""))[:120]
            try:
                from . import search as search_module
                found = search_module.results(query, options=engine.options(""))
                return self._json({"results": found})
            except Exception as error:
                log_exception("search route failed", error)
                return self._json({"results": [], "error": "البحث ماردّش. جرّب تاني."})
        if path == "/api/logs":
            return self.export_logs()
        if path == "/api/metrics":
            name = str(payload.get("milestone", ""))[:64]
            if name == "first-paint":
                log("milestone first-paint %.3f" % time.monotonic())
            return self._json({"logged": True})
        if path == "/api/js-error":
            log("page error: " + str(payload.get("message"))[:2000])
            return self._json({"logged": True})
        return self._send(404, "not found")


def state_engine_jobs(engine):
    return engine.list_jobs()


# One response holds at most this much of a file: a player that asks for the
# whole thing gets the first slice with the true range and asks for the rest,
# so a long download cannot hold the socket that also serves the page.
MAX_STREAM_BYTES = 8 * 1024 * 1024


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, engine, token, port):
        self.engine = engine
        self.token = token
        self.first_state_seen = False
        # Set when the page has asked for its first state: the engine may load
        # from then on, not before.
        self.first_state = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def port(self):
        return self.server_address[1]

    def boot_url(self):
        return "http://127.0.0.1:%d/boot?t=%s" % (self.port, self.token)


def start(engine, token, port=config.PORT):
    """Serve on a background thread; fall back to any free port."""
    try:
        server = Server(engine, token, port)
    except OSError as error:
        log("port %d is busy (%r); taking any free port" % (port, error))
        server = Server(engine, token, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
