[app]
title = Nazel
package.name = downloader
package.domain = com.nazel
source.dir = .
source.include_exts = py,html,css,js,json,txt,ttf,xml,pem,png
source.exclude_dirs = tests,docs,tools,keystore,.github
version = 2.4.0
presplash.filename = %(source.dir)s/assets/presplash.png
icon.filename = %(source.dir)s/assets/presplash.png
# buildozer only accepts portrait/landscape/all; the manifest value is
# what actually allows both, with portrait as the default.
orientation = portrait
android.manifest.orientation = user
requirements = python3,sqlite3,android,pyjnius,yt-dlp-ejs
p4a.bootstrap = webview
p4a.port = 5391
# The service owns the local server and the download engine, so a download keeps
# running after the activity is gone. It is started only from the activity.
services = nazel:service.py:foreground:sticky:foregroundServiceType=dataSync
android.permissions = INTERNET,ACCESS_NETWORK_STATE,FOREGROUND_SERVICE,FOREGROUND_SERVICE_DATA_SYNC,POST_NOTIFICATIONS,WAKE_LOCK,REQUEST_IGNORE_BATTERY_OPTIMIZATIONS
android.api = 34
android.numeric_version = 2005000
android.minapi = 30
android.archs = arm64-v8a
android.res_xml = network_security_config.xml
android.add_src = android_src
# Shown by the activity before Python is ready, so the first frame is the app.
android.add_assets = assets/boot.html:nazel_boot.html
android.allow_backup = False
android.enable_androidx = True
android.gradle_dependencies = com.squareup.okhttp3:okhttp:4.12.0,androidx.media3:media3-exoplayer:1.4.1,androidx.media3:media3-ui:1.4.1,androidx.profileinstaller:profileinstaller:1.3.1
