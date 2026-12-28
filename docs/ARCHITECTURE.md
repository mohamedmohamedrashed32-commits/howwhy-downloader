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
`state.json`, `cookies.txt`, `staging/` and `nazel.log`.

## The patched loader

`tools/patch_p4a.py` removes the stock ping-and-navigate loop, makes Back send
the app to the background and replaces blanket cleartext with a loopback-only
network security config. Python is therefore the only thing that navigates.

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

`nazel.state.State` is the only mutable state. `claim()` admits one job at a
time. It is written atomically to `state.json` when a job starts or ends; on
restart a row still `active` becomes `failed`, and `staging/` is emptied.

## Scan and download

yt-dlp lists the formats and `nazel.formats.build_rows` makes the two lists:
video is progressive MP4, or H.264 MP4 merged with the best M4A; audio is M4A.
Other containers appear only when a site has nothing else. A download selects
exactly one `format_id` per stream, merges with `MediaMuxer` (ffmpeg off
Android) and publishes through MediaStore into `Download/HowWhyDownloader/`.

## Adding a site

yt-dlp already covers most sites. For site-specific behaviour add one file to
`nazel/sites/` defining `DOMAINS`, and optionally `FAILURE_HINT` and
`YDL_OPTIONS`. It is discovered automatically.
