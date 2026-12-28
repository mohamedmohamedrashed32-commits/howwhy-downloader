# How Nazel works

Nazel is one Python program running inside an Android WebView. Python does the
work; the page is only a view over a local HTTP API. This document follows one
launch from the Android activity to a finished file, and explains why each part
is built the way it is.

## 1. The container: python-for-android with the webview bootstrap

The app is packaged by python-for-android (p4a) with its `webview` bootstrap.
That bootstrap gives an Android activity (`org.kivy.android.PythonActivity`) that
starts a Python interpreter, runs `main.py`, and shows a `WebView` pointed at
`http://127.0.0.1:<p4a.port>` (5391 here).

The first version of this app used Kivy. It crashed on Android 14 and later with
`pthread_mutex_lock called on a destroyed mutex` before the first frame, because
of how SDL2 interacts with newer Android lifecycle rules. Kivy was dropped
entirely: there is no SDL, no Kivy, no OpenGL surface. What ships is CPython,
the standard library, `pyjnius` for the few Android APIs the app needs, and
`yt-dlp`. The APK carries `libpython3.14.so`, `libpybundle.so`, `libsqlite3.so`
(yt-dlp needs sqlite3), and nothing graphical.

The UI is HTML because the page is the cheapest way to get Arabic shaping,
right-to-left layout and a decent looking list without shipping a UI toolkit.

## 2. The patched loader

p4a's webview loader is patched at build time by `tools/patch_p4a.py`. The
workflow clones p4a to `$HOME/p4a-patched`, resets it to a pinned commit, runs
the patch script, and hands that tree to buildozer with `p4a.source_dir`.
Buildozer resets its own p4a checkout before every build, which silently threw
away every earlier attempt to patch it; that is why the patched tree is kept
outside buildozer's copy.

The patch does three things:

1. **Back handling.** The loader's `PythonActivity` gets an
   `OnBackInvokedCallback` path so the Android 13+ back gesture reaches Python
   instead of killing the activity. The page uses it to warn while a download is
   running.
2. **No `pingHost` loop.** The stock loader pings `localhost` from Java before
   it navigates. That loop races the Python server and can leave the WebView on
   a blank page forever. It is removed, which means **Python is now the only
   thing that navigates the WebView**. This is why a Python failure before
   `loadUrl` shows a splash and nothing else: nothing else can move the page.
3. **Manifest and resource hooks.** The patch makes the loader's manifest carry
   `android:networkSecurityConfig` and stops it setting blanket
   `usesCleartextTraffic`.

## 3. The two processes

There are two Python processes when the service is enabled (2.2):

- **The activity process** runs `main.py`. It starts the service, waits for the
  service's port to answer, then hands the WebView the boot URL.
- **The service process** runs `service.py`. It owns the HTTP server and the
  download engine, posts the foreground notification, and keeps running when the
  activity goes away.

Both processes read the same files in the app's private directory: the session
token, the port number, the cookie jar path, and the journal. Neither trusts the
other's memory.

In the diagnostic build (2.3) the service is disabled and `main.py` serves in
the activity process exactly as 2.1 did. That is the difference the next build
is meant to isolate.

## 4. The loopback server

`http.server.ThreadingHTTPServer` on `127.0.0.1` and, when the kernel allows it,
on `::1` with the same port. It is `http.server` rather than `wsgiref` because
p4a's webview bootstrap blacklists `wsgiref`.

Routes:

| Route | What it does |
| --- | --- |
| `/` | the app page, or the splash when the caller has no cookie |
| `/boot?t=<token>` | sets the `HttpOnly; SameSite=Strict` cookie and redirects to `/` |
| `/static/<name>` | the two Cairo fonts |
| `/api/state` | the whole state, once |
| `/api/wait?since=<version>&timeout=<s>` | the same state, but blocks until it changes |
| `/api/scan` | POST: start a scan for a URL |
| `/api/download` | POST: start the row whose id is in the body |
| `/api/cookies`, `/api/cookies/clear` | POST: save or clear a cookies.txt body |
| `/api/js-error` | POST: a beacon for page errors |

Every request must carry the cookie. Two other checks run first: the `Host`
header must be this port on loopback (so a DNS-rebinding page cannot reach it),
and the cookie value must equal the session token.

## 5. The cookie handshake, and why there is no token header

The page's JavaScript cannot read an `HttpOnly` cookie, so a design where the
page sends `X-HowWhy-Token` can never work: the token is never available to the
page. 2.0 shipped exactly that mistake.

The handshake is:

1. Python generates a random token (or reads the one it saved) and builds
   `http://127.0.0.1:5391/boot?t=<token>`.
2. Python calls `PythonActivity.loadUrl(url)`.
3. `/boot` checks the token, answers `302` with
   `Set-Cookie: howwhy=<token>; Path=/; HttpOnly; SameSite=Strict`, and points at
   `/`.
4. Every later request, including every `fetch()` from the page, carries the
   cookie automatically. The page never sees the token.

The splash is served to any request without the cookie, and it contains no data
and no token.

## 6. State and the long poll

`STATE` is a dict guarded by a `Condition`. Writers call `set_state()` or
`set_row()`, which bump a version counter and notify the condition. The page
runs one loop:

```
GET /api/wait?since=<last version seen>&timeout=20
```

The server holds the request until the version changes or the timeout expires,
then returns the whole state. The page repaints only what changed. This is a
long poll rather than WebSockets or SSE because it is a few lines of stdlib
code, it survives the WebView being backgrounded, and it needs no extra
dependency in the APK.

The state the page reads is:

```json
{
  "version": 12, "status": "...", "status_bad": false, "busy": true,
  "url": "...", "active": "137", "progress": 37.0,
  "cookie_status": "...", "cookie_count": 0,
  "video": [{"id": "137", "label": "1080p  مع دمج الصوت", "meta": "MP4 · 51.5 م.بايت",
             "state": "active", "percent": 37}],
  "audio": [{"id": "140", "label": "129 kbps  صوت", "meta": "M4A · 3.8 م.بايت",
             "state": "idle", "percent": 0}]
}
```

Rows carry their own `state` (`idle`, `active`, `done`, `failed`) and `percent`,
so several rows can be painted independently and a finished row keeps its state
while the next one runs.

## 7. The journal

The service process can be killed at any time. Memory is therefore not the
source of truth: every event that matters is appended to `journal.jsonl` in the
app's private directory, with an `fsync`:

```json
{"event": "scan", "url": "...", "title": "...", "rows": [...], "status": "..."}
{"event": "row", "id": "18", "state": "done", "percent": 100}
{"event": "status", "text": "..."}
```

Progress ticks are **not** journaled; only transitions are, so a download does
not fsync itself to death. On start the service replays the last 400 events: the
newest scan wins, later row and status events are applied on top, and any row
still marked `active` is turned into `failed` with the message that the download
was cut. That is the whole recovery story: there is no resume.

## 8. From a URL to two lists

`/api/scan` starts a thread that asks yt-dlp for the format list with
`skip_download=True`. `build_rows()` turns that list into the two lists:

- **Video** rows must end up as MP4 with sound:
  - a progressive MP4 that already has audio is offered as it is;
  - a video-only MP4 whose codec is H.264 (avc1/avc3/h264) is offered as a
    *merge* row, paired with the best M4A track; its size is the sum of both;
  - video-only WebM/VP9 is dropped, because the muxer cannot put VP9 into MP4
    with AAC.
- **Audio** rows are the M4A tracks themselves, labelled with their bitrate.

If a site offers no MP4 at all, its own containers are used for the video list
instead, and if it offers no M4A the audio-only rows it does have are used for
the audio list, so a source with media never shows an empty page.

## 9. From a row to a file

`/api/download` takes the row **id**. The row is marked `active`, and a thread
runs yt-dlp with a format selector that picks exactly that `format_id`:

- **video**: one download, published as is.
- **merge**: the video stream, then the audio stream, then `merge_media()`.
  On Android that is `android.media.MediaMuxer` driven through pyjnius: it
  remuxes H.264 + AAC without decoding, then `verify_merged_mp4()` reopens the
  result with `MediaExtractor` and checks both tracks have samples and that
  their first sample times are within 250 ms of each other. Off Android it is
  `ffmpeg -c copy`.
- **audio**: one download, published as is.

`publish_download()` puts the finished file in the phone's Downloads folder
under `HowWhyDownloader/`. On Android 11+ it goes through MediaStore, so the app
needs no storage permission. Off Android it is a plain move into
`~/Downloads/HowWhyDownloader`.

## 10. What is deliberately not here

- No playlist or queue: one scan, one download.
- No resume: a killed download is a failed row.
- No background scheduler or boot receiver: the service starts only from the
  activity, so nothing runs unless the app was opened.
- No analytics, no network calls except the sites yt-dlp talks to.
