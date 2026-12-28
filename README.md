# Nazel (نازل)

An Android app that downloads video and audio from YouTube and the other sites
yt-dlp supports. Two lists, one for video that plays with sound, one for audio
on its own, and each row downloads by itself with its own progress.

- Version: 2.3, a diagnostic build (versionCode 2003000; see `buildozer.spec`)
- Minimum Android: 11 (API 30), target 34
- Signed with the debug key pinned in `keystore/`, so new builds install over old ones
- License: MIT

The interface is Arabic, right to left, dark glass. The app name is Nazel
("نازل", "downloading").

## What it does

Paste a link, press فحص (scan). The app asks yt-dlp for the available formats
and shows two lists:

- **فيديو** (video): MP4 rows that end up with sound. A progressive MP4 is used
  as it is; a video-only MP4 is merged with the best M4A track into one MP4.
- **صوت** (audio): the M4A tracks, audio only.

Tap a row and it downloads. The row shows its own percentage while it runs,
then "تم" (done) or "تاني" (retry). Finished files go to the phone's Downloads
folder under `HowWhyDownloader/`. Version 2.2 put the download in a foreground
service so that it keeps running after the app is closed; that path has not been
proven on a device yet. Version 2.3 is diagnostic: it runs everything inside the
activity and reports the startup on screen. See `docs/ISSUES.md`.

Private or bot-checked sites can be fed a `cookies.txt` from the Cookies panel.
YouTube in particular often wants cookies when it decides a client looks
automated.

## Screenshot

The page the app serves is in `ui/index.html`. `docs/preview.html` is a static
copy of it with demo rows, so you can open it in a browser without building
anything.

## Install

There is no Play Store release. Build it:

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
| `POST_NOTIFICATIONS` | the service must show a notification while it runs. Android 13+ asks you the first time. |

There is no storage permission: finished files are published through MediaStore,
and the app's own files live in its private directory.

The app opens a local HTTP server on `127.0.0.1` and `::1` only, and every route
needs a session cookie the app sets itself. Nothing is sent anywhere else.

## Limitations, honestly

- One download at a time. The page shows a progress bar for the current one.
- If the service process is killed mid-download (aggressive battery managers do
  this), the row comes back marked failed with a "the download was cut" message.
  There is no resume.
- Merging needs H.264 video plus AAC audio, both already in MP4. A source that
  only offers WebM/VP9 video is dropped from the video list rather than shipped
  as a silent file.
- No playlists, no batch queue, no scheduling.
- YouTube may demand cookies at any time; the app cannot solve a bot check.
- The app has never been run on a physical phone by its own CI. Everything the
  release notes claim is read out of the built APK, not off a device. See
  `docs/ISSUES.md`.
- The Termux/desktop mode (`tools/termux-run.sh`) runs the same Python without
  Android, for testing and for phones where installing an APK is not an option.

## Repository layout

| Path | What it is |
| --- | --- |
| `main.py` | the activity's entry point: starts the service, waits for it, loads the page |
| `service.py` | the service's entry point: replays the journal, starts the server and the engine |
| `ui/index.html` | the page, served by the app |
| `buildozer.spec` | the Android build config |
| `network_security_config.xml` | allows cleartext to loopback only |
| `Cairo-*.ttf` | the two fonts the page uses, served at `/static/` |
| `keystore/` | the pinned debug signing key and its README |
| `tests/` | the desktop and browser tests CI runs |
| `tools/` | p4a patching, APK slimming, dependency check, preview generator |
| `docs/` | architecture, file map, issue history, preview page |
| `.github/workflows/` | Build APK, and the smoke build that proves the bootstrap |

More detail: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md),
[`docs/FILES.md`](docs/FILES.md), [`docs/ISSUES.md`](docs/ISSUES.md).
