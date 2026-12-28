# File map

Every file in the repository, what it does, and who uses it.

## Application

| File | What it is | Used by |
| --- | --- | --- |
| `main.py` | The activity's entry point. Loads the token, starts the server (and, in 2.2, the service), records startup breadcrumbs, and hands the boot URL to the WebView. Holds the state model, the HTTP handler, the engine, the merge code and the journal. | p4a runs it as the app entry; `service.py` and the tests import it |
| `service.py` | The service's entry point: imports `main` and calls `run_service()`. Present in the package but not started in 2.3. | declared in `buildozer.spec` `services` (2.2 only) |
| `ui/index.html` | The page the app serves: markup, CSS and the polling JavaScript. Arabic, RTL, two lists. | served by `main.py` at `/` |
| `buildozer.spec` | Android build config: package id, version, permissions, the p4a bootstrap, the port, the optional service. | buildozer, and the CI workflow |
| `network_security_config.xml` | Allows cleartext HTTP to `127.0.0.1` and `localhost` only; everything else stays HTTPS-only. | `android.res_xml` in `buildozer.spec`, so it lands in `res/xml/` |
| `Cairo-Regular.ttf`, `Cairo-Bold.ttf` | The two fonts the page uses. They sit at the app root because the server serves them from there at `/static/<name>`. | `main.py` `STATIC`, `ui/index.html` `@font-face` |
| `Cairo-OFL.txt` | The licence the Cairo fonts ship under. | humans |

## Signing

| File | What it is | Used by |
| --- | --- | --- |
| `keystore/debug.keystore` | The pinned debug key, so every build carries the same certificate and updates install over each other. Alias `androiddebugkey`, password `android`. | `.github/workflows/build.yml` when it re-signs the slim APK |
| `keystore/README.md` | Explains the key, its certificate fingerprint and what it must never be used for. | humans |

## Tests

Run with `APP_DIR=<repo> python3 tests/<file>.py`; each prints `PASS`/`FAIL` lines and exits non-zero on failure. CI runs all four in the `unit` job.

| File | What it covers |
| --- | --- |
| `tests/test_v2.py` | The two lists: which formats become video rows, which become audio rows, merge pairing and sizes, DRM and empty formats hidden, the state shape the page reads, the journal replay, the served page being byte-identical to `ui/index.html`, and the yt-dlp format selector and file naming |
| `tests/test_cookies.py` | The cookie control and the HTTP layer: junk rejected, save/clear, the boot handshake, the page carrying no token, the cookie being required on every route, the token header and query token being refused, a foreign `Host` refused, and the API endpoints |
| `tests/test_bridge.py` | The real page in real Chromium: rows render in both lists, the status and counters update, tapping a row posts its id, Python pushes that row's own percent back, RTL and the Cairo font, no page errors |
| `tests/test_termux.py` | The non-Android path: no Android imports, `~/.howwhy-downloader`, Downloads fallback, `HOWWHY_HOME` override |

## CI

| File | What it does |
| --- | --- |
| `.github/workflows/build.yml` | The real build: unit job (the four test files plus a bridge test in Chromium), then build job (p4a patch, buildozer, manifest and content checks, slim, zipalign, re-sign with the pinned key, verify), then an optional emulator job behind a manual input. Uploads the `apk` artifact. |
| `.github/workflows/smoke.yml` | Builds a minimal webview app from `tests/smoke/` and checks the patched bootstrap launches and the cookie handshake works, without yt-dlp or the app itself. |

## Tools

| File | What it does | Called by |
| --- | --- | --- |
| `tools/patch_p4a.py` | Patches the p4a tree: `OnBackInvokedCallback` in the loader activity, no `pingHost` loop, the manifest's network security config. Takes the p4a directory as its only argument. | both workflows, before buildozer |
| `tools/slim_apk.py` | Drops files the app never uses from the built APK (unused libs, docs, test data) and prints what it removed. | `build.yml` before zipalign |
| `tools/check_elf_deps.py` | Checks every `.so` in the APK resolves its dependencies inside the APK, so the app cannot fail on a missing system library. | `build.yml` |
| `tools/make_preview.py` | Regenerates `docs/preview.html` from `ui/index.html`, replacing the polling script with a demo one that fills both lists with fixed rows. | a human, when the page changes |
| `tools/termux-run.sh` | Runs the app without Android, in Termux or on a desktop, and prints the URL to open. | a human |

## Docs

| File | What it is |
| --- | --- |
| `README.md` | What the app is, install, build, permissions, limitations, layout |
| `docs/ARCHITECTURE.md` | How it works, launch to finished file |
| `docs/FILES.md` | This file |
| `docs/ISSUES.md` | What broke, why, how it was fixed, and what is still open |
| `docs/termux.md` | The Termux / desktop mode |
| `docs/preview.html` | A static copy of the page with demo rows, openable in any browser |
