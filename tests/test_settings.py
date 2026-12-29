import unittest

from tests.support import TempHomeTest
from nazel import settings


class SettingsTest(TempHomeTest):
    def test_defaults_and_persistence(self):
        self.assertEqual(settings.get(), {"max_workers": 2, "download_folder": "Nazel"})
        saved = settings.update(4, "My Clips/2026")
        self.assertEqual(saved, {"max_workers": 4, "download_folder": "My Clips/2026"})
        self.assertEqual(settings.get(), saved)

    def test_worker_count_is_limited_to_one_through_four(self):
        for value in (0, 5, "bad"):
            with self.assertRaises(ValueError):
                settings.update(value, None)

    def test_folder_traversal_is_rejected(self):
        for value in ("../Other", "Nazel/../../Other", "C:/private"):
            with self.assertRaises(ValueError):
                settings.update(None, value)


if __name__ == "__main__":
    unittest.main()
