#!/usr/bin/env python3
r"""
ble_bridge.py -- WIRELESS Switch 2 Pro Controller -> virtual Xbox 360 pad bridge.

The cordless twin of bridge.py: instead of reading the controller over USB-HID,
it connects over Bluetooth LE, parses the BLE input report, and republishes the
state as a real driver-level Xbox 360 pad via ViGEmBus (vigem.py) -- so Dolphin
and any game see a standard XInput pad with no cable attached.

It reuses the USB bridge's proven pieces directly:
  * mapping.STICK_CAL / mapping._norm  -- the calibrated 12-bit stick normalization
    (the BLE sticks report the SAME raw 12-bit values as USB)
  * bridge.BUTTON_TO_XUSB              -- the Nintendo -> Xbox button map
  * bridge._detect_slot / _sync_dolphin_slot, xinput -- Dolphin slot handling
  * ble_connect.*                      -- the BLE protocol (scan/connect/pair)

The BLE protocol it builds on (GATT UUIDs, command framing, pairing handshake,
input layout) is adapted from CareyScott/switch2controllerpc (MIT). See
ble_connect.py and THIRD_PARTY_NOTICES.md.

NATIVE MODE (bridge.OUTPUT = "native"): instead of an Xbox pad, the controller is
republished as itself: a virtual Switch 2 Pro Controller plugged into Windows
through the usbip-win2 driver (native.py). Programs that know the controller but
not its Bluetooth side, such as Steam, then see it as if it were on a cable. The
host's rumble, player light and feature choices are passed on to the controller.

PERSISTENCE: the virtual pad is created ONCE and held for the whole process life.
A Bluetooth drop just reads neutral, then it rescans and reconnects automatically.
Only you closing the window (Ctrl+C) ends it.

Usage:  python procon2/ble_bridge.py        (needs: pip install bleak)
First run: put the controller in PAIRING MODE (hold sync until the LEDs run) so it
bonds to this PC. After that it auto-reconnects -- just turn it on (tap any button).
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bridge          # noqa: E402  (Nintendo->Xbox map, Dolphin slot helpers)
import mapping         # noqa: E402  (calibrated stick normalization)
import xinput          # noqa: E402
import ble_connect as blec  # noqa: E402  (BLE protocol: scan/connect/pair)
import native          # noqa: E402  (native mode: the virtual Switch 2 Pro Controller)
from vigem import X360Pad    # noqa: E402

from bleak import BleakClient  # noqa: E402


# --- BLE rumble (Dolphin/game -> controller HD haptics) --------------------
# Vibration GATT characteristic + 40-bit HD-rumble packet format adapted from
# CareyScott/switch2controllerpc (MIT). The Pro Controller write is
#   b"\x00" + motor + motor      where  motor = [0x50|pid] + vib1 + vib2 + vib3
# and each vib is a 5-byte little-endian field: lf_freq/amp + hf_freq/amp.
VIBRATION_UUID = "cc483f51-9258-427d-a939-630c31f72b05"


def _vd(lf_freq, lf_amp, hf_freq, hf_amp):
    v = (lf_freq & 0x1FF)
    v |= (lf_amp & 0x3FF) << 10
    v |= (hf_freq & 0x1FF) << 20
    v |= (hf_amp & 0x3FF) << 30
    return v.to_bytes(5, "little")


_VD_REST = _vd(0x0E1, 0, 0x1E1, 0)   # neutral/stop field (zero amplitude)


def _vib_packet(large, small, pid):
    """Dolphin motors (0..255) -> one Pro Controller vibration packet.
    large_motor -> low-frequency (strong) amp; small_motor -> high-frequency.
    Amplitude capped at ~0x300 (clearly felt, within the safe observed range)."""
    lf_amp = int(large / 255.0 * 0x300) if large else 0
    hf_amp = int(small / 255.0 * 0x300) if small else 0
    vib1 = _vd(0x060, lf_amp, 0x0C0, hf_amp)
    motor = bytes([0x50 | (pid & 0x0F)]) + vib1 + _VD_REST + _VD_REST
    return b"\x00" + motor + motor


async def _rumble_pump(client, pad):
    """Stream the latest rumble Dolphin sends the pad to the controller over BLE
    while active; send one 'stop' when it ends, then go quiet. ~25 Hz."""
    pid = 0
    was_active = False
    try:
        while True:
            large, small = pad.rumble if bridge.RUMBLE else (0, 0)
            active = bool(large or small)
            if active or was_active:
                try:
                    await client.write_gatt_char(
                        VIBRATION_UUID, _vib_packet(large, small, pid), response=False)
                except Exception:
                    pass
                pid = (pid + 1) & 0x0F
            was_active = active
            await asyncio.sleep(0.04)
    except asyncio.CancelledError:
        try:
            await client.write_gatt_char(
                VIBRATION_UUID, _vib_packet(0, 0, pid), response=False)
        except Exception:
            pass
        raise


def make_feeder(pad, counter):
    """Build the BLE input-notification handler that drives the virtual pad."""
    SB = blec.SWITCH_BUTTONS
    B2X = bridge.BUTTON_TO_XUSB
    cal = mapping.STICK_CAL
    norm = mapping._norm
    # buttons the user's mapping sends to the analog triggers (default: ZL / ZR)
    zl = sum(SB[n] for n in bridge.TRIGGERS_LEFT if n in SB)
    zr = sum(SB[n] for n in bridge.TRIGGERS_RIGHT if n in SB)

    def on_input(_sender, data):
        if len(data) < 16:
            return
        buttons = int.from_bytes(data[4:8], "little")
        try:
            lx, ly = blec._stick(data[10:13])
            rx, ry = blec._stick(data[13:16])
            lx, ly = norm(lx, cal["LX"]), norm(ly, cal["LY"])
            rx, ry = norm(rx, cal["RX"]), norm(ry, cal["RY"])
            if bridge.LIVE is not None:
                bridge.publish([name for name, bit in SB.items() if buttons & bit],
                               lx, ly, rx, ry)
            pad.reset()
            for name, bit in SB.items():
                if buttons & bit:
                    x = B2X.get(name)
                    if x:
                        pad.set_button(x, True)
            if buttons & zl:
                pad.set_trigger_left(1.0)
            if buttons & zr:
                pad.set_trigger_right(1.0)
            pad.set_stick_left(lx, ly)
            pad.set_stick_right(rx, ry)
            pad.update()
            counter["n"] += 1
        except Exception:
            pass

    return on_input


def make_native_feeder(pad, counter):
    """The BLE input-notification handler for native mode: the controller's state,
    with the sticks calibrated, goes to the virtual Switch 2 Pro Controller. No
    dead zone and no button mapping here: the host gets the controller as it is."""
    SB = blec.SWITCH_BUTTONS
    cal = mapping.STICK_CAL

    def norm(raw, ends):                         # mapping._norm without the dead zone
        low, high = ends
        v = 2.0 * (raw - low) / ((high - low) or 1) - 1.0
        return -1.0 if v < -1.0 else 1.0 if v > 1.0 else v

    def on_input(_sender, data):
        if len(data) < 16:
            return
        buttons = int.from_bytes(data[4:8], "little")
        try:
            lx, ly = blec._stick(data[10:13])
            rx, ry = blec._stick(data[13:16])
            lx, ly = norm(lx, cal["LX"]), norm(ly, cal["LY"])
            rx, ry = norm(rx, cal["RX"]), norm(ry, cal["RY"])
            names = [name for name, bit in SB.items() if buttons & bit]
            bridge.publish(names, lx, ly, rx, ry)
            pad.set_state(names, lx, ly, rx, ry, extra=bytes(data))
            counter["n"] += 1
        except Exception:
            pass

    return on_input


async def _native_rumble_pump(client, pad):
    """Pass the host's rumble on to the controller as it arrives. The two 16-byte
    actuator blocks of USB output report 0x02 are what the controller takes over
    Bluetooth, after a zero byte. Only the newest packet is kept."""
    loop = asyncio.get_running_loop()
    newest = {"packet": None}
    arrived = asyncio.Event()

    def heard(left, right):                      # runs on the USB/IP thread
        newest["packet"] = b"\x00" + left + right
        loop.call_soon_threadsafe(arrived.set)

    pad.pad.on_rumble = heard
    try:
        while True:
            await arrived.wait()
            arrived.clear()
            packet, newest["packet"] = newest["packet"], None
            if packet and bridge.RUMBLE:
                try:
                    await client.write_gatt_char(VIBRATION_UUID, packet, response=False)
                except Exception:
                    pass
    finally:
        pad.pad.on_rumble = None


COMMAND_LEDS, SUB_SET_LEDS = 0x09, 0x07      # the player lights
SUB_FEATURE_DISABLE = 0x05


def _setting_commands(pad, sent):
    """The commands that bring the real controller in line with what the host has
    asked of the virtual one. sent: what was last passed on, updated in place."""
    commands = []
    mask, features, leds = pad.feature_mask, pad.features, pad.leds
    on = features & ~sent["features"]
    off = sent["features"] & ~features
    if on:
        commands.append((blec.COMMAND_FEATURE, blec.SUB_FEATURE_INIT, bytes([mask, 0, 0, 0])))
        commands.append((blec.COMMAND_FEATURE, blec.SUB_FEATURE_ENABLE, bytes([on, 0, 0, 0])))
    if off:
        commands.append((blec.COMMAND_FEATURE, SUB_FEATURE_DISABLE, bytes([off, 0, 0, 0])))
    if leds != sent["leds"]:
        commands.append((COMMAND_LEDS, SUB_SET_LEDS, bytes([leds]) + bytes(7)))
    sent["features"], sent["leds"] = features, leds
    return commands


async def _native_settings_pump(cmd, pad):
    """Repeat on the real controller what the host sets on the virtual one: which
    features are on (motion, for one) and the player light. Also once on connect,
    for a host that was there first."""
    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    changed.set()

    def note(_value):                            # runs on the USB/IP thread
        loop.call_soon_threadsafe(changed.set)

    sent = {"features": 0, "leds": 0}
    pad.pad.on_features = pad.pad.on_leds = note
    try:
        while True:
            await changed.wait()
            changed.clear()
            for command, sub, data in _setting_commands(pad.pad, sent):
                try:
                    await cmd.write(command, sub, data)
                except Exception as e:
                    print(f"[ble-bridge] (the controller did not take setting "
                          f"{command:02x}/{sub:02x}: {type(e).__name__})")
    finally:
        pad.pad.on_features = pad.pad.on_leds = None


async def _pair(cmd):
    """Bond the controller to this PC (fixed sequence, CareyScott/MIT). Best-effort."""
    mac = await blec._host_mac()
    await cmd.write(blec.COMMAND_PAIR, blec.SUB_SET_MAC,
                    b"\x00\x02" + mac.to_bytes(6, "little") + mac.to_bytes(6, "little"))
    await cmd.write(blec.COMMAND_PAIR, blec.SUB_LTK1, bytes(
        [0x00, 0xea, 0xbd, 0x47, 0x13, 0x89, 0x35, 0x42, 0xc6, 0x79,
         0xee, 0x07, 0xf2, 0x53, 0x2c, 0x6c, 0x31]))
    await cmd.write(blec.COMMAND_PAIR, blec.SUB_LTK2, bytes(
        [0x00, 0x40, 0xb0, 0x8a, 0x5f, 0xcd, 0x1f, 0x9b, 0x41, 0x12,
         0x5c, 0xac, 0xc6, 0x3f, 0x38, 0xa0, 0x73]))
    await cmd.write(blec.COMMAND_PAIR, blec.SUB_FINISH, b"\0")


async def _heartbeat(counter):
    """Print a periodic alive/throughput line, like the USB bridge does."""
    last = 0
    while True:
        await asyncio.sleep(5.0)
        n = counter["n"]
        print(f"[ble-bridge] live: {(n - last) / 5.0:5.0f} reports/s ({n} total)")
        last = n


async def _wait_disconnect_or_stop(disconnected, stop_when):
    """Return when the controller disconnects, or (auto mode) when USB appears."""
    while not disconnected.is_set():
        if stop_when and stop_when():
            return
        try:
            await asyncio.wait_for(disconnected.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            pass


class XboxOutput:
    """What the controller becomes by default: a virtual Xbox 360 pad (ViGEmBus)."""

    live = "[ble-bridge] >>> WIRELESS INPUT LIVE -- translating to Xbox 360 pad. <<<"
    lost = "[ble-bridge] controller disconnected -- holding the pad, reconnecting..."

    def open(self):
        print("[ble-bridge] creating virtual Xbox 360 pad via ViGEmBus...")
        xi = xinput.load()
        before = xinput.connected_slots(xi)
        self.pad = pad = X360Pad()
        pad.update()
        pad.enable_rumble()   # capture rumble Dolphin sends; _rumble_pump forwards it over BLE
        slot = bridge._detect_slot(xi, before)
        bridge._sync_dolphin_slot(slot)
        print("[ble-bridge] virtual Xbox 360 pad is LIVE and stays up until you close this.")
        if slot is not None:
            print(f"[ble-bridge] >>> In Dolphin, choose device  XInput/{slot}/Gamepad  <<<")
            if before:
                print(f"[ble-bridge]     (slots {sorted(before)} were already taken -- "
                      "don't pick those.)")
            print("[ble-bridge]     If it's not in Dolphin's list, click REFRESH there first.")
        print("[ble-bridge] Wireless. Auto-reconnects when the controller is on. "
              "Ctrl+C to stop.\n")

    def feeder(self, counter):
        return make_feeder(self.pad, counter)

    def pumps(self, client, cmd):
        return [_rumble_pump(client, self.pad)]

    def neutral(self):
        try:
            self.pad.reset()
            self.pad.update()
        except Exception:
            pass

    def close(self):
        try:
            self.pad.close()
        except Exception:
            pass
        print("[ble-bridge] virtual pad removed.")


class NativeOutput:
    """Native mode: a virtual Switch 2 Pro Controller, plugged in through usbip-win2."""

    live = ("[ble-bridge] >>> WIRELESS INPUT LIVE -- Windows sees a Switch 2 Pro "
            "Controller. <<<")
    lost = "[ble-bridge] controller disconnected -- holding the pad, reconnecting..."

    def open(self):
        print("[ble-bridge] creating virtual Switch 2 Pro Controller (native mode)...")
        self.pad = native.NativePad().open()         # NativeError says why not
        print("[ble-bridge] virtual Switch 2 Pro Controller is plugged in and stays "
              "until you close this.")
        print("[ble-bridge] Wireless. Auto-reconnects when the controller is on. "
              "Ctrl+C to stop.\n")

    def feeder(self, counter):
        return make_native_feeder(self.pad, counter)

    def pumps(self, client, cmd):
        return [_native_rumble_pump(client, self.pad), _native_settings_pump(cmd, self.pad)]

    def neutral(self):
        self.pad.neutral()

    def close(self):
        try:
            self.pad.close()
        except Exception:
            pass
        print("[ble-bridge] virtual pad removed.")


async def run(stop_when=None):
    output = NativeOutput() if bridge.OUTPUT == "native" else XboxOutput()
    try:
        output.open()
    except native.NativeError as e:
        print(f"[ble-bridge] native mode cannot start ({e.code}): {e}")
        return "quit"

    counter = {"n": 0}
    feeder = output.feeder(counter)
    loop = asyncio.get_running_loop()
    neutral = output.neutral

    result = "quit"
    try:
        while True:
            if stop_when and stop_when():
                result = "switch"
                break
            dev, pairing = await blec.find_controller(should_stop=stop_when)
            if not dev:
                if stop_when and stop_when():
                    result = "switch"
                    break
                print("[ble-bridge] controller not seen -- still looking "
                      "(turn it on / tap a button; first time, hold sync)...")
                continue

            disconnected = asyncio.Event()
            tasks = []
            try:
                async with BleakClient(
                    dev, timeout=20.0,
                    winrt={"use_cached_services": False},  # force fresh GATT discovery
                    disconnected_callback=lambda _c: loop.call_soon_threadsafe(disconnected.set),
                ) as client:
                    print(f"[ble-bridge] connected to {dev.address}.")
                    cmd = blec._Cmd(client)
                    await client.start_notify(blec.COMMAND_RESP_UUID, cmd.on_response)
                    if pairing:
                        try:
                            await _pair(cmd)
                            print("[ble-bridge] bonded to this PC (auto-reconnects next time).")
                        except Exception as e:
                            print(f"[ble-bridge] (pairing skipped: {type(e).__name__})")
                    await client.start_notify(blec.INPUT_REPORT_UUID, feeder)
                    print(output.live)
                    tasks.append(asyncio.create_task(_heartbeat(counter)))
                    tasks += [asyncio.create_task(pump) for pump in output.pumps(client, cmd)]
                    await _wait_disconnect_or_stop(disconnected, stop_when)
                if stop_when and stop_when():
                    result = "switch"
                    break
                print(output.lost)
            except Exception as e:
                print(f"[ble-bridge] connection error ({type(e).__name__}: {e}) -- retrying...")
                if "Characteristic" in str(e) or "CharacteristicNotFound" in type(e).__name__:
                    print("[ble-bridge]   TIP: Steam (which now detects the Switch 2 Pro) is "
                          "probably holding the controller's Bluetooth. CLOSE STEAM and retry.")
            finally:
                for t in tasks:
                    t.cancel()
                neutral()
            await asyncio.sleep(0.5)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n[ble-bridge] stopping (Ctrl+C).")
        result = "quit"
    finally:
        neutral()
        output.close()
    return result


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
