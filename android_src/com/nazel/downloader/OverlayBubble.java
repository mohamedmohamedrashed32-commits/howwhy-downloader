package com.nazel.downloader;

import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.TextView;

/** A tiny service-owned shortcut bubble. All window operations run on main. */
public final class OverlayBubble {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static TextView view;
    private static WindowManager manager;
    private static Context appContext;

    private OverlayBubble() { }

    public static void show(Context context) {
        if (context == null) return;
        final Context app = context.getApplicationContext();
        MAIN.post(() -> {
            try {
                if (view != null && view.isAttachedToWindow()) return;
                appContext = app;
                manager = (WindowManager) app.getSystemService(Context.WINDOW_SERVICE);
                if (manager == null) return;
                TextView bubble = new TextView(app);
                bubble.setText("N");
                bubble.setTextColor(Color.rgb(9, 9, 11));
                bubble.setTextSize(18f);
                bubble.setGravity(Gravity.CENTER);
                bubble.setElevation(12f);
                bubble.setBackground(makeBackground(app));
                bubble.setContentDescription("فتح نازل");
                bubble.setOnClickListener(v -> launchApp());
                WindowManager.LayoutParams params = new WindowManager.LayoutParams(
                    dp(app, 54), dp(app, 54),
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE |
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT);
                params.gravity = Gravity.TOP | Gravity.END;
                params.x = dp(app, 12);
                params.y = dp(app, 160);
                manager.addView(bubble, params);
                view = bubble;
            } catch (Exception ignored) { }
        });
    }

    public static void hide(Context context) {
        MAIN.post(() -> {
            try {
                if (view != null && manager != null && view.isAttachedToWindow()) {
                    manager.removeView(view);
                }
            } catch (Exception ignored) { }
            view = null;
            manager = null;
            appContext = null;
        });
    }

    private static GradientDrawable makeBackground(Context context) {
        GradientDrawable shape = new GradientDrawable();
        shape.setShape(GradientDrawable.OVAL);
        shape.setColor(Color.rgb(245, 245, 247));
        shape.setStroke(dp(context, 1), Color.argb(90, 255, 255, 255));
        return shape;
    }

    private static int dp(Context context, int value) {
        return Math.round(value * context.getResources().getDisplayMetrics().density);
    }

    private static void launchApp() {
        try {
            if (appContext == null) return;
            Intent launch = appContext.getPackageManager().getLaunchIntentForPackage(
                appContext.getPackageName());
            if (launch != null) {
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
                appContext.startActivity(launch);
            }
        } catch (Exception ignored) { }
    }
}
