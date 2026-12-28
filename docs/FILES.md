# File map

| File | What it does |
| --- | --- |
| `main.py` / `service.py` | entry points for the activity and the service |
| `nazel/app.py` | start-up of both processes |
| `nazel/config.py`, `files.py`, `logs.py` | paths, private files and token, logging |
| `nazel/state.py` | page state, versioning, persistence |
| `nazel/downloads.py` | persistent index of published files and their content URIs |
| `nazel/jobs.py` | durable job store and restart reconciliation |
| `android_src/com/nazel/downloader/CancelDownloadReceiver.java` | notification action bridge to the service command file |
| `android_src/com/nazel/downloader/OverlayBubble.java` | main-thread WindowManager bubble that opens the app |
| `assets/presplash.png` | dark Android launcher icon and presplash |
| `nazel/server.py` | loopback HTTP server and API |
| `nazel/engine.py` | scan and download jobs |
| `nazel/formats.py` | yt-dlp formats to the two lists |
| `nazel/sites/` | one file per site with special behaviour |
| `nazel/cookies.py` | the pasted cookies.txt |
| `nazel/muxer.py` | joins video and audio |
| `nazel/android.py` | the rest of the Java calls |
| `nazel/storage.py` | delivers the finished file |
| `ui/` | three-screen page, style, script, Noto Kufi Arabic font and its OFL licence |
| `tests/test_formats.py` | format lists |
| `tests/test_state_cookies.py` | state, restore, cookies, sites |
| `tests/test_engine.py` | scan and download with a fake yt-dlp; real ffmpeg merge |
| `tests/test_jobs.py` | durable job-store round-trip and restart recovery |
| `tests/test_server.py` | handshake, refusals, API |
| `tests/test_android.py` | Java calls against a fake jnius; packaging |
| `tests/test_bridge.py` | the real page in Chromium |
| `tests/smoke/` | minimal APK for the bootstrap (`smoke.yml`) |
| `android_src/` | notification receiver and floating quick-launch bubble helpers |
| `tools/` | `patch_p4a.py`, `slim_apk.py`, `check_elf_deps.py`, `make_preview.py`, `termux-run.sh` |
| `buildozer.spec`, `network_security_config.xml` | Android build settings |
