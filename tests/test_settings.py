import unittest

from tests.support import TempHomeTest
from nazel import settings


class SettingsTest(TempHomeTest):
    def test_defaults_and_persistence(self):
        self.assertEqual(settings.get(), {"max_workers": 3, "download_folder": "Nazel",
                                          "default_quality": "best", "wifi_only": False})
        saved = settings.update(4, "My Clips/2026")
        self.assertEqual(saved, {"max_workers": 4, "download_folder": "My Clips/2026",
                                 "default_quality": "best", "wifi_only": False})
        self.assertEqual(settings.get(), saved)

    def test_worker_count_is_limited_to_one_through_six(self):
        # 2.5.0 raised the default to three and the ceiling to six
        # (nazel/settings.py:9 and :14), which is the change that lets him run more
        # downloads at once.
        for value in (0, 7, "bad"):
            with self.assertRaises(ValueError):
                settings.update(value, None)

    def test_a_folder_name_the_volume_refuses_is_rejected(self):
        for value in ('Bad<name', 'Bad>name', 'Bad*name', 'Bad?name', 'Bad"name',
                      'Bad|name', "Bad:name"):
            with self.assertRaises(ValueError):
                settings.update(None, value)

    def test_a_very_long_folder_name_is_rejected(self):
        with self.assertRaises(ValueError):
            settings.update(None, "x" * 41)

    def test_valid_json_that_is_not_an_object_does_not_break_the_read(self):
        from nazel import files
        for raw in ("[1, 2]", "5", '"Nazel"', "null"):
            files.write_private(settings.FILE, raw)
            self.assertEqual(settings.get(), settings.DEFAULTS)

    def test_the_default_quality_is_one_of_the_known_choices(self):
        self.assertEqual(settings.update(default_quality="720")["default_quality"], "720")
        for bad in ("9999", "", "high"):
            with self.assertRaises(ValueError):
                settings.update(default_quality=bad)

    def test_wifi_only_is_a_switch(self):
        self.assertTrue(settings.update(wifi_only=True)["wifi_only"])
        self.assertFalse(settings.update(wifi_only=False)["wifi_only"])

    def test_folder_traversal_is_rejected(self):
        for value in ("../Other", "Nazel/../../Other", "C:/private"):
            with self.assertRaises(ValueError):
                settings.update(None, value)


if __name__ == "__main__":
    unittest.main()
