# Nazel architecture

Short version: one service process owns the engine, the queue and the transfer;
the window is a thin client over a local HTTP API; every site is one module
behind one interface; every byte transfer keeps its own resume state on disk.

## Layers

1. **UI** - WebView, static HTML/CSS/JS, no engine. Its API is the local server
   on 127.0.0.1, guarded by a per-launch cookie token; the one external request
   it makes is the share sheet's thumbnail (public HTTPS names only, no
   referrer). The
   activity's first frame is the real UI (`assets/boot.html`, generated from
   `ui/index.html` + `ui/app.css` by `tools/make_boot.py`), so the window is
   interactive before any Python engine is imported.
2. **API and view state** - `nazel/server.py`. Routes, cookie check, asset
   serving, log export, and one versioned state object the page long-polls
   (`/api/wait`). The page renders state; it never computes it.
3. **Jobs** - `nazel/jobs.py` (durable JSON store) plus the queue in
   `nazel/queue.py`. A job is `id, url, format_id, folder, state, percent,
   bytes, speed, error`. Every transition is logged. The store survives process
   death: interrupted jobs resume, user-paused jobs stay paused.
4. **Extraction** - `nazel/engine.py` + yt-dlp, `nazel/sites/*.py` for per-site
   behaviour resolved by host: `DOMAINS`, `FAILURE_HINT`, `YDL_OPTIONS`, and an
   optional `extract(url)` that returns `{id, title, formats}` with plain
   http(s) URLs and is tried before yt-dlp (`nazel/sites/__init__.py`,
   `sites.extract`). `nazel/fallback.py` is a second implementation behind the
   same call. A host with no module, or a module that declines, falls through to
   yt-dlp's generic extractor.
5. **Transfer** - `nazel/native.py` -> `NativeDownloader.java` (segmented,
   resumable, platform HTTP) for plain http(s) formats; yt-dlp's own downloader
   for fragmented streams (HLS/DASH); `fallback.download` for direct URLs found
   by the second extractor.
6. **Storage** - `nazel/android.py` publishes through MediaStore into
   `Download/Nazel/{Video,Audio,Logs}`; `nazel/downloads.py` is the registry the
   Downloads screen reads.
7. **Platform** - `nazel/android.py`: foreground service (`dataSync`, sticky),
   per-job notifications with pause/resume/cancel actions, wake lock, share
   sheet, log export.

## Rules that keep the layers apart

- The service process owns the engine; the activity starts it and points the
  WebView at it, so downloads outlive the window. One exception, deliberate and
  narrow: if the service cannot be started at all, the activity serves in its
  own process (`app.py`, `if not port: port = serve().port`) so the app still
  opens. If the service was started but is slow, the activity waits twice and
  then shows an error instead of starting a second engine over the same
  `jobs.json`.
- Extraction never writes files; transfer never chooses formats; storage never
  decides names.
- The queue is built from what it uses (store, lock, view state, the engine's
  transfer callables) instead of reaching back into the engine, so it can be
  read on its own. `nazel/engine.py` keeps the scan, the extraction and the
  transfer; `nazel/queue.py` owns dispatch, running one job, and pause, resume
  and cancel.
- A job's identity is `(url, job_id)`. A row is bound to both, never to a
  `format_id` alone.
- Every user-facing string is Arabic, and the merging word never appears.
- The UI shows its own loading state per screen; no screen waits on an import.

## What changed in this pass

- Transfer: one yt-dlp stream -> segmented native ranges, each segment writing
  its own offset into one preallocated `.part` and checkpointing that offset to
  the job store's `files_dir/jobs/<job_id>.parts` (done).
- Diagnostics: a rolling timestamped log plus a one-tap report shared from
  Settings (done).
- Sites: `nazel/sites/` covers youtube, facebook, instagram, x/twitter, reddit,
  pinterest, vimeo, dailymotion, snapchat and tiktok (done).
- Next: a direct-scrape fast path inside the site modules where it beats yt-dlp,
  the platform player in place of the WebView `<video>` element, and the startup
  path measured on the phone.


## Service lifetime (verified, not assumed)

Android 15 (API 35) puts a time limit on `dataSync` foreground services for apps
that target 35 or higher: six hours in any 24, after which the system calls
`Service.onTimeout(int, int)`, the service stops being foreground, and it has a
few seconds to call `stopSelf()` or the system throws
`android.app.RemoteServiceException: A foreground service of type dataSync did
not stop within its timeout`. The timer is shared by all of the app's `dataSync`
services and resets when the user brings the app to the foreground.
Source: https://developer.android.com/develop/background-work/services/fgs/timeout

What that means here: this build sets `android.api = 34` (buildozer.spec:22), so
the limit does not apply to it today. Raising the target to 35 or higher makes
it apply, and at that point the service must override `onTimeout` to persist job
state and `stopSelf()` inside the window - the Python service class comes from
python-for-android, so that means shipping a Java subclass and pointing the
manifest at it. Until then the timer is still worth knowing about, because
opening the app resets it, and a transfer that is paused rather than killed
resumes from its per-segment state either way.

## Costs of each decision

- **Four segments.** More sockets per file; some servers rate-limit per IP.
  Measured benefit on a per-connection-capped server: 8 MB at 0.5 MB/s per
  connection, 15.32 s single stream vs 3.81 s with four. Kept at four, not more.
- **`dataSync` foreground service.** The correct type for Android 14+. Apps
  targeting Android 15+ get new timeout behaviour on `dataSync`, and
  JobScheduler *user-initiated data transfer* jobs are the API Google recommends
  for transfers longer than 10 minutes (Google Maps measured a >10% improvement
  in download failure rate after moving to it). Cost: UIDT is a Java-side job
  with its own lifecycle, so the transfer would have to be startable from a
  `JobService` rather than only from Python. Not done; noted as the next
  reliability step.
- **yt-dlp as the extractor.** Hundreds of sites for one dependency, at the cost
  of bundle size and a slow import (mitigated by warming it up after the first
  frame). Writing our own scrapers per site would be fragile and would cover
  fewer sites; site modules add behaviour and hints instead, and a direct path
  is added only where it measurably helps.
- **Platform player before Media3.** The platform MediaPlayer costs zero APK
  bytes and plays mp4/webm/m4a/opus from our storage; Media3 is roughly 3 MB of
  AARs and a real build risk with python-for-android. Platform first, then
  measure the codec gap.
- **One Python service process.** One engine, one queue, no cross-process
  state. A Python crash takes the transfer with it, which is why the transfer
  keeps its own resume state on disk instead of in memory.

## References

- NewPipe, extractor/collector pattern and one connector per service:
  https://teamnewpipe.github.io/documentation/01_Concept_of_the_extractor/ and
  https://teamnewpipe.github.io/documentation/03_Implement_a_service/
- Android foreground service types, `dataSync`:
  https://developer.android.com/develop/background-work/services/fgs/service-types
- Android user-initiated data transfer jobs (JobScheduler `setUserInitiated`),
  Google Maps reliability result:
  https://android-developers.googleblog.com/2024/09/google-maps-improved-download-reliability-user-initiated-data-transfer-api.html
- yt-dlp core orchestration (YoutubeDL: extractor -> format selection ->
  downloader -> postprocessor): https://deepwiki.com/yt-dlp/yt-dlp/2-core-architecture
