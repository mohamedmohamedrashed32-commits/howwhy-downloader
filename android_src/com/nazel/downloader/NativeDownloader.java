package com.nazel.downloader;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.File;
import java.io.FileReader;
import java.io.FileWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * Segmented native byte transfer.
 *
 * <p>The file is split into up to four byte ranges and each range is fetched by
 * its own connection straight into its offset inside one preallocated
 * {@code <target>.part} file, so nothing is ever concatenated at the end. Each
 * segment's progress is checkpointed to {@code <target>.part.state} while it
 * runs and again when the transfer stops, so a pause, a dropped connection or a
 * force-stop resumes every segment from where that segment stopped instead of
 * starting the file over.
 *
 * <p>Python only watches {@link #bytes()} and {@link #total()} twice a second,
 * so the transfer never crosses the bridge per chunk.
 */
public final class NativeDownloader {

    private static final int MAX_SEGMENTS = 4;
    // aria2's own floor: a split below this is not worth a connection.
    private static final long MIN_SEGMENT_BYTES = 8L << 20;
    private static final long CHECKPOINT_MS = 800L;
    private static final long GROW_INTERVAL_MS = 2000L;
    private static final double GROWTH_THRESHOLD = 1.10;
    private static final int TIMEOUT_MS = 20000;
    private static final int BUFFER_BYTES = 64 * 1024;
    private static final int ATTEMPTS = 3;
    private static final int MAX_REDIRECTS = 5;
    private static final String STATE_VERSION = "nazel-segments-2";
    private static final String OLD_STATE_VERSION = "nazel-segments-1";
    private static final java.util.regex.Pattern CONTENT_RANGE =
            java.util.regex.Pattern.compile("bytes\\s+(\\d+)-(\\d+)/(\\d+|\\*)",
                                            java.util.regex.Pattern.CASE_INSENSITIVE);

    private final java.util.concurrent.atomic.AtomicLong downloaded =
            new java.util.concurrent.atomic.AtomicLong(0L);
    private volatile long total = -1L;
    private volatile String error = "";
    private volatile boolean pauseRequested = false;
    // One per segment worker: a cancel has to drop all of them, and the first
    // worker to finish must not clear the handle the others are still using.
    private final java.util.Set<HttpURLConnection> live =
            java.util.Collections.newSetFromMap(
                    new java.util.concurrent.ConcurrentHashMap<HttpURLConnection, Boolean>());
    private volatile boolean cancelRequested = false;
    private volatile boolean running = false;

    private final List<Segment> segments = new ArrayList<Segment>();
    private File partFile;
    private File stateFile;
    private String url = "";
    private String userAgent = "";
    private String referer = "";
    private String cookie = "";
    private String tag = "";
    private boolean ranged = false;

    /** Bytes on disk across every segment. */
    public long bytes() {
        return downloaded.get();
    }

    /** Total size in bytes, or -1 when the server did not say. */
    public long total() {
        return total;
    }

    /** The last failure as text; empty while it is fine. */
    public String error() {
        return error;
    }

    public boolean running() {
        return running;
    }

    public void pause() {
        pauseRequested = true;
    }

    public void resume() {
        pauseRequested = false;
    }

    public void cancel() {
        cancelRequested = true;
        pauseRequested = false;
        // Without this the cancel waits for the transfer: the flag is only read
        // between reads, and a stalled connection never gives one. Every worker
        // holds its own connection, so every one of them has to be dropped.
        for (HttpURLConnection open : new java.util.ArrayList<HttpURLConnection>(live)) {
            try {
                open.disconnect();
            } catch (Exception ignored) {
                // nothing to do: the flag above is still read on the next tick
            }
        }
    }

    /** One byte range of the file and how much of it is already on disk. */
    private static final class Segment {
        final long start;
        // Volatile: the grower carves a new range off the tail of a running
        // segment, and the worker has to see the shorter end and stop there.
        volatile long end;
        volatile long done;
        volatile String failure = "";

        Segment(long start, long end, long done) {
            this.start = start;
            this.end = end;
            this.done = done;
        }

        long length() {
            return end < 0 ? -1L : (end - start + 1L);
        }

        boolean complete() {
            return end >= 0 && done >= length();
        }
    }

    /**
     * Download {@code url} into {@code path}, resuming what is already on disk.
     *
     * @return true only when the whole file is on disk under {@code path}.
     */
    public boolean start(String url, String path, String userAgent, String referer) {
        return start(url, path, userAgent, referer, "", "");
    }

    /**
     * Same transfer, with the segment state kept at {@code statePath} instead of
     * next to the partial file, so the job store owns it and a cleanup of the
     * job folder cannot lose the resume information.
     */
    public boolean start(String url, String path, String userAgent, String referer,
                         String statePath) {
        return start(url, path, userAgent, referer, "", statePath);
    }

    /**
     * The same transfer, with the page's cookies: a host that only serves a
     * logged-in visitor answers 403 without them, and the page that chose the
     * quality had them all along.
     */
    public boolean start(String url, String path, String userAgent, String referer,
                         String cookie, String statePath) {
        if (running) {
            fail("التحميل شغال بالفعل");
            return false;
        }
        running = true;
        downloaded.set(0L);
        total = -1L;
        error = "";
        pauseRequested = false;
        cancelRequested = false;
        this.url = url == null ? "" : url;
        this.userAgent = userAgent == null ? "" : userAgent;
        this.referer = referer == null ? "" : referer;
        this.cookie = cookie == null ? "" : cookie;
        partFile = new File(path + ".part");
        stateFile = (statePath == null || statePath.isEmpty())
                ? new File(path + ".part.state") : new File(statePath);
        segments.clear();

        try {
            Probe probe = probe();
            total = probe.total;
            tag = probe.tag;
            ranged = probe.ranged;
            List<Segment> saved = loadState(probe);
            if (saved != null) {
                segments.addAll(saved);
            } else {
                // Nothing on disk can be trusted: a different size, a different
                // ETag or a different URL. Drop the partial instead of leaving
                // its tail behind for the new segments to write over.
                if (partFile.exists() && !partFile.delete()) {
                    fail("مقدرتش أمسح الملف الناقص");
                    return false;
                }
                plan(probe.ranged);
            }
            preparePart();
            recount();
            if (complete()) {
                return finish();
            }
            run();
            if (cancelRequested) {
                return false;
            }
            if (pauseRequested) {
                saveState();
                return false;
            }
            if (!error.isEmpty()) {
                saveState();
                return false;
            }
            if (total > 0L && !complete()) {
                fail("الملف مانزلش كامل");
                saveState();
                return false;
            }
            // With no known length there is no segment to "complete": the stream
            // ending without an error is the whole answer.
            return finish();
        } catch (Exception failure) {
            fail(describe(failure));
            // Nothing was planned, so there is nothing to record: writing here
            // would replace a good segment map with an empty one and throw away
            // everything already downloaded.
            if (!segments.isEmpty()) {
                saveState();
            }
            return false;
        } finally {
            running = false;
        }
    }

    private static final class Probe {
        long total = -1L;
        String tag = "";
        boolean ranged = false;
    }

    private Probe probe() throws IOException {
        HttpURLConnection connection = connect(url, "bytes=0-0");
        try {
            int code = connection.getResponseCode();
            if (code >= 400) {
                throw new IOException("HTTP " + code + " " + url);
            }
            Probe probe = new Probe();
            probe.tag = tagOf(connection);
            String contentRange = connection.getHeaderField("Content-Range");
            String length = connection.getHeaderField("Content-Length");
            if (code == 206 && contentRange != null && contentRange.indexOf('/') > 0) {
                probe.total = parseLong(contentRange.substring(contentRange.indexOf('/') + 1), -1L);
                probe.ranged = probe.total > 0L;
            } else if (code == 200 && length != null) {
                probe.total = parseLong(length, -1L);
                probe.ranged = false;
            }
            // A 206 without Content-Range tells us the length of this range, not
            // of the file, so nothing can be planned from it: total stays -1 and
            // the transfer runs as one unknown-length stream.
            return probe;
        } finally {
            release(connection);
        }
    }

    private void plan(boolean ranged) {
        // Start with one connection and let run() carve the rest while the link
        // proves it can use them. A fixed split cannot know the link.
        segments.add(new Segment(0L, (ranged && total > 0L) ? total - 1L : -1L, 0L));
    }

    private void preparePart() throws IOException {
        File folder = partFile.getParentFile();
        if (folder != null && !folder.isDirectory()) {
            folder.mkdirs();
        }
        // Only a ranged transfer may preallocate: its workers write at offsets.
        // Without ranges the bytes arrive in order, and a file already sized to
        // total would be written after its own zeros, doubling it.
        if (ranged && total > 0L) {
            RandomAccessFile file = new RandomAccessFile(partFile, "rw");
            try {
                if (file.length() != total) {
                    file.setLength(total);
                }
            } finally {
                file.close();
            }
        }
    }

    private void run() throws InterruptedException {
        final List<Thread> workers = new ArrayList<Thread>();
        // A resumed transfer already has several ranges on disk: every one of
        // them gets its worker back, not just the first.
        for (int index = 0; index < segments.size(); index++) {
            if (!segments.get(index).complete()) {
                startWorker(workers, segments.get(index), index);
            }
        }
        long lastSample = System.currentTimeMillis();
        long lastBytes = downloaded.get();
        double lastGain = 0.0;
        boolean held = false;
        while (true) {
            if (cancelRequested || pauseRequested || !error.isEmpty()) {
                break;
            }
            if (complete()) {
                break;
            }
            Thread.sleep(GROW_INTERVAL_MS);
            long now = System.currentTimeMillis();
            long bytes = downloaded.get();
            double elapsed = (now - lastSample) / 1000.0;
            double throughput = elapsed > 0 ? (bytes - lastBytes) / elapsed : 0.0;
            lastSample = now;
            lastBytes = bytes;
            if (ranged && !held && total > 0L && segments.size() < MAX_SEGMENTS
                    && remaining() > MIN_SEGMENT_BYTES * segments.size()
                    && (lastGain <= 0.0 || throughput > lastGain * GROWTH_THRESHOLD)) {
                Segment carved = carveTail();
                if (carved != null) {
                    lastGain = throughput;
                    startWorker(workers, carved, segments.size() - 1);
                    log("segment " + segments.size() + " opened at "
                            + Math.round(throughput / 1024.0) + " kB/s");
                }
            } else if (lastGain > 0.0 && throughput <= lastGain * GROWTH_THRESHOLD) {
                // More connections did not buy more throughput: hold where we are.
                held = true;
            }
        }
        for (Thread worker : workers) {
            worker.join();
        }
    }

    private void startWorker(List<Thread> workers, final Segment segment, int index) {
        Thread worker = new Thread(new Runnable() {
            public void run() {
                try {
                    fetch(segment);
                } catch (Throwable failure) {
                    // Nothing above catches this: an exception here used to kill the
                    // segment thread with no line in nazel.log, and the transfer just
                    // stopped. Say what happened instead of dying quietly.
                    log("segment " + segment.start + " stopped: " + describe(
                            failure instanceof Exception ? (Exception) failure
                                    : new Exception(failure)));
                    fail(describe(failure instanceof Exception ? (Exception) failure
                            : new Exception(failure)));
                }
            }
        }, "nazel-segment-" + index);
        worker.setDaemon(true);
        workers.add(worker);
        worker.start();
    }

    /** Take the tail of the largest unfinished range, or null when none fits. */
    private synchronized Segment carveTail() {
        Segment biggest = null;
        for (Segment segment : segments) {
            if (segment.end < 0L || segment.complete()) {
                continue;
            }
            long left;
            synchronized (segment) {
                left = segment.end - (segment.start + segment.done) + 1L;
            }
            if (left >= 2L * MIN_SEGMENT_BYTES
                    && (biggest == null || left > biggest.end - biggest.start)) {
                biggest = segment;
            }
        }
        if (biggest == null) {
            return null;
        }
        long oldEnd;
        long cut;
        synchronized (biggest) {
            long left = biggest.end - (biggest.start + biggest.done) + 1L;
            if (left < 2L * MIN_SEGMENT_BYTES) {
                return null;
            }
            long tail = Math.max(MIN_SEGMENT_BYTES, left / 2L);
            cut = biggest.end - tail;
            if (cut < biggest.start + biggest.done) {
                return null;
            }
            oldEnd = biggest.end;
            biggest.end = cut;
        }
        Segment carved = new Segment(cut + 1L, oldEnd, 0L);
        segments.add(carved);
        saveState();
        return carved;
    }

    private long remaining() {
        long left = 0L;
        for (Segment segment : segments) {
            if (segment.end < 0L) {
                continue;
            }
            left += Math.max(0L, segment.end - (segment.start + segment.done) + 1L);
        }
        return left;
    }

    /**
     * True when the saved ranges describe the whole file, in order, without a gap
     * or an overlap. An unknown length cannot be checked this way and is refused.
     */
    private static boolean coversFile(List<Segment> saved, long size) {
        if (size <= 0L) {
            return false;
        }
        List<Segment> ordered = new ArrayList<Segment>(saved);
        java.util.Collections.sort(ordered, new java.util.Comparator<Segment>() {
            public int compare(Segment one, Segment other) {
                return Long.compare(one.start, other.start);
            }
        });
        long next = 0L;
        for (Segment segment : ordered) {
            if (segment.end < segment.start || segment.start != next) {
                return false;
            }
            next = segment.end + 1L;
        }
        return next == size;
    }

    private static void log(String text) {
        // Logcat, through the same tag the Python side uses.
        android.util.Log.i("nazel", text);
    }

    private void fetch(Segment segment) {
        int attempt = 0;
        while (attempt < ATTEMPTS) {
            if (cancelRequested || pauseRequested || !error.isEmpty()) {
                return;
            }
            HttpURLConnection connection = null;
            RandomAccessFile file = null;
            try {
                connection = connect(url, ranged && segment.end >= 0L
                        ? "bytes=" + (segment.start + segment.done) + "-" + segment.end : null);
                int code = connection.getResponseCode();
                if (code >= 400) {
                    segment.failure = "HTTP " + code;
                    if (code != 408 && code != 429 && code < 500) {
                        fail(segment.failure);
                        return;
                    }
                    attempt++;
                    backoff(attempt);
                    continue;
                }
                if (ranged && segment.end >= 0L && code != 206) {
                    // The server answered a range request with the whole file;
                    // writing it at an offset would corrupt the result.
                    fail("السيرفر مايدعمش التجزئة");
                    return;
                }
                if (code == 206) {
                    // A 206 is only usable if it is the range that was asked for:
                    // a different range written at this offset reaches the end of
                    // the counter with somebody else's bytes in the file.
                    long from = segment.start + segment.done;
                    long[] range = contentRange(connection);
                    boolean wrong = range == null || range[0] != from;
                    if (!wrong && segment.end >= 0L && range[1] > segment.end) {
                        wrong = true;
                    }
                    if (!wrong && total > 0L && range[2] > 0L && range[2] != total) {
                        wrong = true;
                    }
                    if (wrong) {
                        fail("السيرفر رجّع نطاق غلط");
                        return;
                    }
                }
                file = new RandomAccessFile(partFile, "rw");
                if (!ranged) {
                    // A server that cannot resume sends the file from its first
                    // byte on every request. Writing that after the old part kept
                    // the old bytes and appended a second copy of the whole file;
                    // start over instead, or the result is corrupt.
                    downloaded.addAndGet(-segment.done);
                    segment.done = 0L;
                    segment.end = -1L;
                    file.setLength(0L);
                } else if (segment.end < 0L) {
                    // No length either: the server sends the whole file from its
                    // start, so this attempt writes from the start too. A file
                    // longer than the bytes already counted (an older build
                    // preallocated it) is cut back first, or the result would
                    // carry its tail.
                    if (segment.done <= 0L || file.length() > segment.start + segment.done) {
                        file.setLength(Math.max(0L, segment.start + segment.done));
                    }
                }
                file.seek(segment.start + segment.done);
                InputStream stream = connection.getInputStream();
                byte[] buffer = new byte[BUFFER_BYTES];
                long since = System.currentTimeMillis();
                int read;
                boolean carvedAway = false;
                while ((read = stream.read(buffer)) > 0) {
                    if (cancelRequested || pauseRequested) {
                        saveState();
                        return;
                    }
                    long writePos;
                    synchronized (segment) {
                        writePos = segment.start + segment.done;
                        if (segment.end >= 0L) {
                            // The grower may have carved this range's tail away while
                            // this request was in flight: never write past the end it
                            // now has, or the two ranges overwrite each other.
                            long room = segment.end - writePos + 1L;
                            if (room <= 0L) {
                                // Saved outside the lock: saveState and carveTail
                                // take this object's lock first, then a segment's.
                                carvedAway = true;
                                break;
                            }
                            if (read > room) {
                                read = (int) room;
                            }
                        }
                        file.write(buffer, 0, read);
                        segment.done += read;
                    }
                    downloaded.addAndGet(read);
                    long now = System.currentTimeMillis();
                    if (now - since >= CHECKPOINT_MS) {
                        saveState();
                        since = now;
                    }
                }
                try {
                    file.getFD().sync();
                } catch (IOException ignored) {
                    // best effort before checkpointing completion
                }
                saveState();
                if (carvedAway) {
                    return;
                }
                if (segment.end < 0L && total <= 0L) {
                    // Nobody named a size, so the framing has to prove the end:
                    // a length that was met, or a finished chunked body.
                    long declared = parseLong(connection.getHeaderField("Content-Length"), -1L);
                    boolean chunked = "chunked".equalsIgnoreCase(
                            connection.getHeaderField("Transfer-Encoding"));
                    if (declared < 0L && !chunked) {
                        fail("السيرفر ماقالش حجم الملف، فمقدرتش أتأكد إنه كامل");
                        return;
                    }
                    if (declared >= 0L && segment.done < declared) {
                        attempt++;
                        backoff(attempt);
                        continue;
                    }
                }
                if (segment.end < 0L) {
                    // The stream ended and nobody said how long it would be:
                    // what arrived is the file. Without this the segment can
                    // never be complete and the transfer waits forever.
                    segment.end = segment.start + segment.done - 1L;
                    saveState();
                    return;
                }
                if (segment.done >= segment.length()) {
                    return;
                }
                attempt++;
                backoff(attempt);
            } catch (Exception failure) {
                if (cancelRequested || pauseRequested) {
                    saveState();
                    return;
                }
                segment.failure = describe(failure);
                attempt++;
                if (attempt >= ATTEMPTS) {
                    fail(segment.failure);
                    return;
                }
                backoff(attempt);
            } finally {
                if (file != null) {
                    try {
                        file.close();
                    } catch (IOException ignored) {
                        // the bytes are already on disk
                    }
                }
                if (connection != null) {
                    connection.disconnect();
                    // live is a ConcurrentHashMap-backed set: remove(null) throws
                    // NullPointerException. open(url) is the first statement in the
                    // try, so a DNS or connect failure left connection null here and
                    // the finally threw over the real reason.
                    live.remove(connection);
                }
            }
        }
        if (!segment.complete() && error.isEmpty()) {
            fail(segment.failure.isEmpty() ? "الشبكة قطعت التحميل" : segment.failure);
        }
    }

    private void backoff(int attempt) {
        try {
            Thread.sleep(400L * attempt);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
    }

    private boolean complete() {
        for (Segment segment : segments) {
            if (!segment.complete()) {
                return false;
            }
        }
        return !segments.isEmpty();
    }

    private void recount() {
        long sum = 0L;
        for (Segment segment : segments) {
            sum += segment.done;
        }
        downloaded.set(sum);
    }

    private boolean finish() throws IOException {
        if (total > 0L && downloaded.get() < total) {
            fail("الملف مانزلش كامل");
            return false;
        }
        if (total > 0L && (!partFile.isFile() || partFile.length() != total)) {
            // A counter can agree with itself while the file on disk does not.
            fail("حجم الملف على الجهاز مش مطابق");
            return false;
        }
        if (total <= 0L && (!partFile.isFile() || partFile.length() <= 0L)) {
            fail("الملف فاضي أو مش موجود");
            return false;
        }
        String path = partFile.getAbsolutePath();
        path = path.substring(0, path.length() - ".part".length());
        File target = new File(path);
        if (target.exists() && !target.delete()) {
            fail("ماقدرتش أستبدل الملف القديم");
            return false;
        }
        if (!partFile.renameTo(target)) {
            fail("ماقدرتش أحفظ الملف");
            return false;
        }
        if (stateFile.exists()) {
            stateFile.delete();
        }
        return true;
    }

    /** start, end and total of a Content-Range answer, or null when it is missing or malformed. */
    private static long[] contentRange(HttpURLConnection connection) {
        String header = connection.getHeaderField("Content-Range");
        if (header == null) {
            return null;
        }
        java.util.regex.Matcher match = CONTENT_RANGE.matcher(header.trim());
        if (!match.matches()) {
            return null;
        }
        long start = parseLong(match.group(1), -1L);
        long end = parseLong(match.group(2), -1L);
        long size = "*".equals(match.group(3)) ? -1L : parseLong(match.group(3), -1L);
        if (start < 0L || end < start) {
            return null;
        }
        return new long[] {start, end, size};
    }

    /**
     * Connect and answer, following redirects by hand: the platform would carry
     * the Cookie header to whatever host the server names.
     */
    private HttpURLConnection connect(String address, String range) throws IOException {
        URL first = new URL(address);
        URL target = first;
        for (int hop = 0; hop <= MAX_REDIRECTS; hop++) {
            HttpURLConnection connection =
                    open(target, first.getHost().equalsIgnoreCase(target.getHost()));
            if (range != null) {
                connection.setRequestProperty("Range", range);
            }
            live.add(connection);
            boolean keep = false;
            try {
                int code = connection.getResponseCode();
                if (code != 301 && code != 302 && code != 303 && code != 307 && code != 308) {
                    keep = true;
                    return connection;
                }
                String location = connection.getHeaderField("Location");
                if (location == null) {
                    throw new IOException("HTTP " + code + " without Location");
                }
                URL next = new URL(target, location);
                if ("https".equalsIgnoreCase(target.getProtocol())
                        && !"https".equalsIgnoreCase(next.getProtocol())) {
                    throw new IOException("redirect from https to http refused");
                }
                target = next;
            } finally {
                if (!keep) {
                    release(connection);
                }
            }
        }
        throw new IOException("too many redirects");
    }

    private void release(HttpURLConnection finished) {
        finished.disconnect();
        live.remove(finished);
    }

    private HttpURLConnection open(URL address, boolean sameHost) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) address.openConnection();
        connection.setConnectTimeout(TIMEOUT_MS);
        connection.setReadTimeout(TIMEOUT_MS);
        connection.setInstanceFollowRedirects(false);
        connection.setRequestProperty("Accept-Encoding", "identity");
        if (!userAgent.isEmpty()) {
            connection.setRequestProperty("User-Agent", userAgent);
        }
        if (!referer.isEmpty()) {
            connection.setRequestProperty("Referer", referer);
        }
        if (sameHost && !cookie.isEmpty()) {
            connection.setRequestProperty("Cookie", cookie);
        }
        return connection;
    }

    private static String tagOf(HttpURLConnection connection) {
        String etag = connection.getHeaderField("ETag");
        if (etag != null && !etag.isEmpty()) {
            return etag.replace('\n', ' ').replace('\r', ' ');
        }
        String modified = connection.getHeaderField("Last-Modified");
        if (modified != null && !modified.isEmpty()) {
            return modified.replace('\n', ' ').replace('\r', ' ');
        }
        return "-";
    }

    // --- segment state on disk -------------------------------------------------

    private synchronized void saveState() {
        if (stateFile == null) {
            return;
        }
        // Counts are taken first and the bytes forced to disk after: the state
        // must never claim more than a sudden kill would leave in the file.
        StringBuilder ranges = new StringBuilder();
        for (Segment segment : segments) {
            ranges.append("seg=").append(segment.start).append(' ').append(segment.end)
                    .append(' ').append(segment.done).append('\n');
        }
        int count = segments.size();
        if (partFile != null && partFile.isFile()) {
            try (RandomAccessFile data = new RandomAccessFile(partFile, "rw")) {
                data.getFD().sync();
            } catch (IOException unsynced) {
                return; // the older state is still true
            }
        }
        File temp = new File(stateFile.getAbsolutePath() + ".tmp");
        BufferedWriter writer = null;
        try {
            writer = new BufferedWriter(new FileWriter(temp));
            writer.write(STATE_VERSION);
            writer.write("\nurl=" + url);
            writer.write("\ntotal=" + total);
            writer.write("\ntag=" + tag);
            writer.write("\nranged=" + (ranged ? "1" : "0"));
            writer.write("\nsegments=" + count);
            writer.write("\n");
            writer.write(ranges.toString());
            writer.close();
            writer = null;
            // Rename over the old file in one step: deleting it first meant a
            // failed rename left no resume data at all.
            if (!temp.renameTo(stateFile)) {
                if (stateFile.exists() && stateFile.delete() && temp.renameTo(stateFile)) {
                    return;
                }
                // The next checkpoint will try again; the bytes on disk are safe.
                temp.delete();
            }
        } catch (Exception ignored) {
            if (writer != null) {
                try {
                    writer.close();
                } catch (Exception alsoIgnored) {
                    // nothing else to do
                }
            }
            temp.delete();
        }
    }

    /**
     * True when the saved state describes the same file this transfer wants.
     *
     * <p>The URL itself is the wrong test: a media URL is signed, and reading
     * the page again hands back the same file under a new signature, so a
     * ninety-percent download would start over. What identifies the file is the
     * endpoint, the total size and the ETag - the last two are compared by the
     * caller. When the server gives no ETag at all, the URL is the only identity
     * there is, and then it still has to match exactly.
     */
    private boolean sameFile(String saved) {
        if (saved.equals(url)) {
            return true;
        }
        String before = endpoint(saved);
        String now = endpoint(url);
        if (before.isEmpty() || now.isEmpty()) {
            return false;
        }
        if (!before.equals(now)) {
            // googlevideo hands the same file back from another server, so the
            // host is the one part of the endpoint that means nothing there: the
            // identity is the itag and the content length.
            String wasFile = googleVideoId(saved);
            if (wasFile.isEmpty() || !wasFile.equals(googleVideoId(url))) {
                return false;
            }
        }
        return !"-".equals(tag);
    }

    /**
     * "itag|clen" for a googlevideo URL, empty for anything else.
     *
     * <p>A fresh signature from the same page keeps both, and a different file
     * cannot: the itag names the quality and clen the byte count.
     */
    private static String googleVideoId(String value) {
        try {
            java.net.URI uri = new java.net.URI(value);
            String host = uri.getHost();
            if (host == null || !(host.equals("googlevideo.com") || host.endsWith(".googlevideo.com"))) {
                return "";
            }
            String query = uri.getQuery();
            if (query == null) {
                return "";
            }
            String itag = "";
            String clen = "";
            for (String part : query.split("&")) {
                int equals = part.indexOf('=');
                if (equals <= 0) {
                    continue;
                }
                String name = part.substring(0, equals);
                if (name.equals("itag")) {
                    itag = part.substring(equals + 1);
                } else if (name.equals("clen")) {
                    clen = part.substring(equals + 1);
                }
            }
            return (itag.isEmpty() && clen.isEmpty()) ? "" : itag + "|" + clen;
        } catch (Exception invalid) {
            return "";
        }
    }

    /** Host and path of a URL: the parts a fresh signature does not change. */
    private static String endpoint(String value) {
        try {
            java.net.URI uri = new java.net.URI(value);
            String host = uri.getHost();
            if (host == null) {
                return "";
            }
            String path = uri.getPath();
            return host + (path == null ? "" : path);
        } catch (Exception invalid) {
            return "";
        }
    }

    private List<Segment> loadState(Probe probe) {
        if (stateFile == null || !stateFile.isFile()) {
            return null;
        }
        BufferedReader reader = null;
        try {
            reader = new BufferedReader(new FileReader(stateFile));
            String version = reader.readLine();
            boolean migrated = OLD_STATE_VERSION.equals(version);
            if (!STATE_VERSION.equals(version) && !migrated) {
                return null;
            }
            String savedUrl = "";
            long savedTotal = -1L;
            String savedTag = "";
            String savedRanged = "";
            int savedCount = -1;
            List<Segment> saved = new ArrayList<Segment>();
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("url=")) {
                    savedUrl = line.substring(4);
                } else if (line.startsWith("total=")) {
                    savedTotal = parseLong(line.substring(6), -1L);
                } else if (line.startsWith("tag=")) {
                    savedTag = line.substring(4);
                } else if (line.startsWith("ranged=")) {
                    savedRanged = line.substring(7);
                } else if (line.startsWith("segments=")) {
                    savedCount = (int) parseLong(line.substring(9), -1L);
                } else if (line.startsWith("seg=")) {
                    String[] parts = line.substring(4).trim().split(" ");
                    if (parts.length == 3) {
                        saved.add(new Segment(parseLong(parts[0], 0L),
                                parseLong(parts[1], -1L),
                                parseLong(parts[2], 0L)));
                    }
                }
            }
            reader.close();
            reader = null;
            if (saved.isEmpty() || !sameFile(savedUrl)) {
                return null;
            }
            // The count written has to be the count read, and the ranges have to
            // cover the file end to end with no gap and no overlap: a state that
            // does not is worse than no state, because it resumes into a hole.
            // A state written by the old version has no segments= line at all:
            // the count is only checked when the file was written by this one.
            if (!migrated && savedCount != saved.size()) {
                return null;
            }
            if (!coversFile(saved, probe.total > 0L ? probe.total : savedTotal)) {
                return null;
            }
            if (savedTotal > 0L && probe.total > 0L && savedTotal != probe.total) {
                return null;
            }
            if (probe.total > 0L && !"-".equals(probe.tag) && !probe.tag.equals(savedTag)) {
                return null;
            }
            if (migrated && !canMigrate(saved, probe)) {
                return null;
            }
            if (!migrated && !savedRanged.equals(ranged ? "1" : "0")) {
                // Saved from a server that honoured Range, resuming against one
                // that does not (or the other way round): the offsets mean
                // different things, so the partial cannot be reused.
                return null;
            }
            long onDisk = partFile.isFile() ? partFile.length() : 0L;
            for (Segment segment : saved) {
                long length = segment.length();
                if (length > 0L && segment.done > length) {
                    return null;
                }
                if (segment.done < 0L) {
                    segment.done = 0L;
                }
                // The state lives with the job, not with the file, so the file
                // can be gone or short: a resume over missing bytes would leave
                // zeros in the middle of the result.
                long needed = (length > 0L) ? segment.start + segment.done : segment.done;
                if (onDisk < needed) {
                    return null;
                }
            }
            return saved;
        } catch (Exception broken) {
            return null;
        } finally {
            if (reader != null) {
                try {
                    reader.close();
                } catch (IOException ignored) {
                    // state will be rewritten
                }
            }
        }
    }

    /**
     * A state written before the format recorded `ranged` is usable only when
     * this run is ranged and the saved plan covers the whole file without a gap;
     * anything else is unknown, not a match.
     */
    private static boolean canMigrate(List<Segment> saved, Probe probe) {
        if (!probe.ranged || probe.total <= 0L || saved.isEmpty()) {
            return false;
        }
        long cursor = 0L;
        for (Segment segment : saved) {
            if (segment.start != cursor || segment.end < segment.start) {
                return false;
            }
            cursor = segment.end + 1L;
        }
        return cursor == probe.total;
    }

    private static long parseLong(String text, long fallback) {
        try {
            return Long.parseLong(text.trim());
        } catch (Exception invalid) {
            return fallback;
        }
    }

    /** Set the failure and put one line about it in the log the user exports. */
    private void fail(String reason) {
        error = reason;
        NazelLog.line("native transfer failed: " + reason
                + (partFile == null ? "" : " file " + partFile.getName()));
    }

    private static String describe(Exception failure) {
        String message = failure.getMessage();
        String name = failure.getClass().getSimpleName();
        return message == null || message.isEmpty() ? name : name + ": " + message;
    }
}
