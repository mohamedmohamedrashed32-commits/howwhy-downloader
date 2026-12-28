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

## Open

| Issue | State |
| --- | --- |
| Launch, service, notification, MediaStore, MediaMuxer, wake lock on a phone | Not yet run on a device |
| YouTube | no JavaScript runtime in the APK; yt-dlp deprecated that mode, so qualities may be missing. Bot checks may also need cookies |
| Emulator test | removed: it drove the deleted Kivy app |
| Resume after the OS kills a download | not supported; the row shows retry |
| One download at a time | by design |
| Cookies are paste-only | no file picker in the WebView |
