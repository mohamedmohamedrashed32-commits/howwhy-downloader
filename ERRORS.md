# Nazel - every defect raised today, and where each one stands

Head of this zip: `1d49558` (branch `nazel-m2`). Open and unknown first, then fixed, then the things that turned out not to be defects.

## Open or unknown

| # | What it was | Where | Status | How it was proven |
|---|---|---|---|---|
| 1 | The app reports a download "done" at 100% and the published file is a fraction of the size. A 1 GiB file: job done, MediaStore shows 2,310,144 B. Four 250 MB files: all four "done" within 7.5 s, MediaStore shows 3,342,336 / 8,957,952 / 0 / 8,933,376 B. | `nazel/android.py:911-934` (publish copy and its size check), `nazel/queue.py:104-115` (state on finish) | **CLOSED - not a defect, see row 18.** The bytes on disk were always complete; the small numbers were MediaStore's `_size` lagging the write. | Load runs 53291200360 (1 GiB) and 53295320952, disk sizes read with `stat` next to every sample. |
| 2 | Nazel is not offered as a target when a video is shared from another app. | `tools/patch_p4a.py:236-241` - the ShareActivity filter declares `<data android:mimeType="text/plain" />` only | **IMPLEMENTED in source, not verified on a device** - the filter declares `video/*` and `audio/*` and `ShareActivity` takes a `content://` stream. | Chooser scrolled five times and every target listed: Messages, المشاركة عن قرب, Bluetooth, Photos, تحميل إلى تطبيق الصور, Maps, Add to Maps, Drive, Gmail, YouTube. Nazel absent, four runs. |
| 3 | A Google Play services restart kills the app in the middle of a download. | App-wide: the app holds a dependency on GMS's downloadable-fonts provider (Kivy font handling or the WebView), no code line yet | **OPEN** - the app's source asks for no downloadable font; Chromium's WebView is the likely requester, which app code cannot switch off. Downloads run in the separate service process; verify they survive. | System log in load run 53274914887: `Killing 5088:com.nazel.downloader/u0a174 (adj 0): depends on provider com.google.android.gms/.fonts.provider.FontsProvider in dying proc com.google.android.gms.persistent`. |
| 4 | The row's cancel X cannot be pressed by the test harness. | The page's own button, `ui/app.js:105-112` (aria-label إلغاء التحميل) | **NOT AN APP DEFECT** - the WebView's accessibility tree does not expose it, so the harness calls the same endpoint the button posts to and records that it did. | `probe.json` field `cancel_how` in every probe run. |
| 5 | Review items pachat-179 / 186 / 187 / 196 | - | **NOT APPLIED, by instruction** - read as cross-checks only. | - |

## Fixed

| # | What it was | Where | Status | How it was proven |
|---|---|---|---|---|
| 6 | مشاركة on a finished file answered "الملف مش موجود أو مقدرتش أشارك الملف." for a file that فتح and حذف both worked on. Three wrong-typed arguments in a row: `putExtra(EXTRA_STREAM, Uri)`, `ClipData.newRawUri(CharSequence, Uri)`, `Intent.createChooser(Intent, CharSequence)`. | `nazel/android.py:801-845` | **FIXED** - `cc8373d` (the Uri itself to `newRawUri`), `05ec30b` (a real `java.lang.String` for the static chooser call), `1d49558` (the file name as the clip label) | Emulator probe 53268882176: `/api/downloads/share` answered `{"shared": true}` and the Android chooser appeared over the app (screenshot). The label text inside the sheet is not yet in a screenshot. |
| 7 | فتح answered `{"opened": true}` and nothing opened - the same class of lie as the share message. | `nazel/android.py:948-985`, `nazel/server.py:412-421` | **FIXED** - `98d57f0` | Probe 53264263956 and 53268882176: `{"opened": false, "error": "مفيش مشغل على الموبايل يشغل النوع ده. جرّب مشاركته."}`, launcher on top, nothing opened. |
| 8 | The dark WebView background was never painted, so the first frame was white. `setBackgroundColor(int)` was given 0xFF09090B = 4278782219, which pyjnius boxes as a long. | `nazel/android.py:269-275` | **FIXED** - `cc8373d` (same colour as a signed int) | App log: `No methods called setBackgroundColor in android/webkit/WebView matching your arguments, requested: (4278782219,), available: ['(I)V']`. |
| 9 | The native transfer died on the first connect or DNS failure: `finally` called `live.remove(null)`, which throws on a ConcurrentHashMap-backed set, so the retry loop never ran and nothing reached the log. The offline case. | `android_src/com/nazel/downloader/NativeDownloader.java:554-566` | **FIXED** - `c48d2c2` | Source test that fails if `live.remove` leaves the null guard; full suite green. Not yet exercised on a device. |
| 10 | A segment worker could die without any line in the log. | `android_src/com/nazel/downloader/NativeDownloader.java:346-362` | **FIXED** - `c48d2c2` (catch Throwable, report through `fail()`) | Source test; suite green. |
| 11 | `app_instance` logged a bare `TypeError` and nothing else. | `nazel/android.py:139-145` | **FIXED** - `c48d2c2` | Source test; suite green. |
| 12 | Notification actions threw "No methods called addAction" - the pause and cancel buttons never appeared. | `nazel/android.py` (`_add_action`, `_add_cancel_action`) | **FIXED** - `8ac8721` (built via `Notification.Action` with `java.lang.String`) | App log from the emulator, then the buttons on screen in the probe screenshots. |
| 13 | The app class could not be resolved from a worker thread. | `nazel/android.py` (`app_class`) | **FIXED** - `0fc4318`, `45cf47c` | App log plus the download checks on the emulator. |

## Not defects (reported at some point, withdrawn here)

| # | What was reported | Reality |
|---|---|---|
| 14 | "No progress, no pause, no cancel" - the app looked like it showed nothing while downloading. | **Not a defect.** The accessibility tree read 0% while `/api/state` showed 19%, 68%, 95% and the pixels showed 49% with إيقاف. uiautomator does not see into the WebView. Withdrawn. |
| 15 | The app process died at t=48.8 s during the 1 GiB test. | **Not an app defect.** The system killed it because of the GMS font-provider dependency, row 3 above. Same cause in the later run at 08:59:11. |
| 16 | Several runs reported "no jobs", "no progress" or "no saved file in the app's own list". | **Harness defects, mine.** The fixture server's port was passed as the app's own API port, and later a `port=0` line in the app log won the lookup, so every `/api` call went nowhere. Fixed in the test harness (nazel-testers `f6b6bd2`, `4959e2a`), not in the app. |
| 17 | A "live poll" of the page, and an extra request log line. | **My own wrong diagnoses.** Both were reverted (`7237eab`, `121b8eb`). |
| 18 | "The published file is truncated" (row 1, and the 95%-then-failed jobs). | **Not a defect in the file.** Every file was byte-complete on disk: 104,857,600 B four times, 1,073,741,824 B once. Two separate things looked like truncation: MediaStore's `_size` column lags the real write by seconds, and the post-download cleanup called `resolver.delete` on a uri stored as the Python repr (`str(uri)` on a pyjnius Uri), which threw `IllegalArgumentException: Unknown URL` and marked a finished job "failed" at 95%. The uri is now written with `toString()` (`_uri_text`), and a file is only called short after a real `stat`. |
