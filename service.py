"""Entry point of the foreground service. The code lives in nazel/."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nazel.app import run_service  # noqa: E402

if __name__ == "__main__":
    run_service()
