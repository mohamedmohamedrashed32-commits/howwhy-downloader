"""YouTube site hints: multi-client extraction without requiring manual cookies."""

DOMAINS = ("youtube.com", "youtu.be")
FAILURE_HINT = "يوتيوب رفض الطلب مؤقتاً. جرّب إعادة المحاولة بعد ثوانٍ."


def ydl_options(url):
    return {
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "ios", "mweb", "tv_embedded"],
            }
        }
    }
