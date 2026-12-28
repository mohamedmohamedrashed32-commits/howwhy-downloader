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
orientation = all
requirements = python3,sqlite3,android,pyjnius
p4a.bootstrap = webview
p4a.port = 5391
# The service owns the local server and the download engine, so a download keeps
# running after the activity is gone. It is started only from the activity.
services = nazel:service.py:foreground:sticky:foregroundServiceType=dataSync
android.permissions = INTERNET,ACCESS_NETWORK_STATE,FOREGROUND_SERVICE,FOREGROUND_SERVICE_DATA_SYNC,POST_NOTIFICATIONS,WAKE_LOCK,SYSTEM_ALERT_WINDOW
android.api = 34
android.numeric_version = 2004000
android.minapi = 30
android.archs = arm64-v8a
android.res_xml = network_security_config.xml
android.add_src = android_src
android.allow_backup = False
