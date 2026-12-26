"""Drop libraries the app never uses from a built APK, then report the size.

Usage:
    python tools/slim_apk.py <signed.apk> <slim.apk> [--arch arm64-v8a]

The APK it writes is unsigned: the build aligns and signs it afterwards.
"""
import sys
import zipfile
from pathlib import Path

# Each of these was checked against the app: no audio playback, no image files,
# and yt-dlp guards its sqlite3 import (we never hand it browser cookies).
DROPPED_LIBS = ("libSDL2_mixer.so", "libSDL2_image.so", "libsqlite3.so")
LIMIT = 26_214_400
TARGET = 25_000_000


def rewrite(source, target, arch):
    removed = []
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for item in src.infolist():
            name = item.filename
            if name in {f"lib/{arch}/{lib}" for lib in DROPPED_LIBS}:
                removed.append(name)
                continue
            info = zipfile.ZipInfo(name, item.date_time)
            info.compress_type = item.compress_type
            info.external_attr = item.external_attr
            info.create_system = item.create_system
            dst.writestr(info, src.read(name))
    return removed


def main(argv):
    if len(argv) < 3:
        print(__doc__.strip())
        return 2
    source, target = Path(argv[1]), Path(argv[2])
    arch = "arm64-v8a"
    if "--arch" in argv:
        arch = argv[argv.index("--arch") + 1]
    removed = rewrite(source, target, arch)
    size = target.stat().st_size
    print("removed:", ", ".join(removed) or "nothing")
    print(f"slim apk: {target} ({size} bytes, was {source.stat().st_size})")
    if size > LIMIT:
        print(f"ERROR: {size} bytes is over the {LIMIT} byte delivery limit")
        return 1
    if size > TARGET:
        print(f"WARNING: {size} bytes is over the {TARGET} byte target")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
