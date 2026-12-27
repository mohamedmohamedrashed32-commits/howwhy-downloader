[app]
title = How &amp; Why Downloader
package.name = howwhydownloader
package.domain = com.howandwhy
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,json,txt,ttf
source.exclude_dirs = bin,.buildozer,.github,.git,__pycache__,tools,tests,keystore
version = 1.2
requirements = python3,kivy==2.3.1,yt-dlp==2026.12.12,certifi,android,pyjnius,arabic-reshaper==3.0.0,python-bidi==0.4.2,six
orientation = portrait
fullscreen = 0
android.permissions = INTERNET,ACCESS_NETWORK_STATE
android.api = 34
android.minapi = 30
android.ndk = 28c
android.ndk_api = 30
android.archs = arm64-v8a
android.release_artifact = apk
android.allow_backup = False
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 1
