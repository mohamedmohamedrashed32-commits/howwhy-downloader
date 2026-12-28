# Termux and desktop mode

The same Python runs without Android. It serves the same page on loopback and
prints the URL to open. Nothing is installed by the script itself.

First time only, on the phone:

```bash
pkg install python
pip install yt-dlp
pkg install ffmpeg      # only needed for video, it merges the audio track
```

Every time:

```bash
sh tools/termux-run.sh
```

It prints a line like `http://127.0.0.1:5391/boot?t=...`. Open exactly that
link; the token in it is what lets the page talk to the app, so other apps on
the phone cannot reach the server. Keep the Termux window open while a download
runs: if Android kills Termux in the background, the download stops. That is a
limitation of this mode, not of the APK, which uses a foreground service.

Downloads land in `~/storage/downloads/Nazel/Video/` or
`~/storage/downloads/Nazel/Audio/` when you have run `termux-setup-storage`,
otherwise in the matching `~/Downloads/Nazel/` subfolders.

Cookies: open the Cookies panel and paste the contents of a `cookies.txt`. The
text is saved to `~/.nazel/cookies.txt`.

On a desktop, the same script works if `python3` has `yt-dlp`; set
`NAZEL_HOME` to move the app's private files somewhere else.
