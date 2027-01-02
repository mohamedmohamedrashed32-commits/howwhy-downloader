package com.nazel.downloader;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;

/**
 * The only route Android 11 and later allows for deleting a MediaStore row this
 * install does not own: the system asks the user, and the answer comes back here.
 *
 * <p>The row belongs to the install that created it, so a file published before a
 * reinstall cannot be deleted with ContentResolver.delete; it throws instead. The
 * system's confirmation is the permitted path, and its result is the only proof
 * the file is gone. That result is written to the app's private folder as
 * {@code delete-result-<record id>.txt}, which is where the rest of the app
 * already looks for answers from Java, so the record is dropped only on "ok".
 */
public final class DeleteActivity extends Activity {

    public static final String EXTRA_URI = "uri";
    public static final String EXTRA_ID = "id";
    private static final int REQUEST = 41;
    private static final java.util.regex.Pattern RECORD_ID =
            java.util.regex.Pattern.compile("[0-9a-f]{32}");

    private String recordId = "";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent intent = getIntent();
        String uri = intent == null ? null : intent.getStringExtra(EXTRA_URI);
        String id = intent == null ? null : intent.getStringExtra(EXTRA_ID);
        if (uri == null || uri.isEmpty() || id == null || !RECORD_ID.matcher(id).matches()) {
            finish();
            return;
        }
        recordId = id;
        // Recreated (rotation): the system dialog is already up, and its answer
        // comes to this instance, which only needed the id.
        if (state != null) {
            return;
        }
        ArrayList<Uri> uris = new ArrayList<Uri>();
        uris.add(Uri.parse(uri));
        try {
            PendingIntent request = MediaStore.createDeleteRequest(getContentResolver(), uris);
            startIntentSenderForResult(request.getIntentSender(), REQUEST, null, 0, 0, 0);
        } catch (Exception error) {
            writeResult("failed");
            finish();
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == REQUEST) {
            writeResult(result == RESULT_OK ? "ok" : "cancelled");
        }
        super.onActivityResult(request, result, data);
        finish();
    }

    /** The outcome goes where the app already looks: a file in its private folder. */
    private void writeResult(String outcome) {
        if (!RECORD_ID.matcher(recordId).matches()) {
            return;
        }
        File target = new File(getFilesDir(), "delete-result-" + recordId + ".txt");
        // Written beside the target and renamed into place: the app reads every
        // *.txt it finds, and a file that appears before its bytes do reads as
        // an empty answer and is consumed.
        File temp = new File(target.getAbsolutePath() + ".tmp");
        FileOutputStream out = null;
        try {
            out = new FileOutputStream(temp);
            out.write((outcome + "\n").getBytes("UTF-8"));
            out.getFD().sync();
            out.close();
            out = null;
            if (!temp.renameTo(target)) {
                temp.delete();
            }
        } catch (IOException ignored) {
            temp.delete();
        } finally {
            if (out != null) {
                try {
                    out.close();
                } catch (IOException ignored) {
                }
            }
        }
    }
}
