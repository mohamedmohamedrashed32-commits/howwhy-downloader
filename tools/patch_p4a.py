"""Patch the p4a webview bootstrap in place, and fail loudly if a pattern moves.

    python tools/patch_p4a.py <p4a_dir>

Four changes, all deliberate and recorded in the design:
  1. WebViewLoader neither pings nor navigates. Python binds an ephemeral port
     and is the only thing that calls loadUrl, so no fixed port can be squatted.
  2. Back backgrounds the app: OnBackInvokedCallback on API 33+, onKeyDown below.
  3. History is cleared once the real page has loaded, so the boot URL with its
     token is not left in the back stack.
  4. The manifest template stops forcing usesCleartextTraffic="true" and points
     at the app's network security config instead, which permits cleartext for
     127.0.0.1 and localhost only. A blanket attribute would let the WebView
     load any http origin.
"""
import pathlib
import sys

LOADER = """package org.kivy.android;

public class WebViewLoader {
    // Patched: the loader does not ping and does not navigate. Python binds an
    // ephemeral port and calls PythonActivity.mWebView.loadUrl itself.
    public static void testConnection() {
    }
}
"""


def replace(path, old, new, label):
    text = path.read_text()
    if old not in text:
        raise SystemExit("patch anchor missing: %s (%s)" % (label, path))
    path.write_text(text.replace(old, new, 1))
    print("patched", label)


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__.strip())
    root = pathlib.Path(argv[1])
    loader = root / "pythonforandroid/bootstraps/webview/build/templates/WebViewLoader.tmpl.java"
    activity = root / "pythonforandroid/bootstraps/webview/build/src/main/java/org/kivy/android/PythonActivity.java"

    loader.write_text(LOADER)
    print("patched loader: no ping, no navigation")

    # back: register the platform callback where it exists
    replace(activity,
            "            setContentView(mLayout);\n",
            """            setContentView(mLayout);

            if (android.os.Build.VERSION.SDK_INT >= 33) {
                getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                        android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                        new android.window.OnBackInvokedCallback() {
                            @Override
                            public void onBackInvoked() {
                                moveTaskToBack(true);
                            }
                        });
            }
""",
            "back: OnBackInvokedCallback on API 33+")

    # back below 33: background instead of finishing
    replace(activity,
            """        if (keyCode == KeyEvent.KEYCODE_BACK) {
            // Go back if there is web page history behind,""",
            """        if (keyCode == KeyEvent.KEYCODE_BACK) {
            moveTaskToBack(true);
            return true;
        }
        if (false) {
            // Go back if there is web page history behind,""",
            "back: moveTaskToBack below API 33")

    # clear history once the real page has loaded
    replace(activity,
            """                        public void onPageFinished(WebView view, String url) {
                            CookieManager.getInstance().flush();
                        }""",
            """                        public void onPageFinished(WebView view, String url) {
                            CookieManager.getInstance().flush();
                            if (url != null && url.startsWith("http://127.0.0.1:")) {
                                view.clearHistory();
                            }
                        }""",
            "history cleared after the real page loads")

    # 4. no blanket cleartext: the network security config decides
    manifest = root / "pythonforandroid/bootstraps/webview/build/templates/AndroidManifest.tmpl.xml"
    text = manifest.read_text()
    if 'android:usesCleartextTraffic="true"' not in text:
        raise SystemExit("patch anchor missing: manifest cleartext attribute")
    text = text.replace('android:usesCleartextTraffic="true"',
                        'android:networkSecurityConfig="@xml/network_security_config"', 1)
    manifest.write_text(text)
    if "usesCleartextTraffic" in text:
        raise SystemExit("manifest still carries usesCleartextTraffic after patching")
    if 'android:networkSecurityConfig="@xml/network_security_config"' not in text:
        raise SystemExit("manifest does not point at the network security config")
    print("patched manifest: loopback-only cleartext through the security config")

    text = activity.read_text()
    for marker in ("OnBackInvokedCallback", "moveTaskToBack(true)", "clearHistory()"):
        if marker not in text:
            raise SystemExit("patch marker missing after patching: " + marker)
    print("all patches verified in the source")


if __name__ == "__main__":
    main(sys.argv)
