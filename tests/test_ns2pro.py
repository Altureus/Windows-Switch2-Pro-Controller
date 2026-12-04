"""The virtual Switch 2 Pro Controller: its USB identity, reports and command replies,
by itself and as a host sees it through the USB/IP server."""
import ast
import os
import struct
import time
import unittest

import _support
import mapping
import ns2pro
import remap
import usbip
from _usbip_client import Client

PROCON2 = _support.PROCON2


def command(code, sub, data=b""):
    """A command packet as a host sends it over USB."""
    return bytes([code, 0x91, 0x00, sub, 0x00, len(data), 0x00, 0x00]) + data


def descriptors(config):
    """[(type, bytes)] of a configuration descriptor's parts."""
    parts, at = [], 0
    while at < len(config):
        parts.append((config[at + 1], config[at:at + config[at]]))
        at += config[at]
    return parts


def hid_reports(descriptor):
    """{(kind, report id): bits} from a HID report descriptor's main items."""
    sizes, size, count, report, at = {}, 0, 0, 0, 0
    while at < len(descriptor):
        head = descriptor[at]
        length = (0, 1, 2, 4)[head & 3]
        value = int.from_bytes(descriptor[at + 1:at + 1 + length], "little")
        tag = head & 0xFC
        if tag == 0x74:
            size = value
        elif tag == 0x94:
            count = value
        elif tag == 0x84:
            report = value
        elif tag in (0x80, 0x90):
            key = ("in" if tag == 0x80 else "out", report)
            sizes[key] = sizes.get(key, 0) + size * count
        at += 1 + length
    return sizes


class IdentityTests(unittest.TestCase):
    def test_device_descriptor(self):
        d = ns2pro.DEVICE_DESCRIPTOR
        self.assertEqual((len(d), d[0], d[1]), (18, 18, 1))
        usb, cls, sub, proto, ep0, vid, pid, release = struct.unpack_from("<HBBBBHHH", d, 2)
        self.assertEqual((usb, cls, sub, proto, ep0), (0x0200, 0xEF, 0x02, 0x01, 64))
        self.assertEqual((vid, pid, release), (0x057E, 0x2069, 0x0101))
        self.assertEqual(tuple(d[14:18]), (1, 2, 3, 1))        # strings 1, 2, 3; 1 configuration

    def test_configuration_is_the_real_controllers(self):
        config = ns2pro.CONFIG_DESCRIPTOR
        self.assertEqual(struct.unpack_from("<H", config, 2)[0], len(config))
        self.assertEqual(tuple(config[4:9]), (2, 1, 4, 0xC0, 0xFA))     # 2 interfaces, self powered
        # byte for byte what a firmware 1.1.5 controller sends, except the length
        # of the HID report descriptor, which is this project's own
        real = bytes.fromhex(
            "09025000020104c0fa" "080b000103000000" "090400000203000005" "092111010001226100"
            "07058103400004" "07050103400004" "080b0101ff000000" "0904010002ff000006"
            "07050202400000" "07058202400000")
        same = bytearray(config)
        same[33:35] = real[33:35]
        self.assertEqual(bytes(same), real)
        self.assertEqual(struct.unpack_from("<H", config, 33)[0], len(ns2pro.REPORT_DESCRIPTOR))

    def test_interfaces_and_endpoints(self):
        self.assertEqual(usbip.interfaces_of(ns2pro.CONFIG_DESCRIPTOR),
                         [(0x03, 0, 0), (0xFF, 0, 0)])
        endpoints = [(p[2], p[3], struct.unpack_from("<H", p, 4)[0], p[6])
                     for kind, p in descriptors(ns2pro.CONFIG_DESCRIPTOR) if kind == 5]
        self.assertEqual(endpoints, [(0x81, 3, 64, 4), (0x01, 3, 64, 4),      # interrupt, 4 ms
                                     (0x02, 2, 64, 0), (0x82, 2, 64, 0)])     # bulk

    def test_report_descriptor_declares_the_three_reports(self):
        self.assertEqual(hid_reports(ns2pro.REPORT_DESCRIPTOR),
                         {("in", 0x05): 63 * 8, ("in", 0x09): 63 * 8, ("out", 0x02): 63 * 8})
        self.assertEqual(ns2pro.REPORT_DESCRIPTOR[-1], 0xC0)

    def test_strings(self):
        pad = ns2pro.VirtualPro()
        self.assertEqual(pad.string(1)[2:].decode("utf-16-le"), "Nintendo")
        self.assertEqual(pad.string(2)[2:].decode("utf-16-le"), "Switch 2 Pro Controller")
        self.assertEqual(pad.string(3)[2:].decode("utf-16-le"), ns2pro.SERIAL)
        # Windows names the game controller after string 5, the HID interface's
        for index in (4, 5, 6):
            self.assertEqual(pad.string(index)[2:].decode("utf-16-le"),
                             "Switch 2 Pro Controller")
        for missing in (7, 8, 0x10):
            self.assertIsNone(pad.string(missing))

    def test_windows_is_told_to_use_winusb_for_the_command_interface(self):
        # the three answers a real controller gives, as recorded from one
        self.assertEqual(ns2pro.VirtualPro().string(0xEE).hex(),
                         "12034d005300460054003100300030000100")
        self.assertEqual(ns2pro.ms_compat_id().hex(),
                         "28000000000104000100000000000000010157494e555342"
                         "00000000000000000000000000000000")
        real = ns2pro.ms_properties(ns2pro.REAL_INTERFACE_GUID)
        self.assertEqual(real[:20].hex(), "8e00000000010500010084000000010000002800")
        self.assertEqual(len(real), 0x8E)
        self.assertEqual(real[20:60].decode("utf-16-le"), "DeviceInterfaceGUID\0")
        self.assertEqual(real[60:64].hex(), "4e000000")
        self.assertEqual(real[64:].decode("utf-16-le"), ns2pro.REAL_INTERFACE_GUID + "\0")

    def test_its_own_interface_guid_and_serial_tell_it_from_a_real_one(self):
        self.assertNotEqual(ns2pro.INTERFACE_GUID.lower(), ns2pro.REAL_INTERFACE_GUID.lower())
        self.assertRegex(ns2pro.INTERFACE_GUID, r"^\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}$")
        pad = ns2pro.VirtualPro()
        self.assertIn(ns2pro.INTERFACE_GUID.encode("utf-16-le"),
                      pad.control(struct.pack("<BBHHH", 0xC1, 1, 0, 5, 255), b""))
        self.assertEqual(len(ns2pro.SERIAL), 16)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.pad = ns2pro.VirtualPro()

    def test_button_tables_cover_the_same_buttons(self):
        self.assertEqual(set(ns2pro.BUTTONS), set(remap.SWITCH_BUTTONS))
        self.assertEqual(set(ns2pro.BUTTONS), set(mapping.BUTTON_BITS))
        bits = list(ns2pro.COMMON_BUTTONS.values())
        self.assertEqual(len(set(bits)), len(bits))

    def test_report_05_buttons_are_the_bluetooth_reports(self):
        with open(os.path.join(PROCON2, "ble_connect.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        table = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], "id", "") == "SWITCH_BUTTONS")
        self.assertEqual(ns2pro.COMMON_BUTTONS, table)

    def test_this_projects_own_reader_understands_report_09(self):
        self.pad.report_id = ns2pro.REPORT_PRO
        for name in ns2pro.BUTTONS:
            self.pad.set_state([name], 0, 0, 0, 0)
            report = self.pad.report()
            self.assertTrue(mapping.is_target_report(report))
            self.assertEqual(mapping.parse(report).buttons, {name})
        self.pad.set_state({"A", "ZL", "GR", "C"}, 1.0, -1.0, -0.5, 0.25)
        report = self.pad.report()
        self.assertEqual((len(report), report[0], report[2]), (64, 0x09, 0x23))
        self.assertEqual(mapping.parse(report).buttons, {"A", "ZL", "GR", "C"})
        left = mapping._unpack_12bit(report, 6, 7, 8)
        right = mapping._unpack_12bit(report, 9, 10, 11)
        self.assertEqual(left, (0x800 + 2047, 0x800 - 2047))
        self.assertEqual(right, (0x800 - 1024, 0x800 + 512))
        self.assertEqual(report[13:], bytes(51))

    def test_sticks_match_the_calibration_it_reports(self):
        # centre 0x800, 2047 above and 2048 below: what read_memory hands a host
        cal = ns2pro.read_memory(self.pad.memory, 0x130A8, 9)
        centre = mapping._unpack_12bit(cal, 0, 1, 2)
        above = mapping._unpack_12bit(cal, 3, 4, 5)
        below = mapping._unpack_12bit(cal, 6, 7, 8)
        self.assertEqual((centre, above, below), ((0x800, 0x800), (2047, 2047), (2048, 2048)))
        self.assertEqual(ns2pro.stick_raw(0.0), centre[0])
        self.assertEqual(ns2pro.stick_raw(1.0), centre[0] + above[0])
        self.assertGreaterEqual(ns2pro.stick_raw(-1.0), centre[0] - below[0])
        self.assertEqual((ns2pro.stick_raw(9.0), ns2pro.stick_raw(-9.0)), (4095, 1))

    def test_until_a_host_asks_it_sends_report_05_with_motion(self):
        # so a program that only reads HID (Kaepora's own reader) gets motion too
        self.assertEqual((self.pad.report_id, self.pad.feature_mask, self.pad.features),
                         (ns2pro.REPORT_COMMON, ns2pro.FEATURE_MOTION, ns2pro.FEATURE_MOTION))
        self.assertEqual(self.pad.report()[0], 0x05)

    def test_report_05(self):
        self.pad.report_id = ns2pro.REPORT_COMMON
        self.pad.command(command(0x0C, 0x03))                    # every feature off
        self.pad.set_state({"B", "UP", "GL", "HOME"}, 0.0, 1.0, -1.0, 0.0)
        r = self.pad.report()
        self.assertEqual((len(r), r[0]), (64, 0x05))
        self.assertEqual(struct.unpack_from("<I", r, 5)[0], 0x04 | 0x20000 | 0x2000000 | 0x1000)
        self.assertEqual(mapping._unpack_12bit(r, 0x0B, 0x0C, 0x0D), (0x800, 4095))   # up is high
        self.assertEqual(mapping._unpack_12bit(r, 0x0E, 0x0F, 0x10), (1, 0x800))
        self.assertEqual(struct.unpack_from("<HB", r, 0x20), (3800, 0x20))             # battery
        self.assertEqual(r[0x2B:0x3D], bytes(18))              # no motion while it is off

    def test_report_05_carries_the_controllers_battery_and_motion(self):
        self.pad.report_id = ns2pro.REPORT_COMMON
        bluetooth = bytearray(63)
        struct.pack_into("<HB", bluetooth, 0x1F, 4012, 0x34)                 # charging
        bluetooth[0x2A:0x2E] = b"\x11\x22\x33\x44"                           # its own clock
        bluetooth[0x2E:0x3C] = bytes(range(0xA0, 0xAE))                      # temp, accel, gyro
        self.pad.set_state((), 0, 0, 0, 0, extra=bytes(bluetooth))
        r = self.pad.report()
        self.assertEqual(struct.unpack_from("<HB", r, 0x20), (4012, 0x34))
        self.assertEqual(r[0x2F:0x3D], bytes(range(0xA0, 0xAE)))   # motion is on from the start
        self.assertEqual(struct.unpack_from("<I", r, 0x2B)[0], 1)   # its own steady clock
        self.pad.command(command(0x0C, 0x05, bytes([0x04, 0, 0, 0])))   # a host turns it off
        self.assertEqual(self.pad.report()[0x2B:0x3D], bytes(18))
        self.pad.command(command(0x0C, 0x02, bytes([0x27, 0, 0, 0])))
        self.pad.command(command(0x0C, 0x04, bytes([0x27, 0, 0, 0])))
        r = self.pad.report()
        self.assertEqual(r[0x2F:0x3D], bytes(range(0xA0, 0xAE)))

    def test_clocks_step_by_one_report(self):
        self.pad.report_id = ns2pro.REPORT_COMMON
        self.pad.features = ns2pro.FEATURE_MOTION
        stamps = []
        for sent in (0, 1, 2, 1000):
            self.pad.sent = sent
            r = self.pad.report()
            stamps.append((struct.unpack_from("<I", r, 1)[0], struct.unpack_from("<I", r, 0x2B)[0]))
        self.assertEqual(stamps, [(0, 1), (4, 4001), (8, 8001), (4000, 4000001)])
        self.pad.sent = 0x1FF
        self.assertEqual(self.pad.report(ns2pro.REPORT_PRO)[1], 0xFF)

    def test_a_short_bluetooth_report_is_ignored(self):
        self.pad.set_state({"A"}, 0, 0, 0, 0, extra=bytes(16))
        self.assertEqual(struct.unpack_from("<HB", self.pad.report(ns2pro.REPORT_COMMON), 0x20),
                         (3800, 0x20))


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.pad = ns2pro.VirtualPro()

    def ask(self, code, sub, data=b""):
        reply = self.pad.command(command(code, sub, data))
        self.assertEqual(reply[:8], bytes([code, 0x01, 0x00, sub, 0x00, 0xF8, 0x00, 0x00]))
        return reply[8:]

    def test_every_command_is_acknowledged(self):
        self.assertEqual(self.ask(0x07, 0x01), b"\x00")
        self.assertEqual(self.ask(0x10, 0x01).hex(), "010105020c000000ffffffff")   # firmware 1.1.5
        self.assertEqual(self.ask(0x11, 0x01), bytes([1, 0, 0, 0]))
        self.assertEqual(self.ask(0x01, 0x0C).hex(), "61125010")
        self.assertEqual(self.ask(0x0A, 0x08, bytes(20)), b"")
        self.assertEqual(self.ask(0x7E, 0x55, b"abc"), b"")                # one it has never heard of

    def test_bluetooth_transport_byte_is_echoed(self):
        reply = self.pad.command(bytes([0x07, 0x91, 0x01, 0x01, 0, 0, 0, 0]))
        self.assertEqual(reply[:4], bytes([0x07, 0x01, 0x01, 0x01]))

    def test_other_bytes_are_not_commands(self):
        for junk in (b"", b"\x03\x91", bytes(16), b"\x03\x90" + bytes(14)):
            self.assertIsNone(self.pad.command(junk))

    def test_the_wake_sequence_this_project_sends_a_real_controller(self):
        # winusb.py is Windows-only, so its packets are read from the source
        with open(os.path.join(PROCON2, "winusb.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        packets = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                       and getattr(node.targets[0], "id", "") == "WAKE_SEQUENCE")
        sequence = [ast.literal_eval(call.args[0]) for call in packets.elts]
        self.assertEqual(len(sequence), 5)
        self.pad.streaming = False
        self.pad.report_id = ns2pro.REPORT_COMMON
        for packet in sequence:
            self.assertEqual(self.pad.command(bytes(packet))[5], 0xF8)
        self.assertTrue(self.pad.streaming)
        self.assertEqual(self.pad.report_id, ns2pro.REPORT_PRO)

    def test_sdls_start_sequence(self):
        # what SDL's Switch 2 driver sends a controller it has just opened
        for address in (0x13000, 0x13040, 0x13080, 0x130C0, 0x13100, 0x13140, 0x1FC040):
            self.ask(0x02, 0x01, bytes([0x40, 0x7E, 0, 0]) + struct.pack("<I", address))
        self.ask(0x07, 0x01)
        self.assertEqual(self.ask(0x0C, 0x02, bytes([0x27, 0, 0, 0])), bytes(4))
        self.ask(0x11, 0x01)
        self.ask(0x0A, 0x08, bytes.fromhex("01ffffffffffffffff3500460000000000000000"))
        self.assertEqual(self.ask(0x0C, 0x04, bytes([0x27, 0, 0, 0])), bytes(4))
        self.ask(0x01, 0x0C)
        self.ask(0x01, 0x01)
        self.ask(0x08, 0x02, bytes([1, 0, 0, 0]))
        self.assertEqual(self.ask(0x03, 0x0A, bytes([0x05, 0, 0, 0])), b"")
        self.assertEqual(self.ask(0x03, 0x0D, bytes([1, 0]) + b"\xff" * 6), bytes([1, 0, 0, 0]))
        self.assertEqual(self.pad.report_id, 0x05)
        self.assertTrue(self.pad.streaming)
        self.assertEqual(self.pad.features, 0x27)
        self.assertEqual(self.pad.report()[0], 0x05)

    def test_memory_reads(self):
        reply = self.ask(0x02, 0x01, bytes([0x40, 0x7E, 0, 0]) + struct.pack("<I", 0x13080))
        self.assertEqual(len(reply) + 8, 80)                   # arrives as 64 + 16 bytes
        self.assertEqual(reply[:8], bytes([0x40, 0, 0, 0]) + struct.pack("<I", 0x13080))
        block = reply[8:]
        self.assertEqual(block[0x28:0x31].hex(), "000880fff77f000880")     # where SDL looks
        self.assertEqual(block[:0x28], b"\xff" * 0x28)

        block = self.ask(0x02, 0x01, bytes([0x40, 0x7E, 0, 0]) + struct.pack("<I", 0x13000))[8:]
        self.assertEqual(block[2:18], ns2pro.SERIAL.encode())
        self.assertEqual(block[0x12:0x16], bytes.fromhex("7e056920"))
        self.assertEqual(block[0x19:0x25].hex(), "232323a0a0a0e6e6e6323232")

        gyro = self.ask(0x02, 0x01, bytes([0x40, 0x7E, 0, 0]) + struct.pack("<I", 0x13040))[8:]
        self.assertEqual(struct.unpack_from("<4f", gyro), (25.0, 0.0, 0.0, 0.0))
        accel = self.ask(0x02, 0x01, bytes([0x40, 0x7E, 0, 0]) + struct.pack("<I", 0x13100))[8:]
        self.assertEqual(struct.unpack_from("<3f", accel, 12)[:2], (0.0, 0.0))
        self.assertAlmostEqual(struct.unpack_from("<f", accel, 20)[0], 9.80665, places=4)

        user = self.ask(0x02, 0x04, bytes([0x10, 0x7E, 0, 0]) + struct.pack("<I", 0x1FC000))
        self.assertEqual(user, bytes([0x10, 0, 0, 0]) + struct.pack("<I", 0x1FC000) + b"\xff" * 16)
        self.assertEqual(self.ask(0x02, 0x01, b"\x40"), b"")   # too short to be a read

    def test_a_custom_serial_is_in_both_places(self):
        pad = ns2pro.VirtualPro(serial="ABC123")
        self.assertEqual(pad.string(3)[2:].decode("utf-16-le"), "ABC123")
        self.assertEqual(ns2pro.read_memory(pad.memory, 0x13002, 16), b"ABC123" + bytes(10))

    def test_features(self):
        heard = []
        self.pad.on_features = heard.append
        self.assertEqual((self.pad.feature_mask, self.pad.features), (0x04, 0x04))   # motion
        self.ask(0x0C, 0x03)
        self.assertEqual((self.pad.feature_mask, self.pad.features), (0, 0))
        self.ask(0x0C, 0x04, bytes([0x04, 0, 0, 0]))           # nothing is allowed now
        self.assertEqual(self.pad.features, 0)
        self.ask(0x0C, 0x02, bytes([0x27, 0, 0, 0]))
        self.ask(0x0C, 0x04, bytes([0x23, 0, 0, 0]))
        self.ask(0x0C, 0x04, bytes([0x04, 0, 0, 0]))           # adds to what is on
        self.assertEqual(self.pad.features, 0x27)
        self.ask(0x0C, 0x04, bytes([0x80, 0, 0, 0]))           # not in the mask
        self.assertEqual(self.pad.features, 0x27)
        self.ask(0x0C, 0x05, bytes([0x04, 0, 0, 0]))
        self.assertEqual(self.pad.features, 0x23)
        self.assertEqual(self.pad.report(ns2pro.REPORT_PRO)[12], 0x38)     # rumble on
        self.ask(0x0C, 0x03)
        self.assertEqual((self.pad.features, self.pad.feature_mask), (0, 0))
        self.assertEqual(self.pad.report(ns2pro.REPORT_PRO)[12], 0x30)
        self.assertEqual(heard, [0, 0x23, 0x27, 0x23, 0])
        self.assertEqual(len(self.ask(0x0C, 0x01)), 12)

    def test_input_reports_can_be_stopped_and_chosen(self):
        self.assertEqual(self.ask(0x03, 0x03, bytes([0, 0, 0, 0])), bytes([1, 0, 0, 0]))
        self.assertFalse(self.pad.streaming)
        self.ask(0x03, 0x03, bytes([1, 0, 0, 0]))
        self.assertTrue(self.pad.streaming)
        self.ask(0x03, 0x0A, bytes([0x05]))
        self.assertEqual(self.pad.report_id, 0x05)
        self.ask(0x03, 0x0A, bytes([0x77]))                    # not a report it has
        self.assertEqual(self.pad.report_id, 0x05)
        self.ask(0x03, 0x0A, bytes([0x09, 0, 0, 0]))
        self.assertEqual(self.pad.report_id, 0x09)

    def test_player_lights(self):
        heard = []
        self.pad.on_leds = heard.append
        self.assertEqual(self.ask(0x09, 0x07, bytes([0x01, 0, 0, 0, 0, 0, 0, 0])), b"")
        self.ask(0x09, 0x07, bytes([0x0F]))
        self.assertEqual((heard, self.pad.leds), ([1, 15], 15))

    def test_a_listener_that_fails_does_not_break_the_reply(self):
        def broken(_mask):
            raise RuntimeError("no controller to tell")
        self.pad.on_leds = broken
        self.assertEqual(self.ask(0x09, 0x07, bytes([1])), b"")


class RumbleTests(unittest.TestCase):
    def frame(self, low_amp, high_amp, low_freq=0x060, high_freq=0x0C0):
        value = low_freq | (low_amp << 10) | (high_freq << 20) | (high_amp << 30)
        return value.to_bytes(5, "little")

    def report(self, left, right):
        rest = self.frame(0, 0, 0x0E1, 0x1E1)
        return (bytes([0x02, 0x53]) + left + rest + rest
                + bytes([0x53]) + right + rest + rest + bytes(31))

    def test_blocks_are_what_goes_to_the_controller_over_bluetooth(self):
        report = self.report(self.frame(0x300, 0), self.frame(0, 0x180))
        self.assertEqual(len(report), 64)
        left, right = ns2pro.rumble_blocks(report)
        self.assertEqual((len(left), len(right), left[0], right[0]), (16, 16, 0x53, 0x53))
        self.assertEqual(ns2pro.rumble_strength(left), (0x300, 0))
        self.assertEqual(ns2pro.rumble_strength(right), (0, 0x180))
        self.assertEqual(report[1:33], left + right)

    def test_a_frame_sdl_is_known_to_send(self):
        # SDL_RumbleGamepad(0x8000, 0x4000) puts 87 c5 21 91 38 in each frame
        block = bytes([0x50]) + bytes.fromhex("87c5219138") * 3
        first, second = ns2pro.rumble_strength(block)
        self.assertEqual(min(255, round(first * 64 * 255 / 29000)), 64)     # weak motor
        self.assertEqual(min(255, round(second * 64 * 255 / 29000)), 127)   # strong motor

    def test_other_reports_are_not_rumble(self):
        self.assertIsNone(ns2pro.rumble_blocks(bytes(64)))
        self.assertIsNone(ns2pro.rumble_blocks(bytes([0x02]) + bytes(20)))
        self.assertIsNone(ns2pro.rumble_blocks(b""))

    def test_the_host_reaches_the_listener_both_ways_hid_allows(self):
        pad, heard = ns2pro.VirtualPro(), []
        pad.on_rumble = lambda left, right: heard.append((left, right))
        report = self.report(self.frame(0x100, 0x200), self.frame(0x100, 0x200))
        pad.out(ns2pro.EP_HID, report)                                       # interrupt OUT
        pad.control(struct.pack("<BBHHH", 0x21, 0x09, 0x0202, 0, 64), report)   # SET_REPORT
        pad.out(ns2pro.EP_HID, bytes(64))                                    # an empty packet
        self.assertEqual(heard, [(report[1:17], report[17:33])] * 2)


class ThroughTheServerTests(unittest.TestCase):
    """The whole path a host's USB driver takes."""

    def setUp(self):
        self.pad = ns2pro.VirtualPro()
        self.server = usbip.Server(self.pad, port=0).start()
        self.addCleanup(self.server.close)
        self.host = Client(self.server.port)
        self.addCleanup(self.host.close)
        status, self.record = self.host.attach()
        self.assertEqual(status, 0)

    def test_enumeration_as_windows_does_it(self):
        h = self.host
        self.assertEqual(struct.unpack_from(">HHH", self.record, 300), (0x057E, 0x2069, 0x0101))
        self.assertEqual(self.record[311], 2)                                # two interfaces
        self.assertEqual(h.control_in(0x80, 6, 0x0100, 0, 18), ns2pro.DEVICE_DESCRIPTOR)
        self.assertEqual(h.control_in(0x80, 6, 0x0200, 0, 255), ns2pro.CONFIG_DESCRIPTOR)
        self.assertEqual(h.control_in(0x80, 6, 0x0303, 0x0409, 255)[2:].decode("utf-16-le"),
                         ns2pro.SERIAL)
        self.assertEqual(h.control_in(0x80, 6, 0x03EE, 0, 18), ns2pro.MS_OS_STRING)
        self.assertEqual(h.control_in(0xC0, ns2pro.MS_VENDOR_CODE, 0, 4, 40), ns2pro.ms_compat_id())
        self.assertEqual(h.control_in(0xC0, ns2pro.MS_VENDOR_CODE, 0, 4, 16),
                         ns2pro.ms_compat_id()[:16])                         # header first
        properties = h.control_in(0xC1, ns2pro.MS_VENDOR_CODE, 1, 5, 255)
        self.assertEqual(properties, ns2pro.ms_properties(ns2pro.INTERFACE_GUID))
        self.assertIsNone(h.control_in(0x80, 6, 0x0600, 0, 10))              # full speed only
        self.assertIsNone(h.control_in(0x80, 6, 0x0F00, 0, 5))               # no BOS: USB 2.0
        self.assertEqual(h.control_out(0x00, 9, 1), 0)
        # the HID driver's part
        self.assertEqual(h.control_out(0x21, 0x0A, 0, 0), 0)                 # set idle
        self.assertEqual(h.control_in(0x81, 6, 0x2200, 0, 255), ns2pro.REPORT_DESCRIPTOR)
        self.assertEqual(h.control_in(0x81, 6, 0x2100, 0, 9), ns2pro.CONFIG_DESCRIPTOR[26:35])
        self.assertIsNone(h.control_in(0x81, 6, 0x2200, 1, 255))             # interface 1 is not HID
        self.assertEqual(h.control_in(0xA1, 0x01, 0x0109, 0, 64)[0], 0x09)   # get report

    def test_input_reports_arrive_every_four_milliseconds(self):
        self.pad.set_state({"A", "GL"}, 0.5, 0, 0, 0)
        first = self.host.read_in(ns2pro.EP_HID, 64)
        self.assertEqual((first[0], mapping.parse_any(first).buttons), (0x05, {"A", "GL"}))
        started = time.perf_counter()
        # (report 0x05 counts in milliseconds, 4 a report)
        counters = [struct.unpack_from("<I", self.host.read_in(ns2pro.EP_HID, 64), 1)[0] // 4
                    for _ in range(50)]
        took = time.perf_counter() - started
        self.assertEqual(counters, [counters[0] + n for n in range(50)])
        self.assertGreater(took, 0.15)                                       # not a flood
        self.assertLess(took, 1.0)                                           # nominally 0.2 s

    def test_newest_state_wins(self):
        self.pad.set_state({"B"}, 0, 0, 0, 0)
        time.sleep(0.05)                               # nobody reading: these are dropped
        self.pad.set_state({"X"}, 0, 0, 0, 0)
        self.assertEqual(mapping.parse_any(self.host.read_in(ns2pro.EP_HID, 64)).buttons, {"X"})

    def test_a_command_and_its_reply(self):
        h = self.host
        h.write(ns2pro.EP_COMMAND, command(0x03, 0x0A, bytes([0x05, 0, 0, 0])))
        self.assertEqual(h.read_in(ns2pro.EP_COMMAND, 64),
                         bytes([0x03, 0x01, 0x00, 0x0A, 0x00, 0xF8, 0x00, 0x00]))
        h.write(ns2pro.EP_COMMAND, command(0x02, 0x01, bytes([0x40, 0x7E, 0, 0])
                                           + struct.pack("<I", 0x13080)))
        reply = h.read_in(ns2pro.EP_COMMAND, 64) + h.read_in(ns2pro.EP_COMMAND, 64)
        self.assertEqual((len(reply), reply[8 + 8 + 0x28:8 + 8 + 0x31].hex()),
                         (80, "000880fff77f000880"))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.host.read_in(ns2pro.EP_HID, 64)[0] == 0x05:
                break
        else:
            self.fail("the host asked for report 0x05 and kept getting 0x09")

    def test_rumble_from_the_host(self):
        heard = []
        self.pad.on_rumble = lambda left, right: heard.append((left, right))
        report = bytes([0x02, 0x51]) + bytes(range(15)) + bytes([0x51]) + bytes(range(15)) + bytes(31)
        self.assertEqual(self.host.write(ns2pro.EP_HID, report)["actual"], 64)
        self.assertEqual(heard, [(report[1:17], report[17:33])])

    def test_a_new_host_starts_from_scratch(self):
        self.host.write(ns2pro.EP_COMMAND, command(0x03, 0x0A, bytes([0x05])))
        self.host.write(ns2pro.EP_COMMAND, command(0x0C, 0x02, bytes([0x27, 0, 0, 0])))
        self.host.write(ns2pro.EP_COMMAND, command(0x0C, 0x04, bytes([0x27, 0, 0, 0])))
        self.host.close()
        deadline = time.monotonic() + 3
        while self.server.attached and time.monotonic() < deadline:
            time.sleep(0.01)
        again = Client(self.server.port)
        self.addCleanup(again.close)
        self.assertEqual(again.attach()[0], 0)
        report = again.read_in(ns2pro.EP_HID, 64)
        self.assertEqual((report[0], self.pad.features, self.pad.feature_mask), (0x05, 0x04, 0x04))
        with self.assertRaises(OSError):                   # and no stale reply is waiting
            again.read_in(ns2pro.EP_COMMAND, 64, timeout=0.1)

    def test_a_new_host_brings_motion_back_on_the_real_controller(self):
        heard = []
        self.pad.on_features = heard.append
        self.host.write(ns2pro.EP_COMMAND, command(0x0C, 0x03))           # this host: all off
        self.host.read_in(ns2pro.EP_COMMAND, 64)
        self.host.close()
        deadline = time.monotonic() + 3
        while self.server.attached and time.monotonic() < deadline:
            time.sleep(0.01)
        again = Client(self.server.port)
        self.addCleanup(again.close)
        self.assertEqual(again.attach()[0], 0)
        deadline = time.monotonic() + 3                    # (the server answers the import
        while len(heard) < 2 and time.monotonic() < deadline:   # first, then calls attached)
            time.sleep(0.01)
        self.assertEqual(heard, [0, ns2pro.FEATURE_MOTION])


if __name__ == "__main__":
    unittest.main()
