"""The shared file the bridge reports the controller's state in, for the Tester."""
import os
import tempfile
import time
import unittest

import _support  # noqa: F401
import livestate
import remap


class LiveStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "sub", livestate.FILE_NAME)
        self.reader = livestate.Reader(self.path)          # makes the folder and the file
        self.addCleanup(self.reader.close)

    def writer(self):
        writer = livestate.Writer(self.path)
        self.addCleanup(writer.close)
        return writer

    def test_nothing_until_the_bridge_writes(self):
        self.assertEqual(os.path.getsize(self.path), livestate.SIZE)
        self.assertIsNone(self.reader.read())

    def test_buttons_and_sticks_come_through(self):
        self.writer().publish({"A", "ZR", "GL", "CAPTURE"}, 0.5, -1.0, 0.0, 1.0)
        state = self.reader.read()
        self.assertEqual(state["buttons"], {"A", "ZR", "GL", "CAPTURE"})
        self.assertAlmostEqual(state["lx"], 0.5, places=3)
        self.assertEqual((state["ly"], state["rx"], state["ry"]), (-1.0, 0.0, 1.0))

    def test_every_button_has_its_own_bit(self):
        writer = self.writer()
        for name in livestate.BUTTONS:
            writer.publish([name], 0, 0, 0, 0)
            self.assertEqual(self.reader.read()["buttons"], {name})
        writer.publish(livestate.BUTTONS, 0, 0, 0, 0)
        self.assertEqual(self.reader.read()["buttons"], set(livestate.BUTTONS))

    def test_covers_exactly_the_controller_buttons_the_app_knows(self):
        self.assertEqual(set(livestate.BUTTONS), set(remap.SWITCH_BUTTONS))
        self.assertEqual(len(set(livestate.BUTTONS)), len(livestate.BUTTONS))

    def test_out_of_range_sticks_and_unknown_names_are_harmless(self):
        self.writer().publish({"A", "TURBO"}, 7.0, -7.0, float("0.25"), 0)
        state = self.reader.read()
        self.assertEqual(state["buttons"], {"A"})
        self.assertEqual((state["lx"], state["ly"]), (1.0, -1.0))

    def test_old_state_is_not_shown(self):
        self.writer().publish({"B"}, 0, 0, 0, 0)
        now = time.time()
        self.assertIsNotNone(self.reader.read(now=now))
        self.assertIsNone(self.reader.read(now=now + livestate.STALE_AFTER + 0.1))
        self.assertIsNone(self.reader.read(now=now - 5))       # the clock jumped back

    def test_clear_blanks_it_at_once(self):
        writer = self.writer()
        writer.publish({"B"}, 0, 0, 0, 0)
        writer.clear()
        self.assertIsNone(self.reader.read())

    def test_latest_write_wins_and_the_file_never_grows(self):
        writer = self.writer()
        for i in range(500):
            writer.publish({"X"} if i % 2 else {"Y"}, 0, 0, 0, 0)
        self.assertEqual(self.reader.read()["buttons"], {"X"})
        self.assertEqual(os.path.getsize(self.path), livestate.SIZE)

    def test_a_second_window_reuses_the_file(self):
        self.writer().publish({"HOME"}, 0, 0, 0, 0)
        again = livestate.Reader(self.path)                # must not wipe or resize it
        self.addCleanup(again.close)
        self.assertEqual(again.read()["buttons"], {"HOME"})

    def test_the_bridge_can_run_without_the_window(self):
        alone = os.path.join(os.path.dirname(self.path), "alone.bin")
        writer = livestate.Writer(alone)
        self.addCleanup(writer.close)
        writer.publish({"C"}, 0, 0, 0, 0)
        self.assertEqual(os.path.getsize(alone), livestate.SIZE)

    def test_a_folder_that_cannot_be_made_is_an_error_not_a_crash_later(self):
        blocker = os.path.join(os.path.dirname(self.path), "file")
        open(blocker, "w").close()
        with self.assertRaises(OSError):
            livestate.Reader(os.path.join(blocker, "x", livestate.FILE_NAME))
        with self.assertRaises(OSError):
            livestate.Writer(os.path.join(blocker, "x", livestate.FILE_NAME))


if __name__ == "__main__":
    unittest.main()
