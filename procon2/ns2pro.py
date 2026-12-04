#!/usr/bin/env python3
r"""
ns2pro.py -- a Switch 2 Pro Controller in software, for "native" mode.

VirtualPro is a usbip.Device that looks to the host like the real controller on a
USB cable: the same USB identity and interfaces, the same 4 ms input reports, and
answers to the commands a host sends to set the controller up. Steam and other
programs that know the Switch 2 Pro Controller then see one, including the
buttons an Xbox pad has no place for (C, GL, GR, Capture) and motion.

    pad = ns2pro.VirtualPro()
    usbip.Server(pad).start()
    pad.set_state({"A", "ZR"}, lx, ly, rx, ry)       # sticks -1.0 .. 1.0, up is +

What it is modelled on (see THIRD_PARTY_NOTICES.md for the sources):
  * the USB descriptors of a Pro Controller on firmware 1.1.5 (two interfaces:
    HID, and a vendor interface for commands that Windows binds to WinUSB by
    itself through Microsoft OS descriptors, as it does for the real one);
  * the command and reply format: [command, 0x91, transport, subcommand, 0,
    length, 0, 0] + data, answered with [command, 0x01, transport, subcommand,
    0, 0xF8, 0, 0] + data;
  * input report 0x09 as this project reads it from a real controller
    (mapping.py), and report 0x05, which carries the same layout the controller
    uses over Bluetooth, plus motion;
  * output report 0x02 (rumble), the same 16 bytes per side as over Bluetooth.

Where it differs on purpose:
  * the serial number says it is this bridge's, so the app can tell it from a
    real controller on a cable;
  * its WinUSB interface has its own interface GUID, for the same reason;
  * it starts sending input reports as soon as a host attaches (a real one waits
    to be woken), so programs that only read HID get input too;
  * and those first reports are report 0x05 with motion on (STARTING_REPORT,
    STARTING_FEATURES), so a program that only reads HID gets motion as well.
    A program that sets the controller up (Steam, SDL) chooses for itself;
  * the sticks arrive already calibrated, so its "factory calibration" is the
    ideal one: centre 0x800, full travel.
"""
import os
import struct
import threading
import time

import mapping
import usbip

VID, PID = 0x057E, 0x2069
SERIAL = "S2PBRIDGE0000001"              # 16 characters; marks the pad as virtual
INTERFACE_GUID = "{234F6D10-6A8B-4E34-B865-2B20CB5EFD80}"
REAL_INTERFACE_GUID = "{6F13725E-EF0E-4FD3-AE5F-B2DE989EC825}"   # a real controller's

EP_HID = 1                               # interrupt IN 0x81 and interrupt OUT 0x01
EP_COMMAND = 2                           # bulk OUT 0x02 and bulk IN 0x82
REPORT_COMMON, REPORT_PRO, REPORT_RUMBLE = 0x05, 0x09, 0x02
REPORT_LEN = 64
REPORT_INTERVAL = 0.004                  # the controller reports every 4 ms

FEATURE_BUTTONS, FEATURE_STICKS, FEATURE_MOTION = 0x01, 0x02, 0x04
FEATURE_MOUSE, FEATURE_RUMBLE, FEATURE_MAGNETOMETER = 0x10, 0x20, 0x80
# What a host gets before it asks for anything. A real controller sends nothing
# until a host sets it up; a program that only reads HID (Kaepora's own reader,
# for one) never does, so it gets the report that carries motion, with motion on.
STARTING_REPORT, STARTING_FEATURES = REPORT_COMMON, FEATURE_MOTION
ACK = 0xF8

COMMON_BUTTONS = mapping.COMMON_BUTTONS     # report 0x05's 32-bit button field
BUTTONS = tuple(COMMON_BUTTONS)

# ---- USB identity -------------------------------------------------------------
# Device descriptor: USB 2.0, class EF/02/01 (composite with interface
# associations), 64-byte endpoint 0, 057E:2069, release 1.01, strings 1/2/3.
DEVICE_DESCRIPTOR = bytes.fromhex("12010002ef0201407e056920010101020301")
PRODUCT = "Switch 2 Pro Controller"

# HID report descriptor. Three reports of 63 bytes each after the report ID:
# input 0x05, input 0x09 and output 0x02, as opaque bytes on a game pad
# collection. (Written for this project: hosts that know the controller read
# the reports by ID and never look at this, and Windows only needs the sizes.)
REPORT_DESCRIPTOR = bytes([
    0x05, 0x01,                          # Usage Page (Generic Desktop)
    0x09, 0x05,                          # Usage (Game Pad)
    0xA1, 0x01,                          # Collection (Application)
    0x06, 0x00, 0xFF,                    #   Usage Page (Vendor 0xFF00)
    0x15, 0x00,                          #   Logical Minimum (0)
    0x26, 0xFF, 0x00,                    #   Logical Maximum (255)
    0x75, 0x08,                          #   Report Size (8)
    0x95, 0x3F,                          #   Report Count (63)
    0x85, REPORT_COMMON,                 #   Report ID (5)
    0x09, 0x01,                          #   Usage (1)
    0x81, 0x02,                          #   Input (Data, Variable, Absolute)
    0x85, REPORT_PRO,                    #   Report ID (9)
    0x09, 0x02,                          #   Usage (2)
    0x81, 0x02,                          #   Input (Data, Variable, Absolute)
    0x85, REPORT_RUMBLE,                 #   Report ID (2)
    0x09, 0x03,                          #   Usage (3)
    0x91, 0x02,                          #   Output (Data, Variable, Absolute)
    0xC0,                                # End Collection
])

_HID_DESCRIPTOR = bytes([0x09, 0x21, 0x11, 0x01, 0x00, 0x01, 0x22]) + struct.pack(
    "<H", len(REPORT_DESCRIPTOR))

# Configuration: self powered, 500 mA; interface 0 is HID with interrupt
# endpoints 0x81 and 0x01 (64 bytes every 4 ms); interface 1 is vendor specific
# with bulk endpoints 0x02 and 0x82 (64 bytes). Each has an interface association.
_CONFIG_BODY = (
    bytes.fromhex("080b000103000000")            # association: interface 0, HID
    + bytes.fromhex("090400000203000005")        # interface 0: HID, 2 endpoints
    + _HID_DESCRIPTOR
    + bytes.fromhex("07058103400004")            # interrupt IN 0x81
    + bytes.fromhex("07050103400004")            # interrupt OUT 0x01
    + bytes.fromhex("080b0101ff000000")          # association: interface 1, vendor
    + bytes.fromhex("0904010002ff000006")        # interface 1: vendor, 2 endpoints
    + bytes.fromhex("07050202400000")            # bulk OUT 0x02
    + bytes.fromhex("07058202400000"))           # bulk IN 0x82
CONFIG_DESCRIPTOR = (bytes([0x09, 0x02]) + struct.pack("<H", 9 + len(_CONFIG_BODY))
                     + bytes.fromhex("020104c0fa") + _CONFIG_BODY)

# ---- Microsoft OS descriptors: how Windows learns to give interface 1 to WinUSB
MS_VENDOR_CODE = 0x01
MS_OS_STRING = (bytes([18, usbip.DESC_STRING]) + "MSFT100".encode("utf-16-le")
                + bytes([MS_VENDOR_CODE, 0x00]))


def ms_compat_id(interface=1, driver=b"WINUSB"):
    """Extended compat ID descriptor: 'interface N wants this driver'."""
    function = bytes([interface, 0x01]) + driver.ljust(8, b"\0") + bytes(8) + bytes(6)
    return struct.pack("<IHHB7x", 16 + len(function), 0x0100, 4, 1) + function


def ms_properties(guid):
    """Extended properties descriptor: the interface GUID programs open it by."""
    name = "DeviceInterfaceGUID\0".encode("utf-16-le")
    value = (guid + "\0").encode("utf-16-le")
    section = (struct.pack("<IH", 1, len(name)) + name
               + struct.pack("<I", len(value)) + value)
    section = struct.pack("<I", 4 + len(section)) + section
    return struct.pack("<IHHH", 10 + len(section), 0x0100, 5, 1) + section


# ---- the controller's memory, as far as hosts read it --------------------------
STICK_CALIBRATION = bytes.fromhex("000880fff77f000880")     # centre 0x800, +2047, -2048


def factory_memory(serial=SERIAL):
    """Address -> bytes of the factory data a host reads. The rest reads 0xFF."""
    f = struct.pack
    return {
        0x13000: bytes([0x01, 0x00]),
        0x13002: serial.encode("ascii", "replace")[:16].ljust(16, b"\0"),
        0x13012: f("<HH", VID, PID),
        0x13016: bytes([0x01, 0x06, 0x01]),
        0x13019: bytes.fromhex("232323" "a0a0a0" "e6e6e6" "323232"),   # body, buttons, ...
        0x13040: f("<4f", 25.0, 0.0, 0.0, 0.0),             # temperature, gyro bias
        0x130A8: STICK_CALIBRATION,
        0x130E8: STICK_CALIBRATION,
        0x13100: bytes(12),
        0x1310C: f("<3f", 0.0, 0.0, 9.80665),               # accelerometer at rest
    }


def read_memory(memory, address, count):
    out = bytearray(b"\xff" * count)
    for start, data in memory.items():
        lo, hi = max(start, address), min(start + len(data), address + count)
        if lo < hi:
            out[lo - address:hi - address] = data[lo - start:hi - start]
    return bytes(out)


# ---- reports ------------------------------------------------------------------
def pack_stick(x, y):
    """Two 12-bit values in three bytes, as the controller packs a stick."""
    return bytes([x & 0xFF, (x >> 8) | ((y & 0x0F) << 4), y >> 4])


def stick_raw(value):
    """-1.0 .. 1.0 -> the 12-bit value of an ideally calibrated stick."""
    value = -1.0 if value < -1.0 else 1.0 if value > 1.0 else value
    return max(0, min(4095, 0x800 + int(round(value * 2047))))


def rumble_blocks(report):
    """The left and right actuator blocks (16 bytes each) of output report 0x02,
    or None if this is not a rumble report. The same bytes drive the actuators
    over Bluetooth."""
    if len(report) < 33 or report[0] != REPORT_RUMBLE:
        return None
    return bytes(report[1:17]), bytes(report[17:33])


def rumble_strength(block):
    """Largest low and high band amplitudes (0..1023) in one actuator block: three
    40-bit frames of frequency (9 bits), flag, amplitude (10 bits), twice."""
    low = high = 0
    for at in (1, 6, 11):
        frame = int.from_bytes(block[at:at + 5], "little")
        low = max(low, (frame >> 10) & 0x3FF)
        high = max(high, (frame >> 30) & 0x3FF)
    return low, high


class VirtualPro(usbip.Device):
    """The virtual controller. Feed it with set_state(); it does the rest."""

    device_descriptor = DEVICE_DESCRIPTOR
    config_descriptor = CONFIG_DESCRIPTOR

    def __init__(self, serial=SERIAL, interface_guid=INTERFACE_GUID):
        # 4 names the configuration and 5 and 6 the two interfaces. Windows takes
        # the game controller's name from 5, so they all carry the product's name.
        # (What the real controller answers for these three is not on record.)
        self.strings = {1: "Nintendo", 2: PRODUCT, 3: serial,
                        4: PRODUCT, 5: PRODUCT, 6: PRODUCT}
        self.memory = factory_memory(serial)
        self._properties = ms_properties(interface_guid)
        self._lock = threading.Lock()
        self._buttons = frozenset()
        self._sticks = (0.0, 0.0, 0.0, 0.0)
        self._extra = None
        self._ticker = None
        # what the host has asked for (until it asks: STARTING_REPORT, _FEATURES)
        self.report_id = STARTING_REPORT
        self.streaming = True
        self.feature_mask = STARTING_FEATURES
        self.features = STARTING_FEATURES
        self.leds = 0
        self.sent = 0                    # input reports delivered since the host attached
        # told about what the host wants done on the real controller (any thread)
        self.on_rumble = None            # (left block, right block)
        self.on_leds = None              # (player light mask)
        self.on_features = None          # (enabled feature bits)

    # ---- fed by the bridge ---------------------------------------------------
    def set_state(self, buttons, lx, ly, rx, ry, extra=None):
        """The controller's state now. extra: the controller's own Bluetooth input
        report, whose battery and motion bytes are passed on to the host."""
        with self._lock:
            self._buttons = frozenset(buttons)
            self._sticks = (lx, ly, rx, ry)
            self._extra = bytes(extra) if extra is not None and len(extra) >= 0x3C else None

    def neutral(self):
        self.set_state((), 0.0, 0.0, 0.0, 0.0)

    # ---- reports -------------------------------------------------------------
    def report(self, report_id=None):
        """The input report the host would get right now."""
        with self._lock:
            buttons, sticks, extra = self._buttons, self._sticks, self._extra
            sent, features = self.sent, self.features
        left = pack_stick(stick_raw(sticks[0]), stick_raw(sticks[1]))
        right = pack_stick(stick_raw(sticks[2]), stick_raw(sticks[3]))
        r = bytearray(REPORT_LEN)
        if (report_id or self.report_id) == REPORT_COMMON:
            r[0] = REPORT_COMMON
            struct.pack_into("<I", r, 1, (sent * 4) & 0xFFFFFFFF)       # milliseconds
            mask = 0
            for name in buttons:
                mask |= COMMON_BUTTONS.get(name, 0)
            struct.pack_into("<I", r, 5, mask)
            r[0x0B:0x0E] = left
            r[0x0E:0x11] = right
            if extra:
                r[0x20:0x23] = extra[0x1F:0x22]          # battery mV and charge state
            else:
                struct.pack_into("<HB", r, 0x20, 3800, 0x20)
            r[0x2A] = 0x01
            if features & FEATURE_MOTION:
                struct.pack_into("<I", r, 0x2B, (1 + sent * 4000) & 0xFFFFFFFF)
                if extra:
                    r[0x2F:0x3D] = extra[0x2E:0x3C]      # temperature, accel, gyro
        else:
            r[0] = REPORT_PRO
            r[1] = sent & 0xFF
            r[2] = 0x23
            for name in buttons:
                where = mapping.BUTTON_BITS.get(name)
                if where:
                    r[where[0]] |= 1 << where[1]
            r[6:9] = left
            r[9:12] = right
            r[12] = 0x38 if features & FEATURE_RUMBLE else 0x30
        return bytes(r)

    # ---- usbip.Device --------------------------------------------------------
    def attached(self, link):
        self.report_id, self.streaming = STARTING_REPORT, True
        before = self.features
        self.feature_mask = self.features = STARTING_FEATURES
        self.leds = 0
        if self.features != before and self.on_features:   # (a host before turned it off)
            self._tell(self.on_features, self.features)
        self.sent = 0
        self.link = link
        self._ticker = threading.Thread(target=self._tick, args=(link,),
                                        name="ns2pro-reports", daemon=True)
        self._ticker.start()

    def detached(self):
        self.link = None

    def _tick(self, link):
        """Send the newest state every 4 ms, as the controller does."""
        finer = _finer_timer()
        try:
            due = time.perf_counter()
            while self.link is link and not link.closed:
                if self.streaming and link.send_in(EP_HID, self.report(), keep=False):
                    with self._lock:
                        self.sent += 1
                due += REPORT_INTERVAL
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                elif wait < -0.1:                        # fell behind: do not burst
                    due = time.perf_counter()
        finally:
            if finer:
                finer()

    def string(self, index):
        if index == 0xEE:
            return MS_OS_STRING
        return super().string(index)

    def control(self, setup, data):
        request_type, request, value, index, _length = struct.unpack("<BBHHH", setup)
        kind = request_type & 0x60
        if kind == 0x40 and request_type & 0x80:                 # vendor, to the host
            if index == 4:
                return ms_compat_id()
            if index == 5:
                return self._properties
            return None
        if kind == 0x00 and request == usbip.GET_DESCRIPTOR and (index & 0xFF) == 0:
            if value >> 8 == 0x22:
                return REPORT_DESCRIPTOR
            if value >> 8 == 0x21:
                return _HID_DESCRIPTOR
            return None
        if kind == 0x20 and (index & 0xFF) == 0:                 # HID class requests
            if request == 0x01:                                  # GET_REPORT
                wanted = value & 0xFF
                return self.report(wanted if wanted in (REPORT_COMMON, REPORT_PRO) else None)
            if request == 0x09:                                  # SET_REPORT
                self._output(data)
                return b""
            if request in (0x0A, 0x0B):                          # SET_IDLE, SET_PROTOCOL
                return b""
            if request == 0x02:                                  # GET_IDLE
                return b"\x00"
            if request == 0x03:                                  # GET_PROTOCOL
                return b"\x01"
        return None

    def out(self, endpoint, data):
        if endpoint == EP_HID:
            self._output(data)
        elif endpoint == EP_COMMAND:
            reply = self.command(data)
            link = self.link
            if reply and link:
                link.send_in(EP_COMMAND, reply)

    def _output(self, report):
        blocks = rumble_blocks(report)
        if blocks and self.on_rumble:
            self._tell(self.on_rumble, *blocks)

    @staticmethod
    def _tell(callback, *args):
        try:
            callback(*args)
        except Exception:
            pass                         # a listener's trouble is not the host's

    # ---- commands ------------------------------------------------------------
    def command(self, packet):
        """Answer one command packet from the host. Returns the reply packet, or
        None for bytes that are not a command."""
        if len(packet) < 8 or packet[1] != 0x91:
            return None
        command, transport, sub = packet[0], packet[2], packet[3]
        data = bytes(packet[8:])
        first = data[0] if data else 0
        reply = b""
        if command == 0x02 and sub in (0x01, 0x04) and len(data) >= 8:      # read memory
            count = min(first, 0x50)
            address = struct.unpack_from("<I", data, 4)[0]
            reply = (struct.pack("<II", count, address)
                     + read_memory(self.memory, address, count))
        elif command == 0x03 and sub == 0x0D:                    # start input reports
            self.streaming = True
            reply = bytes([1, 0, 0, 0])
        elif command == 0x03 and sub == 0x03:                    # input reports on / off
            self.streaming = bool(first)
            reply = bytes([1, 0, 0, 0])
        elif command == 0x03 and sub == 0x0A:                    # choose the input report
            if first in (REPORT_COMMON, REPORT_PRO):
                self.report_id = first
        elif command == 0x07 and sub == 0x01:
            reply = bytes([0])
        elif command == 0x09 and sub == 0x07:                    # player lights
            self.leds = first
            if self.on_leds:
                self._tell(self.on_leds, first)
        elif command == 0x0C and sub in (0x01, 0x02, 0x03, 0x04, 0x05):     # features
            before = self.features
            if sub == 0x01:          # (what a real one puts in these 8 bytes is not known)
                reply = bytes(4) + struct.pack("<II", self.feature_mask, self.features)
            else:
                if sub == 0x02:
                    self.feature_mask = first
                elif sub == 0x03:
                    self.feature_mask = self.features = 0
                elif sub == 0x04:
                    self.features |= first & self.feature_mask
                else:
                    self.features &= ~(first & self.feature_mask)
                reply = bytes(4)
            if self.features != before and self.on_features:
                self._tell(self.on_features, self.features)
        elif command == 0x10 and sub == 0x01:                    # firmware 1.1.5
            reply = bytes.fromhex("010105020c000000ffffffff")
        elif command == 0x11 and sub == 0x01:
            reply = bytes([1, 0, 0, 0])
        elif command == 0x01 and sub == 0x0C:
            reply = bytes.fromhex("61125010")
        return bytes([command, 0x01, transport, sub, 0x00, ACK, 0x00, 0x00]) + reply


def _finer_timer():
    """Windows wakes sleeping threads every 15.6 ms unless asked for better; 4 ms
    reports need better. Returns the call that undoes it, or None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        winmm = ctypes.WinDLL("winmm")
        if winmm.timeBeginPeriod(1) == 0:
            return lambda: winmm.timeEndPeriod(1)
    except Exception:
        pass
    return None
