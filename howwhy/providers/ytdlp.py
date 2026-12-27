"""The yt-dlp adapter. Every site we support today goes through this one file."""

import logging
from pathlib import Path

from ..text import ar, human_size
from .base import MediaInfo, Provider, Quality

media_log = logging.getLogger("nazel.yt_dlp")
media_log.setLevel(logging.WARNING)


class YtDlpProvider(Provider):
    name = "yt-dlp"

    def supports(self, url):
        return url.startswith(("http://", "https://"))

    # ---------- yt-dlp options ----------
    def options(self, cookie_path=None, **extra):
        opts = {
            "noplaylist": True,
            "quiet": True,
            "logger": media_log,
            "plugin_dirs": [],
            "no_warnings": True,
            "windowsfilenames": True,
        }
        if cookie_path and Path(cookie_path).is_file():
            opts["cookiefile"] = str(cookie_path)
        opts.update(extra)
        return opts

    # ---------- scanning ----------
    def scan(self, url, *, allow_merge, cookie_path=None):
        import yt_dlp

        with yt_dlp.YoutubeDL(self.options(cookie_path, skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        qualities = build_rows(info.get("formats") or [], allow_merge)
        return MediaInfo(title=str(info.get("title") or "")[:60], qualities=qualities)

    # ---------- downloading ----------
    def download(self, url, quality, folder, *, cookie_path=None, progress=None):
        import yt_dlp

        folder = Path(folder)
        folder.mkdir()
        hook = (lambda data: progress(data)) if progress else None
        opts = self.options(
            cookie_path,
            outtmpl=str(folder / ("%(title).70s [%(id)s] (" + quality.short.replace(" ", "_") + ").%(ext)s")),
            format=lambda ctx: (fmt for fmt in ctx.get("formats", [])
                                if fmt.get("format_id") == quality.id),
        )
        if hook:
            opts["progress_hooks"] = [hook]
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = ydl.download([url])
        outputs = [p for p in folder.iterdir() if p.is_file() and p.stat().st_size > 0
                   and p.suffix not in {".part", ".ytdl", ".tmp"}]
        if result != 0 or len(outputs) != 1:
            raise OSError("No complete media file was downloaded")
        return outputs[0]


provider = YtDlpProvider()
def compatible_merge_audio(formats):
    def bitrate(fmt):
        return fmt.get("abr") or fmt.get("tbr") or 0

    candidates = [fmt for fmt in formats
                  if fmt.get("format_id") and fmt.get("vcodec") == "none"
                  and fmt.get("ext") == "m4a" and not fmt.get("has_drm")
                  and (fmt.get("acodec") or "").lower().startswith(("mp4a.40.", "aac"))]
    return max(candidates, key=lambda f: (bitrate(f), f.get("asr") or 0), default=None)


def build_rows(formats, allow_merge):
    """List the qualities we can actually finish on this device.

    Returns Quality objects. allow_merge decides whether video-only streams are
    offered: without a way to merge them they would arrive silent, so they are
    hidden instead.
    """
    rows = []
    audio = compatible_merge_audio(formats) if allow_merge else None
    for fmt in formats:
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        ext = (fmt.get("ext") or "").lower()
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        if (vcodec == "none" and acodec == "none") or ext in {"", "mhtml", "jpg", "png"}:
            continue
        if not fmt.get("format_id") or fmt.get("has_drm"):
            continue
        audio_ext = ext in {"m4a", "mp3", "opus", "aac", "wav", "flac", "ogg", "oga"}
        if vcodec is None and acodec is None and ext in {
                "mp4", "webm", "mkv", "mov", "m4a", "mp3", "opus", "ogg", "oga",
                "aac", "wav", "flac"}:
            # A direct media link has no streams to choose between, but it is a
            # real file: offer it as a single row instead of hiding it.
            kind = "audio" if audio_ext else "video"
            short = ar("صوت") if audio_ext else ar("فيديو")
            label = f"{short}  ·  {ext.upper()}  ·  {ar(human_size(size))}"
            rows.append(Quality(id=fmt["format_id"], label=label, short=short,
                                size=size or 0, kind=kind, audio_id=None))
            continue
        if vcodec == "none" or (vcodec is None and audio_ext):
            kind = "audio"
            short = ar("صوت")
            if fmt.get("abr"):
                short = f"{fmt['abr']} kbps  {short}"
        else:
            kind = "video"
            if acodec == "none":
                # Video without sound is only offered when we can merge a track into it.
                if (not audio or ext != "mp4" or not vcodec
                        or not vcodec.lower().startswith(("avc1", "avc3", "h264"))):
                    continue
                kind = "merge"
                if size:
                    size += (audio.get("filesize") or audio.get("filesize_approx") or 0)
                short = ar("مع دمج الصوت")
            elif not acodec:
                continue
            else:
                short = ar("مع صوت")
            if fmt.get("height"):
                short = f"{fmt['height']}p  {short}"
        label = f"{short}  ·  {ext.upper()}  ·  {ar(human_size(size))}"
        rows.append(Quality(id=fmt["format_id"], label=label, short=short, size=size or 0,
                            kind=kind, audio_id=audio["format_id"] if kind == "merge" else None))
    rows.sort(key=lambda r: (r.kind == "audio", -r.size))
    return rows
