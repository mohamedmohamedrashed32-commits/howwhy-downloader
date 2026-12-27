"""Text the user sees. Arabic needs no reshaping: the WebView shapes it."""

ARABIC = "ar"


def ar(text):
    """Kept as a single place to touch if shaping ever has to come back."""
    return text


def human_size(num):
    if not num:
        return ar("الحجم غير معروف")
    size = float(num)
    for unit in ("بايت", "ك.بايت", "م.بايت", "ج.بايت"):
        if size < 1024:
            return "%.1f %s" % (size, unit)
        size /= 1024
    return "%.1f ت.بايت" % size
