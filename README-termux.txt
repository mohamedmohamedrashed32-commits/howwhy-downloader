How & Why Downloader - browser version for Termux
=================================================

What this is: the same app as the APK, but it runs as a small web server on the
phone and you use it in Chrome. Nothing is installed by run.sh.

First time only (once per phone):
    pkg install python
    pip install yt-dlp
    pkg install ffmpeg      # only needed for video, it merges the audio track

Every time:
    sh run.sh
It prints a link like http://127.0.0.1:54321/?t=... - open exactly that link in
Chrome. The port is picked at random each launch and the token in the link is
what lets the page talk to the app, so other apps on the phone cannot reach it.

Downloads land in ~/storage/downloads/HowWhyDownloader when you have run
termux-setup-storage, otherwise in ~/Downloads/HowWhyDownloader.

Cookies: open the Cookies panel, pick a cookies.txt file or paste its contents.
The file is read as text and saved inside ~/.howwhy-downloader/cookies.txt.

Keep the Termux window open while a download runs. If Android kills Termux in
the background, the download stops; that is a limitation of this version.
