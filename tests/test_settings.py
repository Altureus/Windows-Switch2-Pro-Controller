import json
import os
import tempfile
import unittest

import _support  # noqa: F401
import remap
import settings


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, "sub", "settings.json")

    def test_missing_file_gives_defaults(self):
        self.assertEqual(settings.load(self.file), settings.clean(None))
        self.assertEqual(settings.load(self.file)["mapping"], remap.DEFAULT_MAPPING)

    def test_round_trip(self):
        s = settings.load(self.file)
        s.update(mode="bluetooth", theme="light", close_to_tray=False, deadzone=0.15, rumble=False)
        s["mapping"]["A"] = "B"
        self.assertTrue(settings.save(s, self.file))
        again = settings.load(self.file)
        self.assertEqual(again, s)

    def test_bad_values_fall_back(self):
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump({"mode": "carrier-pigeon", "theme": 3, "close_to_tray": "yes",
                       "deadzone": 99, "mapping": {"A": "ZZZ", "B": "A"}, "extra": 1}, f)
        s = settings.load(self.file)
        self.assertEqual(s["mode"], "auto")
        self.assertEqual(s["theme"], "system")
        self.assertIs(s["close_to_tray"], True)
        self.assertEqual(s["deadzone"], remap.MAX_DEADZONE)
        self.assertEqual(s["mapping"]["A"], "A")
        self.assertEqual(s["mapping"]["B"], "A")
        self.assertNotIn("extra", s)

    def test_output_is_xbox_unless_native_is_chosen(self):
        self.assertEqual(settings.load(self.file)["output"], "xbox")
        s = settings.load(self.file)
        s["output"] = "native"
        settings.save(s, self.file)
        self.assertEqual(settings.load(self.file)["output"], "native")
        s["output"] = "playstation"
        settings.save(s, self.file)
        self.assertEqual(settings.load(self.file)["output"], "xbox")

    def test_corrupt_file_gives_defaults(self):
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(settings.load(self.file), settings.clean(None))

    def test_defaults_are_not_shared_between_loads(self):
        a = settings.load(self.file)
        a["mapping"]["A"] = "B"
        self.assertEqual(settings.load(self.file)["mapping"]["A"], "A")
        self.assertEqual(settings.DEFAULTS["mapping"]["A"], "A")


if __name__ == "__main__":
    unittest.main()
