# Pinned debug signing key

`debug.keystore` is the debug key this app is signed with, kept in the repo so
every build carries the same certificate and a new version installs straight
over the previous one instead of demanding an uninstall first.

It is a debug key for this app only. It is not a Play Store or release key, it
is not secret in any meaningful sense, and it must never be used for anything
other than signing How & Why Downloader builds.

- alias: `androiddebugkey`
- store password: `android`
- key password: `android`
- certificate SHA-256: `EF:E3:DD:11:D5:2C:F4:A7:4C:E0:81:99:3D:FD:9D:B4:CB:3C:5C:C4:B2:97:2F:1B:79:7E:97:BB:A7:AC:51:64`

The workflow signs the slimmed APK with it after `zipalign`.

**Not for production.** This key is public, so anyone can sign an "update" with
it. CI signs with a private key instead when these repository secrets exist:
`NAZEL_KEYSTORE_B64`, `NAZEL_KEYSTORE_PASSWORD`, `NAZEL_KEY_ALIAS`,
`NAZEL_KEY_PASSWORD`. Android will not update an install across a key change:
uninstall once when switching.
