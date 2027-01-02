package com.nazel.downloader;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.net.Uri;
import android.provider.MediaStore;

/**
 * Typed access to IS_PENDING: Python cannot hand ContentValues a boxed Integer,
 * so the one column that needs it is set from here.
 */
public final class MediaPublisher {
    public int setPending(ContentResolver resolver, Uri uri, boolean pending) {
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.IS_PENDING, pending ? 1 : 0);
        return resolver.update(uri, values, null, null);
    }
}
