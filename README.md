# Nazel (نازل)

An Android app that downloads video and audio from YouTube and the other sites
yt-dlp supports. Two lists, one for video that plays with sound, one for audio
on its own, and each row downloads by itself with its own progress.

- Version: 2.4.0 (versionCode 2005000; see `buildozer.spec`), portrait and landscape
- Minimum Android: 11 (API 30), target 34
- Test builds are signed with the public debug key in `keystore/` (not for production); CI uses a private key when its secrets are set
- License: MIT

The interface is Arabic, right to left, dark glass. The app name is Nazel
("نازل", "downloading").

## What it does

Paste a link, press فحص (scan). The app asks yt-dlp for the available formats
and shows two lists:

- **فيديو** (video): MP4 rows. A progressive MP4 is used as it is; a
  supported video-only H.264 MP4 is merged with the best M4A track. A few sites
  report an unknown codec for a progressive MP4, so those direct playable rows
  are retained even when yt-dlp cannot confirm an audio track.
- **صوت** (audio): the M4A tracks, audio only.

Tap a row and it downloads. The row shows its own percentage while it runs,
then "تم" (done) or "تاني" (retry). Finished files go to `Download/Nazel/Video/` or `Download/Nazel/Audio/`. The in-app
downloads list keeps the published file name, size and MediaStore URI, and can
open or delete a saved file. Downloads run in the foreground service, with a FIFO queue (one to four active jobs, two by default), per-row progress, pause/resume, and cancellation. A paused job keeps its partial files in the app-private jobs directory until resumed or cancelled.

Private or bot-checked sites can be fed a Netscape-format `cookies.txt` from
Settings → YouTube cookies. Export the cookie text from the browser session
where you are already signed in, paste it into Settings, and save it. Treat the
text as a password: it stays in the app's private storage and should not be
shared. YouTube refusals (429 / sign-in checks) are reported separately from
network failures. The APK still has no JavaScript runtime, so some YouTube
extractor paths can remain unavailable even with cookies.

## Screenshot

The page the app serves is in `ui/index.html`. `docs/preview.html` is a static
copy of it with demo rows, so you can open it in a browser without building
anything.

## Install

There is no Play Store release. Build it:

**Package change in 2.4.0.** The new application id is `com.nazel.downloader`.
Android treats it as a separate app from the previous `com.howandwhy.howwhydownloader`
installation, so both icons can appear with the same name during the switch. The
new app starts with empty private data: paste your cookies into it once again;
old cookies, state and download history are not migrated. After confirming the
new app works, uninstall the old app named Nazel whose package id is
`com.howandwhy.howwhydownloader` (not the new `com.nazel.downloader`). Existing
media files are left in their original folders.

**On GitHub Actions.** Push to a branch, then run the **Build APK** workflow
(Actions → Build APK → Run workflow). When it finishes, download the `apk`
artifact from the run page; that zip holds the installable APK.

**On your own machine.** You need Linux, JDK 17, the Android SDK with platform
34 and build-tools 34.0.0, and about 20 GB of disk. Then:

```bash
pip install buildozer==1.6.0 'Cython==0.29.34' setuptools
git clone https://github.com/kivy/python-for-android.git "$HOME/p4a-patched"
git -C "$HOME/p4a-patched" reset --hard 58d21141f17c889bf8585f5665921d72028f8831
python tools/patch_p4a.py "$HOME/p4a-patched"
# hand the patched tree to buildozer, which would otherwise reset its own copy
printf 'p4a.source_dir = %s\nandroid.sdk_path = %s\nandroid.skip_update = True\n' \
  "$HOME/p4a-patched" "$ANDROID_HOME" >> buildozer.spec
buildozer android debug
```

`buildozer.spec` must stay at the repository root: that is where buildozer looks
for it, and `main.py` must stay next to it for the same reason.

## Permissions, and why each one

| Permission | Why |
| --- | --- |
| `INTERNET` | yt-dlp talks to the sites, and the WebView talks to the local server. |
| `ACCESS_NETWORK_STATE` | lets yt-dlp notice that the network dropped instead of hanging. |
| `FOREGROUND_SERVICE` | the download runs in a service so closing the app does not stop it. |
| `FOREGROUND_SERVICE_DATA_SYNC` | Android 14+ requires a type for that service; this is the data-transfer type. |
| `WAKE_LOCK` | keeps the processor on while a download runs with the screen off. |
| `POST_NOTIFICATIONS` | the service must show a notification while it runs. Android 13+ asks you the first time. |

There is no storage permission: finished files are published through MediaStore,
and the app's own files live in its private directory.

The app opens a local HTTP server on `127.0.0.1` only, and every route
needs a session cookie the app sets itself. The app's own requests go to the
site you paste, its media hosts, and, on the share sheet, the HTTPS thumbnail
address that site names.

## Limitations, honestly

- The queue limit is configurable from one to four concurrent downloads
  (default two). Muxing is serialized and cannot be paused while the muxer is
  running. The save-folder setting chooses a folder below Android's `Download/`.
- A running job recovered after a process restart is marked paused; resume uses
  yt-dlp's partial-file continuation. Expired signed URLs can still fail and
  require a fresh scan.
- Merging needs H.264 video plus AAC audio, both already in MP4. A source that
  only offers WebM/VP9 video is dropped from the video list rather than shipped
  as a silent file.
- No playlists, no batch queue, no scheduling.
- YouTube may demand cookies at any time; the app cannot solve a bot check.
- The APK ships no JavaScript runtime, which yt-dlp needs for full YouTube
  support, so some YouTube qualities may be missing or fail.
- Sharing a link opens a translucent quality picker over the sending app, and
  sharing a video or audio file saves it to Downloads. Both are implemented in
  the source and still need verification on a device.
- The notification cancel receiver, share target, orientation, MediaStore
  open/delete/share, and force-stop partial-file recovery still need physical-
  phone verification. Cold-start time has not yet been measured.
  The app has never been run on a physical phone by its own CI.
  See `docs/ISSUES.md`.
- The Termux/desktop mode (`tools/termux-run.sh`) runs the same Python without
  Android, for testing and for phones where installing an APK is not an option.

## Repository layout

| Path | What it is |
| --- | --- |
| `main.py`, `service.py` | thin entry points for the activity and the service |
| `nazel/` | the application package |
| `ui/` | the page (HTML, CSS, JS) and its fonts |
| `tests/` | `python -m unittest discover -s tests -t .` |
| `tools/` | p4a patching, APK checks, preview generator |
| `docs/`, `keystore/`, `.github/` | documentation, debug signing key, CI |

More detail: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md),
[`docs/FILES.md`](docs/FILES.md), [`docs/ISSUES.md`](docs/ISSUES.md).
