"""ffmpeg fallback for the platforms that have no MediaMuxer (Termux, desktop)."""

import shutil
import subprocess
from pathlib import Path

from ..text import ar


def available():
    return shutil.which("ffmpeg") is not None


def merge(video, audio, output):
    """Copy both streams into one mp4 without re-encoding."""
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
