import unittest

import _support  # noqa: F401
from status import BridgeStatus


class StatusTests(unittest.TestCase):
    def test_bluetooth_session(self):
        s = BridgeStatus()
        self.assertEqual(s.feed("[launch] === No USB cable -> WIRELESS bridge (plug in to go wired). ==="), [])
        self.assertEqual(s.transport, "bluetooth")
        self.assertEqual(s.feed("[ble-bridge] >>> In Dolphin, choose device  XInput/1/Gamepad  <<<"),
                         [("slot", 1)])
        self.assertEqual(s.feed("[ble-bridge] connected to AA:BB:CC:DD:EE:FF."),
                         [("connected", "bluetooth", "AA:BB:CC:DD:EE:FF")])
        self.assertTrue(s.connected)
        self.assertEqual(s.feed("[ble-bridge] live:   250 reports/s (1250 total)"), [("rate", 250.0)])
        self.assertEqual(
            s.feed("[ble-bridge] controller disconnected -- holding the pad, reconnecting..."),
            [("disconnected", "bluetooth", "controller disconnected")])
        self.assertFalse(s.connected)
        self.assertIsNone(s.rate)

    def test_retry_errors_while_searching_are_not_disconnects(self):
        s = BridgeStatus()
        for _ in range(3):
            self.assertEqual(s.feed("[ble-bridge] connection error (TimeoutError: ) -- retrying..."), [])

    def test_usb_session(self):
        s = BridgeStatus()
        s.feed("[bridge] creating virtual Xbox 360 pad via ViGEmBus...")
        self.assertEqual(s.transport, "usb")
        s.feed("[bridge] >>> In Dolphin, choose device  XInput/0/Gamepad  <<<")
        self.assertEqual(s.slot, 0)
        ev = s.feed("[bridge] attached to 'Pro Controller' (report len 64). Translating -> Xbox 360 pad.")
        self.assertEqual(ev, [("connected", "usb", "Pro Controller")])
        self.assertEqual(s.feed("[bridge] attached to 'Pro Controller' (report len 64)."), [])
        ev = s.feed("[bridge] controller away -- holding the pad, waiting for it...")
        self.assertEqual(ev, [("disconnected", "usb", "controller unplugged or asleep")])

    def test_auto_mode_switching(self):
        s = BridgeStatus()
        s.feed("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        self.assertEqual(s.feed("[launch] USB cable detected -> switching to WIRED..."),
                         [("disconnected", "bluetooth", "switched to USB")])
        s.feed("[launch] === USB cable present -> WIRED bridge (unplug to go wireless). ===")
        self.assertEqual(s.transport, "usb")
        s.feed("[bridge] attached to 'Pro Controller' (report len 64).")
        self.assertEqual(s.feed("[launch] USB cable removed -> switching to WIRELESS..."),
                         [("disconnected", "usb", "USB cable removed")])

    def test_slot_cleared_when_pad_removed_and_on_stop(self):
        s = BridgeStatus()
        s.feed("[bridge] >>> In Dolphin, choose device  XInput/2/Gamepad  <<<")
        s.feed("[bridge] virtual pad removed.")
        self.assertIsNone(s.slot)
        s.feed("[ble-bridge] >>> In Dolphin, choose device  XInput/2/Gamepad  <<<")
        s.feed("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        self.assertEqual(s.stopped(), [("disconnected", "bluetooth", "bridge stopped")])
        self.assertEqual((s.slot, s.transport, s.connected), (None, None, False))
        self.assertEqual(s.stopped(), [])

    def test_problems(self):
        s = BridgeStatus()
        self.assertIn(("problem", "driver_missing"),
                      s.feed("vigem.ViGEmError: vigem_connect failed: BUS_NOT_FOUND"))
        self.assertIn(("problem", "bleak_missing"),
                      s.feed("[launch] The wireless path needs the 'bleak' package. Install it with:"))
        self.assertIn(("problem", "steam"), s.feed(
            "[ble-bridge]   TIP: Steam (which now detects the Switch 2 Pro) is "
            "probably holding the controller's Bluetooth. CLOSE STEAM and retry."))

    def test_unrelated_lines_are_ignored(self):
        s = BridgeStatus()
        self.assertEqual(s.feed("[ble-bridge] controller not seen -- still looking"), [])
        self.assertEqual(s.feed(""), [])


if __name__ == "__main__":
    unittest.main()
