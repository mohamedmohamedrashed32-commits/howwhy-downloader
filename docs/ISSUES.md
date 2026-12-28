# What broke, why, and what is still open

In order, with the cause each time. This is the history of the build, not a
changelog of features.

## Fixed

### 1. Kivy crashed before the first frame on Android 14+
The first version was a Kivy app. On Android 14 and later it died with
`pthread_mutex_lock called on a destroyed mutex` in SDL2 before drawing
anything. No upstream fix was available for the pinned versions.
**Fix:** dropped Kivy and SDL entirely and moved to p4a's `webview` bootstrap
with an HTML page. The APK now contains no SDL and no Kivy libraries, which the
build asserts.

### 2. The build failed on the app title
`title = How & Why Downloader` put a raw `&` into a generated XML resource and
broke the Android build.
**Fix:** the app title is `Nazel`; the `&` form survives only in comments.

### 3. Patches to p4a were silently thrown away
buildozer resets its own p4a checkout (`~/.buildozer/...`) before every build,
so every edit made to the manifest template or the loader was discarded and the
build produced the same unpatched APK, run after run.
**Fix:** clone p4a to `$HOME/p4a-patched`, reset it to a pinned commit, patch
that tree, and hand it to buildozer with `p4a.source_dir`.

### 4. A token header the page could never send
2.0 required `X-HowWhy-Token` on API calls, but the session cookie is
`HttpOnly`, so the page's JavaScript could never read the token to send it. The
API was unusable while looking correct in the code.
**Fix:** the cookie is the only credential. `/boot?t=<token>` trades the token
for the cookie, and every route after that needs only the cookie.

### 5. Two CI assertions were wrong
The APK content check asserted that `/boot` appears in the dex (it lives in the
compiled entrypoint inside `assets/private.tar`) and that `main.py` is in
`private.tar` (p4a ships `main.pyc`).
**Fix:** the `/boot` check reads the packaged entrypoint, and the entrypoint
check accepts `.py` or `.pyc`.

### 6. The APK check read `dex` before computing it
The check asserted on `dex` two lines above the line that built it, so the step
died with `NameError` and the slim/sign steps after it never ran.
**Fix:** compute the dex bytes first.

### 7. `p4a_dir` was used but never set in the check step
`set -u` turned that into an instant exit 1 in the check step, which again
skipped signing.
**Fix:** set `p4a_dir="$HOME/p4a-patched"` in that step.

### 8. The app served the old page
The approved design has two lists in `ui/index.html`, but `main.py` served the
flat `index.html` with one mixed list, and `/api/state` returned a `rows` array.
**Fix:** serve `ui/index.html` and return `{video: [...], audio: [...]}` with
`id`, `label`, `meta`, `state`, `percent` per row.

### 9. The tests encoded the old contract
`tests/test_v2.py` asserted the single-list row set and that the page carries the
token; `tests/test_bridge.py` drove `.format` rows that no longer exist. Both
went red for the right reason.
**Fix:** both were rewritten for the two-list page and the cookie handshake, and
the journal replay gained its own checks.

### 10. The service entrypoint was asserted as `.py`
p4a ships Python as `.pyc`, so `service.py` in `private.tar` is `service.pyc` and
the new assertion failed a build that had otherwise worked.
**Fix:** the check accepts either.

### 11. The APK attachment did not download on his phone
A 16 MB APK sent as a chat attachment would not open on the device.
**Fix:** delivered through Drive with a direct download link
(`drive.usercontent.google.com/download?id=...&export=download&confirm=t`), which
was verified to return the exact bytes with no cookies and no sign-in.

## Fixed in 2.3

| Problem | Cause |
| --- | --- |
| Stuck on the splash | `show_in_webview` used an undefined `activity`, so `loadUrl` never ran |
| Every HTTPS request would fail | `pem` missing from `source.include_exts`, so `certifi/cacert.pem` was not packaged |
| The service could not save files | it used `PythonActivity.mActivity`, which is null in the service process |
| The page polled about 16 times a second | it never stored the state version it had painted |
| Taps could be lost | the lists were rebuilt on every update |
| Long Arabic titles could fail | the file name was limited by characters, not bytes |
| The token was written to the log | the boot URL was logged and saved to `url.txt` |
| Partial files piled up | staging was never cleared after a killed download |

## Fixed in 2.3.1

### 12. The merge refused a perfectly good track
`_mux_android` checked `getSampleSize()` right after `selectTrack()` and treated a
non-positive value as an empty track. Android reports no size until a sample has
been read, and it reports no sample time either until the extractor is
positioned, so a normal M4A track looked empty and every merge failed with
"التراك مفيهوش عينات صالحة".
**Fix:** only `getSampleTime()` is checked up front, and the extractor is rewound
with `seekTo(0, SEEK_TO_PREVIOUS_SYNC)` after the track is selected. Sample sizes
are validated inside the copy loop, where `readSampleData` already proves each
sample is complete.

The emulator harness printed the evidence: for the audio fixture the first
sample time was `-23219` before the seek and `0` after it.

### 13. The emulator test had been dropped with the Kivy app
The old `verify` job drove the Kivy UI that 2.3 removed, so it was deleted. That
left the Android merge, the one step no build log can prove, untested.
**Fix:** the job is back and much smaller. It builds a Kivy harness that imports
`nazel.muxer` directly, runs the real `MediaExtractor`/`MediaMuxer` path on an
Android 30 x86_64 emulator, and uploads `result.txt` and the merged file. It
prints extractor facts (track count, mimes, first sample time before and after
the seek, sample size) so a failure names its cause.

### 14. The browser test could not find its browser
`tests/support.py` swaps `HOME` for every test, which also hid Playwright's
browsers and made `test_bridge` fail on CI with "Executable doesn't exist".
**Fix:** the browser path is captured before `HOME` is swapped and passed through
as `PLAYWRIGHT_BROWSERS_PATH`.

## Open

| Issue | State |
| --- | --- |
| Launch, service, notification, MediaStore, MediaMuxer, wake lock on a phone | Not yet run on a device |
| YouTube | no JavaScript runtime in the APK; yt-dlp deprecated that mode, so qualities may be missing. Bot checks may also need cookies |
| Emulator test | restored in 2.3.1 and passing: it builds a small x86_64 app that calls `nazel.muxer.merge` on an Android 30 emulator |
| Resume after process death | implemented in the job model; phone proof with a real `.part` file is still required |
| Concurrent downloads | bounded to two workers; real-device throughput and merge behavior need verification |
| Cookies are paste-only | no file picker in the WebView |


## 2.4.0 implementation notes (2026-12-28)

- Changed the application id to `com.nazel.downloader`; private data from the
  previous package is not migrated.
- Added portrait/landscape support, the Black Obsidian / Smoked Glass page,
  focus-to-select URL behavior, and `Download/Nazel/{Video,Audio}/` output.
- Added best-effort determinate notification updates and a persistent published
  downloads index with open/delete API routes.
- Added startup milestone logging, a data-URL splash and a shorter service-port
  polling interval. Device timing measurements are still required.
- The floating share panel and dedicated share-session format source are still
  not implemented. Incoming shares currently hand the extracted URL to the
  ordinary in-app scan flow.
- Needs a phone: orientation behavior, MediaStore subfolder publication and
  duplicate naming, open/delete and externally deleted-file detection,
  notification permission behavior/progress, service behavior after swiping the
  activity away, and real startup milestone measurements.


## 2.4.0 implementation pass — 2026-12-28

- Added durable `jobs.json` records, FIFO queue with `MAX_WORKERS = 2`, per-job
  persistent folders, per-row progress, a serialized merge lock, and a shared
  reference-counted wake lock.
- Added pause/resume/cancel controls. yt-dlp continuation is enabled and paused
  job folders are retained; process-recovered `running` records become `paused`.
  Merge itself remains non-pausable.
- Added authenticated job-list/control routes and UI row controls. Existing API
  routes and state fields remain unchanged.
- Added MediaStore URI sharing from the downloads list and an incoming
  `ACTION_SEND` text/plain intent handoff (including `onNewIntent` for an
  already-running activity). It queues the extracted URL until the legacy scan
  slot is free; the requested immediate floating overlay panel and dedicated
  share session are still outstanding.
- Added a Java notification receiver and private command-file watcher for
  cancel-all. The notification action and service restart behavior need a phone.
- `SYSTEM_ALERT_WINDOW` is declared and permission helpers exist, but no overlay
  window is created. Do not treat the floating panel as complete.
- Still needs a phone: force-stop/resume proof with `.part` sizes, concurrent
  real downloads, MediaStore URI open/delete/share, notification action, share
  target, orientation, and notification permission denial.
