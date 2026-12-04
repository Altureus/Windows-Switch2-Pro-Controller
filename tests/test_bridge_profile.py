"""The bridges must translate buttons exactly as before by default, and honour a
custom mapping. The Windows-only layers (HID, WinUSB, ViGEm, bleak) are stubbed."""
import sys
import types
import unittest
from unittest import mock

import _support  # noqa: F401
import remap
from test_remap import LEGACY_BUTTONS


class FakePad:
    def __init__(self):
        self.reset()
        self.rumble = (0, 0)

    def reset(self):
        self.buttons, self.lt, self.rt = 0, 0.0, 0.0
        self.left = self.right = (0.0, 0.0)

    def set_button(self, mask, pressed=True):
        if pressed:
            self.buttons |= mask

    def set_trigger_left(self, v):
        self.lt = v

    def set_trigger_right(self, v):
        self.rt = v

    def set_stick_left(self, x, y):
        self.left = (x, y)

    def set_stick_right(self, x, y):
        self.right = (x, y)

    def update(self):
        self.updated = True


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    return mod


class BridgeProfileTests(unittest.TestCase):
    def setUp(self):
        stubs = {
            "hid": _stub("hid"), "winusb": _stub("winusb"),
            "vigem": _stub("vigem", X360Pad=FakePad),
            "bleak": _stub("bleak", BleakClient=object, BleakScanner=object),
        }
        patcher = mock.patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("bridge", "ble_bridge", "ble_connect", "mapping"):
            sys.modules.pop(name, None)
            self.addCleanup(sys.modules.pop, name, None)
        import bridge
        import mapping
        self.bridge, self.mapping = bridge, mapping

    def state(self, *buttons):
        st = self.mapping.ParsedState()
        st.buttons = set(buttons)
        return st

    def test_default_feed_matches_the_original_table(self):
        for name in remap.SWITCH_BUTTONS:
            pad = FakePad()
            self.bridge.feed(pad, self.state(name))
            self.assertEqual(pad.buttons, LEGACY_BUTTONS.get(name, 0), name)
            self.assertEqual(pad.lt, 1.0 if name == "ZL" else 0.0, name)
            self.assertEqual(pad.rt, 1.0 if name == "ZR" else 0.0, name)

    def test_sticks_pass_through(self):
        pad = FakePad()
        st = self.state()
        st.lx, st.ly, st.rx, st.ry = 0.5, -0.25, -1.0, 1.0
        self.bridge.feed(pad, st)
        self.assertEqual((pad.left, pad.right), ((0.5, -0.25), (-1.0, 1.0)))

    def test_custom_mapping(self):
        self.bridge.apply_profile(button_map=dict(remap.POSITIONS_MAPPING, GL="LT", ZL="LB", C="GUIDE"))
        pad = FakePad()
        self.bridge.feed(pad, self.state("A", "GL", "ZL", "C"))
        self.assertEqual(pad.buttons, 0x2000 | 0x0100 | 0x0400)   # Xbox B + LB + Guide
        self.assertEqual((pad.lt, pad.rt), (1.0, 0.0))

    def test_deadzone_and_rumble_are_applied(self):
        self.bridge.apply_profile(deadzone=0.2, rumble=False)
        self.assertEqual(self.mapping.DEADZONE, 0.2)
        self.assertEqual(self.mapping._norm(2100, (1000, 3000)), 0.0)     # inside 20 %
        self.assertNotEqual(self.mapping._norm(2600, (1000, 3000)), 0.0)  # outside it
        self.assertFalse(self.bridge.RUMBLE)
        self.bridge.apply_profile(deadzone=9)
        self.assertEqual(self.mapping.DEADZONE, remap.MAX_DEADZONE)

    def test_none_leaves_the_profile_alone(self):
        before = dict(self.bridge.BUTTON_TO_XUSB)
        self.bridge.apply_profile()
        self.assertEqual(self.bridge.BUTTON_TO_XUSB, before)
        self.assertTrue(self.bridge.RUMBLE)

    def test_launcher_applies_the_saved_profile(self):
        import io
        import json
        import os
        import tempfile
        from contextlib import redirect_stdout
        sys.modules.pop("launch", None)
        self.addCleanup(sys.modules.pop, "launch", None)
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "settings.json")
            with open(cfg, "w", encoding="utf-8") as f:
                json.dump({"mapping": remap.POSITIONS_MAPPING, "deadzone": 0.12, "rumble": False}, f)
            out = io.StringIO()
            with redirect_stdout(out):
                launch._apply_profile(cfg)
        self.assertEqual(self.bridge.BUTTON_TO_XUSB["A"], 0x2000)
        self.assertAlmostEqual(self.mapping.DEADZONE, 0.12)
        self.assertFalse(self.bridge.RUMBLE)
        self.assertIn("button layout: positions", out.getvalue())
        self.assertIn("dead zone 12%", out.getvalue())
        self.assertIn("rumble off", out.getvalue())

    def test_launcher_is_quiet_with_default_settings(self):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout
        sys.modules.pop("launch", None)
        self.addCleanup(sys.modules.pop, "launch", None)
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                launch._apply_profile(os.path.join(tmp, "missing.json"))
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(self.bridge.BUTTON_TO_XUSB, LEGACY_BUTTONS)

    # ---- Bluetooth feeder ----------------------------------------------------
    def ble_report(self, blec, *buttons, sticks=(2048, 2048, 2048, 2048)):
        bits = 0
        for name in buttons:
            bits |= blec.SWITCH_BUTTONS[name]
        lx, ly, rx, ry = sticks
        data = bytearray(16)
        data[4:8] = bits.to_bytes(4, "little")
        data[10:13] = (lx | (ly << 12)).to_bytes(3, "little")
        data[13:16] = (rx | (ry << 12)).to_bytes(3, "little")
        return bytes(data)

    def test_bluetooth_default_matches_the_original_table(self):
        import ble_bridge
        import ble_connect as blec
        for name in blec.SWITCH_BUTTONS:
            pad, counter = FakePad(), {"n": 0}
            ble_bridge.make_feeder(pad, counter)(None, self.ble_report(blec, name))
            self.assertEqual(pad.buttons, LEGACY_BUTTONS.get(name, 0), name)
            self.assertEqual(pad.lt, 1.0 if name == "ZL" else 0.0, name)
            self.assertEqual(pad.rt, 1.0 if name == "ZR" else 0.0, name)
            self.assertEqual(counter["n"], 1)

    def test_bluetooth_custom_mapping(self):
        import ble_bridge
        import ble_connect as blec
        self.bridge.apply_profile(button_map=dict(remap.DEFAULT_MAPPING, GL="LT", GR="RT", ZL="A",
                                                  ZR="NONE"))
        pad = FakePad()
        feeder = ble_bridge.make_feeder(pad, {"n": 0})
        feeder(None, self.ble_report(blec, "GL", "ZL", "ZR"))
        self.assertEqual(pad.buttons, 0x1000)
        self.assertEqual((pad.lt, pad.rt), (1.0, 0.0))
        feeder(None, self.ble_report(blec, "GR"))
        self.assertEqual((pad.buttons, pad.lt, pad.rt), (0, 0.0, 1.0))

    # ---- telling the control panel what is pressed (the Tester) ----------------
    class FakeLive:
        def __init__(self):
            self.seen = []

        def publish(self, buttons, lx, ly, rx, ry):
            self.seen.append((set(buttons), lx, ly, rx, ry))

    def test_nothing_is_shared_unless_asked(self):
        self.assertIsNone(self.bridge.LIVE)
        self.bridge.publish({"A"}, 0, 0, 0, 0)               # a no-op, not an error

    def test_usb_state_is_shared_as_the_controller_sent_it(self):
        live = self.bridge.LIVE = self.FakeLive()
        self.bridge.apply_profile(button_map=dict(remap.DEFAULT_MAPPING, A="B", C="NONE"))
        self.bridge.publish({"A", "C"}, 0.5, -0.5, 0.0, 1.0)
        self.assertEqual(live.seen, [({"A", "C"}, 0.5, -0.5, 0.0, 1.0)])   # before any remapping

    def test_a_failing_share_never_reaches_the_bridge_loop(self):
        self.bridge.LIVE = mock.Mock()
        self.bridge.LIVE.publish.side_effect = OSError("file went away")
        self.bridge.publish({"A"}, 0, 0, 0, 0)

    def test_bluetooth_state_is_shared_too(self):
        import ble_bridge
        import ble_connect as blec
        live = self.bridge.LIVE = self.FakeLive()
        pad = FakePad()
        feeder = ble_bridge.make_feeder(pad, {"n": 0})
        low, high = self.mapping.STICK_CAL["LX"]
        feeder(None, self.ble_report(blec, "CAPTURE", "GL", "UP", sticks=(high, 2048, 2048, 2048)))
        buttons, lx, _ly, _rx, _ry = live.seen[-1]
        self.assertEqual(buttons, {"CAPTURE", "GL", "UP"})    # CAPTURE is unmapped but still shown
        self.assertEqual(lx, 1.0)
        self.assertEqual(pad.left[0], 1.0)                    # and the pad still gets the stick

    def test_launcher_opens_the_shared_file_when_given_one(self):
        import os
        import tempfile
        import livestate
        sys.modules.pop("launch", None)
        self.addCleanup(sys.modules.pop, "launch", None)
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, livestate.FILE_NAME)
            reader = livestate.Reader(path)
            launch._share_live_state(path)
            try:
                self.bridge.publish({"HOME"}, 0, 0, 0, 0)
                self.assertEqual(reader.read()["buttons"], {"HOME"})
            finally:
                self.bridge.LIVE.close()
                reader.close()

    def test_launcher_carries_on_if_the_shared_file_cannot_be_opened(self):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout
        sys.modules.pop("launch", None)
        self.addCleanup(sys.modules.pop, "launch", None)
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                launch._share_live_state(os.path.join(tmp, "no-such-folder", "x.bin"))
        self.assertIsNone(self.bridge.LIVE)
        self.assertIn("the Tester will not show input", out.getvalue())

    # ---- native mode -------------------------------------------------------------
    def test_output_is_part_of_the_profile(self):
        self.assertEqual(self.bridge.OUTPUT, "xbox")
        self.bridge.apply_profile(output="native")
        self.assertEqual(self.bridge.OUTPUT, "native")
        self.bridge.apply_profile(output="something else")       # ignored
        self.bridge.apply_profile()
        self.assertEqual(self.bridge.OUTPUT, "native")
        self.bridge.apply_profile(output="xbox")
        self.assertEqual(self.bridge.OUTPUT, "xbox")

    def test_launcher_applies_the_saved_output_and_the_command_line_wins(self):
        import io
        import json
        import os
        import tempfile
        from contextlib import redirect_stdout
        sys.modules.pop("launch", None)
        self.addCleanup(sys.modules.pop, "launch", None)
        import launch
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "settings.json")
            with open(cfg, "w", encoding="utf-8") as f:
                json.dump({"output": "native"}, f)
            out = io.StringIO()
            with redirect_stdout(out):
                launch._apply_profile(cfg)
                launch._announce_output()
        self.assertEqual(self.bridge.OUTPUT, "native")
        self.assertIn("[launch] output: native", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            launch._apply_output("xbox")
            launch._announce_output()
        self.assertEqual(self.bridge.OUTPUT, "xbox")
        self.assertEqual(out.getvalue(), "")                      # Xbox is the quiet default

    class FakeNativePad:
        def __init__(self):
            self.states = []

        def set_state(self, buttons, lx, ly, rx, ry, extra=None):
            self.states.append((set(buttons), lx, ly, rx, ry, extra))

    def test_native_feeder_passes_the_controller_through(self):
        import ble_bridge
        import ble_connect as blec
        live = self.bridge.LIVE = self.FakeLive()
        # a mapping and a dead zone that must NOT touch what the host gets
        self.bridge.apply_profile(button_map=dict(remap.DEFAULT_MAPPING, A="B", C="NONE"),
                                  deadzone=0.3)
        pad, counter = self.FakeNativePad(), {"n": 0}
        feeder = ble_bridge.make_native_feeder(pad, counter)
        low, high = self.mapping.STICK_CAL["LX"]
        middle = (low + high) // 2
        nudge = middle + (high - low) // 20                       # 10 % out: inside the dead zone
        data = self.ble_report(blec, "A", "C", "GL", sticks=(nudge, 2048, 2048, 2048))
        feeder(None, data)
        buttons, lx, _ly, _rx, _ry, extra = pad.states[-1]
        self.assertEqual(buttons, {"A", "C", "GL"})
        self.assertAlmostEqual(lx, 0.1, delta=0.01)
        self.assertEqual(extra, data)                             # motion, battery and the rest
        self.assertEqual(live.seen[-1][0], {"A", "C", "GL"})      # the Tester sees it too
        self.assertEqual(counter["n"], 1)
        feeder(None, self.ble_report(blec, sticks=(high + 500, 0, 2048, 2048)))
        self.assertEqual(pad.states[-1][1], 1.0)                  # held inside -1 .. 1
        feeder(None, b"short")
        self.assertEqual(counter["n"], 2)

    def test_host_settings_become_commands_for_the_real_controller(self):
        import types as types_
        import ble_bridge
        import ble_connect as blec
        pad = types_.SimpleNamespace(feature_mask=0x27, features=0x27, leds=0x01)
        sent = {"features": 0, "leds": 0}
        self.assertEqual(ble_bridge._setting_commands(pad, sent), [
            (blec.COMMAND_FEATURE, blec.SUB_FEATURE_INIT, bytes([0x27, 0, 0, 0])),
            (blec.COMMAND_FEATURE, blec.SUB_FEATURE_ENABLE, bytes([0x27, 0, 0, 0])),
            (ble_bridge.COMMAND_LEDS, ble_bridge.SUB_SET_LEDS, bytes([0x01]) + bytes(7)),
        ])
        self.assertEqual(ble_bridge._setting_commands(pad, sent), [])     # nothing new
        pad.features = 0x23                                               # motion switched off
        self.assertEqual(ble_bridge._setting_commands(pad, sent), [
            (blec.COMMAND_FEATURE, ble_bridge.SUB_FEATURE_DISABLE, bytes([0x04, 0, 0, 0]))])
        pad.leds = 0x03
        self.assertEqual(ble_bridge._setting_commands(pad, sent), [
            (ble_bridge.COMMAND_LEDS, ble_bridge.SUB_SET_LEDS, bytes([0x03]) + bytes(7))])

    def test_motion_is_asked_of_the_real_controller_before_any_host_asks(self):
        # Kaepora's own reader only reads HID and never sets the controller up
        import ble_bridge
        import ble_connect as blec
        import ns2pro
        self.assertEqual(ble_bridge._setting_commands(ns2pro.VirtualPro(), {"features": 0, "leds": 0}), [
            (blec.COMMAND_FEATURE, blec.SUB_FEATURE_INIT, bytes([0x04, 0, 0, 0])),
            (blec.COMMAND_FEATURE, blec.SUB_FEATURE_ENABLE, bytes([0x04, 0, 0, 0])),
        ])

    def test_bluetooth_bridge_says_why_native_mode_cannot_start(self):
        import asyncio
        import io
        from contextlib import redirect_stdout
        import ble_bridge
        self.bridge.apply_profile(output="native")
        error = ble_bridge.native.NativeError("driver_missing", "Native mode needs the driver.")
        out = io.StringIO()
        with mock.patch.object(ble_bridge.native, "NativePad") as pad, redirect_stdout(out):
            pad.return_value.open.side_effect = error
            result = asyncio.run(ble_bridge.run())
        self.assertEqual(result, "quit")
        self.assertIn("[ble-bridge] native mode cannot start (driver_missing): "
                      "Native mode needs the driver.", out.getvalue())

    def native_usb_run(self, reports, wake=True):
        """Run bridge.run_native() against a fake controller that sends these reports
        (None = a read that timed out), then goes quiet. -> (result, output, woken)."""
        import io
        from contextlib import redirect_stdout
        bridge = self.bridge
        queue = list(reports)
        woken = []
        reads = {"n": 0}

        def read_report(_h, _length, _timeout):
            reads["n"] += 1
            return queue.pop(0) if queue else None

        def wake_():
            woken.append(reads["n"])
            return wake

        bridge.hid.find_device = lambda: {"path": "pad", "in_len": 64,
                                          "product": "Switch 2 Pro Controller"}
        bridge.hid.open_for_read = lambda path, write=False: "handle"
        bridge.hid.read_report = read_report
        bridge.hid.close = lambda h: None
        bridge.winusb.wake = wake_
        out = io.StringIO()
        with mock.patch.object(bridge.time, "sleep"), redirect_stdout(out):
            result = bridge.run_native(stop_when=lambda: reads["n"] >= len(reports) + 4)
        return result, out.getvalue(), woken

    def usb_report(self, *buttons):
        rep = bytearray(64)
        rep[0] = self.mapping.REPORT_ID
        for name in buttons:
            index, bit = self.mapping.BUTTON_BITS[name]
            rep[index] |= 1 << bit
        return bytes(rep)

    def test_native_usb_makes_no_pad_and_reads_along(self):
        live = self.bridge.LIVE = self.FakeLive()
        created = []
        self.bridge.X360Pad = lambda: created.append(1)
        self.bridge.apply_profile(output="native")
        result, text, woken = self.native_usb_run([self.usb_report("A"), self.usb_report("B", "ZL")])
        self.assertEqual(result, "switch")
        self.assertEqual(created, [])                              # no Xbox pad in native mode
        self.assertIn("[bridge] native mode:", text)
        self.assertIn("[bridge] attached to 'Switch 2 Pro Controller' (report len 64). "
                      "Native mode.", text)
        self.assertIn("[bridge] native mode stopped.", text)
        self.assertEqual([seen[0] for seen in live.seen], [{"A"}, {"B", "ZL"}])
        self.assertEqual(woken, [])                                # it was already talking

    def test_native_usb_wakes_a_controller_that_stays_quiet(self):
        self.bridge.apply_profile(output="native")
        _result, text, woken = self.native_usb_run([None] * 6)
        self.assertEqual(woken, [self.bridge.WAKE_AFTER_MISSES])   # once, not on every miss
        self.assertIn("woke controller", text)

    def test_native_usb_reads_the_other_report_too(self):
        import ns2pro
        live = self.bridge.LIVE = self.FakeLive()
        pad = ns2pro.VirtualPro()
        pad.set_state({"X", "GR", "LEFT"}, 0.0, 1.0, -1.0, 0.0)
        report = bytes(pad.report(ns2pro.REPORT_COMMON))           # what Steam switches it to
        self.assertEqual(report[0], self.mapping.COMMON_REPORT_ID)
        self.assertIsNone(self.mapping.parse_any(b"\x02" + bytes(63)))
        self.assertIsNone(self.mapping.parse_any(b""))
        self.bridge.apply_profile(output="native")
        self.native_usb_run([report])
        buttons, _lx, ly, rx, _ry = live.seen[-1]
        self.assertEqual(buttons, {"X", "GR", "LEFT"})
        self.assertEqual((ly, rx), (1.0, -1.0))


if __name__ == "__main__":
    unittest.main()
