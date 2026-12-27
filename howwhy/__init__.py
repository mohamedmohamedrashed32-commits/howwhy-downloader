"""How & Why Downloader: a local web app wrapped in an Android WebView.

Layout:
    config        constants and platform facts, imported by everything
    logs          startup and crash logging
    storage       where files live and how a finished download is published
    merge         joining a video-only stream with an audio-only stream
    providers     one adapter per site; a new site is a new file here
    jobs          the queue, the state machine and the journal
    server        HTTP, routes and the loopback auth
"""
