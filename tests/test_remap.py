import unittest

import _support  # noqa: F401
import remap

# The table bridge.py shipped with before remapping existed (XUSB wButtons bits).
LEGACY_BUTTONS = {
    "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000,
    "UP": 0x0001, "DOWN": 0x0002, "LEFT": 0x0004, "RIGHT": 0x0008,
    "L": 0x0100, "R": 0x0200, "MINUS": 0x0020, "PLUS": 0x0010,
    "L3": 0x0040, "R3": 0x0080, "GL": 0x0200, "GR": 0x0200, "HOME": 0x0400,
}


class RemapTests(unittest.TestCase):
    def test_default_mapping_reproduces_the_original_behaviour(self):
        buttons, lt, rt = remap.compile_mapping(remap.DEFAULT_MAPPING)
        self.assertEqual(buttons, LEGACY_BUTTONS)
        self.assertEqual(lt, frozenset({"ZL"}))
        self.assertEqual(rt, frozenset({"ZR"}))

    def test_every_switch_button_has_a_default_and_a_label(self):
        self.assertEqual(set(remap.DEFAULT_MAPPING), set(remap.SWITCH_BUTTONS))
        self.assertEqual(set(remap.SWITCH_LABELS), set(remap.SWITCH_BUTTONS))
        self.assertTrue(all(t in remap.TARGETS for t in remap.DEFAULT_MAPPING.values()))

    def test_target_labels_are_unique(self):
        labels = [label for label, _bit in remap.TARGETS.values()]
        self.assertEqual(len(labels), len(set(labels)))

    def test_positions_preset_swaps_face_buttons_only(self):
        buttons, lt, rt = remap.compile_mapping(remap.POSITIONS_MAPPING)
        self.assertEqual(buttons["A"], LEGACY_BUTTONS["B"])
        self.assertEqual(buttons["B"], LEGACY_BUTTONS["A"])
        self.assertEqual(buttons["X"], LEGACY_BUTTONS["Y"])
        self.assertEqual(buttons["Y"], LEGACY_BUTTONS["X"])
        rest = {k: v for k, v in buttons.items() if k not in "ABXY"}
        self.assertEqual(rest, {k: v for k, v in LEGACY_BUTTONS.items() if k not in "ABXY"})
        self.assertEqual((lt, rt), (frozenset({"ZL"}), frozenset({"ZR"})))

    def test_custom_mapping_triggers_and_unmapped(self):
        buttons, lt, rt = remap.compile_mapping({"GL": "LT", "GR": "RT", "ZL": "LB", "C": "NONE",
                                                 "CAPTURE": "BACK"})
        self.assertEqual(lt, frozenset({"GL"}))
        self.assertEqual(rt, frozenset({"GR", "ZR"}))
        self.assertEqual(buttons["ZL"], 0x0100)
        self.assertEqual(buttons["CAPTURE"], 0x0020)
        self.assertNotIn("C", buttons)
        self.assertNotIn("GL", buttons)

    def test_clean_mapping_drops_junk_and_fills_gaps(self):
        m = remap.clean_mapping({"A": "B", "BOGUS": "A", "X": "NOPE", "Y": 7})
        self.assertEqual(m["A"], "B")
        self.assertEqual(m["X"], "X")
        self.assertEqual(m["Y"], "Y")
        self.assertNotIn("BOGUS", m)
        self.assertEqual(remap.clean_mapping("nonsense"), remap.DEFAULT_MAPPING)

    def test_preset_name(self):
        self.assertEqual(remap.preset_name(remap.DEFAULT_MAPPING), "labels")
        self.assertEqual(remap.preset_name(remap.POSITIONS_MAPPING), "positions")
        self.assertEqual(remap.preset_name(dict(remap.DEFAULT_MAPPING, C="A")), "custom")

    def test_clean_deadzone(self):
        self.assertEqual(remap.clean_deadzone(0.12), 0.12)
        self.assertEqual(remap.clean_deadzone(-1), 0.0)
        self.assertEqual(remap.clean_deadzone(5), remap.MAX_DEADZONE)
        self.assertEqual(remap.clean_deadzone("x"), remap.DEFAULT_DEADZONE)
        self.assertEqual(remap.clean_deadzone(float("nan")), remap.DEFAULT_DEADZONE)


if __name__ == "__main__":
    unittest.main()
