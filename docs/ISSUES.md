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

## Open

| Issue | State | Next step |
| --- | --- | --- |
| **2.2 hangs on the splash on his phone** (white screen, purple bars, no page) | Known broken. The splash is p4a's loader page; because the loader patch removed the `pingHost` loop, Python is the only thing that can navigate, so a Python failure before `loadUrl` leaves exactly this screen | 2.3 diagnostic build: no service, activity-only server, breadcrumbs on the splash and in `startup.txt`, exception text on screen. That isolates "the service broke it" from "Python never started" |
| The service actually starting on a device | Unproven. Its declaration, type, permissions and packaged code are verified in the APK; the process has never been seen running | After 2.3, re-enable the service and watch the breadcrumbs |
| The notification appearing | Unproven. `POST_NOTIFICATIONS` is requested at launch and the channel is `IMPORTANCE_LOW`, but nobody has seen it | Same as above |
| Sticky restart after a swipe-away | Unproven | Same as above |
| The merge path end to end on a device | Unproven. `MediaMuxer` remux and the `MediaExtractor` verification have never run on hardware | Needs a video-only MP4 source and a device; the ffmpeg path is exercised only off Android |
| YouTube scanning | Unverified from CI: the runner gets a bot check from YouTube, so the scan path is tested against a direct MP4 link and synthetic format lists | A device run with a real link, and a `cookies.txt` when YouTube asks |
| No device or emulator test in CI | The emulator job exists but is behind a manual input and has never run green | Decide whether to run it per release; it costs about 75 minutes |
| A download killed by the OS cannot resume | By design for now: the row comes back `failed` with a cut message | Journal the staging path and resume, or mark it clearly and offer retry (already offered) |
| One download at a time | By design for now | A queue in the journal, one worker |
| The cookies panel is paste-only | No file picker: the WebView's file input is not wired in the bootstrap | Add `onShowFileChooser` in the patched activity, or keep paste |
| The page is built for portrait | 2.3 locks the app to landscape and adds a wide layout, so this is being addressed | Verify on the device |
| The `howwhy/` package was dead code | Removed. It described a modular layout (`storage`, `merge`, `providers`, `jobs`, `server`) that never existed; `main.py` never imported it | If the monolith is ever split, start from `docs/ARCHITECTURE.md`, not from that skeleton |
| Termux mode is untested in CI | `tests/test_termux.py` covers the desktop path; the shell script and Termux itself are manual | Run it once on a phone |
| The repository history still contains the deleted debris | Deleting a file on the current branch does not remove it from history | Optional: rewrite history before publishing, or accept it |
