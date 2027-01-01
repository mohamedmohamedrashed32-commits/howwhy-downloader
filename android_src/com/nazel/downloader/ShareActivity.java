package com.nazel.downloader;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Translucent bottom sheet for a shared link. It shows the local /share page,
 * which asks the service for the qualities; choosing one starts the download and
 * the sheet closes. The main activity is never opened.
 */
public class ShareActivity extends Activity {
    private static final Pattern URL_IN_TEXT =
            Pattern.compile("https?://[^\\s<>\"']+", Pattern.CASE_INSENSITIVE);
    private static final int MAX_TRIES = 80;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private WebView webView;
    private View skeleton;
    private TextView statusText;
    private String sharedUrl = "";
    private boolean loading = false;
    private boolean loaded = false;
    private int tries = 0;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowManager.LayoutParams params = getWindow().getAttributes();
        params.gravity = Gravity.BOTTOM;
        params.dimAmount = 0.55f;
        params.width = ViewGroup.LayoutParams.MATCH_PARENT;
        params.height = ViewGroup.LayoutParams.WRAP_CONTENT;
        getWindow().setAttributes(params);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        setFinishOnTouchOutside(true);
        setContentView(buildLayout());
        sharedUrl = extract(getIntent());
        if (sharedUrl.isEmpty()) {
            finish();
            return;
        }
        startService();
        connect();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String next = extract(intent);
        if (next.isEmpty()) {
            return;
        }
        sharedUrl = next;
        loading = false;
        loaded = false;
        tries = 0;
        if (webView != null) {
            webView.setVisibility(View.GONE);
        }
        if (skeleton != null) {
            skeleton.setVisibility(View.VISIBLE);
        }
        connect();
    }

    private int sheetHeight() {
        DisplayMetrics metrics = new DisplayMetrics();
        getWindowManager().getDefaultDisplay().getMetrics(metrics);
        int height = (int) (metrics.heightPixels * 0.72);
        return Math.max(420, Math.min(height, metrics.heightPixels - 60));
    }

    private View buildLayout() {
        int height = sheetHeight();
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.TRANSPARENT);

        FrameLayout placeholder = new FrameLayout(this);
        placeholder.setBackgroundColor(0xFF0B0B0E);
        ProgressBar bar = new ProgressBar(this);
        FrameLayout.LayoutParams barParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        barParams.gravity = Gravity.CENTER_HORIZONTAL | Gravity.TOP;
        barParams.topMargin = 90;
        placeholder.addView(bar, barParams);
        TextView text = new TextView(this);
        text.setText("بيجيب الجودات...");
        text.setTextColor(0xFFF2F2F4);
        text.setTextSize(15);
        FrameLayout.LayoutParams textParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        textParams.gravity = Gravity.CENTER_HORIZONTAL | Gravity.TOP;
        textParams.topMargin = 40;
        placeholder.addView(text, textParams);
        root.addView(placeholder, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, height));
        skeleton = placeholder;
        statusText = text;

        WebView view = new WebView(this);
        view.setBackgroundColor(Color.TRANSPARENT);
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        view.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView source, String url) {
                if (url == null) {
                    return false;
                }
                if (url.startsWith("nazel://close")) {
                    finish();
                    return true;
                }
                if (url.startsWith("nazel://open")) {
                    String screen = "";
                    int at = url.indexOf("screen=");
                    if (at >= 0) {
                        screen = url.substring(at + 7);
                    }
                    openApp(screen);
                    finish();
                    return true;
                }
                return false;
            }

            @Override public void onPageFinished(WebView source, String url) {
                loaded = true;
                loading = false;
                if (skeleton != null) {
                    skeleton.setVisibility(View.GONE);
                }
                if (webView != null) {
                    webView.setVisibility(View.VISIBLE);
                }
            }

            @Override public void onReceivedError(WebView source, int code, String description,
                                                  String failingUrl) {
                // The page did not open: let the retry loop try again rather
                // than leaving the sheet on a raw connection error.
                loading = false;
            }

            @Override public void onReceivedError(WebView source,
                                                  android.webkit.WebResourceRequest request,
                                                  android.webkit.WebResourceError error) {
                // From API 23 the main frame's error arrives here instead of
                // the four-argument callback above.
                if (request == null || request.isForMainFrame()) {
                    loading = false;
                }
            }
        });
        view.setVisibility(View.GONE);
        root.addView(view, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, height));
        webView = view;
        return root;
    }

    private void connect() {
        int port = readPort();
        String token = readPrivate("session.token").trim();
        // port.txt outlives the process that wrote it, so the file is not proof
        // that anything is listening: ask the socket before loading the page,
        // and a page that fails to open is retried instead of ending the sheet.
        if (port > 0 && !token.isEmpty() && !loaded && !loading && listening(port)) {
            loading = true;
            String url = "http://127.0.0.1:" + port + "/share?t=" + token
                    + "&u=" + android.net.Uri.encode(sharedUrl);
            webView.loadUrl(url);
            return;
        }
        if (tries++ > MAX_TRIES) {
            giveUp();
            return;
        }
        handler.postDelayed(new Runnable() {
            @Override public void run() {
                connect();
            }
        }, 150);
    }

    /** True when something accepts a connection on that loopback port. */
    private boolean listening(int port) {
        java.net.Socket socket = new java.net.Socket();
        try {
            socket.connect(new java.net.InetSocketAddress("127.0.0.1", port), 250);
            return true;
        } catch (Exception notYet) {
            return false;
        } finally {
            try {
                socket.close();
            } catch (Exception ignored) {
                // Closing a socket that never opened cannot fail in a way we act on.
            }
        }
    }

    private void giveUp() {
        if (statusText != null) {
            statusText.setText("مقدرتش أوصل للتطبيق. افتح نازل وجرب تاني.");
        }
        handler.postDelayed(new Runnable() {
            @Override public void run() {
                finish();
            }
        }, 2500);
    }

    private int readPort() {
        try {
            String text = readPrivate("port.txt").trim();
            return text.isEmpty() ? 0 : Integer.parseInt(text);
        } catch (Exception error) {
            return 0;
        }
    }

    private String readPrivate(String name) {
        File file = new File(getFilesDir(), name);
        if (!file.isFile()) {
            return "";
        }
        try (FileInputStream stream = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int read;
            while ((read = stream.read(buffer)) > 0) {
                out.write(buffer, 0, read);
            }
            return out.toString("UTF-8");
        } catch (Exception error) {
            return "";
        }
    }

    private String extract(Intent intent) {
        if (intent == null || !Intent.ACTION_SEND.equals(intent.getAction())) {
            return "";
        }
        CharSequence shared = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        if (shared == null) {
            return "";
        }
        Matcher match = URL_IN_TEXT.matcher(shared.toString());
        return match.find() ? match.group(0) : "";
    }

    private void startService() {
        try {
            // ServiceNazel.start builds the intent PythonService needs. A bare
            // intent with setClassName reaches onStartCommand with no extras,
            // and PythonService reads them without a null check: sharing with the
            // app closed crashed there instead of starting the service.
            ServiceNazel.start(this, "");
        } catch (Exception error) {
            NazelLog.line("share sheet: service start failed: " + NazelLog.describe(error));
        }
    }

    private void openApp(String screen) {
        try {
            Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
            if (launch != null) {
                if (screen != null && !screen.isEmpty()) {
                    launch.putExtra("nazel_screen", screen);
                }
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(launch);
            }
        } catch (Exception error) {
            NazelLog.line("share sheet: open app failed: " + NazelLog.describe(error));
        }
    }
}
