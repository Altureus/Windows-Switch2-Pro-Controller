#!/usr/bin/env python3
r"""
status.py -- turn the bridge's console output into structured status.

The bridge (launch.py and friends) reports what it is doing as plain log lines.
BridgeStatus reads those lines and tracks: which transport is active, whether the
controller is connected, the XInput slot of the virtual pad and the report rate.
Pure Python, no Windows imports -- unit-tested in tests/test_status.py.
"""
import re

_RE_BT_CONNECTED = re.compile(r"\[ble-bridge\] connected to ([0-9A-Fa-f:]+)")
_RE_USB_ATTACHED = re.compile(r"\[bridge\] attached to '([^']*)'")
_RE_SLOT = re.compile(r"XInput/(\d)")
_RE_RATE = re.compile(r"live:\s*([\d.]+)\s*reports/s")


class BridgeStatus:
    """Feed it bridge output lines; read its fields; act on the events it returns.

    feed(line) returns a list of events, each a tuple:
      ("connected", transport, detail)      transport = "usb" | "bluetooth"
      ("disconnected", transport, reason)
      ("slot", n)
      ("rate", reports_per_second)
      ("problem", code)                     code = "driver_missing" | "bleak_missing" | "steam"
    """

    def __init__(self):
        self.transport = None     # "usb" | "bluetooth" | None  (what the bridge is using)
        self.connected = False
        self.detail = ""          # Bluetooth address or USB product name
        self.slot = None          # XInput slot of the virtual pad
        self.rate = None          # reports per second (last heartbeat)

    # -- helpers --------------------------------------------------------------
    def _connect(self, transport, detail):
        events = []
        if self.connected and self.transport != transport:
            events += self._disconnect("switched transport")
        self.transport = transport
        if not self.connected or self.detail != detail:
            self.connected = True
            self.detail = detail
            events.append(("connected", transport, detail))
        return events

    def _disconnect(self, reason):
        if not self.connected:
            return []          # repeated errors while still searching aren't disconnects
        self.connected = False
        self.rate = None
        transport, self.detail = self.transport, ""
        return [("disconnected", transport, reason)]

    # -- public ---------------------------------------------------------------
    def feed(self, line):
        events = []
        m = _RE_SLOT.search(line)
        if m and ("choose device" in line or "re-pointed" in line):
            slot = int(m.group(1))
            if slot != self.slot:
                self.slot = slot
                events.append(("slot", slot))

        m = _RE_RATE.search(line)
        if m:
            try:
                self.rate = float(m.group(1))
                events.append(("rate", self.rate))
            except ValueError:
                pass

        if "[launch] ===" in line:
            self.transport = "usb" if "WIRED" in line else "bluetooth"
        elif "[bridge] creating virtual" in line:
            self.transport = "usb"
        elif "[ble-bridge] creating virtual" in line:
            self.transport = "bluetooth"

        m = _RE_BT_CONNECTED.search(line)
        if m:
            return events + self._connect("bluetooth", m.group(1))
        m = _RE_USB_ATTACHED.search(line)
        if m:
            return events + self._connect("usb", m.group(1) or "Pro Controller")

        if "[ble-bridge] controller disconnected" in line:
            events += self._disconnect("controller disconnected")
        elif "[ble-bridge] connection error" in line:
            events += self._disconnect("connection error")
        elif "[bridge] controller away" in line:
            events += self._disconnect("controller unplugged or asleep")
        elif "[launch] USB cable detected" in line:
            events += self._disconnect("switched to USB")
        elif "[launch] USB cable removed" in line:
            events += self._disconnect("USB cable removed")
        elif "] stopping" in line:
            events += self._disconnect("bridge stopping")
        elif "virtual pad removed" in line:
            events += self._disconnect("bridge stopping")
            self.slot = None

        if "BUS_NOT_FOUND" in line:
            events.append(("problem", "driver_missing"))
        elif "needs the 'bleak' package" in line:
            events.append(("problem", "bleak_missing"))
        elif "CLOSE STEAM" in line:
            events.append(("problem", "steam"))
        return events

    def stopped(self):
        """The bridge process ended. Returns the events that implies."""
        events = self._disconnect("bridge stopped")
        self.transport = None
        self.slot = None
        self.rate = None
        return events
