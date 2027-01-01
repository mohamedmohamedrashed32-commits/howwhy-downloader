"""Entry point of the foreground service. The code lives in nazel/."""
import os
import sys
import time

# The first moment this process runs any of our code. Everything before it is
# p4a and CPython starting a second interpreter, which is most of the wait the
# user feels between the shell and a usable screen.
_START = time.monotonic()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nazel.app import run_service  # noqa: E402
from nazel.logs import log  # noqa: E402

if __name__ == "__main__":
    log("milestone service-imported %.3f" % (time.monotonic() - _START))
    run_service()
