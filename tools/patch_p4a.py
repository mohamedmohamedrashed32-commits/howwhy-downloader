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
  5. The manifest registers the text/plain share target and cancel receiver.
  6. The activity and WebView use an obsidian background before navigation.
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



def validate_java(text, path="generated PythonActivity.java"):
    """Fail the build before javac if generated activity source is malformed."""
    if re.search(r'(?:\w""|""\w)', text):
        raise SystemExit("generated Java contains a doubled quote sequence: %s" % path)
    if re.search(r"@Override\s+private\s+(?:final\s+)?[\w<>\[\].?]+\s+\w+\s*\(", text):
        raise SystemExit("generated Java has @Override on a private method: %s" % path)
    if len(re.findall(r"\b(?:public|protected)\s+void\s+onNewIntent\s*\(", text)) != 1:
        raise SystemExit("generated Java must declare onNewIntent exactly once (found %d): %s" % (len(re.findall(r"\b(?:public|protected)\s+void\s+onNewIntent\s*\(", text)), path))
    # Strip comments and string/char literals before delimiter validation.
    clean = re.sub(r'"(?:\\.|[^"\\])*"', "STRING", text)
    clean = re.sub(r"/\*.*?\*/|//[^\n]*", " ", clean, flags=re.S)
    clean = re.sub(r"'(?:\\.|[^'\\])*'", "CHAR", clean)
    for left, right in (("{", "}"), ("(", ")")):
        depth = 0
        for char in clean:
            if char == left:
                depth += 1
            elif char == right:
                depth -= 1
                if depth < 0:
                    raise SystemExit("generated Java delimiter imbalance: %s" % path)
        if depth:
            raise SystemExit("generated Java delimiter imbalance: %s" % path)
    return True


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__.strip())
    # The first frame is the app's own UI: regenerate the shell from ui/ so it
    # can never drift from what ships.
    import subprocess
    subprocess.run([sys.executable, "tools/make_boot.py"], check=True)
    root = pathlib.Path(argv[1])
    loader = root / "pythonforandroid/bootstraps/webview/build/templates/WebViewLoader.tmpl.java"
    activity = root / "pythonforandroid/bootstraps/webview/build/src/main/java/org/kivy/android/PythonActivity.java"

    loader.write_text(LOADER)
    print("patched loader: no ping, no navigation")

    # back: register the platform callback where it exists
    replace(activity,
            "            setContentView(mLayout);\n",
            """            getWindow().setBackgroundDrawable(
                    new android.graphics.drawable.ColorDrawable(0xFF09090B));
            if (mWebView != null) {
                mWebView.setBackgroundColor(0xFF09090B);
            }
            setContentView(mLayout);

            // First frame is the app's own shell, drawn from the APK before
            // Python is ready; Python replaces it as soon as the service answers.
            if (mWebView != null) {
                mWebView.getSettings().setAllowFileAccess(true);
                mWebView.loadUrl("file:///android_asset/nazel_boot.html");
            }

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
    annotated_anchor = "    @Override\n    public boolean onKeyDown(int keyCode, KeyEvent event) {"
    plain_anchor = "    public boolean onKeyDown(int keyCode, KeyEvent event) {"
    text = activity.read_text()
    if annotated_anchor in text:
        activity.write_text(text.replace(annotated_anchor, back_method + annotated_anchor, 1))
    elif plain_anchor in text:
        activity.write_text(text.replace(plain_anchor, back_method + plain_anchor, 1))
    else:
        raise SystemExit("patch anchor missing: activity onKeyDown for the back handler")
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
    # The webview template already declares onNewIntent, so the bridge goes inside
    # that method: a second declaration does not compile.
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
            activity.write_text(text)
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
            activity.write_text(text)
            print("patched activity: incoming shares also reach an already-running process")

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

    # Android 11 hides other apps unless the intents we resolve are declared;
    # without this every "is there a player?" check answered no.
    if "<queries>" not in text:
        queries = "<queries>" + "".join(
            '<intent><action android:name="android.intent.action.VIEW" />'
            '<data android:mimeType="%s" /></intent>' % mime
            for mime in ("video/*", "audio/*", "*/*")) + "</queries>\n    "
        anchor = re.search(r"<application[\s>]", text)
        if not anchor:
            raise SystemExit("patch anchor missing: application tag for queries")
        text = text[:anchor.start()] + queries + text[anchor.start():]

    # The share target is its own translucent activity: a link shared from any
    # app opens a bottom sheet over that app, never the main activity.
    if "com.nazel.downloader.ShareActivity" not in text:
        share_activity = (
            "\n        <activity android:name=\"com.nazel.downloader.ShareActivity\""
            " android:theme=\"@style/NazelShareTheme\" android:exported=\"true\""
            " android:launchMode=\"singleTop\" android:excludeFromRecents=\"true\""
            " android:noHistory=\"true\" android:taskAffinity=\"\">"
            "\n            <intent-filter>"
            "\n                <action android:name=\"android.intent.action.SEND\" />"
            "\n                <category android:name=\"android.intent.category.DEFAULT\" />"
            "\n                <data android:mimeType=\"text/plain\" />"
            "\n                <data android:mimeType=\"video/*\" />"
            "\n                <data android:mimeType=\"audio/*\" />"
            "\n            </intent-filter>"
            "\n        </activity>\n        ")
        if "</application>" not in text:
            raise SystemExit("patch anchor missing: application tag for ShareActivity")
        text = text.replace("</application>", share_activity + "</application>", 1)
    if "com.nazel.downloader.CancelDownloadReceiver" not in text:
        receiver = "\n        <receiver android:name=\"com.nazel.downloader.CancelDownloadReceiver\" android:exported=\"false\">\n            <intent-filter><action android:name=\"com.nazel.downloader.CANCEL_DOWNLOADS\" /></intent-filter>\n        </receiver>\n        "
        if "</application>" not in text:
            raise SystemExit("patch anchor missing: application closing tag")
        text = text.replace("</application>", receiver + "</application>", 1)
        # The platform player is a second activity: fullscreen, no title bar,
        # not exported, and it survives rotation without being recreated.
        player = ("\n        <activity android:name=\"com.nazel.downloader.PlayerActivity\""
                  " android:exported=\"false\""
                  " android:configChanges=\"orientation|screenSize|keyboardHidden\""
                  " android:theme=\"@android:style/Theme.Black.NoTitleBar.Fullscreen\" />\n        ")
        if "PlayerActivity" not in text:
            text = text.replace("</application>", player + "</application>", 1)
    # Deleting a row this install does not own needs the system's own
    # confirmation, and only an Activity can show it and hear the answer. Its own
    # check, not nested in the receiver's: a tree that already carries the
    # receiver would otherwise silently lose this activity.
    if "com.nazel.downloader.DeleteActivity" not in text:
        deleter = ("\n        <activity android:name=\"com.nazel.downloader.DeleteActivity\""
                   " android:exported=\"false\" android:noHistory=\"true\""
                   " android:theme=\"@android:style/Theme.Translucent.NoTitleBar\" />\n        ")
        if "</application>" not in text:
            raise SystemExit("patch anchor missing: application tag for DeleteActivity")
        text = text.replace("</application>", deleter + "</application>", 1)
    # Give the activity a dark window theme before Android creates the WebView.
    activity_tag = re.search(r"<activity\b(?:\{\{.*?\}\}|\{\%.*?\%\}|[^>{])*?>", text, re.DOTALL)
    if not activity_tag:
        raise SystemExit("patch anchor missing: activity theme")
    tag = activity_tag.group(0)
    if re.search(r"android:theme=\"[^\"]*\"", tag):
        themed = re.sub(r"android:theme=\"[^\"]*\"",
                        'android:theme="@style/NazelTheme"', tag, count=1)
    else:
        themed = tag[:-1] + ' android:theme="@style/NazelTheme">'
    text = text[:activity_tag.start()] + themed + text[activity_tag.end():]
    resource_dir = root / "pythonforandroid/bootstraps/webview/build/src/main/res/values"
    resource_dir.mkdir(parents=True, exist_ok=True)
    (resource_dir / "nazel_theme.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<resources><style name="NazelTheme" parent="@android:style/Theme.Material.Light.NoActionBar">'
        '<item name="android:windowBackground">#09090B</item>'
        '<item name="android:statusBarColor">#09090B</item>'
        '<item name="android:navigationBarColor">#09090B</item>'
        '<item name="android:windowLightStatusBar">false</item>'
        '</style>'
        '<style name="NazelShareTheme" parent="@android:style/Theme.Material.NoActionBar">'
        '<item name="android:windowIsTranslucent">true</item>'
        '<item name="android:windowBackground">@android:color/transparent</item>'
        '<item name="android:windowIsFloating">true</item>'
        '<item name="android:backgroundDimEnabled">true</item>'
        '<item name="android:windowNoTitle">true</item>'
        '<item name="android:windowCloseOnTouchOutside">true</item>'
        '<item name="android:colorBackgroundCacheHint">@null</item>'
        '<item name="android:windowContentOverlay">@null</item>'
        '<item name="android:statusBarColor">@android:color/transparent</item>'
        '<item name="android:navigationBarColor">@android:color/transparent</item>'
        '<item name="android:windowLightStatusBar">false</item>'
        '</style></resources>')
    manifest.write_text(text)
    for marker in ("android.intent.action.SEND", "CancelDownloadReceiver", "@style/NazelTheme",
                   "com.nazel.downloader.ShareActivity", "@style/NazelShareTheme"):
        if marker not in text:
            raise SystemExit("manifest patch missing marker: " + marker)
    print("patched manifest: share target, cancel receiver and the player activity")

    text = activity.read_text()
    for marker in ("OnBackInvokedCallback", "handleNazelBack()", "history.back()", "moveTaskToBack(true)", "clearHistory()", "pending-share.txt", "fetch('/api/state'", "android_asset/nazel_boot.html"):
        if marker not in text:
            raise SystemExit("patch marker missing after patching: " + marker)
    validate_java(text, str(activity))
    print("all patches verified in the source")
    bundle_js_runtime()


def bundle_js_runtime():
    """Compile the optional JS runtime and keep the spec line honest.

    The binary is optional: when it is missing, the spec must not ask buildozer
    for it, or the build breaks over an empty glob.
    """
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).with_name("build_quickjs.py")
    try:
        subprocess.run([sys.executable, str(script)], check=False, timeout=900)
    except Exception as error:
        print("quickjs: skipped (%r)" % (error,))
    spec = Path("buildozer.spec")
    if not spec.is_file():
        return
    text = spec.read_text(encoding="utf-8")
    line = "android.add_libs_arm64_v8a = libs/arm64-v8a/*.so\n"
    present = "android.add_libs_arm64_v8a" in text
    built = Path("libs/arm64-v8a/libqjs.so").is_file()
    if built and not present:
        spec.write_text(text.replace("[app]\n", "[app]\n" + line, 1), encoding="utf-8")
        print("patched spec: bundling the JS runtime")
    elif not built and present:
        spec.write_text("".join(l for l in text.splitlines(True) if "add_libs_arm64_v8a" not in l), encoding="utf-8")
        print("patched spec: no JS runtime to bundle")


if __name__ == "__main__":
    main(sys.argv)
