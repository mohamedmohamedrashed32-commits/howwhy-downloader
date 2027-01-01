"""Activity entry point (p4a runs this file). The code lives in nazel/."""
import time
import traceback

# The first moment our code runs. Everything before it is p4a and CPython
# starting the interpreter, which the app cannot shorten but should not be
# blamed for either: the log needs to tell the two apart.
_START = time.monotonic()

if __name__ == "__main__":
    try:
        from nazel.app import run_activity

        from nazel.logs import log

        log("milestone activity-imported %.3f" % (time.monotonic() - _START))
        run_activity()
    except KeyboardInterrupt:
        pass
    except Exception:
        detail = traceback.format_exc()
        print(detail, flush=True)
        try:
            from nazel import android, config

            if not config.IS_ANDROID:
                raise SystemExit(1)
            android.init()
            android.show_error(detail)
        except ImportError:
            raise SystemExit(1) from None
        import time

        while True:  # leaving would close the screen that shows the error
            time.sleep(3600)
