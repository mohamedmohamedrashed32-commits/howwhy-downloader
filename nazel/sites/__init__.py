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


def extract(url):
    """A site module's own extraction, or None to let yt-dlp do it.

    A module may define `extract(url)` returning {id, title, formats} with plain
    http(s) URLs. Anything it declines, raises on, or does not implement falls
    through to the generic extractor.
    """
    module = for_url(url)
    quick = getattr(module, "extract", None) if module is not None else None
    if quick is None:
        return None
    try:
        return quick(url)
    except Exception:
        return None


def failure_hint(url, error=None):
    module = for_url(url)
    if module is None:
        return None
    raw = str(error or "").lower()
    if "youtube" in getattr(module, "__name__", ""):
        if not error:
            return getattr(module, "FAILURE_HINT", None)
        if any(token in raw for token in ("429", "confirm you're not a bot", "sign in", "login")):
            return "YouTube رفض الطلب. افتح الإعدادات والصق كوكيز حديثة."
        if any(token in raw for token in ("timed out", "timeout", "connection", "network", "dns")):
            return "مشكلة في الاتصال بالإنترنت. راجع الشبكة وحاول تاني."
        return None
    return getattr(module, "FAILURE_HINT", None)


def ydl_options(url):
    return dict(getattr(for_url(url), "YDL_OPTIONS", {}))
