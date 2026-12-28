"""Start-up for the two processes.

Activity: starts the service, waits for it, points the WebView at it.
Service:  owns the server and the engine, so downloads survive the activity.
"""
import socket
import threading
import time

from . import android, config, cookies, engine, files, server
from .logs import log
from .state import State

PORT_FILE = "port.txt"
SERVICE_WAIT_SECONDS = 20.0


def serve():
    """Build the state and engine and start serving them."""
    state = State()
    state.restore()
    cookies.refresh(state)
    engine.clean_staging()
    running = server.start(engine.Engine(state), files.load_token())
    files.write_private(PORT_FILE, "%d\n" % running.port)
    threading.Thread(target=engine.preload, daemon=True).start()
    return running


def wait_for_service(timeout=SERVICE_WAIT_SECONDS):
    """Return the service's port once it accepts connections, else 0."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            port = int(files.read_private(PORT_FILE).strip())
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return port
        except (ValueError, OSError, OverflowError):
            time.sleep(0.1)
    return 0


def _sleep_forever():
    while True:
        time.sleep(3600)


def run_service():
    android.init()
    android.post_notification("جاهز للتحميل")
    running = serve()
    log("service serving on 127.0.0.1:%d" % running.port)
    _sleep_forever()


def run_activity():
    token = files.load_token()  # created before the service can race for it
    port = 0
    if config.IS_ANDROID:
        android.init()
        android.ask_notification_permission()
        if android.start_service():
            port = wait_for_service()
        if not port:
            log("no background service; serving from the activity")
    if not port:
        port = serve().port
    url = "http://127.0.0.1:%d/boot?t=%s" % (port, token)
    if config.IS_ANDROID:
        android.load_url(url)
    else:
        print(url, flush=True)
    _sleep_forever()
