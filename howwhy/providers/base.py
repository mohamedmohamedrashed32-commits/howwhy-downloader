"""The interface every site adapter implements.

A new site is a new file in this package: implement scan() and download(), then
add an instance to REGISTRY in __init__.py. Nothing in jobs/ or server/ changes.
"""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Quality:
    """One row the UI can offer."""

    id: str
    label: str
    short: str
    size: int = 0
    kind: str = "video"          # video | audio | merge
    audio_id: str | None = None  # the audio track to merge, when kind == "merge"


@dataclass
class MediaInfo:
    title: str
    qualities: list = field(default_factory=list)


class Provider:
    """Base class: subclasses override supports(), scan() and download()."""

    name = "base"

    def supports(self, url):
        return False

    def scan(self, url, *, allow_merge, cookie_path=None):
        """Return MediaInfo for the URL. May raise; the queue reports the message."""
        raise NotImplementedError

    def download(self, url, quality, folder, *, cookie_path=None, progress=None):
        """Download one quality into folder and return the single output file."""
        raise NotImplementedError
