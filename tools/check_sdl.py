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
        sdl = load(sys.argv[1])
        try:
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
