"""Report an APK's size by entry, largest compressed first.

    python tools/apk_report.py bin/app.apk

The build calls it from tools/slim_apk.py so every CI log shows where the
megabytes went; it needs no workflow change and adds nothing to the APK.
"""
import sys
import zipfile
from pathlib import Path

TOP = 20


def report(apk, top=TOP):
    path = Path(apk)
    print("APK total: %d bytes (%s)" % (path.stat().st_size, path.name))
    with zipfile.ZipFile(path) as archive:
        entries = sorted(archive.infolist(), key=lambda item: item.compress_size, reverse=True)
        for entry in entries[:top]:
            print("%10d  %s" % (entry.compress_size, entry.filename))


def main(argv):
    if len(argv) < 2:
        print(__doc__.strip())
        return 2
    for apk in argv[1:]:
        report(apk)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
