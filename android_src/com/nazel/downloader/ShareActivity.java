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
    private boolean hadError = false;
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
        handleIntent(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
    }

    private void handleIntent(Intent intent) {
        String next = extract(intent);
        if (!next.isEmpty()) {
            showLink(next);
            return;
        }
        android.net.Uri streamUri = extractStream(intent);
        if (streamUri != null) {
            saveSharedStream(streamUri, intent == null ? null : intent.getType());
            return;
        }
        if (sharedUrl.isEmpty()) {
            finish();
        }
    }

    /** Start the sheet over for a new link, dropping any retry still queued. */
    private void showLink(String link) {
        handler.removeCallbacksAndMessages(null);
        sharedUrl = link;
        loading = false;
        loaded = false;
        hadError = false;
        tries = 0;
        if (statusText != null) {
            statusText.setText("بيجيب الجودات...");
        }
        if (webView != null) {
            webView.setVisibility(View.GONE);
        }
        if (skeleton != null) {
            skeleton.setVisibility(View.VISIBLE);
        }
        startService();
        connect();
    }

    @Override protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (webView != null) {
            try {
                webView.stopLoading();
                webView.destroy();
            } catch (Exception ignored) {
                // tearing down
            }
            webView = null;
        }
        super.onDestroy();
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
                loading = false;
                if (hadError) {
                    // Android calls onPageFinished right after onReceivedError;
                    // retry instead of revealing an error page.
                    if (tries++ <= MAX_TRIES) {
                        handler.postDelayed(new Runnable() {
                            @Override public void run() {
                                connect();
                            }
                        }, 150);
                    } else {
                        giveUp();
                    }
                    return;
                }
                loaded = true;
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
                hadError = true;
                loading = false;
            }

            @Override public void onReceivedError(WebView source,
                                                  android.webkit.WebResourceRequest request,
                                                  android.webkit.WebResourceError error) {
                // From API 23 the main frame's error arrives here instead of
                // the four-argument callback above.
                if (request == null || request.isForMainFrame()) {
                    hadError = true;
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
        // readPort() already refuses a stale port; a page that fails to open is
        // retried instead of ending the sheet on a raw error.
        if (port > 0 && !token.isEmpty() && !loaded && !loading) {
            loading = true;
            hadError = false;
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
            File file = new File(getFilesDir(), "port.txt");
            // The file outlives the service that wrote it, so the number alone
            // is not proof of life: the service touches it four times a second,
            // and only a file touched in the last few seconds is worth dialing.
            // Reading a timestamp, not connecting: a socket here would be
            // network work on the main thread.
            if (System.currentTimeMillis() - file.lastModified() > 5000) {
                return 0;
            }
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

    private android.net.Uri extractStream(Intent intent) {
        if (intent == null || !Intent.ACTION_SEND.equals(intent.getAction())) {
            return null;
        }
        android.net.Uri stream = intent.getParcelableExtra(Intent.EXTRA_STREAM);
        if (stream == null) {
            stream = intent.getData();
        }
        return stream;
    }

    private void saveSharedStream(final android.net.Uri uri, final String rawMime) {
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        if ("http".equals(scheme) || "https".equals(scheme)) {
            showLink(uri.toString());
            return;
        }
        if (statusText != null) {
            statusText.setText("جاري حفظ الملف في التنزيلات...");
        }
        new Thread(new Runnable() {
            @Override public void run() {
                String message = "تم حفظ الملف في التنزيلات.";
                try {
                    String mime = (rawMime == null || rawMime.isEmpty())
                            ? getContentResolver().getType(uri) : rawMime;
                    if (mime == null || mime.isEmpty()) {
                        mime = "video/mp4";
                    }
                    String sub = mime.startsWith("audio/") ? "Audio" : "Video";
                    String name = queryDisplayName(uri);
                    if (name == null || name.isEmpty()) {
                        String ext = android.webkit.MimeTypeMap.getSingleton()
                                .getExtensionFromMimeType(mime);
                        name = "nazel-shared-" + System.currentTimeMillis()
                                + (ext != null && !ext.isEmpty() ? "." + ext : "");
                    }
                    android.content.ContentValues values = new android.content.ContentValues();
                    values.put(android.provider.MediaStore.Downloads.DISPLAY_NAME, name);
                    values.put(android.provider.MediaStore.Downloads.MIME_TYPE, mime);
                    values.put(android.provider.MediaStore.Downloads.RELATIVE_PATH,
                            "Download/" + downloadFolder() + "/" + sub + "/");
                    values.put(android.provider.MediaStore.Downloads.IS_PENDING, 1);
                    android.content.ContentResolver resolver = getContentResolver();
                    android.net.Uri target = resolver.insert(
                            android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                    if (target == null) {
                        throw new java.io.IOException("MediaStore insert returned null");
                    }
                    long written = 0L;
                    try {
                        try (java.io.InputStream in = resolver.openInputStream(uri);
                             java.io.OutputStream out = resolver.openOutputStream(target)) {
                            if (in == null || out == null) {
                                throw new java.io.IOException("Could not open shared stream");
                            }
                            byte[] buffer = new byte[64 * 1024];
                            int read;
                            while ((read = in.read(buffer)) > 0) {
                                out.write(buffer, 0, read);
                                written += read;
                            }
                            out.flush();
                        }
                        if (written <= 0L) {
                            throw new java.io.IOException("Shared file is empty");
                        }
                        android.content.ContentValues done = new android.content.ContentValues();
                        done.put(android.provider.MediaStore.Downloads.IS_PENDING, 0);
                        resolver.update(target, done, null, null);
                    } catch (Exception copyError) {
                        resolver.delete(target, null, null);
                        throw copyError;
                    }
                } catch (Exception error) {
                    NazelLog.line("share sheet: stream save failed: " + NazelLog.describe(error));
                    message = "مقدرتش أحفظ الملف المشترك.";
                }
                final String finalMessage = message;
                handler.post(new Runnable() {
                    @Override public void run() {
                        if (statusText != null) {
                            statusText.setText(finalMessage);
                        }
                        handler.postDelayed(new Runnable() {
                            @Override public void run() {
                                finish();
                            }
                        }, 1800);
                    }
                });
            }
        }, "nazel-share-save").start();
    }

    /** The folder chosen in settings, checked the way settings.py checks it. */
    private String downloadFolder() {
        try {
            String value = new org.json.JSONObject(readPrivate("settings.json"))
                    .optString("download_folder", "Nazel");
            StringBuilder clean = new StringBuilder();
            for (String part : value.replace('\\', '/').split("/")) {
                part = part.trim();
                if (part.isEmpty()) {
                    continue;
                }
                if (part.equals(".") || part.equals("..") || part.matches(".*[<>:\"|?*\\x00-\\x1f].*")) {
                    return "Nazel";
                }
                if (clean.length() > 0) {
                    clean.append('/');
                }
                clean.append(part);
            }
            return clean.length() == 0 ? "Nazel" : clean.toString();
        } catch (Exception error) {
            return "Nazel";
        }
    }

    private String queryDisplayName(android.net.Uri uri) {
        android.database.Cursor cursor = null;
        try {
            cursor = getContentResolver().query(uri,
                    new String[] { android.provider.OpenableColumns.DISPLAY_NAME },
                    null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                return cursor.getString(0);
            }
        } catch (Exception ignored) {
            // fall back to generated name
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        return "";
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
