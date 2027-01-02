package com.nazel.downloader;

import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;

/**
 * Pure-Java media actions (share, open, play).
 *
 * Called from Python with plain Strings only, avoiding pyjnius Parcelable/CharSequence
 * proxy issues that caused "Uri jself=<LocalRef ...>" in the Android share sheet.
 */
public final class MediaActions {

    private MediaActions() {}

    public static boolean share(Context context, String uriString, String mime, String label) {
        if (context == null || uriString == null || uriString.isEmpty()) {
            return false;
        }
        Uri uri = Uri.parse(uriString);
        String type = (mime == null || mime.isEmpty()) ? "*/*" : mime;
        String title = (label == null || label.isEmpty()) ? "مشاركة الملف" : label;

        Intent send = new Intent(Intent.ACTION_SEND);
        send.setType(type);
        send.putExtra(Intent.EXTRA_STREAM, uri);
        send.putExtra(Intent.EXTRA_TITLE, title);
        send.setClipData(ClipData.newUri(context.getContentResolver(), title, uri));
        send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);

        Intent chooser = Intent.createChooser(send, "مشاركة الملف");
        chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        context.startActivity(chooser);
        return true;
    }

    public static boolean open(Context context, String uriString, String mime) {
        if (context == null || uriString == null || uriString.isEmpty()) {
            return false;
        }
        Uri uri = Uri.parse(uriString);
        String type = (mime == null || mime.isEmpty()) ? "*/*" : mime;

        Intent view = new Intent(Intent.ACTION_VIEW);
        view.setDataAndType(uri, type);
        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        view.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        PackageManager pm = context.getPackageManager();
        if (pm.resolveActivity(view, PackageManager.MATCH_DEFAULT_ONLY) == null) {
            return false;
        }
        context.startActivity(view);
        return true;
    }

    public static boolean play(Context context, String uriString, String mime, String title) {
        if (context == null || uriString == null || uriString.isEmpty()) {
            return false;
        }
        Uri uri = Uri.parse(uriString);
        String type = (mime == null || mime.isEmpty()) ? "*/*" : mime;

        Intent player = new Intent(context, PlayerActivity.class);
        player.setDataAndType(uri, type);
        player.putExtra(PlayerActivity.EXTRA_TITLE, title == null ? "" : title);
        player.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        player.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(player);
        return true;
    }
}
