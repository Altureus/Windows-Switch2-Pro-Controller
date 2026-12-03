"""Ask SDL 3 what it makes of the virtual controller of native mode.

    python tools/check_sdl.py path\\to\\SDL3.dll

SDL 3 is the library Steam and many games and emulators read controllers with,
and it has a driver for the Switch 2 Pro Controller. This plugs the virtual
controller in through the usbip-win2 driver, holds a few buttons and a stick on
it, and prints what SDL reports: the device it lists, the kind of gamepad it
takes it for, the buttons and sticks it reads, whether it found motion sensors,
and whether its rumble and player light reach the virtual controller.

A look, not a gate: it always exits 0. Put libusb-1.0.dll next to SDL3.dll; SDL's
Switch 2 driver talks to the controller's command interface through it.

Which SDL3.dll matters. The standard SDL 3 download for Windows (3.4.22 was tried)
is built without libusb, and so without the Switch 2 driver: it lists any Switch 2
Pro Controller as a plain joystick. SDL built with -DSDL_HIDAPI_LIBUSB=ON has the
driver, and that one takes the virtual controller as a Switch Pro gamepad. CI
builds it and runs this when the workflow is started by hand.
"""
import ctypes as C
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "procon2"))

import native  # noqa: E402
import ns2pro  # noqa: E402

INIT_GAMEPAD = 0x00002000
HELD = {"A", "X", "GL", "UP", "ZR"}
STICKS = (1.0, 0.0, 0.0, -1.0)             # left stick right, right stick down
AXES = ("left x", "left y", "right x", "right y", "left trigger", "right trigger")


class Guid(C.Structure):
    _fields_ = [("data", C.c_uint8 * 16)]


class HidInfo(C.Structure):
    """SDL_hid_device_info: one entry of SDL's own list of HID devices."""


HidInfo._fields_ = [
    ("path", C.c_char_p), ("vendor_id", C.c_ushort), ("product_id", C.c_ushort),
    ("serial_number", C.c_wchar_p), ("release_number", C.c_ushort),
    ("manufacturer_string", C.c_wchar_p), ("product_string", C.c_wchar_p),
    ("usage_page", C.c_ushort), ("usage", C.c_ushort), ("interface_number", C.c_int),
    ("interface_class", C.c_int), ("interface_subclass", C.c_int),
    ("interface_protocol", C.c_int), ("bus_type", C.c_int), ("next", C.POINTER(HidInfo))]


def say(text=""):
    print(text, flush=True)


def load(path):
    folder = os.path.dirname(os.path.abspath(path))
    os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")   # for libusb
    sdl = C.CDLL(os.path.abspath(path))
    for name, restype, argtypes in (
            ("SDL_GetVersion", C.c_int, []),
            ("SDL_SetHint", C.c_bool, [C.c_char_p, C.c_char_p]),
            ("SDL_SetLogPriorities", None, [C.c_int]),
            ("SDL_Init", C.c_bool, [C.c_uint32]),
            ("SDL_Quit", None, []),
            ("SDL_GetError", C.c_char_p, []),
            ("SDL_PumpEvents", None, []),
            ("SDL_free", None, [C.c_void_p]),
            ("SDL_GetJoysticks", C.POINTER(C.c_uint32), [C.POINTER(C.c_int)]),
            ("SDL_GetJoystickNameForID", C.c_char_p, [C.c_uint32]),
            ("SDL_GetJoystickPathForID", C.c_char_p, [C.c_uint32]),
            ("SDL_GetJoystickVendorForID", C.c_uint16, [C.c_uint32]),
            ("SDL_GetJoystickProductForID", C.c_uint16, [C.c_uint32]),
            ("SDL_GetJoystickGUIDForID", Guid, [C.c_uint32]),
            ("SDL_GUIDToString", None, [Guid, C.c_char_p, C.c_int]),
            ("SDL_IsGamepad", C.c_bool, [C.c_uint32]),
            ("SDL_OpenGamepad", C.c_void_p, [C.c_uint32]),
            ("SDL_CloseGamepad", None, [C.c_void_p]),
            ("SDL_GetGamepadName", C.c_char_p, [C.c_void_p]),
            ("SDL_GetGamepadSerial", C.c_char_p, [C.c_void_p]),
            ("SDL_GetGamepadType", C.c_int, [C.c_void_p]),
            ("SDL_GetGamepadStringForType", C.c_char_p, [C.c_int]),
            ("SDL_GetGamepadStringForButton", C.c_char_p, [C.c_int]),
            ("SDL_GamepadHasButton", C.c_bool, [C.c_void_p, C.c_int]),
            ("SDL_GetGamepadButton", C.c_bool, [C.c_void_p, C.c_int]),
            ("SDL_GetGamepadAxis", C.c_int16, [C.c_void_p, C.c_int]),
            ("SDL_GamepadHasSensor", C.c_bool, [C.c_void_p, C.c_int]),
            ("SDL_SetGamepadSensorEnabled", C.c_bool, [C.c_void_p, C.c_int, C.c_bool]),
            ("SDL_GetGamepadSensorData", C.c_bool,
             [C.c_void_p, C.c_int, C.POINTER(C.c_float), C.c_int]),
            ("SDL_hid_init", C.c_int, []),
            ("SDL_hid_enumerate", C.POINTER(HidInfo), [C.c_ushort, C.c_ushort]),
            ("SDL_hid_free_enumeration", None, [C.POINTER(HidInfo)]),
            ("SDL_RumbleGamepad", C.c_bool, [C.c_void_p, C.c_uint16, C.c_uint16, C.c_uint32]),
            ("SDL_SetGamepadPlayerIndex", C.c_bool, [C.c_void_p, C.c_int])):
        function = getattr(sdl, name)
        function.restype, function.argtypes = restype, argtypes
    return sdl


def text(value):
    return value.decode("utf-8", "replace") if value else ""


def joysticks(sdl):
    count = C.c_int(0)
    ids = sdl.SDL_GetJoysticks(C.byref(count))
    found = [ids[i] for i in range(count.value)] if ids else []
    if ids:
        sdl.SDL_free(ids)
    return found


def pump(sdl, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        sdl.SDL_PumpEvents()
        time.sleep(0.02)


def what_the_dll_has(path):
    """SDL's Switch 2 driver exists only in a build with libusb support."""
    with open(path, "rb") as f:
        blob = f.read()
    say(f"\nIn {os.path.basename(path)} ({len(blob):,} bytes):")
    for label, marker in (("the Switch 2 driver's hint name", b"SDL_JOYSTICK_HIDAPI_SWITCH2"),
                          ("the Switch (1) driver's hint name", b"SDL_JOYSTICK_HIDAPI_SWITCH\x00"),
                          ("a libusb library to load", b"libusb-1.0"),
                          ("libusb calls", b"libusb_claim_interface"),
                          ("the libusb hint", b"SDL_HIDAPI_LIBUSB")):
        say(f"  {label}: {'present' if marker in blob else 'NOT present'}")


def try_libusb(folder):
    """Open the virtual controller the way SDL's Switch 2 driver would: through libusb."""
    path = os.path.join(folder, "libusb-1.0.dll")
    say("\nThrough libusb directly:")
    if not os.path.isfile(path):
        say("  no libusb-1.0.dll next to SDL3.dll")
        return
    usb = C.CDLL(path)
    usb.libusb_init.argtypes = [C.POINTER(C.c_void_p)]
    usb.libusb_exit.argtypes = [C.c_void_p]
    usb.libusb_open_device_with_vid_pid.restype = C.c_void_p
    usb.libusb_open_device_with_vid_pid.argtypes = [C.c_void_p, C.c_uint16, C.c_uint16]
    usb.libusb_close.argtypes = [C.c_void_p]
    usb.libusb_error_name.restype = C.c_char_p
    usb.libusb_error_name.argtypes = [C.c_int]
    for name in ("libusb_claim_interface", "libusb_release_interface"):
        getattr(usb, name).argtypes = [C.c_void_p, C.c_int]
    for name in ("libusb_bulk_transfer", "libusb_interrupt_transfer"):
        getattr(usb, name).argtypes = [C.c_void_p, C.c_ubyte, C.c_char_p, C.c_int,
                                       C.POINTER(C.c_int), C.c_uint]

    def outcome(code):
        return "ok" if code == 0 else text(usb.libusb_error_name(code))

    context = C.c_void_p()
    code = usb.libusb_init(C.byref(context))
    if code:
        say(f"  libusb_init: {outcome(code)}")
        return
    handle = usb.libusb_open_device_with_vid_pid(context, ns2pro.VID, ns2pro.PID)
    say(f"  open 057E:2069: {'ok' if handle else 'no (not found, or no driver libusb can use)'}")
    if handle:
        got = C.c_int(0)
        code = usb.libusb_claim_interface(handle, 0)
        say(f"  claim interface 0 (HID): {outcome(code)}")
        if code == 0:
            buf = C.create_string_buffer(64)
            code = usb.libusb_interrupt_transfer(handle, 0x81, buf, 64, C.byref(got), 1000)
            say(f"    read an input report: {outcome(code)}, {got.value} bytes "
                f"{buf.raw[:8].hex()}")
            usb.libusb_release_interface(handle, 0)
        code = usb.libusb_claim_interface(handle, 1)
        say(f"  claim interface 1 (commands): {outcome(code)}")
        if code == 0:
            ask = bytes([0x10, 0x91, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00])    # firmware version
            code = usb.libusb_bulk_transfer(handle, 0x02, ask, len(ask), C.byref(got), 1000)
            say(f"    send a command: {outcome(code)}, {got.value} bytes")
            buf = C.create_string_buffer(64)
            code = usb.libusb_bulk_transfer(handle, 0x82, buf, 64, C.byref(got), 1000)
            say(f"    read its answer: {outcome(code)}, {got.value} bytes "
                f"{buf.raw[:got.value].hex()}")
            usb.libusb_release_interface(handle, 1)
        usb.libusb_close(handle)
    usb.libusb_exit(context)


def sdl_hid_list(sdl):
    """SDL's own HID list says which of its backends found the controller."""
    say("\nSDL's HID list for 057E:2069:")
    if sdl.SDL_hid_init() != 0:
        say(f"  SDL_hid_init failed: {text(sdl.SDL_GetError())}")
        return
    first = sdl.SDL_hid_enumerate(ns2pro.VID, ns2pro.PID)
    entry = first
    if not entry:
        say("  nothing")
    while entry:
        info = entry.contents
        say(f"  interface {info.interface_number}, class {info.interface_class}, usage "
            f"{info.usage_page:#06x}/{info.usage:#04x}, bus {info.bus_type}, "
            f"'{info.product_string}'")
        say(f"    path {text(info.path)}")
        entry = info.next
    if first:
        sdl.SDL_hid_free_enumeration(first)


def watch_commands(device):
    """Note the set-up commands the host sends on the command interface."""
    seen = []
    command = device.command

    def noting(packet):
        if len(packet) >= 4:
            seen.append(f"{packet[0]:02x}/{packet[3]:02x}")
        return command(packet)
    device.command = noting
    return seen


def look(sdl, pad):
    version = sdl.SDL_GetVersion()
    say(f"SDL {version // 1000000}.{version // 1000 % 1000}.{version % 1000}")
    sdl.SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
    sdl.SDL_SetLogPriorities(3)                      # debug: SDL says what it tries
    if not sdl.SDL_Init(INIT_GAMEPAD):
        say(f"SDL_Init failed: {text(sdl.SDL_GetError())}")
        return

    ours = None
    end = time.monotonic() + 20
    while time.monotonic() < end and ours is None:
        pump(sdl, 0.5)
        for jid in joysticks(sdl):
            if (sdl.SDL_GetJoystickVendorForID(jid), sdl.SDL_GetJoystickProductForID(jid)) \
                    == (ns2pro.VID, ns2pro.PID):
                ours = jid
    say("\nWhat SDL lists:")
    for jid in joysticks(sdl):
        guid = C.create_string_buffer(33)
        sdl.SDL_GUIDToString(sdl.SDL_GetJoystickGUIDForID(jid), guid, 33)
        say(f"  {sdl.SDL_GetJoystickVendorForID(jid):04X}:{sdl.SDL_GetJoystickProductForID(jid):04X}"
            f"  '{text(sdl.SDL_GetJoystickNameForID(jid))}'  gamepad: {sdl.SDL_IsGamepad(jid)}"
            f"  guid {text(guid.value)}")
        say(f"    path {text(sdl.SDL_GetJoystickPathForID(jid))}")
    if ours is None:
        say("  no 057E:2069 device. SDL did not take the virtual controller.")
        return
    if not sdl.SDL_IsGamepad(ours):
        say("SDL lists it as a joystick but not as a gamepad.")
        return

    gamepad = sdl.SDL_OpenGamepad(ours)
    if not gamepad:
        say(f"SDL_OpenGamepad failed: {text(sdl.SDL_GetError())}")
        return
    kind = sdl.SDL_GetGamepadType(gamepad)
    say(f"\nOpened as '{text(sdl.SDL_GetGamepadName(gamepad))}', "
        f"type {text(sdl.SDL_GetGamepadStringForType(kind))} ({kind}), "
        f"serial '{text(sdl.SDL_GetGamepadSerial(gamepad))}'")

    pump(sdl, 1.5)
    names = []
    for button in range(32):
        label = text(sdl.SDL_GetGamepadStringForButton(button))
        if label and sdl.SDL_GetGamepadButton(gamepad, button):
            names.append(label)
    say(f"held on the virtual controller: {', '.join(sorted(HELD))}; "
        f"left stick right, right stick down")
    say(f"buttons SDL reads:  {', '.join(names) or 'none'}")
    say("axes SDL reads:     " + ", ".join(
        f"{label} {sdl.SDL_GetGamepadAxis(gamepad, axis)}" for axis, label in enumerate(AXES)))
    extra = [text(sdl.SDL_GetGamepadStringForButton(b)) for b in range(15, 32)
             if sdl.SDL_GamepadHasButton(gamepad, b)]
    say(f"buttons beyond an Xbox pad's that SDL offers: {', '.join(extra) or 'none'}")

    for sensor, label in ((1, "accelerometer"), (2, "gyroscope")):
        has = sdl.SDL_GamepadHasSensor(gamepad, sensor)
        line = f"{label}: {'yes' if has else 'no'}"
        if has and sdl.SDL_SetGamepadSensorEnabled(gamepad, sensor, True):
            pump(sdl, 0.5)
            data = (C.c_float * 3)()
            if sdl.SDL_GetGamepadSensorData(gamepad, sensor, data, 3):
                line += f", reads {data[0]:+.2f} {data[1]:+.2f} {data[2]:+.2f}"
        say(line)

    heard = []
    pad.pad.on_rumble = lambda left, right: heard.append(
        (ns2pro.rumble_strength(left), ns2pro.rumble_strength(right)))
    asked = sdl.SDL_RumbleGamepad(gamepad, 0xC000, 0xC000, 400)
    pump(sdl, 0.6)
    strongest = max((max(max(left), max(right)) for left, right in heard), default=0)
    say(f"rumble: SDL said {'yes' if asked else 'no: ' + text(sdl.SDL_GetError())}; the virtual "
        f"controller got {len(heard)} rumble report(s), strongest amplitude {strongest}")
    pad.pad.on_rumble = None

    before = pad.pad.leds
    asked = sdl.SDL_SetGamepadPlayerIndex(gamepad, 1)
    pump(sdl, 0.5)
    say(f"player light: SDL said {'yes' if asked else 'no'}; lights went from "
        f"{before:#04x} to {pad.pad.leds:#04x}")
    say(f"the controller is now sending report {pad.pad.report_id:#04x} with features "
        f"{pad.pad.features:#04x} on")
    sdl.SDL_CloseGamepad(gamepad)


def main():
    if os.name != "nt" or len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        say(__doc__)
        return
    import hid                                       # Windows only
    pad = native.NativePad()
    try:
        pad.open()
    except native.NativeError as e:
        say(f"the virtual controller could not be plugged in: {e}")
        return
    try:
        pad.set_state(HELD, *STICKS)
        commands = watch_commands(pad.pad)
        end = time.monotonic() + 30
        while time.monotonic() < end and not hid.find_device(virtual=True):
            time.sleep(0.25)
        say(f"Windows has the virtual controller: {bool(hid.find_device(virtual=True))}")
        what_the_dll_has(sys.argv[1])
        try_libusb(os.path.dirname(os.path.abspath(sys.argv[1])))
        sdl = load(sys.argv[1])
        try:
            sdl_hid_list(sdl)
            look(sdl, pad)
        finally:
            sdl.SDL_Quit()
        say(f"\nset-up commands SDL sent (command/subcommand): {' '.join(commands) or 'none'}")
        if not commands:
            say("none means SDL's Switch 2 driver did not open the command interface: it "
                "read the controller as a plain HID device, or not at all.")
    except Exception as e:                           # a look, not a gate
        say(f"stopped early: {type(e).__name__}: {e}")
    finally:
        pad.close()


if __name__ == "__main__":
    main()
