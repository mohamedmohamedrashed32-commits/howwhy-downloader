"""Android's own muxer: remux H.264 video and AAC audio without decoding."""

from pathlib import Path

from ..text import ar

MERGE_VIDEO_MIME = "video/avc"
MERGE_AUDIO_MIME = "audio/mp4a-latm"
MAX_SAMPLE_BYTES = 16 * 1024 * 1024
SYNC_TOLERANCE_US = 250000


def mux_mp4_android(video, audio, output):
    """Remux H.264 video and AAC audio into one MP4 without decoding anything."""
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    Muxer = autoclass("android.media.MediaMuxer")
    MuxerFormat = autoclass("android.media.MediaMuxer$OutputFormat")
    BufferInfo = autoclass("android.media.MediaCodec$BufferInfo")
    Codec = autoclass("android.media.MediaCodec")
    ByteBuffer = autoclass("java.nio.ByteBuffer")
    expected = ((video, MERGE_VIDEO_MIME), (audio, MERGE_AUDIO_MIME))
    opened = []
    tracks = []
    muxer = None
    try:
        for filename, mime in expected:
            extractor = Extractor()
            opened.append(extractor)
            extractor.setDataSource(str(filename))
            index = next((i for i in range(extractor.getTrackCount())
                          if extractor.getTrackFormat(i).getString("mime") == mime), None)
            if index is None:
                raise OSError(ar("الملف مفيهوش تراك متوافق للدمج"))
            track_format = extractor.getTrackFormat(index)
            extractor.selectTrack(index)
            first = extractor.getSampleTime()
            if extractor.getSampleSize() <= 0 or first < 0:
                raise OSError(ar("التراك مفيهوش عينات صالحة"))
            hint = 0
            if track_format.containsKey("max-input-size"):
                hint = track_format.getInteger("max-input-size")
            tracks.append((extractor, track_format, mime, first, hint))

        capacity = max(1024 * 1024, max(track[4] for track in tracks))
        capacity = min(MAX_SAMPLE_BYTES, capacity)
        muxer = Muxer(str(output), MuxerFormat.MUXER_OUTPUT_MPEG_4)
        rotation = next((track[1].getInteger("rotation-degrees") for track in tracks
                         if track[2] == MERGE_VIDEO_MIME and track[1].containsKey("rotation-degrees")), 0)
        if rotation in (90, 180, 270):
            muxer.setOrientationHint(rotation)
        active = [(track[0], muxer.addTrack(track[1]), track[2]) for track in tracks]
        muxer.start()

        buffer = ByteBuffer.allocateDirect(capacity)
        sample = BufferInfo()
        counts = {index: 0 for _, index, _ in active}
        while active:
            position = min(range(len(active)), key=lambda k: active[k][0].getSampleTime())
            extractor, index, mime = active[position]
            pts = extractor.getSampleTime()
            size = extractor.getSampleSize()
            if pts < 0 or size < 0:
                active.pop(position)
                continue
            flags = extractor.getSampleFlags()
            if flags & (Extractor.SAMPLE_FLAG_ENCRYPTED | Extractor.SAMPLE_FLAG_PARTIAL_FRAME):
                raise OSError(ar("الملف فيه عينات مش مدعومة"))
            if size > MAX_SAMPLE_BYTES:
                raise OSError(ar("فيه عينة فيديو كبيرة جدا على الدمج"))
            if size > capacity:
                capacity = min(MAX_SAMPLE_BYTES, 1 << (size - 1).bit_length())
                buffer = ByteBuffer.allocateDirect(capacity)
            buffer.clear()
            if extractor.readSampleData(buffer, 0) != size:
                raise OSError(ar("مقدرتش أقرا عينة كاملة من الملف"))
            if size:
                sync = Codec.BUFFER_FLAG_KEY_FRAME if flags & Extractor.SAMPLE_FLAG_SYNC else 0
                if mime == MERGE_VIDEO_MIME and counts[index] == 0 and not sync:
                    raise OSError(ar("أول فريم فيديو مش key frame"))
                sample.set(0, size, pts, sync)
                muxer.writeSampleData(index, buffer, sample)
                counts[index] += 1
            if not extractor.advance():
                active.pop(position)
        if not all(counts.values()):
            raise OSError(ar("الدمج مطلعش صوت وفيديو"))
        muxer.stop()
        muxer.release()
        muxer = None
    finally:
        for item in opened + ([muxer] if muxer is not None else []):
            try:
                item.release()
            except Exception:
                pass

    if not Path(output).is_file() or Path(output).stat().st_size == 0:
        raise OSError(ar("الملف المدموج فاضي"))
    verify_merged_mp4(output, expected)


def verify_merged_mp4(path, expected):
    """Prove the merged file has both tracks, real samples and aligned starts."""
    from jnius import autoclass

    Extractor = autoclass("android.media.MediaExtractor")
    check = Extractor()
    firsts = {}
    try:
        check.setDataSource(str(path))
        for _, mime in expected:
            index = next((i for i in range(check.getTrackCount())
                          if check.getTrackFormat(i).getString("mime") == mime), None)
            if index is None:
                raise OSError(ar("الملف المدموج ناقص تراك"))
            check.selectTrack(index)
            first = check.getSampleTime()
            if first < 0 or check.getSampleSize() <= 0:
                raise OSError(ar("التراك المدموج فاضي"))
            firsts[mime] = first
            check.unselectTrack(index)
            check.seekTo(0, Extractor.SEEK_TO_PREVIOUS_SYNC)
    finally:
        check.release()
    drift = abs(firsts[MERGE_VIDEO_MIME] - firsts[MERGE_AUDIO_MIME])
    if drift > SYNC_TOLERANCE_US:
        raise OSError(ar("الصوت والفيديو مش متزامنين في الملف المدموج"))


def merge_available():
    """Merging needs Android's muxer, or ffmpeg when we are not on Android."""
    if IS_ANDROID:
        return True
    return shutil.which("ffmpeg") is not None


def merge_media(video, audio, output):
    """Join a video-only stream and an audio-only stream into one file."""
    if IS_ANDROID:
        return mux_mp4_android(video, audio, output)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise OSError(ar("محتاج ffmpeg عشان يدمج الصوت مع الفيديو"))
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-y", "-i", str(video), "-i", str(audio),
         "-c", "copy", "-movflags", "+faststart", str(output)],
        capture_output=True, text=True)
    if result.returncode != 0 or not Path(output).is_file() or Path(output).stat().st_size == 0:
        raise OSError(ar("الدمج فشل: ") + (result.stderr or "")[:120])
    return output
