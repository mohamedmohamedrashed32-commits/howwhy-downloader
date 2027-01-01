"""Build QuickJS for arm64-v8a, for yt-dlp's EJS challenge solver.

Optional by design: yt-dlp's own path stays the default, so a failure here must
never fail the build. Prints what it did and the binary's size, and exits 0 even
when it cannot build, so the caller can decide.
"""
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

VERSION = "2025-09-13"
URL = "https://bellard.org/quickjs/quickjs-%s.tar.xz" % VERSION
OUT = Path("libs") / "arm64-v8a" / "libqjs.so"
API = "24"


def ndk_root():
    for key in ("ANDROID_NDK_HOME", "ANDROID_NDK_ROOT", "NDK_HOME"):
        value = os.environ.get(key)
        if value and Path(value).is_dir():
            return Path(value)
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    ndk_dir = Path(sdk) / "ndk" if sdk else None
    if ndk_dir and ndk_dir.is_dir():
        candidates = sorted(ndk_dir.iterdir())
        if candidates:
            return candidates[-1]
    return None


def main():
    root = ndk_root()
    if root is None:
        print("quickjs: no NDK found, skipping (yt-dlp keeps its own path)")
        return 0
    toolchain = root / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
    cc = toolchain / ("aarch64-linux-android%s-clang" % API)
    if not cc.is_file():
        print("quickjs: no arm64 clang at %s, skipping" % cc)
        return 0
    work = Path(tempfile.mkdtemp(prefix="quickjs-"))
    try:
        archive = work / "quickjs.tar.xz"
        print("quickjs: downloading %s" % URL)
        urllib.request.urlretrieve(URL, archive)
        with tarfile.open(archive) as tar:
            tar.extractall(work)
        source = next(work.glob("quickjs-*"))
        build = work / "build"
        build.mkdir()
        version = source.name.split("quickjs-", 1)[-1]
        defines = ["-O2", "-D_GNU_SOURCE", '-DCONFIG_VERSION="%s"' % version,
                   "-I" + str(source)]
        # The tarball's root also holds qjsc.c, run-test262.c, unicode_gen.c and
        # friends, each with its own main(): compiling them all cannot link.
        names = ("quickjs.c", "quickjs-libc.c", "cutils.c", "libregexp.c",
                 "libunicode.c", "dtoa.c")
        common = [str(source / name) for name in names if (source / name).is_file()]
        missing = [name for name in names if not (source / name).is_file()]
        if missing:
            print("quickjs: missing %s, skipping" % ", ".join(missing))
            return 0

        # qjs links a generated repl.c; qjsc produces it and runs on the host, so
        # it is built with the host compiler and only its output crosses over.
        host_cc = os.environ.get("HOST_CC") or "cc"
        qjsc = build / "qjsc"
        print("quickjs: building qjsc with the host compiler")
        made = subprocess.run([host_cc] + defines + ["-o", str(qjsc),
                             str(source / "qjsc.c")] + common + ["-lm", "-lpthread", "-ldl"],
                              capture_output=True, text=True)
        if made.returncode != 0:
            print("quickjs: qjsc failed, skipping\n%s" % made.stderr[-1500:])
            return 0
        repl = build / "repl.c"
        generated = subprocess.run([str(qjsc), "-c", "-o", str(repl), "-m",
                                    str(source / "repl.js")],
                                   capture_output=True, text=True)
        if generated.returncode != 0 or not repl.is_file():
            print("quickjs: repl.c failed, skipping\n%s" % generated.stderr[-800:])
            return 0

        print("quickjs: compiling qjs for arm64-v8a")
        # Android's libc carries pthreads and dlopen since API 21, so the NDK
        # has no -lpthread or -ldl to link against; only libm is separate.
        command = [str(cc)] + defines + ["-o", str(build / "qjs"),
                   str(source / "qjs.c")] + common + [str(repl), "-lm"]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            print("quickjs: compile failed, skipping\n%s" % result.stderr[-1500:])
            return 0
        binary = build / "qjs"
        strip = toolchain / "llvm-strip"
        if strip.is_file():
            subprocess.run([str(strip), "--strip-all", str(binary)], check=False)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(binary, OUT)
        os.chmod(OUT, 0o755)
        size = OUT.stat().st_size
        print("quickjs: built %s, %d bytes (%.2f MiB)" % (OUT, size, size / (1024 * 1024)))
        return 0
    except Exception as error:
        print("quickjs: skipped (%s: %s)" % (type(error).__name__, error))
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
