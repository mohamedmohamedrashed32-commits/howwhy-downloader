package com.nazel.downloader;

import java.io.File;
import java.io.RandomAccessFile;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Native byte transfer for the download queue.
 *
 * Python asks for one URL, this class moves the bytes with the platform's own
 * HTTP stack: a ranged resume when a partial file exists, and up to four
 * parallel range connections for a large file. Python only polls counters, so
 * nothing in the transfer pays the bridge cost per chunk.
 *
 * Errors are kept as text (never thrown across the bridge) so the caller can
 * show the real cause in the row.
 */
public class NativeDownloader {
    private static final int BUFFER = 128 * 1024;
    private static final long PARALLEL_FROM = 2L * 1024 * 1024;
    private static final int MAX_THREADS = 4;

    private final AtomicLong done = new AtomicLong(0);
    private volatile long total = -1;
    private volatile String error = "";
    private volatile boolean cancel = false;
    private volatile boolean paused = false;
    private volatile boolean running = false;
    private Thread[] workers = new Thread[0];

    public long bytes() { return done.get(); }
    public long total() { return total; }
    public String error() { return error; }
    public boolean running() { return running; }
    public void pause() { paused = true; }
    public void resume() { paused = false; }
    public void cancel() { cancel = true; }

    /** Blocking: returns when the file is complete, paused out, or failed. */
    public boolean start(String url, String path, String userAgent, String referer) {
        cancel = false;
        paused = false;
        error = "";
        done.set(0);
        total = -1;
        running = true;
        File target = new File(path);
        File part = new File(path + ".part");
        try {
            long existing = part.isFile() ? part.length() : 0;
            long length = contentLength(url, userAgent, referer);
            if (length <= 0 && existing > 0) {
                existing = 0;
            }
            total = length;
            if (length > PARALLEL_FROM && supportsRanges(url, userAgent, referer)) {
                downloadParallel(url, part, length, userAgent, referer);
            } else {
                downloadSingle(url, part, existing, userAgent, referer);
            }
            if (cancel) {
                return false;
            }
            if (paused) {
                return false;
            }
            if (part.length() != (total > 0 ? total : part.length())) {
                error = "الملف مانزلش كامل";
                return false;
            }
            if (target.exists() && !target.delete()) {
                error = "مش قادر أستبدل الملف القديم";
                return false;
            }
            if (!part.renameTo(target)) {
                error = "مش قادر أحفظ الملف النهائي";
                return false;
            }
            done.set(target.length());
            return true;
        } catch (Exception failure) {
            error = describe(failure);
            return false;
        } finally {
            running = false;
        }
    }

    private String describe(Exception failure) {
        String message = failure.getMessage();
        String name = failure.getClass().getSimpleName();
        return message == null || message.isEmpty() ? name : name + ": " + message;
    }

    private long contentLength(String url, String userAgent, String referer) {
        HttpURLConnection connection = null;
        try {
            connection = open(url, userAgent, referer);
            connection.setRequestMethod("HEAD");
            int code = connection.getResponseCode();
            if (code >= 400) {
                return -1;
            }
            return connection.getContentLengthLong();
        } catch (Exception ignored) {
            return -1;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private boolean supportsRanges(String url, String userAgent, String referer) {
        HttpURLConnection connection = null;
        try {
            connection = open(url, userAgent, referer);
            connection.setRequestProperty("Range", "bytes=0-0");
            return connection.getResponseCode() == 206;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private HttpURLConnection open(String url, String userAgent, String referer) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(20000);
        connection.setReadTimeout(30000);
        connection.setInstanceFollowRedirects(true);
        connection.setRequestProperty("User-Agent", userAgent == null ? "Nazel" : userAgent);
        connection.setRequestProperty("Accept-Encoding", "identity");
        if (referer != null && !referer.isEmpty()) {
            connection.setRequestProperty("Referer", referer);
        }
        return connection;
    }

    private void downloadSingle(String url, File part, long existing, String userAgent, String referer)
            throws Exception {
        HttpURLConnection connection = null;
        try {
            connection = open(url, userAgent, referer);
            if (existing > 0) {
                connection.setRequestProperty("Range", "bytes=" + existing + "-");
            }
            int code = connection.getResponseCode();
            boolean resumed = existing > 0 && code == 206;
            if (code >= 400) {
                throw new java.io.IOException("HTTP " + code);
            }
            if (!resumed) {
                existing = 0;
            }
            done.set(existing);
            RandomAccessFile file = new RandomAccessFile(part, "rw");
            try {
                file.seek(existing);
                java.io.InputStream stream = connection.getInputStream();
                byte[] buffer = new byte[BUFFER];
                int read;
                while ((read = stream.read(buffer)) > 0) {
                    if (cancel) {
                        return;
                    }
                    while (paused && !cancel) {
                        Thread.sleep(150);
                    }
                    file.write(buffer, 0, read);
                    done.addAndGet(read);
                }
            } finally {
                file.close();
            }
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private void downloadParallel(String url, File part, long length, String userAgent, String referer)
            throws Exception {
        int threads = MAX_THREADS;
        long chunk = length / threads;
        RandomAccessFile file = new RandomAccessFile(part, "rw");
        file.setLength(length);
        file.close();
        List<Thread> pool = new ArrayList<Thread>();
        final String[] failures = new String[threads];
        for (int index = 0; index < threads; index++) {
            final int slot = index;
            final long start = index * chunk;
            final long end = (index == threads - 1) ? length - 1 : (start + chunk - 1);
            Thread worker = new Thread(new Runnable() {
                public void run() {
                    try {
                        copyRange(url, part, start, end, userAgent, referer);
                    } catch (Exception failure) {
                        failures[slot] = describe(failure);
                    }
                }
            });
            pool.add(worker);
            worker.start();
        }
        workers = pool.toArray(new Thread[0]);
        for (Thread worker : pool) {
            worker.join();
        }
        for (String failure : failures) {
            if (failure != null && !failure.isEmpty()) {
                throw new java.io.IOException(failure);
            }
        }
    }

    private void copyRange(String url, File part, long start, long end,
                           String userAgent, String referer) throws Exception {
        HttpURLConnection connection = null;
        RandomAccessFile file = null;
        try {
            connection = open(url, userAgent, referer);
            connection.setRequestProperty("Range", "bytes=" + start + "-" + end);
            int code = connection.getResponseCode();
            if (code != 206 && code != 200) {
                throw new java.io.IOException("HTTP " + code);
            }
            file = new RandomAccessFile(part, "rw");
            file.seek(start);
            java.io.InputStream stream = connection.getInputStream();
            byte[] buffer = new byte[BUFFER];
            long position = start;
            int read;
            while (position <= end && (read = stream.read(buffer)) > 0) {
                if (cancel) {
                    return;
                }
                while (paused && !cancel) {
                    Thread.sleep(150);
                }
                int allowed = (int) Math.min(read, end - position + 1);
                file.write(buffer, 0, allowed);
                position += allowed;
                done.addAndGet(allowed);
            }
        } finally {
            if (file != null) {
                file.close();
            }
            if (connection != null) {
                connection.disconnect();
            }
        }
    }
}
