#!/usr/bin/env python3
r"""
status.py -- turn the bridge's console output into structured status.

The bridge (launch.py and friends) reports what it is doing as plain log lines.
BridgeStatus reads those lines and tracks: which transport is active, whether the
controller is connected, what games see (an Xbox pad or, in native mode, the
controller itself), the XInput slot of the virtual pad and the report rate.
Pure Python, no Windows imports -- unit-tested in tests/test_status.py.
"""
import re

_RE_BT_CONNECTED = re.compile(r"\[ble-bridge\] connected to ([0-9A-Fa-f:]+)")
_RE_USB_ATTACHED = re.compile(r"\[bridge\] attached to '([^']*)'")
_RE_SLOT = re.compile(r"XInput/(\d)")
_RE_RATE = re.compile(r"live:\s*([\d.]+)\s*reports/s")
_RE_NATIVE_FAILED = re.compile(r"native mode cannot start \((\w+)\)")


class BridgeStatus:
    """Feed it bridge output lines; read its fields; act on the events it returns.

    feed(line) returns a list of events, each a tuple:
      ("connected", transport, detail)      transport = "usb" | "bluetooth"
      ("disconnected", transport, reason)
      ("slot", n)
      ("rate", reports_per_second)
      ("output", "xbox" | "native")
      ("plugged", True | False)             native mode's virtual Switch 2 Pro Controller
      ("problem", code)                     code = "driver_missing" | "bleak_missing" | "steam"
                                            | "native_driver_missing" | "native_port_busy"
                                            | "native_attach_failed"
    """

    def __init__(self):
        self.transport = None     # "usb" | "bluetooth" | None  (what the bridge is using)
        self.connected = False
        self.detail = ""          # Bluetooth address or USB product name
        self.slot = None          # XInput slot of the virtual pad
        self.rate = None          # reports per second (last heartbeat)
        self.output = None        # "xbox" | "native" | None  (what games see)
        self.plugged = False      # native mode: the virtual Switch 2 Pro is plugged in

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

    def _set_output(self, output):
        if output == self.output:
            return []
        self.output = output
        return [("output", output)]

    def _set_plugged(self, plugged):
        if plugged == self.plugged:
            return []
        self.plugged = plugged
        return [("plugged", plugged)]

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
            events += self._set_output("xbox")
        elif "[bridge] native mode:" in line:
            self.transport = "usb"
            events += self._set_output("native")
        elif "[ble-bridge] creating virtual" in line:
            self.transport = "bluetooth"
            events += self._set_output("native" if "native mode" in line else "xbox")
        elif "[launch] output: native" in line:
            events += self._set_output("native")
        elif "[ble-bridge] virtual Switch 2 Pro Controller is plugged in" in line:
            events += self._set_plugged(True)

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
            events += self._set_plugged(False)
            self.slot = None

        m = _RE_NATIVE_FAILED.search(line)
        if m:
            events.append(("problem", "native_" + m.group(1)))
        elif "BUS_NOT_FOUND" in line:
            events.append(("problem", "driver_missing"))
        elif "needs the 'bleak' package" in line:
            events.append(("problem", "bleak_missing"))
        elif "CLOSE STEAM" in line:
            events.append(("problem", "steam"))
        return events

    def stopped(self):
        """The bridge process ended. Returns the events that implies."""
        events = self._disconnect("bridge stopped")
        events += self._set_plugged(False)
        self.transport = None
        self.slot = None
        self.rate = None
        self.output = None
        return events
