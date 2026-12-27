[app]
title = How & Why Downloader
package.name = howwhydownloader
package.domain = com.howandwhy
source.dir = .
source.include_exts = py,html,css,js,json,txt,ttf,xml
version = 2.0
requirements = python3,sqlite3,android,pyjnius
p4a.bootstrap = webview
p4a.port = 5391
android.permissions = INTERNET,ACCESS_NETWORK_STATE
android.api = 34
android.numeric_version = 2000000
android.minapi = 30
android.archs = arm64-v8a
android.res_xml = network_security_config.xml
android.allow_backup = False
