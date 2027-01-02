"""Join a video-only and an audio-only stream into one MP4 without re-encoding.

Android uses MediaExtractor + MediaMuxer; elsewhere ffmpeg does the same copy.
Errors are OSError with a message that is safe to show the user.
"""
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import config

VIDEO_MIME = "video/avc"
AUDIO_MIME = "audio/mp4a-latm"
MIN_SAMPLE_BYTES = 1024 * 1024
MAX_SAMPLE_BYTES = 16 * 1024 * 1024
SYNC_TOLERANCE_US = 250000


def available():
    return config.IS_ANDROID or shutil.which("ffmpeg") is not None


def merge(video, audio, output, control_check=None):
    check = control_check or (lambda: None)
    check()
    if config.IS_ANDROID:
        _mux_android(video, audio, output, check)
    else:
        _mux_ffmpeg(video, audio, output, check)
    if not Path(output).is_file() or Path(output).stat().st_size == 0:
        raise OSError("الملف المدموج فاضي")
    if config.IS_ANDROID:
        _verify_android(output)


def _mux_ffmpeg(video, audio, output, control_check=None):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise OSError("محتاج ffmpeg عشان يضم الصوت للفيديو")
    check = control_check or (lambda: None)
    # A file, not a pipe: nothing drains a pipe while we wait, and a chatty
    # ffmpeg would fill it and stop forever.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            [ffmpeg, "-v", "error", "-y", "-i", str(video), "-i", str(audio),
             "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
             "-movflags", "+faststart", str(output)],
            stdout=subprocess.DEVNULL, stderr=errors)
        try:
            while process.poll() is None:
                check()
                time.sleep(0.1)
            if process.returncode != 0:
                errors.seek(max(0, errors.seek(0, 2) - 4096))
                tail = errors.read().decode("utf-8", "replace")
                raise OSError("تجهيز الملف فشل: " + tail.strip()[-120:])
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
            raise


def _track_index(extractor, mime):
    for index in range(extractor.getTrackCount()):
        if extractor.getTrackFormat(index).getString("mime") == mime:
            return index
    kind = "فيديو" if mime.startswith("video/") else "صوت"
    raise OSError("الملف مفيهوش تراك %s متوافق" % kind)


def _mux_android(video, audio, output, control_check=None):
    check = control_check or (lambda: None)
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    Muxer = autoclass("android.media.MediaMuxer")
    OutputFormat = autoclass("android.media.MediaMuxer$OutputFormat")
    BufferInfo = autoclass("android.media.MediaCodec$BufferInfo")
    Codec = autoclass("android.media.MediaCodec")
    ByteBuffer = autoclass("java.nio.ByteBuffer")

    opened, tracks, muxer = [], [], None
    try:
        for filename, mime in ((video, VIDEO_MIME), (audio, AUDIO_MIME)):
            extractor = Extractor()
            opened.append(extractor)
            extractor.setDataSource(str(filename))
            index = _track_index(extractor, mime)
            track_format = extractor.getTrackFormat(index)
            extractor.selectTrack(index)
            # Rewind to the first sync sample: some extractors report no sample
            # time until they have been positioned explicitly.
            extractor.seekTo(0, Extractor.SEEK_TO_PREVIOUS_SYNC)
            # Only the sample time is reliable before the first read; Android
            # returns -1 from getSampleSize() until a sample has been read, so
            # sizes are validated inside the copy loop instead.
            if extractor.getSampleTime() < 0:
                raise OSError("التراك مفيهوش عينات صالحة")
            tracks.append((extractor, track_format, mime))

        hints = [f.getInteger("max-input-size") for _, f, _ in tracks
                 if f.containsKey("max-input-size")]
        capacity = min(MAX_SAMPLE_BYTES, max([MIN_SAMPLE_BYTES] + hints))
        muxer = Muxer(str(output), OutputFormat.MUXER_OUTPUT_MPEG_4)
        video_format = tracks[0][1]
        if video_format.containsKey("rotation-degrees"):
            muxer.setOrientationHint(video_format.getInteger("rotation-degrees"))
        active = [(extractor, muxer.addTrack(fmt), mime) for extractor, fmt, mime in tracks]
        muxer.start()

        buffer = ByteBuffer.allocateDirect(capacity)
        sample = BufferInfo()
        written = {index: 0 for _, index, _ in active}
        while active:
            check()
            # interleave: always write the track that is furthest behind
            position = min(range(len(active)), key=lambda k: active[k][0].getSampleTime())
            extractor, index, mime = active[position]
            pts, size = extractor.getSampleTime(), extractor.getSampleSize()
            if pts < 0 or size < 0:
                active.pop(position)
                continue
            flags = extractor.getSampleFlags()
            if flags & (Extractor.SAMPLE_FLAG_ENCRYPTED | Extractor.SAMPLE_FLAG_PARTIAL_FRAME):
                raise OSError("الملف فيه عينات مش مدعومة")
            if size > MAX_SAMPLE_BYTES:
                raise OSError("فيه عينة فيديو كبيرة جدا، مش هينفع تجهيز الملف")
            if size > capacity:
                capacity = min(MAX_SAMPLE_BYTES, 1 << (size - 1).bit_length())
                buffer = ByteBuffer.allocateDirect(capacity)
            buffer.clear()
            if extractor.readSampleData(buffer, 0) != size:
                raise OSError("مقدرتش أقرا عينة كاملة من الملف")
            if size:
                key = Codec.BUFFER_FLAG_KEY_FRAME if flags & Extractor.SAMPLE_FLAG_SYNC else 0
                if mime == VIDEO_MIME and not written[index] and not key:
                    raise OSError("أول فريم فيديو مش key frame")
                sample.set(0, size, pts, key)
                muxer.writeSampleData(index, buffer, sample)
                written[index] += 1
            if not extractor.advance():
                active.pop(position)
        if not all(written.values()):
            raise OSError("الملف الناتج مطلعش صوت وفيديو")
        muxer.stop()
    finally:
        for item in opened + ([muxer] if muxer is not None else []):
            try:
                item.release()
            except Exception:  # releasing must never hide the real error
                pass


def _verify_android(path):
    """Both tracks exist, have samples and start within the sync tolerance."""
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    check = Extractor()
    firsts = []
    try:
        check.setDataSource(str(path))
        for mime in (VIDEO_MIME, AUDIO_MIME):
            index = _track_index(check, mime)
            check.selectTrack(index)
            # Rewind before reading sample time: Android extractors report no
            # position until seekTo() and return -1 from getSampleSize() until a
            # sample has actually been read.
            check.seekTo(0, Extractor.SEEK_TO_PREVIOUS_SYNC)
            first = check.getSampleTime()
            if first < 0:
                raise OSError("التراك المدموج فاضي")
            firsts.append(first)
            check.unselectTrack(index)
    finally:
        check.release()
    if abs(firsts[0] - firsts[1]) > SYNC_TOLERANCE_US:
        raise OSError("الصوت والفيديو مش متزامنين في الملف المدموج")
