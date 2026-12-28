package com.nazel.downloader;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

/** Notification action bridge: Python consumes this command from filesDir. */
public final class CancelDownloadReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        if (intent == null || !"com.nazel.downloader.CANCEL_DOWNLOADS".equals(intent.getAction())) return;
        try (FileOutputStream out = new FileOutputStream(
                new java.io.File(context.getFilesDir(), "notification-command.txt"), false)) {
            out.write("cancel-all\n".getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
        } catch (Exception ignored) { }
        try {
            Intent service = new Intent();
            service.setClassName(context, context.getPackageName() + ".ServiceNazel");
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(service);
            else context.startService(service);
        } catch (Exception ignored) { }
    }
}
