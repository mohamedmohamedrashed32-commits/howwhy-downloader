"""Entry point of the Nazel foreground service.

The service process owns the local server and the download engine, so a download
keeps running when the activity is gone. Everything it shows is rebuilt from the
journal on disk, because this process can be restarted at any time.
"""
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import main  # noqa: E402


if __name__ == "__main__":
    main.run_service()
