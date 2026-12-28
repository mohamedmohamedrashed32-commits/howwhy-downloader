"""Per-site knowledge. Adding a site is adding one file to this folder.

yt-dlp already downloads from hundreds of sites; a file here is only needed to
give a site its own behaviour. It defines:

    DOMAINS      tuple of host names, sub-domains included
    FAILURE_HINT optional message shown when a scan of that site fails
    YDL_OPTIONS  optional dict of extra yt-dlp options
"""
import importlib
import pkgutil
from urllib.parse import urlsplit

_modules = None


def _all():
    global _modules
    if _modules is None:
        _modules = [importlib.import_module("%s.%s" % (__name__, info.name))
                    for info in pkgutil.iter_modules(__path__)]
    return _modules


def for_url(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return None
    for module in _all():
        if any(host == d or host.endswith("." + d) for d in module.DOMAINS):
            return module
    return None


def failure_hint(url):
    return getattr(for_url(url), "FAILURE_HINT", None)


def ydl_options(url):
    return dict(getattr(for_url(url), "YDL_OPTIONS", {}))
