"""Fail if a bundled library needs a library that is not in the APK or the system.

Usage: python tools/check_elf_deps.py <apk> [<apk> ...]

Reads DT_NEEDED from every lib/<abi>/*.so in the APK. A dependency must be either
another bundled library or one the platform provides; anything else means the
loader will refuse the library at runtime, which is how a "missing libpython"
crash happens after a library is removed from a working APK.
"""
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SYSTEM_LIBS = {
    "libc.so", "libm.so", "libdl.so", "libz.so", "liblog.so", "libandroid.so",
    "libGLESv2.so", "libGLESv1_CM.so", "libOpenGLES.so", "libOpenSLES.so",
    "libstdc++.so", "libjnigraphics.so", "libc++_shared.so", "libEGL.so",
    "libc.so.6", "libm.so.6", "libdl.so.2", "libz.so.1",
}
NEEDED = re.compile(r"\(NEEDED\).*\[(.*?)\]")


def check(apk):
    problems = []
    with zipfile.ZipFile(apk) as archive:
        members = [n for n in archive.namelist() if re.fullmatch(r"lib/[^/]+/[^/]+\.so", n)]
        bundled = {Path(m).name for m in members}
        with tempfile.TemporaryDirectory() as tmp:
            archive.extractall(tmp, members)
            for member in members:
                path = Path(tmp) / member
                with path.open("rb") as handle:
                    if handle.read(4) != b"\x7fELF":
                        print(f"skip {member}: not an ELF library")
                        continue
                out = subprocess.run(["readelf", "-d", str(path)], capture_output=True, text=True)
                if out.returncode != 0:
                    problems.append(f"{member}: readelf failed: {out.stderr.strip()[:120]}")
                    continue
                for dep in NEEDED.findall(out.stdout):
                    if dep in bundled or dep in SYSTEM_LIBS:
                        continue
                    problems.append(f"{member} needs {dep}, which is not in the APK")
    print(f"{apk}: {len(members)} bundled libraries checked")
    for problem in problems:
        print("UNRESOLVED", problem)
    return problems


def main(argv):
    if len(argv) < 2:
        print(__doc__.strip())
        return 2
    failed = False
    for apk in argv[1:]:
        if check(apk):
            failed = True
    print("RESULT", "FAIL" if failed else "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
