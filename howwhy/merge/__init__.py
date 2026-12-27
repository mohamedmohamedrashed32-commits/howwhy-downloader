"""Merging a video-only stream with an audio-only stream.

The Android muxer is the real path on the phone; ffmpeg is the fallback that
makes the same feature work in Termux. Callers use merge_available() to decide
whether to offer merge rows at all.
"""

from ..config import IS_ANDROID
from . import ffmpeg

__all__ = ["merge_available", "merge_media"]


def merge_available():
    """Merging needs Android's muxer, or ffmpeg when we are not on Android."""
    return True if IS_ANDROID else ffmpeg.available()


def merge_media(video, audio, output):
    """Join a video-only stream and an audio-only stream into one file."""
    if IS_ANDROID:
        from .android_muxer import mux_mp4_android

        return mux_mp4_android(video, audio, output)
    return ffmpeg.merge(video, audio, output)
