"""Search: a query becomes links, and only real links come back."""
import unittest

from nazel import search


class FakeYdl:
    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, target, download=False):
        FakeYdl.target = target
        return {"entries": [
            {"webpage_url": "https://youtu.be/one", "title": " First  result ",
             "channel": "A channel", "duration": 61, "thumbnail": "http://t/1"},
            {"url": "https://youtu.be/two", "title": "Second", "duration": 0},
            {"title": "no url at all"},
            {"webpage_url": "https://youtu.be/three", "title": ""},
        ]}


class SearchTest(unittest.TestCase):
    def setUp(self):
        import sys
        import types
        module = types.ModuleType("yt_dlp")
        module.YoutubeDL = FakeYdl
        self.saved = sys.modules.get("yt_dlp")
        sys.modules["yt_dlp"] = module
        self.addCleanup(self.restore)

    def restore(self):
        import sys
        if self.saved is None:
            sys.modules.pop("yt_dlp", None)
        else:
            sys.modules["yt_dlp"] = self.saved

    def test_entries_without_a_url_or_a_title_are_dropped(self):
        found = search.results("first result")
        self.assertEqual([item["url"] for item in found],
                         ["https://youtu.be/one", "https://youtu.be/two"])
        self.assertEqual(found[0]["title"], "First result")
        self.assertEqual(found[0]["channel"], "A channel")

    def test_the_query_goes_to_the_search_extractor(self):
        search.results("hello world")
        self.assertEqual(FakeYdl.target, "ytsearch12:hello world")

    def test_an_empty_query_never_calls_out(self):
        FakeYdl.target = None
        self.assertEqual(search.results("   "), [])
        self.assertIsNone(FakeYdl.target)
