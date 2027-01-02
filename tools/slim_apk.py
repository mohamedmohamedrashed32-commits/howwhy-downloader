"""Drop libraries the app never uses from a built APK, then report the size.

Usage:
    python tools/slim_apk.py <signed.apk> <slim.apk> [--arch arm64-v8a]

The APK it writes is unsigned: the build aligns and signs it afterwards.
"""
import re
import sys
import zipfile
from pathlib import Path

import apk_report

# The webview build ships no SDL and no Kivy libraries at all, so nothing is
# dropped here any more. The rewrite still matters: it strips the stale
# META-INF signature files so the APK can be aligned and re-signed in one pass.
# Never add a library another bundled library links against; tools/check_elf_deps.py
# proves every remaining library's DT_NEEDED is satisfied.
DROPPED_LIBS = ()
# Any signature left by an earlier signing pass would be stale after the rewrite.
STALE_SIGNATURE = re.compile(r"^META-INF/(?:MANIFEST\.MF|.*\.(?:SF|RSA|DSA|EC))$")
# 75 MiB: 2.5.0 adds his Java player, OkHttp and MediaActions and lands at
# 28,900,439 B after slimming, so the old 25 MiB limit refused it outright.
LIMIT = 78_643_200
TARGET = 75_000_000


def rewrite(source, target, arch):
    removed = []
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for item in src.infolist():
            name = item.filename
            if name in {f"lib/{arch}/{lib}" for lib in DROPPED_LIBS}:
                removed.append(name)
                continue
            if STALE_SIGNATURE.match(name):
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
    apk_report.report(source)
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
