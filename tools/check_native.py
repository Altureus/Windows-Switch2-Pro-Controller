"""Check native mode end to end on this PC, without a controller.

    python tools/check_native.py [--keep SECONDS]

Plugs the virtual Switch 2 Pro Controller into Windows through the usbip-win2
driver, then checks from the outside, the way a game would, that Windows sees it:
the HID device appears and reports buttons every 4 ms, rumble written to it
arrives, and the command interface opens through WinUSB and answers. Prints one
line per check and exits 1 if any failed. --keep leaves the controller plugged in
for that many seconds at the end, to look at it in Device Manager or Steam.
"""
import argparse
import ctypes as C
import os
import struct
import subprocess
import sys
import time
from ctypes import wintypes as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "procon2"))

import mapping  # noqa: E402
import native  # noqa: E402
import ns2pro  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)
    return ok


def wait_for(find, seconds):
    end = time.monotonic() + seconds
    while True:
        found = find()
        if found or time.monotonic() >= end:
            return found
        time.sleep(0.25)


def powershell(script):
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        return done.stdout.decode("utf-8", "replace").strip()
    except Exception as e:
        return f"(powershell failed: {e})"


# ---- the command interface, through WinUSB ----------------------------------
class Vendor:
    """Interface 1 of the controller, opened the way any Windows program would."""

    def __init__(self, path):
        import hid
        import winusb
        self.hid, self.winusb = hid, winusb
        winusb.winusb.WinUsb_ReadPipe.argtypes = [
            C.c_void_p, C.c_ubyte, C.c_void_p, W.ULONG, C.POINTER(W.ULONG), C.c_void_p]
        winusb.winusb.WinUsb_ReadPipe.restype = W.BOOL
        self.handle = hid.kernel32.CreateFileW(
            path, hid.GENERIC_READ | hid.GENERIC_WRITE,
            hid.FILE_SHARE_READ | hid.FILE_SHARE_WRITE, None,
            hid.OPEN_EXISTING, hid.FILE_FLAG_OVERLAPPED, None)
        if self.handle in (hid.INVALID_HANDLE_VALUE, None):
            raise OSError(f"CreateFile failed (error {C.get_last_error()})")
        self.usb = C.c_void_p()
        if not winusb.winusb.WinUsb_Initialize(self.handle, C.byref(self.usb)):
            error = C.get_last_error()
            hid.kernel32.CloseHandle(self.handle)
            raise OSError(f"WinUsb_Initialize failed (error {error})")

    def pipes(self):
        found = []
        winusb = self.winusb
        setting = winusb.USB_INTERFACE_DESCRIPTOR()
        if winusb.winusb.WinUsb_QueryInterfaceSettings(self.usb, 0, C.byref(setting)):
            for index in range(setting.bNumEndpoints):
                pipe = winusb.WINUSB_PIPE_INFORMATION()
                if winusb.winusb.WinUsb_QueryPipe(self.usb, 0, index, C.byref(pipe)):
                    found.append((pipe.PipeId, pipe.PipeType, pipe.MaximumPacketSize))
        return found

    def write(self, pipe, data):
        return self.winusb._write_pipe(self.usb, pipe, data)

    def read(self, pipe, count=64, timeout_ms=1000):
        hid, winusb = self.hid, self.winusb.winusb
        buf = (C.c_ubyte * count)()
        got = W.ULONG(0)
        event = hid.kernel32.CreateEventW(None, True, False, None)
        overlapped = hid.OVERLAPPED()
        overlapped.hEvent = event
        try:
            if not winusb.WinUsb_ReadPipe(self.usb, pipe, buf, count, C.byref(got),
                                          C.byref(overlapped)):
                if C.get_last_error() != hid.ERROR_IO_PENDING:
                    return None
                if hid.kernel32.WaitForSingleObject(event, timeout_ms) != hid.WAIT_OBJECT_0:
                    winusb.WinUsb_AbortPipe(self.usb, pipe)
                    winusb.WinUsb_GetOverlappedResult(self.usb, C.byref(overlapped),
                                                      C.byref(got), True)
                    return None
                if not winusb.WinUsb_GetOverlappedResult(self.usb, C.byref(overlapped),
                                                         C.byref(got), False):
                    return None
            return bytes(buf[:got.value])
        finally:
            hid.kernel32.CloseHandle(event)

    def close(self):
        self.winusb.winusb.WinUsb_Free(self.usb)
        self.hid.kernel32.CloseHandle(self.handle)


def command(code, sub, data=b""):
    return bytes([code, 0x91, 0x00, sub, 0x00, len(data), 0x00, 0x00]) + data


def trace(device):
    """Note every control request and every write Windows makes to the device."""
    seen = []
    standard, out = device.standard, device.out

    def traced_standard(setup, data):
        reply = standard(setup, data)
        kind, request, value, index, length = struct.unpack("<BBHHH", setup)
        line = (f"control {kind:02x} {request:02x} value {value:04x} index {index:04x} "
                f"length {length:<5} -> " + ("STALL" if reply is None else f"{len(reply)} bytes"))
        if not seen or seen[-1][0] != line:
            seen.append([line, 0])
        seen[-1][1] += 1
        return reply

    def traced_out(endpoint, data):
        if endpoint == ns2pro.EP_COMMAND:
            seen.append([f"command  {bytes(data).hex()}", 1])
        return out(endpoint, data)

    device.standard, device.out = traced_standard, traced_out
    return seen


def experiments(client, pad):
    """What the driver does when the program dies without unplugging. Only printed."""
    def show(title):
        code, output = native._run(client, "port")
        print(f"--- {title}: usbip port (exit {code})\n{output or '(nothing)'}", flush=True)

    import hid
    print("\nExperiments (informative):")
    show("while plugged in")
    code, output = native._run(client, "list", "-r", "127.0.0.1")
    print(f"--- usbip list -r 127.0.0.1 while in use (exit {code})\n{output}", flush=True)
    pad._server.close()                              # die without detaching
    time.sleep(3)
    show("3 s after the server vanished")
    print(f"    HID device still listed: {bool(hid.find_device(virtual=True))}")
    import usbip
    server = usbip.Server(pad.pad, port=usbip.PORT).start()
    came_back = wait_for(lambda: server.attached, 20)
    print(f"    the driver reattached by itself within 20 s: {bool(came_back)}")
    show("after the server came back")
    if not came_back:
        port, output = native.attach(client, pad.pad.busid)
        print(f"    attaching again by hand: port {port} ({output.splitlines()[-1] if output else ''})")
        pad.port = port if port is not None else pad.port
    else:
        port, output = native.attach(client, pad.pad.busid)
        print(f"    a second attach while attached says: {output!r} (port {port})")
    pad._server = server
    show("at the end")


# ---- the checks ----------------------------------------------------------------
def check_hid(pad):
    import hid
    device = wait_for(lambda: hid.find_device(virtual=True), 30)
    if not check("Windows shows a HID device 057E:2069", bool(device),
                 "none appeared within 30 s" if not device else
                 f"'{device['product']}', serial '{device['serial']}', input {device['in_len']} bytes, "
                 f"output {device['out_len']} bytes, usage {device['usage_page']:#06x}/"
                 f"{device['usage']:#04x}"):
        return
    check("its reports are 64 bytes", (device["in_len"], device["out_len"]) == (64, 64))
    check("its name is the controller's", "Pro Controller" in (device["product"] or ""),
          repr(device["product"]))

    handle = hid.open_for_read(device["path"], write=True)
    if not check("the HID device opens for reading and writing", bool(handle)):
        return
    try:
        pad.set_state({"A", "GL", "C"}, 1.0, -1.0, 0.0, 0.5)
        report = None
        end = time.monotonic() + 5
        while time.monotonic() < end:
            report = hid.read_report(handle, 64, 500)
            state = mapping.parse_any(report) if report else None
            if state and state.buttons == {"A", "GL", "C"}:
                break
        state = mapping.parse_any(report) if report else None
        check("input report 0x05 arrives with the buttons that are held, "
              "with nothing asked over the command interface",
              bool(state) and report[0] == 0x05 and state.buttons == {"A", "GL", "C"},
              repr(state) if state else "no report")

        def number(report):                      # which report this is, counted from 0
            if report[0] == 0x05:
                return struct.unpack_from("<I", report, 1)[0] // 4     # milliseconds
            return report[1]

        started, count, last, gaps = time.perf_counter(), 0, None, 0
        while time.perf_counter() - started < 2.0:
            report = hid.read_report(handle, 64, 500)
            if not report:
                continue
            count += 1
            if last is not None and (number(report) - last) & 0xFF != 1:
                gaps += 1
            last = number(report)
        rate = count / (time.perf_counter() - started)
        check("reports come at about 250 a second", 180 <= rate <= 300,
              f"{rate:.0f} a second, {gaps} out of order or missed")

        # the controller's own motion bytes, as they arrive over Bluetooth
        bluetooth = bytearray(63)
        bluetooth[0x2E:0x3C] = bytes(range(0xA0, 0xAE))      # temperature, accel, gyro
        pad.pad.set_state(set(), 0, 0, 0, 0, extra=bytes(bluetooth))
        motion = None
        end = time.monotonic() + 3
        while time.monotonic() < end:
            report = hid.read_report(handle, 64, 500)
            if report and report[0] == 0x05 and report[0x2F:0x3D] == bytes(range(0xA0, 0xAE)):
                motion = report
                break
        check("motion reaches a program that only reads HID", bool(motion),
              "found in report 0x05" if motion else "not in the reports")

        heard = []
        pad.pad.on_rumble = lambda left, right: heard.append((left, right))
        rumble = bytes([0x02, 0x51]) + bytes(range(1, 16)) + bytes([0x51]) + bytes(range(1, 16))
        rumble += bytes(64 - len(rumble))
        wrote = hid.write_report(handle, rumble, 1000)
        wait_for(lambda: heard, 2)
        check("rumble written by a program reaches the controller", wrote and
              heard[:1] == [(rumble[1:17], rumble[17:33])],
              f"write {'ok' if wrote else 'failed'}, {len(heard)} received")
    finally:
        hid.close(handle)


def check_vendor(pad):
    import hid
    import winusb
    path = wait_for(lambda: winusb._find_path(ns2pro.INTERFACE_GUID), 30)
    if not check("Windows gave the command interface to WinUSB by itself", bool(path),
                 path or "no interface with the controller's GUID within 30 s"):
        return
    try:
        vendor = Vendor(path)
    except OSError as e:
        check("the command interface opens", False, str(e))
        return
    try:
        pipes = vendor.pipes()
        check("it has the bulk pipes 0x02 and 0x82",
              sorted(p[0] for p in pipes if p[1] == 2) == [0x02, 0x82], repr(pipes))

        ok, _n = vendor.write(0x02, command(0x10, 0x01))
        reply = vendor.read(0x82) if ok else None
        check("a command is answered (firmware version)",
              reply == bytes.fromhex("1001000100f80000" "010105020c000000ffffffff"),
              reply.hex() if reply else "no reply")

        ok, _n = vendor.write(0x02, command(0x02, 0x01, bytes([0x40, 0x7E, 0, 0])
                                            + struct.pack("<I", 0x13080)))
        reply = b""
        while ok and len(reply) < 80:
            part = vendor.read(0x82)
            if not part:
                break
            reply += part
        check("a memory read returns the stick calibration",
              len(reply) == 80 and reply[16 + 0x28:16 + 0x31].hex() == "000880fff77f000880",
              f"{len(reply)} bytes")

        ok, _n = vendor.write(0x02, command(0x03, 0x0A, bytes([0x09, 0, 0, 0])))
        vendor.read(0x82)
        device = hid.find_device(virtual=True)
        handle = hid.open_for_read(device["path"]) if device else None
        switched = None
        if handle:
            try:
                pad.set_state({"ZR", "HOME"}, 0, 0, 0, 0)
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    report = hid.read_report(handle, 64, 500)
                    if report and report[0] == 0x09:
                        switched = report
                        break
            finally:
                hid.close(handle)
        buttons = mapping.parse(switched).buttons if switched else None
        check("asking for report 0x09 switches the input reports",
              buttons == {"ZR", "HOME"},
              f"buttons {sorted(buttons)}" if buttons is not None else "no 0x09 report")
    finally:
        vendor.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", type=float, default=0, metavar="SECONDS",
                    help="leave the controller plugged in this long at the end")
    ap.add_argument("--trace", action="store_true",
                    help="print every request Windows made to the controller")
    ap.add_argument("--experiments", action="store_true",
                    help="also show what the driver does if the program dies")
    args = ap.parse_args()
    if os.name != "nt":
        print("This check needs Windows with the usbip-win2 driver.")
        return 2

    client = native.find_client()
    if not check(f"the {native.DRIVER_NAME} driver is installed", bool(client),
                 client or f"get it from {native.DRIVER_PAGE}"):
        return 1
    pad = native.NativePad(client)
    seen = trace(pad.pad) if args.trace else []
    try:
        pad.open()
    except native.NativeError as e:
        check("the driver plugs the virtual controller in", False, str(e))
        return 1
    check("the driver plugs the virtual controller in", True, f"port {pad.port}")
    try:
        check_hid(pad)
        check_vendor(pad)
        print("\nWhat Windows lists for 057E:2069:")
        print(powershell(
            "Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match 'VID_057E' } | "
            "Format-Table -AutoSize Status, Class, FriendlyName, InstanceId | Out-String -Width 200"))
        if seen:
            print("What Windows asked the controller:")
            for line, times in seen:
                print(f"  {line}" + (f"  (x{times})" if times > 1 else ""))
        if args.experiments:
            experiments(client, pad)
        if args.keep > 0:
            print(f"Leaving it plugged in for {args.keep:.0f} s...", flush=True)
            time.sleep(args.keep)
    finally:
        pad.close()
    gone = wait_for(lambda: not __import__("hid").find_device(virtual=True), 15)
    check("closing unplugs it", bool(gone))

    print(f"\n{'ALL CHECKS PASSED' if not FAILED else str(len(FAILED)) + ' CHECK(S) FAILED'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
