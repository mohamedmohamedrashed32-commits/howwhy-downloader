package com.nazel.downloader;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Looper;
import android.os.MessageQueue;
import android.os.PowerManager;
import android.provider.Settings;

/**
 * Helpers for reliable background downloads and faster perceived app launch.
 */
public final class BatteryHelper {

    private BatteryHelper() {
    }

    /** Returns true when the app is already exempt from Doze battery optimizations. */
    public static boolean isIgnoringBatteryOptimizations(Context context) {
        if (context == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            return true;
        }
        PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
        if (pm == null) {
            return false;
        }
        return pm.isIgnoringBatteryOptimizations(context.getPackageName());
    }

    /** Prompt the user once to exempt Nazel from background battery killing. */
    public static boolean requestIgnoreBatteryOptimizations(Activity activity) {
        if (activity == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            return false;
        }
        if (isIgnoringBatteryOptimizations(activity)) {
            return true;
        }
        try {
            Intent intent = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            intent.setData(Uri.parse("package:" + activity.getPackageName()));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            activity.startActivity(intent);
            return true;
        } catch (Exception ignored) {
            return false;
        }
    }

    /**
     * Defer non-critical startup work until the main thread finishes rendering
     * the first frame, keeping launch snappy.
     */
    public static void runWhenIdle(final Runnable work) {
        if (work == null) {
            return;
        }
        Looper.myQueue().addIdleHandler(new MessageQueue.IdleHandler() {
            @Override
            public boolean queueIdle() {
                work.run();
                return false;
            }
        });
    }
}
