"""Patch the p4a webview bootstrap in place, and fail loudly if a pattern moves.

    python tools/patch_p4a.py <p4a_dir>

The bootstrap, activity and manifest changes are deliberate and recorded in the design:
  1. WebViewLoader neither pings nor navigates. Python binds an ephemeral port
     and is the only thing that calls loadUrl, so no fixed port can be squatted.
  2. Back navigates the in-page screen history, then backgrounds the app when
     there is no previous screen: OnBackInvokedCallback on API 33+, onKeyDown below.
  3. History is cleared once the real page has loaded, so the boot URL with its
     token is not left in the back stack.
  4. The activity forwards ACTION_SEND text to the service-private handoff file,
     including shares delivered while the activity is already alive.
  5. The manifest registers the text/plain share target and cancel receiver;
     buildozer.spec declares SYSTEM_ALERT_WINDOW for the planned overlay.
  6. The manifest template stops forcing usesCleartextTraffic="true" and points
     at the app's network security config instead, which permits cleartext for
     127.0.0.1 and localhost only. A blanket attribute would let the WebView
     load any http origin.
"""
import pathlib
import re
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


DOUBLED_QUOTE = re.compile(r'(?:\w""|""\w)')
OVERRIDE_PRIVATE = re.compile(r"@Override[ \t]*\r?\n[ \t]*private[ \t]")
ONNEWINTENT_DECL = re.compile(r"(?:public|protected|private)[ \t]+void[ \t]+onNewIntent[ \t]*\(")


def strip_java_noise(text):
    """Drop string literals, char literals and comments so structural checks see code only."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def validate_java(text, path):
    """Refuse to leave generated Java that cannot compile; the unit job then fails fast."""
    problems = []
    for match in DOUBLED_QUOTE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        snippet = text[max(0, match.start() - 40):match.end() + 40].strip()
        problems.append("doubled quote at line %d: %s" % (line, snippet))
    for match in OVERRIDE_PRIVATE.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        problems.append("@Override on a private method at line %d" % line)
    declarations = ONNEWINTENT_DECL.findall(text)
    if len(declarations) != 1:
        problems.append("expected exactly one onNewIntent declaration, found %d" % len(declarations))
    code = strip_java_noise(text)
    for opener, closer, name in (("{", "}", "braces"), ("(", ")", "parentheses")):
        depth = 0
        for ch in code:
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth < 0:
                    break
        if depth != 0:
            problems.append("%s do not balance (depth %d)" % (name, depth))
    if problems:
        raise SystemExit("generated Java failed validation (%s):\n  %s"
                         % (path.name, "\n  ".join(problems)))
    print("validated generated Java: no doubled quotes, no @Override on a private method, "
          "one onNewIntent, balanced braces and parentheses")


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
                                handleNazelBack();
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
            handleNazelBack();
            return true;
        }
        if (false) {
            // Go back if there is web page history behind,""",
            "back: WebView screen history below API 33")

    text = activity.read_text()
    back_method = """    private void handleNazelBack() {
        if (mWebView == null) {
            moveTaskToBack(true);
            return;
        }
        mWebView.evaluateJavascript("history.length > 1 ? 'back' : 'exit'",
                new android.webkit.ValueCallback<String>() {
                    @Override public void onReceiveValue(String value) {
                        if ("\\"back\\"".equals(value)) {
                            mWebView.evaluateJavascript("history.back()", null);
                        } else {
                            moveTaskToBack(true);
                        }
                    }
                });
    }

"""
    annotated = """    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {"""
    plain = "    public boolean onKeyDown(int keyCode, KeyEvent event) {"
    if annotated in text:
        text = text.replace(annotated, back_method + annotated, 1)
    elif plain in text:
        text = text.replace(plain, back_method + plain, 1)
    else:
        raise SystemExit("patch anchor missing: activity onKeyDown for the back handler")
    activity.write_text(text)
    print("patched back: shared history handler")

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

    # Forward shares delivered to an already-running activity to the service.
    # The webview template already declares onNewIntent for its listener list, so
    # the bridge goes inside that method when it exists: a second declaration does
    # not compile. It is inserted first in the body, before the template's early
    # return, so a share is still written when no listener is registered.
    text = activity.read_text()
    if "pending-share.txt" not in text:
        share_body = """        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && android.content.Intent.ACTION_SEND.equals(intent.getAction())) {
            CharSequence shared = intent.getCharSequenceExtra(android.content.Intent.EXTRA_TEXT);
            if (shared != null) {
                try (java.io.FileOutputStream out = new java.io.FileOutputStream(
                        new java.io.File(getFilesDir(), "pending-share.txt"), false)) {
                    out.write(shared.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
                    out.getFD().sync();
                } catch (Exception ignored) { }
                if (mWebView != null) {
                    mWebView.evaluateJavascript(
                            "fetch('/api/state', {cache:'no-store'}).catch(function(){});", null);
                }
            }
        }
"""
        existing = re.search(
            r"(?m)^[ \t]*(?:@Override[ \t]*\r?\n[ \t]*)?"
            r"(?:protected|public)[ \t]+void[ \t]+onNewIntent[ \t]*\([^)]*\)[ \t]*\{[ \t]*\r?\n",
            text)
        if existing:
            cut = existing.end()
            text = text[:cut] + share_body + text[cut:]
            print("patched activity: share bridge injected into the existing onNewIntent")
        else:
            share_bridge = """
    @Override
    protected void onNewIntent(android.content.Intent intent) {
""" + share_body + """    }

"""
            method_anchor = re.search(r"(?m)^\s*(?:@Override\s*)?\s*public boolean onKeyDown\s*\(", text)
            if not method_anchor:
                raise SystemExit("patch anchor missing: activity onKeyDown for onNewIntent")
            text = text[:method_anchor.start()] + share_bridge + text[method_anchor.start():]
            print("patched activity: incoming shares also reach an already-running process")
        activity.write_text(text)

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

    # Share target and notification-action receiver are additive manifest entries.
    if "android.intent.action.SEND" not in text:
        activity_match = re.search(r"<activity\b[^>]*>.*?</activity>", text, re.DOTALL)
        if not activity_match:
            raise SystemExit("patch anchor missing: main activity for ACTION_SEND")
        block = activity_match.group(0)
        share_filter = "\n            <intent-filter>\n                <action android:name=\"android.intent.action.SEND\" />\n                <category android:name=\"android.intent.category.DEFAULT\" />\n                <data android:mimeType=\"text/plain\" />\n            </intent-filter>\n        "
        block = block.replace("</activity>", share_filter + "</activity>")
        text = text[:activity_match.start()] + block + text[activity_match.end():]
    if "com.nazel.downloader.CancelDownloadReceiver" not in text:
        receiver = "\n        <receiver android:name=\"com.nazel.downloader.CancelDownloadReceiver\" android:exported=\"false\">\n            <intent-filter><action android:name=\"com.nazel.downloader.CANCEL_DOWNLOADS\" /></intent-filter>\n        </receiver>\n        "
        if "</application>" not in text:
            raise SystemExit("patch anchor missing: application closing tag")
        text = text.replace("</application>", receiver + "</application>", 1)
    manifest.write_text(text)
    for marker in ("android.intent.action.SEND", "CancelDownloadReceiver"):
        if marker not in text:
            raise SystemExit("manifest patch missing marker: " + marker)
    print("patched manifest: share target and notification cancel receiver")

    text = activity.read_text()
    for marker in ("OnBackInvokedCallback", "handleNazelBack()", "history.back()", "moveTaskToBack(true)", "clearHistory()", "pending-share.txt", "fetch('/api/state'"):
        if marker not in text:
            raise SystemExit("patch marker missing after patching: " + marker)
    validate_java(text, activity)
    print("all patches verified in the source")


if __name__ == "__main__":
    main(sys.argv)
