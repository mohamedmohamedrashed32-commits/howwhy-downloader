package com.nazel.downloader;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.regex.Pattern;

/** Notification action bridge: Python consumes this command from filesDir. */
public final class CancelDownloadReceiver extends BroadcastReceiver {
    public static final String JOB_ACTION = "com.nazel.downloader.JOB_ACTION";
    private static final Pattern JOB_ID = Pattern.compile("[0-9a-f]{32}");

    @Override public void onReceive(Context context, Intent intent) {
        if (intent == null) return;
        String command = null;
        String action = intent.getAction();
        if ("com.nazel.downloader.CANCEL_DOWNLOADS".equals(action)) {
            command = "cancel-all\n";
        } else if (JOB_ACTION.equals(action)) {
            String job = intent.getStringExtra("job_id");
            String verb = intent.getStringExtra("command");
            if (job != null && verb != null && JOB_ID.matcher(job).matches()
                    && ("pause".equals(verb) || "resume".equals(verb) || "cancel".equals(verb))) {
                command = verb + ":" + job + "\n";
            }
        }
        if (command == null) return;
        // One file per press: two quick taps must not overwrite each other while
        // the service is draining the folder.
        File commands = new File(context.getFilesDir(),
                "notification-command-" + System.currentTimeMillis() + ".txt");
        try (FileOutputStream out = new FileOutputStream(commands, false)) {
            out.write(command.getBytes(StandardCharsets.UTF_8));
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
