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
SERVICE_WAIT_SECONDS = 8.0


def serve():
    """Build the state and engine and start serving them."""
    state = State()
    state.restore()
    cookies.refresh(state)
    worker_engine = engine.Engine(state)
    worker_engine.sync_notifications()
    running = server.start(worker_engine, files.load_token())
    running.engine = worker_engine
    log("milestone service-serving %.3f" % time.monotonic())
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
            time.sleep(0.05)
    return 0


def _sleep_forever(running=None):
    """Keep the process alive; the service owns the persistent server."""
    while True:
        time.sleep(3600)


def run_service():
    log("milestone service-process-start %.3f" % time.monotonic())
    android.init()
    android.post_notification("جاهز للتحميل")
    running = serve()
    def watch_notification_commands():
        command_file = config.files_dir() / "notification-command.txt"
        while True:
            try:
                command = command_file.read_text(encoding="utf-8").strip()
                if command:
                    command_file.write_text("", encoding="utf-8")
                    if command == "cancel-all":
                        running.engine.cancel_all()
                    else:
                        verb, _, job_id = command.partition(":")
                        if job_id:
                            if verb == "pause":
                                running.engine.pause(job_id)
                            elif verb == "resume":
                                running.engine.resume(job_id)
                            elif verb == "cancel":
                                running.engine.cancel(job_id)
            except OSError:
                pass
            time.sleep(0.25)
    threading.Thread(target=watch_notification_commands, daemon=True).start()
    log("service serving on 127.0.0.1:%d" % running.port)
    _sleep_forever(running)


def run_activity():
    log("milestone activity-process-start %.3f" % time.monotonic())
    token = files.load_token()  # created before the service can race for it
    port = 0
    if config.IS_ANDROID:
        android.show_splash()
        android.init()
        android.ask_notification_permission()
        shared_text = android.get_shared_text()
        if shared_text:
            files.write_private("pending-share.txt", shared_text)
        launch_screen = android.get_launch_screen()
        if launch_screen:
            files.write_private("pending-screen.txt", launch_screen)
        if android.start_service():
            port = wait_for_service()
        if not port:
            log("no background service; serving from the activity")
    if not port:
        port = serve().port
    url = "http://127.0.0.1:%d/boot?t=%s" % (port, token)
    if config.IS_ANDROID:
        log("milestone load-url %.3f" % time.monotonic())
        android.load_url(url)
    else:
        print(url, flush=True)
    _sleep_forever()
