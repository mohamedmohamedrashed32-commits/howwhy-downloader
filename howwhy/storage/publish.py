"""Publishing a finished file: MediaStore on Android, a folder everywhere else."""

import mimetypes
import os
import shutil

from ..config import IS_ANDROID
from .paths import download_target

MEDIA_MIME = {
    ".mp4": "video/mp4",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mov": "video/quicktime",
}


def publish_download(source):
    """Move a finished file to where the user can find it and return that place."""
    if not IS_ANDROID:
        folder = download_target()
        candidate = folder / source.name
        n = 2
        while candidate.exists():
            candidate = folder / f"{source.stem} ({n}){source.suffix}"
            n += 1
        shutil.move(str(source), str(candidate))
        return "Downloads/HowWhyDownloader"

    # Downloads added by this app do not require broad storage permission on Android 11+.
    from jnius import autoclass

    activity = autoclass("org.kivy.android.PythonActivity").mActivity
    resolver = activity.getContentResolver()
    values = autoclass("android.content.ContentValues")()
    Downloads = autoclass("android.provider.MediaStore$Downloads")
    values.put("_display_name", source.name)
    values.put("mime_type", MEDIA_MIME.get(source.suffix.lower())
                or mimetypes.guess_type(source.name)[0] or "application/octet-stream")
    values.put("relative_path", "Download/HowWhyDownloader/")
    values.put("is_pending", "1")
    uri = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise OSError("Android could not create a file in Downloads")
    try:
        descriptor = resolver.openFileDescriptor(uri, "w")
        if descriptor is None:
            raise OSError("Android could not open the Downloads file")
        with os.fdopen(descriptor.detachFd(), "wb") as output, source.open("rb") as input_file:
            shutil.copyfileobj(input_file, output)
        values.clear()
        values.put("is_pending", "0")
        if resolver.update(uri, values, None, None) != 1:
            raise OSError("Android could not finish publishing the download")
    except Exception:
        resolver.delete(uri, None, None)
        raise
    return "Downloads/HowWhyDownloader"
