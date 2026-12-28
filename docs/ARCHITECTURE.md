# How Nazel works

Python does the work inside python-for-android's `webview` bootstrap (no Kivy,
no SDL). The page is a view over a local HTTP API.

## Processes

- **Activity** (`main.py` -> `nazel.app.run_activity`): asks for the
  notification permission, starts the service, waits for its port and calls
  `PythonActivity.loadUrl`. If anything fails at start, the traceback is shown
  on screen. If the service does not answer, the activity serves by itself.
- **Service** (`service.py` -> `nazel.app.run_service`): foreground service
  that owns the server and the engine, so downloads outlive the activity.

Both share the files in `ANDROID_PRIVATE`: `session.token`, `port.txt`,
`state.json`, `jobs.json`, `downloads.json`, `cookies.txt`, `jobs/<id>/`,
`notification-command.txt`, `pending-share.txt` and `nazel.log`. Legacy `staging/` is not cleared or
used for new jobs.
The application id is `com.nazel.downloader`; the former package's private data
is intentionally not migrated.

## The patched loader

`tools/patch_p4a.py` removes the stock ping-and-navigate loop, routes Android
Back through the WebView's in-page history (and backgrounds the app only when
there is no previous screen), clears the boot URL from history, and replaces
blanket cleartext with a loopback-only network security config. Python is
therefore the only thing that initially navigates.

## Java and threads

pyjnius finds the app's own classes only from the main Python thread.
`nazel.android.init()` resolves them there and keeps the context: the service in
the service process, the activity otherwise. Worker threads use framework
classes only and detach from the JVM before they exit.

## Server

`/boot?t=<token>` trades the token for an HttpOnly, SameSite=Strict cookie.
Every other route needs that cookie and a loopback `Host`. Static files come
from a fixed allow-list. `/api/wait?since=<version>` answers as soon as the
server's version differs from the page's.

## State

`nazel.state.State` is the versioned page state. A scan is exclusive with other scans, but may run while downloads are active;
downloads are represented by durable records in `jobs.json`. A job
contains its URL, selected format IDs, kind, persistent folder, state, bytes,
percent, error, published URI, the title captured at job creation and timestamps. `JobStore` atomically replaces the
JSON file on transitions and progress changes. A `running` job found after a
process restart is reconciled to `paused`; its `jobs/<id>/` folder is preserved.
The queue is FIFO and `MAX_WORKERS = 2`; each row keeps its own percent while the
page's progress value aggregates active jobs. A single merge lock serializes
muxing. The shared partial wake lock is reference-counted across active jobs.

The persistent published-file index is separate in `downloads.json` and is not
cleared by a new scan. It records the MediaStore URI (or a local file URI on
desktop), final display name, MIME type, size, kind and timestamps.

## Scan and download

yt-dlp lists the formats and `nazel.formats.build_rows` makes the two lists:
video is progressive MP4, or H.264 MP4 merged with the best M4A; audio is M4A.
Other containers appear only when a site has nothing else. A download selects
exactly one `format_id` per stream, merges with `MediaMuxer` (ffmpeg off
Android) and publishes through MediaStore into `Download/Nazel/Video/` or
`Download/Nazel/Audio/`. Desktop output mirrors those two subfolders. MediaStore
publication returns its content URI and resolved display name; the downloads
index exposes `GET /api/downloads`, `POST /api/downloads/open` and
`POST /api/downloads/delete` and `POST /api/downloads/share`. These routes use
the same loopback Host and session cookie checks as every other API route. Android open uses `ACTION_VIEW` with a
read grant; delete uses `ContentResolver.delete` and treats a zero result as a
missing-file error.

## Adding a site

yt-dlp already covers most sites. For site-specific behaviour add one file to
`nazel/sites/` defining `DOMAINS`, and optionally `FAILURE_HINT` and
`YDL_OPTIONS`. It is discovered automatically.

## Jobs, pause and resume

`GET /api/jobs` returns durable job records. `POST /api/jobs/pause`, `/resume`
and `/cancel` accept `{ "id": "..." }`. A pause flag is checked by yt-dlp
progress hooks and aborts the current transfer without deleting `.part` and
`.ytdl` files. Resume uses the same persistent output template and yt-dlp's
`continuedl` support. Merge is deliberately not pausable; the job phase is
`merging` and the UI disables pause. Cancel removes the job folder. The
`/api/jobs` and job-control routes retain the same loopback Host and cookie
requirements as all other API routes.

## Notifications, sharing and startup

The foreground notification is created with `startForeground` on the service
main thread. Progress updates use best-effort `NotificationManager.notify`, a
determinate percentage, and `setOnlyAlertOnce(true)`. The notification action
uses `CancelDownloadReceiver.java` to write `cancel-all` into the private
command file; the service watcher passes it to the engine. Failures in
notification updates do not fail a transfer.

`POST /api/downloads/share` shares the saved MediaStore URI with
`ACTION_SEND` and a read grant. `ACTION_SEND` text/plain is registered as an
incoming share target; the activity extracts a URL from the shared text and
hands it to the service through `pending-share.txt`, where the normal scan is
started. This is an in-app scan handoff. The Settings screen can request
`SYSTEM_ALERT_WINDOW`; the foreground service then owns a small Java
`TYPE_APPLICATION_OVERLAY` bubble. Tapping the bubble opens Nazel. This is a
quick-launch bubble, not a floating format-picker WebView panel, and incoming
shares still use the ordinary scan state rather than a dedicated share session.
`POST /api/url` synchronises the URL field: an empty value clears the current
results, while a valid HTTP(S) URL starts a scan. A scan generation prevents a
stale in-flight scan from restoring rows after the field was cleared or changed.
`GET /api/overlay/status` reports the permission and `POST /api/overlay/request`
opens Android's overlay settings. These routes are authenticated.

The UI has three in-page screens (Download, Downloads and Settings), switched
with `history.pushState` and without reloading. Cookies and overlay permission
controls live only in Settings. Format cards remain hidden until a scan returns
rows. URL edits debounce to `POST /api/url`; clearing is immediate. Job actions
are keyed by the current URL plus format ID, and download actions report errors
beside the relevant row.

The Android presplash and app icon use the dark Nazel mark in `assets/`;
`show_splash()` paints the matching mark while the service port is being found.
The page uses the locally served Noto Kufi Arabic font at 16px.

Startup records monotonic milestones for process start, service serving, first
state API request, page paint and `loadUrl`; the activity shows a tiny data-URL
splash while waiting for the service. It polls `port.txt` every 50 ms for up to
eight seconds.
