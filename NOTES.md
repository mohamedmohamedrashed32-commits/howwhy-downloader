# Notes on this zip

Head: `1d49558`, branch `nazel-m2`. versionName stays 2.4.0, numeric_version 2005000, APK ceiling 25 MiB.

## What this head does not have yet

1. **Device proof for sharing.** Link and video/audio shares are implemented in source (`ShareActivity`, `ui/share.*`), pending verification on a device. See ERRORS.md row 2.
2. **The GMS restart kill** (ERRORS.md row 3). Fonts are local; the remaining requester is most likely WebView itself.
3. **The truncated-file question is open** (ERRORS.md row 1). Publishing now reads the file back and compares it; the load run has to be repeated.

## What is in it

- مشاركة on a finished file: the endpoint answers `shared: true` and the Android chooser opens (proven on the emulator).
- فتح: refuses with a sentence naming the missing player instead of claiming success (proven on the emulator).
- إلغاء: accepted on a running transfer, the row goes to cancelled, nothing is published for it (proven on the emulator through the endpoint the X posts to; the X itself is not reachable from the harness).
- Native transfer: no null removal, and a worker that throws reports it (source tests; not yet on a device).
- Tests (audit revision, after `1d49558`): `python -m unittest discover -s tests -t .` -> 340 tests; 339 passed with a stand-in for `yt-dlp`, and the one that needs the real package was not run. The APK below predates these changes.

## Builds

- arm64, commit `1d49558`: https://github.com/mohamedmohamedrashed32-commits/howwhy-downloader/releases/download/nazel-m2-20270102-1052/downloader-2.4.0-arm64-v8a-debug.apk - 16,983,876 B, sha256 `84185664ff681fade296fc1dd09f34e9080b7541e17f4650233abf485dfe238a`.
- The emulator harness (separate repo, not in this zip): https://github.com/mohamedmohamedrashed32-commits/nazel-testers
