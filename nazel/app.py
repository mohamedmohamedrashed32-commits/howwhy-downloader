"""Start-up for the two processes.

Activity: starts the service, waits for it, points the WebView at it.
Service:  owns the server and the engine, so downloads survive the activity.
"""
import os
import socket
import threading
import time

# The activity process imports this module before it can paint, so nothing heavy
# is imported here: the engine, the server and yt-dlp are pulled in by the code
# that actually needs them, which in the activity is only the fallback path.
from . import android, config, files
from .logs import log, log_exception

PORT_FILE = "port.txt"
SERVICE_WAIT_SECONDS = 6.0
SECOND_WAIT_SECONDS = 10.0
WARMUP_DELAY_SECONDS = 10.0
PORT_FRESH_SECONDS = 5.0

COMMAND_PREFIX = "notification-command"
DELETE_PREFIX = "delete-result"
INCOMPLETE_COMMAND_TTL_SECONDS = 30.0
COMMAND_VERBS = ("pause", "resume", "cancel")


def command_file_is_complete(text):
    """Whether a command file holds a whole press and not half of one.

    The receiver writes beside the target and renames into place, so a file it
    finished always ends with a newline; the check is here as well so a half
    written file from any other writer waits for the next tick instead of
    being read as a press with nothing in it and then deleted.
    """
    if not text or not text.endswith("\n"):
        return False
    for line in text.splitlines():
        command = line.strip()
        if not command:
            continue
        if command == "cancel-all":
            continue
        verb, _, job_id = command.partition(":")
        if verb not in COMMAND_VERBS or not job_id.strip():
            return False
    return True


def apply_notification_commands(engine, folder=None):
    """Apply every command the notification buttons wrote, oldest first.

    Each button press lands in its own file, so two quick taps can never
    overwrite each other the way one shared file could.
    """
    folder = folder or config.files_dir()
    paths = sorted(folder.glob(COMMAND_PREFIX + "*.txt"), key=lambda item: item.name)
    applied = 0
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not command_file_is_complete(text):
            # Nothing is deleted before the file is known to be whole: a press
            # read halfway would be thrown away, and the tap would be lost.
            try:
                if time.time() - path.stat().st_mtime > INCOMPLETE_COMMAND_TTL_SECONDS:
                    path.unlink()   # a writer that died mid-write must not block the folder
            except OSError:
                pass
            continue
        lines = text.splitlines()
        try:
            path.unlink()
        except OSError:
            pass
        for line in lines:
            command = line.strip()
            if not command:
                continue
            if command == "cancel-all":
                engine.cancel_all()
                applied += 1
                continue
            verb, _, job_id = command.partition(":")
            if not job_id:
                continue
            if verb == "pause":
                engine.pause(job_id)
            elif verb == "resume":
                engine.resume(job_id)
            elif verb == "cancel":
                engine.cancel(job_id)
            else:
                continue
            applied += 1
    return applied


def apply_delete_results(folder=None):
    """Drop the record of a file the system confirmed it deleted.

    DeleteActivity writes the answer the user gave to Android's own confirmation;
    "ok" is the only outcome that means the file is gone, so it is the only one
    that removes the record.
    """
    folder = folder or config.files_dir()
    confirmed = 0
    for path in sorted(folder.glob(DELETE_PREFIX + "-*.txt")):
        record_id = path.name[len(DELETE_PREFIX) + 1:-4]
        try:
            outcome = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        try:
            path.unlink()
        except OSError:
            pass
        if not record_id:
            continue
        if outcome == "ok":
            from . import downloads
            downloads.remove(record_id)
            confirmed += 1
            log("delete confirmed by the system: %s" % record_id)
        else:
            log("delete not confirmed (%s): %s" % (outcome or "empty", record_id))
    return confirmed


def _warm_up(running=None):
    """Load the heavy downloader only once the page has asked for its state.

    A fixed delay was a guess: on a slow phone it could still overlap the first
    frame, and on a fast one it wasted time. The page's first /api/state is the
    signal that it is up, with a ceiling so the engine never stays cold forever.
    """
    if running is not None:
        ready = getattr(running, "first_state", None)
        if ready is not None and not ready.wait(WARMUP_DELAY_SECONDS):
            log("warm-up: no state request after %.1fs, loading anyway" % WARMUP_DELAY_SECONDS)
    from . import engine
    engine.preload()
    log("milestone engine-loaded %.3f" % time.monotonic())


def serve():
    """Build the state and engine and start serving them.

    The page must be able to load before anything optional is ready: serving
    starts first, and the yt-dlp import (seconds of CPU on the phone) runs
    afterwards on an idle thread instead of holding up the first frame.
    """
    from . import cookies, engine, server
    from .state import State

    state = State()
    state.restore()
    worker_engine = engine.Engine(state)
    running = server.start(worker_engine, files.load_token())
    running.engine = worker_engine
    files.write_private(PORT_FILE, "%d\n" % running.port)
    log("milestone service-serving %.3f" % time.monotonic())
    def _post_start():
        try:
            cookies.refresh(state)
            worker_engine.sync_notifications()
        except Exception as err:
            log_exception("post-start init", err)
    threading.Thread(target=_post_start, daemon=True).start()
    threading.Thread(target=_warm_up, args=(running,), daemon=True).start()
    return running


def touch_port_file():
    """Keep port.txt's mtime fresh: it is how a reader knows the port is alive.

    The file outlives the process that wrote it, so a reader that trusts the
    number alone dials a dead port. A file touched in the last few seconds is
    the one signal both sides can agree on without a call between processes.
    """
    try:
        os.utime(config.files_dir() / PORT_FILE, None)
    except OSError:
        pass


def wait_for_service(timeout=SERVICE_WAIT_SECONDS):
    """Return the service's port once it accepts connections, else 0."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            # A file nobody touched lately belongs to a process that is gone, and
            # its port may be someone else's by now.
            if time.time() - (config.files_dir() / PORT_FILE).stat().st_mtime > PORT_FRESH_SECONDS:
                time.sleep(0.02)
                continue
            port = int(files.read_private(PORT_FILE).strip())
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return port
        except (ValueError, OSError, OverflowError):
            time.sleep(0.02)
    return 0


def _sleep_forever(running=None):
    """Keep the process alive and answer the calls waiting for the main thread."""
    while True:
        android.pump_main()
        android.wait_for_main_call()


def run_service():
    log("milestone service-process-start %.3f" % time.monotonic())
    android.init()
    android.post_notification("جاهز للتحميل")
    running = serve()
    def watch_notification_commands():
        ticks = 0
        while True:
            try:
                apply_notification_commands(running.engine)
                apply_delete_results()
            except OSError:
                pass
            except Exception as error:
                # Anything else here used to kill the thread, and then every
                # notification button stopped working with nothing in the log.
                log_exception("notification command watcher", error)
            touch_port_file()
            # Wi-Fi only: a job waiting for the network starts when it returns.
            ticks += 1
            if ticks % 8 == 0:
                try:
                    android.renew_wake_lock()
                    running.engine.enforce_network_gate()
                    running.engine.resume_after_network()
                    running.engine.pump_gate()
                except Exception as error:
                    log_exception("queue gate", error)
            time.sleep(0.25)
    threading.Thread(target=watch_notification_commands, daemon=True).start()
    log("service serving on 127.0.0.1:%d" % running.port)
    _sleep_forever(running)


def run_activity():
    started = time.monotonic()
    log("milestone activity-process-start %.3f" % started)
    token = files.load_token()  # created before the service can race for it
    port = 0
    if config.IS_ANDROID:
        # The activity already painted the app's own shell from the APK; keep it
        # on screen instead of replacing it with a different splash.
        android.init()
        log("milestone activity-init %.3f" % (time.monotonic() - started))
        # Start Python first and ask for notifications while it boots, so the
        # permission dialog is not dead time in front of the window.
        service_started = android.start_service()
        log("milestone service-requested %.3f" % (time.monotonic() - started))
        android.ask_notification_permission()
        shared_text = android.get_shared_text()
        if shared_text:
            files.write_private("pending-share.txt", shared_text)
        launch_screen = android.get_launch_screen()
        if launch_screen:
            files.write_private("pending-screen.txt", launch_screen)
        if service_started:
            port = wait_for_service()
            log("milestone service-answered %.3f port=%d" % (time.monotonic() - started, port))
            if not port:
                # Started but slow: wait once more. Serving from the activity
                # while the service is still coming up would give two engines
                # and two queues over one jobs.json.
                port = wait_for_service(SECOND_WAIT_SECONDS)
            if not port:
                log("service started but never answered; not serving a second engine")
                android.show_error("الخدمة مااشتغلتش. اقفل التطبيق وافتحه تاني.")
                _sleep_forever()
        if not port:
            log("no background service; serving from the activity")
    if not port:
        port = serve().port
    url = "http://127.0.0.1:%d/boot?t=%s" % (port, token)
    if config.IS_ANDROID:
        log("milestone load-url %.3f since-activity-start=%.3f"
            % (time.monotonic(), time.monotonic() - started))
        android.load_url(url)
    else:
        print(url, flush=True)
    _sleep_forever()
