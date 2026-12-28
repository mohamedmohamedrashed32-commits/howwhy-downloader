[app]
title = Nazel
package.name = howwhydownloader
package.domain = com.howandwhy
source.dir = .
source.include_exts = py,html,css,js,json,txt,ttf,xml
version = 2.3
requirements = python3,sqlite3,android,pyjnius
p4a.bootstrap = webview
p4a.port = 5391
android.permissions = INTERNET,ACCESS_NETWORK_STATE
android.api = 34
android.numeric_version = 2003000
android.minapi = 30
android.archs = arm64-v8a
android.res_xml = network_security_config.xml
# locked to landscape: the diagnostic page is laid out for a wide, short screen
android.manifest.orientation = landscape
android.allow_backup = False
