# Switch 2 Pro Controller → Xbox pad bridge (Windows)

A native Windows app that makes the **Nintendo Switch 2 Pro Controller**
(USB `057E:2069`) work as a standard Xbox 360 controller — in **Dolphin** and any
game/emulator — with **rumble**, an **auto-reconnect/auto-wake** loop, and **zero
third-party Python packages** (pure `ctypes`).

The Switch 2 Pro is a new controller Windows can't use out of the box: it
enumerates as a raw HID device (`If_Hid`), boots **asleep** (streams nothing until
woken), and uses a custom report layout emulators can't parse. Existing tools are
either browser-based (and drop when the tab loses focus) or flaky Bluetooth. As far
as I can tell this is the only **native, USB-wired, self-waking** tool that presents
it as a real driver-level Xbox pad.

There is also a **native mode** (beta) in which games see the Switch 2 Pro Controller
itself instead of an Xbox pad, over Bluetooth too. See [Native mode](#native-mode-beta-the-controller-as-itself).

![The control panel: Home page, dark theme](docs/screenshots/home-dark.png)

## What it does

- **Wakes** the controller over its WinUSB vendor interface.
- **Reads** its 64-byte HID reports and **parses** the custom button/stick layout.
- **Publishes** a virtual Xbox 360 pad via **ViGEmBus** → Dolphin sees normal XInput.
- **Rumble** both ways: emulator → controller haptics.
- **Never drops**: holds the virtual pad and auto-reconnects/re-wakes through any hiccup.

```
Switch 2 Pro (asleep)  ->  WinUSB bulk wake        (winusb.py)
                       ->  read HID reports         (hid.py)
                       ->  parse custom layout      (mapping.py)
                       ->  virtual Xbox 360 pad     (vigem.py / ViGEmBus)  ->  Dolphin (XInput)
                       <-  rumble: HID report 0x02  (haptics.py)
```

## Requirements

- **Windows 10/11 (x64)**
- **Python 3** (any modern version, including 3.14 — **no `pip install` needed**)
- **ViGEmBus driver** installed — <https://github.com/nefarius/ViGEmBus>
  (the bundled `ViGEmClient.dll` is only the user-mode client; the kernel driver is separate)
- A **Switch 2 Pro Controller** connected via USB

## Quick start

> **Don't want to install Python?** Grab **`Switch2ProBridge-Setup`** (installer) or the
> portable **`Switch2ProBridge.exe`** from the [latest release](../../releases/latest) and run
> it. The app tells you if the ViGEmBus driver is missing and installs it with one click.
> The Python steps below are only for running from source.

1. **Install Python 3** — <https://www.python.org/downloads/>. In the installer, tick
   **"Add python.exe to PATH"**. (No `pip install` needed — this app has *zero* Python dependencies.)
2. **Install the ViGEmBus driver** — double-click the bundled
   **`drivers/ViGEmBus_1.22.0_x64_x86_arm64.exe`** (one click, needs admin); it's the
   kernel-mode piece. Newer versions: <https://github.com/nefarius/ViGEmBus/releases/latest>.
3. **Get this repo** — download the [latest release](../../releases/latest) zip (or `git clone`) and unzip it.
4. Run **`Switch 2 Pro.bat`** to open the control panel and press **Start**. It uses **USB**
   if the controller is plugged in, otherwise **Bluetooth**, and switches live when you plug
   or unplug. In Dolphin, set a controller port to **Standard Controller → Configure**, pick
   the **`XInput/N/Gamepad`** shown on the Home page, and bind your controls.

   Prefer a plain console? **`Start (Auto-detect).bat`** runs the same bridge without the
   window (power users: `python procon2\launch.py --usb` or `--bluetooth`).

The bridge keeps Dolphin pointed at whatever XInput slot it lands on, auto-wakes the
controller on every (re)attach, and survives unplugs.

## The control panel

**`Switch 2 Pro.bat`** (or the installed app) opens the control panel. It follows your
Windows light/dark setting, scales with your display, and remembers its size and position.

| Page | What it is for |
|---|---|
| **Home** | Start/Stop, live status (connected over USB or Bluetooth, XInput slot, report rate, driver), USB / Bluetooth / Automatic, **what games see** (an Xbox 360 controller, or the Switch 2 Pro Controller itself), and a one-click copy of the Dolphin device name. |
| **Mapping** | Choose which Xbox control every button drives, including the rear **GL/GR** paddles, **C** and **Capture**. Presets for *match labels* (A sends A) and *match positions* (bottom button sends A). Stick **dead zone** and a **rumble** on/off switch. |
| **Tester** | A live picture of the controller: the button you press lights up and the sticks move, with a line underneath naming what games are being sent, so you can check the controller and your mapping without opening a game. |
| **Log** | Everything the bridge reports, with timestamps. Every **connect and disconnect** is marked. Copy, save to a file, or clear. |
| **Settings** | Theme, start with Windows, start minimized, start the bridge on launch, close to tray, notifications, update check. |
| **About** | Version, update check, licences, links to the project and issue tracker. |

![Mapping page, light theme](docs/screenshots/mapping-light.png)
![Tester page](docs/screenshots/tester-dark.png)

**Tray.** Closing the window with **X** hides it to the **system tray** and the bridge keeps
running. Click the tray icon to bring the window back; right-click it for **Start/Stop** and
**Exit** (which also stops the bridge). The first time you close it, a notification reminds
you it's still running, and you can get a notification whenever the controller connects or
drops while the window is hidden. Opening the app a second time just brings the running
window forward.

**Settings and profiles** are saved to `%APPDATA%\Switch2ProBridge\settings.json`. Changes
to the mapping, dead zone or rumble apply the next time the bridge starts; the app offers a
one-click **Restart** when the bridge is already running. The console bridge
(`launch.py`) reads the same file, so your mapping applies there too (`--no-profile` ignores
it, `--config FILE` uses another one).

**Driver check.** If the ViGEmBus driver is missing the app says so up front and offers to
run the bundled installer, instead of failing when you press Start. In native mode it checks
for the usbip-win2 driver instead and offers to download and open that one's installer.

## Autostart (optional)

Turn on **Settings → Start with Windows** in the control panel: the app then starts in the
tray at every login and starts the bridge, so the controller just works. Per-user, no admin.

Prefer no tray icon at all? Double-click **`Install Autostart.bat`** — the bare bridge then
launches **silently at every login** (no window).

- **`Stop Bridge.bat`** — stop the hidden bridge now.
- **`Uninstall Autostart.bat`** — stop launching it at login.

Both simply drop a shortcut in your Startup folder (`pythonw gui.py --minimized --start` for
the app, `pythonw launch.py` for the bare bridge). You can also drive it directly:
`python procon2\autostart.py install|uninstall|status|stop`.

## Wireless (Bluetooth) — optional

Got a Bluetooth LE adapter? You can run the bridge **cordless**. Windows' own
"Add a device" can't pair the Switch 2 Pro (it doesn't use standard
HID-over-Bluetooth), so this talks to it directly over BLE.

1. **One-time:** `pip install bleak` (only the wireless path needs it; the launcher
   tells you if it's missing).
2. Double-click **`Start (Auto-detect).bat`** — with no USB cable connected, it connects
   over Bluetooth.
3. **First connection:** hold the small recessed sync button until the player LEDs
   run, so the controller **bonds** to this PC. After that, just turn it on / tap a
   button and it reconnects automatically — no pairing mode needed.

Everything downstream is identical to the wired path: same virtual Xbox 360 pad,
same Dolphin setup, and **rumble works wirelessly too** (Dolphin → controller over
BLE). The wireless path is the only piece that needs a Python package (`bleak`); the
USB path stays zero-dependency.

## Native mode (beta): the controller as itself

By default games see an Xbox 360 pad. **Home → What games see → Switch 2 Pro Controller**
switches to *native mode*: no Xbox pad is made, and Windows sees a Switch 2 Pro Controller.

- **On a cable** the controller already is one, so the bridge only wakes it (it boots
  asleep) and reads along so the Tester still works.
- **Over Bluetooth** the bridge builds a copy of the wired controller in software
  (`procon2/ns2pro.py`): the same USB IDs, the same two interfaces, the same input
  reports and the same answers to the set-up commands. It plugs that copy into Windows
  through the [usbip-win2](https://github.com/vadimgrn/usbip-win2) driver, over a USB/IP
  connection that never leaves the PC (`procon2/usbip.py`, `127.0.0.1` only). Buttons,
  sticks, motion and battery come from the real controller; rumble, the player lights and
  the features a game switches on go back to it.

Programs that know the Switch 2 Pro Controller can then use it with its own button names,
the extra buttons (GL, GR, C) and motion. **Today that mostly means Steam.** SDL 3, which
many games and emulators read controllers with, has a driver for this controller, but the
standard SDL 3 download for Windows is built without it (the driver needs libusb), so most
SDL games see only a plain joystick. Games that only take Xbox controllers do not see it at
all. For both kinds use Steam Input, or stay in Xbox mode. The Mapping page's button layout
and dead zone apply in Xbox mode only, because native mode passes the controller through as
it is.

A program can also read the virtual controller's HID reports directly without setting it up,
as some emulators and ports do. Until a program asks for something else, the virtual
controller sends report `0x05` with motion switched on, so such a program gets the gyro and
accelerometer as well as the buttons and sticks. Steam and SDL set the controller up
themselves and get what they ask for.

**The driver.** Native mode over Bluetooth needs **usbip-win2** (free, BSD-2-Clause, a signed
kernel driver). The app notices when it is missing, and its **Install driver** button
downloads the usbip-win2 0.9.8.0 installer from that project's GitHub releases, checks it
against the SHA-256 written into the app (`procon2/native.py`), and opens it. Anything
that does not match is deleted, not run. Xbox mode does not need usbip-win2, and native mode
does not need ViGEmBus.

**What has been checked, and what has not.** On a Windows build machine with the real
usbip-win2 driver and no controller, Windows lists the virtual controller as a HID game
controller plus a WinUSB interface, its reports arrive 250 times a second, and rumble and
commands go through (`tools/check_native.py`, which CI runs on every push). SDL 3.4.22 built
with libusb, and so with its Switch 2 driver, takes the virtual controller as a Switch Pro
gamepad: it runs its whole set-up sequence, reads the buttons, sticks, triggers and rear
buttons correctly, finds the motion sensors, and its rumble and player light arrive
(`tools/check_sdl.py`; CI runs it when the workflow is started by hand). It has **not yet
been tried with a real controller, with Steam or in a game**, which is why it is marked beta
and Xbox mode stays the default.

![Home page in native mode](docs/screenshots/home-native-dark.png)

From the command line: `python procon2\launch.py --output native` (or `--output xbox`).

If Steam is running it may take the controller's Bluetooth connection for itself (see
Troubleshooting below); start the bridge first, or use the cable.

## How & why (deep dive)

See [`procon2/README.md`](procon2/README.md) for the reverse-engineering notes: the report
layout, the wake sequence, the haptic format, and a file-by-file breakdown.

## Tests and building

```powershell
python -m unittest discover -s tests     # unit tests (the window tests need tkinter + a desktop)
python procon2\gui.py --selftest         # builds every page in both themes, then exits
python tools\profile_ui.py              # times the window, each page and each kind of widget
build_exe.bat                            # dist\Switch2ProBridge.exe (PyInstaller)
python tools\check_exe.py                # runs the built exe's own self-test
python tools\check_native.py             # native mode end to end (needs the usbip-win2 driver)
python tools\check_sdl.py SDL3.dll       # what SDL 3 makes of the virtual controller
iscc installer\Switch2ProBridge.iss      # dist\Switch2ProBridge-Setup-x.y.z.exe (Inno Setup 6)
```

The version number lives in `procon2/version.py`; the exe's file properties and the update
check both read it. Every push runs the tests, the self-test and both builds on Windows
(`.github/workflows/ci.yml`) and attaches the portable build and the installer to the run.
The update check compares that version with the newest GitHub release, so tag releases as
`v1.2.0`.

The interface is plain `tkinter` with a theme drawn at runtime (`procon2/theme.py`), so the
app still needs **no third-party packages**.

## Troubleshooting

**The controller is moving my mouse, opening random windows, or popping up an
on-screen keyboard.** That's **Steam Input**, not this bridge. While Steam is
running, its *desktop configuration* grabs any Xbox-style controller — including
this virtual pad — and maps the right stick to the mouse, buttons to clicks, and a
button to Steam's on-screen keyboard. Fix it once in **Steam → Settings →
Controller**: turn **off** Steam Input for **Xbox controllers**, or disable the
**Desktop Layout** so the controller can't drive your desktop. (Fully quitting
Steam — tray icon → Exit — stops it immediately.)

**Wireless won't connect — `BleakCharacteristicNotFoundError: ... was not found`.**
Steam now detects the Switch 2 Pro and **claims its Bluetooth connection**, so the
bridge connects but can't see the controller's custom characteristics. **Close Steam**
(tray icon → Exit) and reconnect — that's the fix. Disabling Steam Input isn't enough
here; Steam still grabs the BLE device, so for the wireless path it has to be closed.

## Credits

- [ViGEmBus / ViGEmClient](https://github.com/nefarius/ViGEmBus) by Nefarius (MIT).
- Wake + haptic protocol reverse-engineered with help from HandHeldLegend's ProCon2Tool
  and [`NSW2-controller-enabler`](https://github.com/ikz87/NSW2-controller-enabler).
- Native mode plugs its virtual controller in through
  [usbip-win2](https://github.com/vadimgrn/usbip-win2) (BSD-2-Clause, installed separately).
  What the virtual controller says and answers follows published captures and notes on the
  real one; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Bluetooth LE** protocol adapted from
  [`CareyScott/switch2controllerpc`](https://github.com/CareyScott/switch2controllerpc)
  by Scott Carey (MIT) — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

MIT — see [LICENSE](LICENSE). Third-party components: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

*Disclaimer: not affiliated with or endorsed by Nintendo. "Nintendo Switch" is a
trademark of Nintendo. Use at your own risk.*
