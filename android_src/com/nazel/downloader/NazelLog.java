package com.nazel.downloader;

import android.content.Context;
import java.io.File;
import java.io.FileOutputStream;
import java.io.RandomAccessFile;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The Java side of nazel.log.
 *
 * <p>Python owns the log: it stamps every line the same way
 * ("YYYY-MM-DD HH:MM:SS [thread] text"), appends to filesDir/nazel.log under a
 * lock file, and rotates the file when it grows. Java only appends one line per
 * event, in that same shape, so an exported report shows where the Java side
 * failed instead of leaving the error in logcat only.
 *
 * <p>No rotation here on purpose: renaming the log under Python's feet would be
 * a second process moving the file Python holds open. Python's next write does
 * the rotation; a few extra lines past the cap between rotations are harmless,
 * and a line that lands in nazel.log.1 is still in the report, which reads both
 * generations.
 *
 * <p>Java's FileLock and Python's flock do not see each other on Linux, so the
 * lock only orders the two Java processes. Ordering against Python comes from
 * the other half: every line is one small append on a file opened O_APPEND,
 * which the kernel does not split, and Java never renames the file.
 *
 * <p>The context comes from p4a's own statics (mService in the service process,
 * mActivity in the activity process), the same pair android.py reads in init(),
 * so binding needs no call and no bridge between the two processes. When both
 * are null - a receiver in a fresh process - the line goes to logcat only.
 */
public final class NazelLog {
    private static final Object GUARD = new Object();
    // The same pair logs.py redacts with: the query goes, a video id stays.
    private static final Pattern URL_QUERY =
            Pattern.compile("(https?://[^\\s?]+)\\?\\S+", Pattern.CASE_INSENSITIVE);
    private static final Pattern VIDEO_ID =
            Pattern.compile("[?&]v=([A-Za-z0-9_-]{6,20})(?![A-Za-z0-9_-])");

    private NazelLog() { }

    /** One line in logcat and, when this process knows the app, in nazel.log. */
    public static void line(String text) {
        if (text == null) {
            return;
        }
        String clean = redact(text).replaceAll("[\\r\\n]+", " ").trim();
        android.util.Log.i("nazel", clean);
        Context owner = org.kivy.android.PythonService.mService;
        if (owner == null) {
            owner = org.kivy.android.PythonActivity.mActivity;
        }
        if (owner == null) {
            return;
        }
        String stamp = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date());
        String who = Thread.currentThread().getName();
        if (who == null) {
            who = "";
        }
        if (who.length() > 16) {
            who = who.substring(0, 16);
        }
        String line = stamp + " [" + who + "] " + clean + "\n";
        try {
            synchronized (GUARD) {
                RandomAccessFile lock = null;
                FileLock held = null;
                try {
                    File folder = owner.getFilesDir();
                    lock = new RandomAccessFile(new File(folder, "nazel.log.lock"), "rw");
                    held = lock.getChannel().lock();
                    FileOutputStream out = new FileOutputStream(new File(folder, "nazel.log"), true);
                    try {
                        out.write(line.getBytes(StandardCharsets.UTF_8));
                        out.flush();
                    } finally {
                        out.close();
                    }
                } finally {
                    if (held != null) {
                        try { held.release(); } catch (Exception ignored) { }
                    }
                    if (lock != null) {
                        try { lock.close(); } catch (Exception ignored) { }
                    }
                }
            }
        } catch (Exception ignored) {
            // Logging must never break the action it is reporting.
        }
    }

    /** The query string of every URL goes; a video id names what failed. */
    static String redact(String text) {
        Matcher match = URL_QUERY.matcher(text);
        StringBuffer out = new StringBuffer();
        while (match.find()) {
            Matcher id = VIDEO_ID.matcher(match.group(0));
            String keep = id.find() ? "?v=" + id.group(1) : "?\u2026";
            match.appendReplacement(out, Matcher.quoteReplacement(match.group(1) + keep));
        }
        match.appendTail(out);
        return out.toString();
    }

    /** The same text NativeDownloader.describe builds, for any Throwable. */
    public static String describe(Throwable failure) {
        String message = failure.getMessage();
        String name = failure.getClass().getSimpleName();
        return message == null || message.isEmpty() ? name : name + ": " + message;
    }
}
