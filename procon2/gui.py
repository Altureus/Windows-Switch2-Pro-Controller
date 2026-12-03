#!/usr/bin/env python3
r"""
gui.py -- the control panel for the Switch 2 Pro Controller bridge.

A small desktop app around the bridge (launch.py), in pure tkinter:

  Home      start / stop, live status (controller, virtual pad, report rate, driver),
            and what games see: an Xbox 360 pad or the Switch 2 Pro Controller itself
  Mapping   choose which Xbox control every button drives, stick dead zone, rumble
  Tester    a live picture of the controller, and what games receive from the Xbox pad
  Log       the bridge's activity log (copy / save / clear)
  Settings  start with Windows, start in the tray, theme, notifications, updates
  About     version, links, licenses

The bridge runs as a child process; Stop ends it and the virtual pad is removed
automatically when that process exits. Closing the window (X) hides the app to the
system tray and the bridge keeps running -- click the tray icon to bring it back,
right-click it for Start/Stop and Exit. Controller connects and disconnects are
logged with timestamps (and shown as notifications while the window is hidden).

Run:  pythonw gui.py     (or double-click "Switch 2 Pro.bat")
      --minimized   start hidden in the tray        --start   start the bridge at once
"""
import collections
import ctypes
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import types
import webbrowser
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import autostart  # noqa: E402
import remap  # noqa: E402
import settings as settings_store  # noqa: E402
import theme as theming  # noqa: E402
import livestate  # noqa: E402
import native  # noqa: E402
import tray  # noqa: E402
import updates  # noqa: E402
from status import BridgeStatus  # noqa: E402
from version import (APP_NAME, APP_SHORT, HOMEPAGE, ISSUES, RELEASES,  # noqa: E402
                     WINDOW_TITLE, __version__)
from tester import TesterView, describe_output  # noqa: E402
from widgets import UI, ScrollPage  # noqa: E402

LAUNCH = os.path.join(HERE, "launch.py")
_CREATE_NO_WINDOW = 0x08000000
LOG_LIMIT = 4000                      # lines kept in the log
WARM_DELAY_MS = 350                   # after the window appears, start building the
WARM_STEP_MS = 40                     # pages not opened yet, one per idle tick

PAGES = (("home", "Home", "home"), ("mapping", "Mapping", "gamepad"),
         ("tester", "Tester", "pulse"), ("log", "Log", "list"),
         ("settings", "Settings", "sliders"), ("about", "About", "info"))

MODE_HELP = {
    "auto": "Uses USB while the cable is plugged in and Bluetooth otherwise. "
            "Switches live when you plug or unplug.",
    "usb": "Wired only. Plug the controller in with a USB-C cable.",
    "bluetooth": "Wireless only. Turn the controller on; the first time, hold the sync "
                 "button until the lights chase so it pairs with this PC.",
}


OUTPUT_HELP = {
    "xbox": "Works in every game that takes an Xbox controller. Buttons follow the "
            "Mapping page.",
    "native": "Windows sees the controller as itself, the same as on a USB cable, over "
              "Bluetooth too. For Steam and other programs that know the Switch 2 Pro "
              "Controller. Bluetooth needs the free usbip-win2 driver.",
}
HOME_SUBTITLE = {
    "xbox": "Use your Switch 2 Pro Controller as an Xbox 360 controller in any PC game.",
    "native": "Use your Switch 2 Pro Controller on this PC as itself, with or without "
              "the cable.",
}
TESTER_HELP = {
    "xbox": "The picture lights up the button you press. \u201cSent to games\u201d is "
            "what comes out after your button mapping and dead zone.",
    "native": "The picture lights up the button you press. In native mode games get the "
              "controller exactly as it is.",
}


def _python():
    """Prefer python.exe (so child stdout streams) even if we're under pythonw."""
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        cand = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.isfile(cand):
            return cand
    return exe


def _bundle_dirs():
    return [d for d in (getattr(sys, "_MEIPASS", None),
                        os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else None,
                        ROOT, HERE) if d]


def _vigembus_installer():
    for base in _bundle_dirs():
        d = os.path.join(base, "drivers")
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.lower().startswith("vigembus") and f.lower().endswith(".exe"):
                    return os.path.join(d, f)
    return None


def _icon_path():
    """The window/app icon (.ico), in the repo root or a frozen (PyInstaller) bundle."""
    for base in _bundle_dirs():
        p = os.path.join(base, "Switch2ProController.ico")
        if os.path.isfile(p):
            return p
    return None


def _notices_path():
    for base in _bundle_dirs():
        p = os.path.join(base, "THIRD_PARTY_NOTICES.md")
        if os.path.isfile(p):
            return p
    return None


def driver_installed():
    """True / False if we can tell whether the ViGEmBus driver is installed, else None."""
    try:
        import winreg
    except ImportError:
        return None
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SYSTEM\CurrentControlSet\Services\ViGEmBus")
        winreg.CloseKey(key)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return None


def usbip_installed():
    """True / False if the usbip-win2 driver (native mode) is installed, None if we
    can't tell (not on Windows)."""
    if os.name != "nt":
        return None
    try:
        return native.driver_installed()
    except Exception:
        return None


def _make_pad_reader():
    """A function slot -> XInput state dict (or None), or None if XInput is unavailable."""
    if os.name != "nt":
        return None
    try:
        import xinput
        handle = xinput.load()
    except Exception:
        return None
    if not handle:
        return None
    return lambda slot: xinput.read_slot(handle, slot)


def _set_titlebar(root, dark):
    """Match the window's title bar to the theme (Windows 10 2004+ / 11)."""
    if os.name != "nt":
        return
    try:
        from ctypes import wintypes
        user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                              ctypes.c_void_p, wintypes.DWORD]
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old id)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value),
                                         ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


# ---- remember window size + position --------------------------------------
def _state_dir():
    return settings_store.app_dir()


def _state_path():
    return os.path.join(_state_dir(), "window.txt")


def _tray_hint_path():
    """Exists once the 'still running in the tray' notice has been shown."""
    return os.path.join(_state_dir(), "tray_hint_shown")


def _on_screen(w, h, x, y):
    """True if the window's title bar would be visible on the (multi-monitor) desktop."""
    try:
        u = ctypes.windll.user32
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)   # X/Y of virtual screen
        vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)   # width/height of virtual screen
    except Exception:
        return True
    return (x + w > vx + 80 and x < vx + vw - 80
            and y + 30 > vy and y < vy + vh - 40)


def _restore_geometry(root):
    try:
        with open(_state_path(), encoding="utf-8") as f:
            geo = f.read().strip()
    except Exception:
        return False
    m = re.fullmatch(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geo)
    if not m:
        return False
    w, h, x, y = (int(m.group(i)) for i in range(1, 5))
    try:
        root.geometry(geo if _on_screen(w, h, x, y) else f"{w}x{h}")
        return True
    except Exception:
        return False


def _save_geometry(root):
    try:
        geo = root.geometry()
        m = re.fullmatch(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", geo)
        if not m or int(m.group(1)) < 200 or int(m.group(2)) < 200:
            return  # don't persist a degenerate/minimized size
        p = _state_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(geo)
    except Exception:
        pass


def _make_tray(on_command):
    """The real Windows tray icon, or None if it can't be shown."""
    icon = tray.TrayIcon(APP_SHORT, _icon_path(), on_command=on_command)
    return icon if icon.start() else None


class App:
    def __init__(self, root, make_tray=None, settings_file=None, minimized=False,
                 autostart_bridge=False, background=True, scale=None, show=True):
        self.root = root
        root.withdraw()                   # build out of sight, then show the finished window
        self.settings_file = settings_file
        self.settings = settings_store.load(settings_file)
        self.background = background      # False: no worker threads / network (tests)
        self.proc = None
        self.status = BridgeStatus()
        self.log_lines = collections.deque(maxlen=LOG_LIMIT)
        self.problem = None               # a status.py problem code, shown as a banner
        self.pending_restart = False      # settings changed while the bridge runs
        self.update = None                # ("update"|"current"|"error", info)
        self.update_note = ""
        self.driver = driver_installed()
        self.usbip = usbip_installed()    # the usbip-win2 driver, for native mode
        self.usbip_busy = False           # its installer is being downloaded
        self.download_driver = native.download_driver
        self.read_pad = None              # slot -> XInput state; made on first use
        self._pad_reader_tried = False
        self.live = None                  # livestate.Reader: what the controller is doing
        self._live_tried = False
        self._tester_output = None
        self._events = queue.Queue()      # worker threads / tray -> Tk thread
        self._closing = False
        self._stopping = False
        self._restart_after_stop = False
        self._tray_state = None
        self._banner_key = None
        self._driver_checked = 0.0
        self.shell = None
        self.tray = None
        self._tester_job = None
        self._poll_job = None
        self._warm_job = None
        self._exit_job = None
        self._builders = {}
        self.build_times = {}             # seconds: "theme", "window", then each page
        self.w = types.SimpleNamespace()

        root.title(WINDOW_TITLE)
        _ico = _icon_path()
        if _ico:
            try:
                root.iconbitmap(default=_ico)
            except Exception:
                pass
        if scale is None:
            try:
                scale = float(os.environ.get("S2P_SCALE") or root.winfo_fpixels("1i") / 96.0)
            except Exception:
                scale = 1.0
        self.scale = max(1.0, min(3.0, round(scale * 20) / 20.0))
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        # ---- state the widgets bind to (survives a theme rebuild) -----------
        s = self.settings
        self.page = tk.StringVar(root, "home")
        self.mode_var = tk.StringVar(root, s["mode"])
        self.output_var = tk.StringVar(root, s["output"])
        self.theme_var = tk.StringVar(root, s["theme"])
        self.layout_var = tk.StringVar(root, remap.preset_name(s["mapping"]))
        self.deadzone_var = tk.DoubleVar(root, round(s["deadzone"] * 100))
        self.bool_vars = {k: tk.BooleanVar(root, s[k]) for k in (
            "debug", "close_to_tray", "start_minimized", "auto_start_bridge",
            "notify_connection", "check_updates", "rumble")}
        self.autostart_var = tk.BooleanVar(root, autostart.is_installed())

        self._build()
        self._size_window()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self._on_callback_error
        root.bind_all("<MouseWheel>", self._on_wheel)
        root.bind_all("<Button-4>", self._on_wheel)
        root.bind_all("<Button-5>", self._on_wheel)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.unbind_class("TCombobox", seq)      # wheel scrolls the page, not the value
        root.bind("<FocusIn>", self._on_focus)

        # ---- system tray: X hides the window there; its menu has Start/Stop + Exit
        if make_tray:
            try:
                self.tray = make_tray(lambda key: self._events.put(("tray", key)))
            except Exception as e:
                self._log(f"Tray icon unavailable ({e}); closing the window will quit.", "warn")
        self._refresh()

        self._log(f"{APP_NAME} {__version__} ready.", "app")
        if self._needs_usbip():
            self._log("Native mode over Bluetooth needs the usbip-win2 driver, which is not "
                      "installed. Install it from the Home page.", "warn")
        elif self.driver is False and self.settings["output"] != "native":
            self._log("The ViGEmBus driver is not installed. Install it from the Home page "
                      "before starting the bridge.", "warn")
        if self.background:
            self._run_bg(self._check_stray_bridge)
            if self.settings["check_updates"]:
                self.check_updates(manual=False)

        if minimized or self.settings["start_minimized"]:
            if not self.tray:             # nowhere to hide: start on the taskbar instead
                root.iconify()
        elif show:
            root.deiconify()
        if autostart_bridge or self.settings["auto_start_bridge"]:
            root.after(300, self.start)
        self._poll_events()

    # =====================================================================
    # Building the window
    # =====================================================================
    def _build(self):
        """(Re)build every widget for the current theme. State lives on self, not in widgets."""
        root = self.root
        self._cancel_warm()
        started = time.perf_counter()
        mode = theming.resolve_mode(self.settings["theme"])
        self.theme = theming.get_theme(root, mode, self.scale)
        self.build_times = {"theme": time.perf_counter() - started}
        self.ui = UI(self.theme)
        if self.shell is not None:
            self.shell.destroy()
        self.w = types.SimpleNamespace(pages={}, combos={})
        self._banner_key = None
        c, px = self.theme.c, self.theme.px

        shell = self.shell = tk.Frame(root, bg=c["bg"], bd=0)
        shell.grid(row=0, column=0, sticky="nsew")
        shell.columnconfigure(1, weight=1)
        shell.rowconfigure(0, weight=1)

        self._build_sidebar(shell)
        content = tk.Frame(shell, bg=c["bg"], bd=0)
        content.grid(row=0, column=1, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(1, weight=1)
        self.w.banners = tk.Frame(content, bg=c["bg"], bd=0)
        self.w.banners.grid(row=0, column=0, sticky="ew", padx=(px(28), px(28)))
        self.w.banners.columnconfigure(0, weight=1)
        stack = tk.Frame(content, bg=c["bg"], bd=0)
        stack.grid(row=1, column=0, sticky="nsew")
        stack.columnconfigure(0, weight=1)
        stack.rowconfigure(0, weight=1)

        # Only the page in view is built now, so the window appears quickly. The others
        # are built the first time they are opened, or in the background once idle.
        self.w.stack = stack
        self._builders = {"home": self._build_home, "mapping": self._build_mapping,
                          "tester": self._build_tester, "log": self._build_log,
                          "settings": self._build_settings, "about": self._build_about}
        self.show_page(self.page.get())
        root.update_idletasks()
        _set_titlebar(root, self.theme.mode == "dark")
        self.build_times["window"] = time.perf_counter() - started
        if self.background:
            self._warm_job = root.after(WARM_DELAY_MS, self._warm_next)

    def _ensure_page(self, key):
        """Build a page if it does not exist yet. True if it was built just now."""
        if key in self.w.pages:
            return False
        started = time.perf_counter()
        page = self._builders[key](self.w.stack)
        page.grid(row=0, column=0, sticky="nsew")
        page.grid_remove()                 # only the current page is mapped
        self.w.pages[key] = page
        if key == "log":
            self._refill_log()
        self._refresh()                    # fill the new widgets with the current state
        self.build_times[key] = time.perf_counter() - started
        return True

    def _warm_next(self):
        """Build one not-yet-opened page per idle tick, so the first click is instant."""
        self._warm_job = None
        if self._closing:
            return
        for key, _label, _icon in PAGES:
            if key not in self.w.pages:
                self._ensure_page(key)
                self._warm_job = self.root.after(WARM_STEP_MS, self._warm_next)
                return

    def _cancel_warm(self):
        if self._warm_job is not None:
            try:
                self.root.after_cancel(self._warm_job)
            except Exception:
                pass
            self._warm_job = None

    def _size_window(self):
        root, px = self.root, self.theme.px
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(px(1010), sw - px(60)), min(px(770), sh - px(110))
        root.minsize(min(px(880), w), min(px(560), h))
        if not _restore_geometry(root):
            root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")

    def _page_header(self, parent, title, subtitle):
        ui, px = self.ui, self.theme.px
        ui.label(parent, title, "title", surface="bg").pack(anchor="w")
        sub = ui.label(parent, subtitle, "body", "muted", surface="bg")
        sub.pack(anchor="w", pady=(px(2), px(16)))
        return sub

    def _card(self, parent, title=None, description=None, pad=18, gap=14):
        ui, px = self.ui, self.theme.px
        card = ui.card(parent, pad)
        card.pack(fill="x", pady=(0, px(gap)))
        if title:
            ui.label(card, title, "heading").pack(anchor="w")
        if description:
            ui.label(card, description, "small", "muted", wraplength=px(600)).pack(
                anchor="w", pady=(px(2), 0))
        return card

    # ---- sidebar ---------------------------------------------------------
    def _build_sidebar(self, shell):
        ui, c, px = self.ui, self.theme.c, self.theme.px
        side = tk.Frame(shell, bg=c["side"], bd=0, width=px(214))
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(2, weight=1)

        brand = ui.frame(side, "side")
        brand.grid(row=0, column=0, sticky="ew", padx=px(16), pady=(px(20), px(18)))
        ui.icon(brand, "logo", "side").grid(row=0, column=0, rowspan=2, padx=(0, px(10)))
        ui.label(brand, "Switch 2 Pro", "bold", surface="side").grid(row=0, column=1, sticky="sw")
        ui.label(brand, "Controller Bridge", "tiny", "muted", surface="side").grid(
            row=1, column=1, sticky="nw")

        nav = ui.frame(side, "side")
        nav.grid(row=1, column=0, sticky="ew", padx=px(10))
        nav.columnconfigure(0, weight=1)
        for i, (key, label, icon) in enumerate(PAGES):
            ttk.Radiobutton(
                nav, text="  " + label, value=key, variable=self.page, style="Nav.TRadiobutton",
                image=self.theme.nav_icon(icon), compound="left",
                takefocus=False, command=lambda k=key: self.show_page(k)).grid(
                row=i, column=0, sticky="ew", pady=px(1))

        foot = ui.frame(side, "side")
        foot.grid(row=3, column=0, sticky="ew", padx=px(16), pady=px(16))
        self.w.side_dot = ui.icon(foot, "dot_gray", "side")
        self.w.side_dot.grid(row=0, column=0, padx=(0, px(6)))
        self.w.side_status = ui.label(foot, "Stopped", "small", "muted", surface="side")
        self.w.side_status.grid(row=0, column=1, sticky="w")
        ui.label(foot, f"Version {__version__}", "tiny", "faint", surface="side").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(px(6), 0))

    # ---- Home ------------------------------------------------------------
    def _build_home(self, parent):
        ui, px, w = self.ui, self.theme.px, self.w
        page = ScrollPage(parent, self.theme)
        body = page.body
        w.home_sub = self._page_header(body, "Home", HOME_SUBTITLE[self.settings["output"]])

        hero = ui.card(body, 20)
        hero.pack(fill="x", pady=(0, px(14)))
        hero.columnconfigure(1, weight=1)
        w.orb = ui.icon(hero, "orb_gray")
        w.orb.grid(row=0, column=0, rowspan=2, padx=(0, px(16)))
        w.hero_title = ui.label(hero, "", "big")
        w.hero_title.grid(row=0, column=1, sticky="sw")
        w.hero_sub = ui.label(hero, "", "body", "muted", wraplength=px(430))
        w.hero_sub.grid(row=1, column=1, sticky="nw", pady=(px(2), 0))
        w.hero_btn = ui.button(hero, "Start", self.toggle, "Hero", icon="i_play_on")
        w.hero_btn.grid(row=0, column=2, rowspan=2, padx=(px(16), 0))

        tiles = ui.frame(body, "bg")
        tiles.pack(fill="x", pady=(0, px(14)))
        w.tiles = {}
        for i, (key, caption) in enumerate((("controller", "CONTROLLER"), ("pad", "VIRTUAL PAD"),
                                            ("rate", "REPORT RATE"), ("driver", "DRIVER"))):
            tiles.columnconfigure(i, weight=1, uniform="tiles")
            tile = ui.card(tiles, 14)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(12), 0))
            ui.label(tile, caption, "caps", "faint").pack(anchor="w")
            value = ui.label(tile, "—", "heading")
            value.pack(anchor="w", pady=(px(6), 0))
            sub = ui.label(tile, "", "tiny", "muted")
            sub.pack(anchor="w", pady=(px(1), 0))
            w.tiles[key] = (value, sub)

        conn = self._card(body, "Connection")
        seg = ui.segmented(conn, self.mode_var, [("auto", "Automatic"), ("usb", "USB only"),
                                                 ("bluetooth", "Bluetooth only")],
                           self._on_mode)
        seg.pack(anchor="w", pady=(px(10), px(8)))
        w.mode_help = ui.label(conn, "", "small", "muted", wraplength=px(600))
        w.mode_help.pack(anchor="w")

        out = self._card(body, "What games see")
        seg = ui.segmented(out, self.output_var,
                           [("xbox", "Xbox 360 controller"),
                            ("native", "Switch 2 Pro Controller (native, beta)")],
                           self._on_output)
        seg.pack(anchor="w", pady=(px(10), px(8)))
        w.output_help = ui.label(out, "", "small", "muted", wraplength=px(600))
        w.output_help.pack(anchor="w")

        guide = self._card(body, "Using it in games", gap=0)
        w.guide = ui.label(guide, "", "small", "muted", wraplength=px(600))
        w.guide.pack(anchor="w", pady=(px(4), 0))
        w.copy_device = ui.button(guide, "Copy device name", self._copy_device, "Plain",
                                  icon="i_copy_text")
        w.copy_device.pack(anchor="w", pady=(px(10), 0))
        return page

    # ---- Mapping ---------------------------------------------------------
    def _build_mapping(self, parent):
        ui, px, w = self.ui, self.theme.px, self.w
        page = ScrollPage(parent, self.theme)
        body = page.body
        self._page_header(body, "Mapping", "Choose which Xbox control each button on your "
                                           "controller drives.")

        w.mapping_note = ui.banner(
            body, "info", "i_info_accent", "Native mode passes the controller through",
            "Games get the controller's own buttons and sticks, so the button mapping and "
            "dead zone on this page apply in Xbox mode only. Rumble on or off still applies.")
        layout = ui.card(body)
        layout.pack(fill="x", pady=(0, px(14)))
        layout.columnconfigure(0, weight=1)
        w.mapping_first = layout
        ui.label(layout, "Face button layout", "heading").grid(row=0, column=0, sticky="w")
        ui.label(layout, "Match labels: pressing A sends A.  Match positions: the bottom "
                         "button sends Xbox A, like on an Xbox controller.",
                 "small", "muted", wraplength=px(600)).grid(row=1, column=0, columnspan=2,
                                                           sticky="w", pady=(px(2), px(10)))
        ui.segmented(layout, self.layout_var,
                     [("labels", "Match labels"), ("positions", "Match positions"),
                      ("custom", "Custom")], self._on_layout).grid(row=2, column=0, sticky="w")
        ui.button(layout, "Reset to defaults", self.reset_mapping, "Plain",
                  icon="i_refresh_text").grid(row=2, column=1, sticky="e")

        grid_card = self._card(body, "Buttons")
        grid = ui.frame(grid_card)
        grid.pack(fill="x", pady=(px(10), 0))
        self._target_labels = [remap.TARGETS[k][0] for k in remap.TARGETS]
        self._target_by_label = {remap.TARGETS[k][0]: k for k in remap.TARGETS}
        per_col = 7
        for i, name in enumerate(remap.SWITCH_BUTTONS):
            col, row = divmod(i, per_col)
            grid.columnconfigure(col * 2 + 1, weight=1, uniform="map")
            ui.label(grid, remap.SWITCH_LABELS[name], "body").grid(
                row=row, column=col * 2, sticky="w",
                padx=(0 if col == 0 else px(18), px(8)), pady=px(4))
            box = ui.combo(grid, self._target_labels, width=16)
            box.grid(row=row, column=col * 2 + 1, sticky="ew", pady=px(4))
            box.bind("<<ComboboxSelected>>", lambda e, n=name: self._on_map(n), add="+")
            w.combos[name] = box

        feel = ui.card(body)
        feel.pack(fill="x")
        feel.columnconfigure(0, weight=1, uniform="feel")
        feel.columnconfigure(1, weight=1, uniform="feel")
        left = ui.frame(feel)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, px(18)))
        head = ui.frame(left)
        head.pack(fill="x")
        ui.label(head, "Stick dead zone", "heading").pack(side="left")
        w.deadzone_value = ui.label(head, "", "bold", "accent")
        w.deadzone_value.pack(side="right")
        ui.label(left, "How far a stick must move before it registers. Raise it if the "
                       "camera or character drifts.", "small", "muted",
                 wraplength=px(290)).pack(anchor="w", pady=(px(2), px(8)))
        scale = ttk.Scale(left, from_=0, to=remap.MAX_DEADZONE * 100, variable=self.deadzone_var,
                          command=self._on_deadzone_drag, takefocus=False)
        scale.pack(fill="x")
        scale.bind("<ButtonRelease-1>", lambda e: self._on_deadzone_done())
        right = ui.frame(feel)
        right.grid(row=0, column=1, sticky="nsew", padx=(px(18), 0))
        head = ui.frame(right)
        head.pack(fill="x")
        ui.label(head, "Rumble", "heading").pack(side="left")
        ui.switch(head, self.bool_vars["rumble"],
                  lambda: self._on_bool("rumble")).pack(side="right")
        ui.label(right, "Pass vibration from games through to the controller.",
                 "small", "muted", wraplength=px(290)).pack(anchor="w", pady=(px(2), 0))
        self._sync_mapping_widgets()
        return page

    # ---- Tester ----------------------------------------------------------
    def _build_tester(self, parent):
        ui, px, w = self.ui, self.theme.px, self.w
        page = ScrollPage(parent, self.theme)
        body = page.body
        self._page_header(body, "Tester", "Press buttons and move the sticks to check "
                                          "your controller.")
        card = ui.card(body, 20)
        card.pack(fill="x")
        head = ui.frame(card)
        head.pack(fill="x")
        w.tester_dot = ui.icon(head, "dot_gray")
        w.tester_dot.pack(side="left", padx=(0, px(6)))
        w.tester_status = ui.label(head, "", "bold")
        w.tester_status.pack(side="left")
        w.tester = TesterView(card, self.theme)
        w.tester.pack(pady=(px(14), px(6)))
        w.tester_output = ui.label(card, "", "bold")
        w.tester_output.pack(anchor="w", pady=(px(6), 0))
        self._tester_output = None
        w.tester_help = ui.label(card, "", "small", "muted", wraplength=px(600))
        w.tester_help.pack(anchor="w", pady=(px(4), 0))
        return page

    # ---- Log -------------------------------------------------------------
    def _build_log(self, parent):
        ui, c, px, w = self.ui, self.theme.c, self.theme.px, self.w
        page = ui.frame(parent, "bg")
        inner = ui.frame(page, "bg")
        inner.pack(fill="both", expand=True, padx=px(28), pady=px(22))
        self._page_header(inner, "Log", "Everything the bridge reports, newest at the bottom.")
        card = ui.card(inner, 16)
        card.pack(fill="both", expand=True)
        bar = ui.frame(card)
        bar.pack(fill="x", pady=(0, px(10)))
        ui.switch(bar, self.bool_vars["debug"], lambda: self._on_bool("debug")).pack(side="left")
        ui.label(bar, "Detailed controller output", "small", "muted").pack(
            side="left", padx=(px(8), 0))
        ui.button(bar, "Clear", self.clear_log, "Ghost", icon="i_trash").pack(side="right")
        ui.button(bar, "Save…", self.save_log, "Ghost", icon="i_save").pack(side="right")
        ui.button(bar, "Copy", self.copy_log, "Ghost", icon="i_copy").pack(side="right")
        box = ttk.Frame(card, style="Inset.TFrame", padding=px(8))
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        w.log = tk.Text(box, wrap="word", state="disabled", font=self.theme.font("mono"),
                        background=c["inset"], foreground=c["log_text"], relief="flat", bd=0,
                        highlightthickness=0, padx=px(6), pady=px(4), width=20, height=4,
                        insertbackground=c["text"], selectbackground=c["accent"],
                        selectforeground=c["on_accent"], spacing1=px(1), spacing3=px(1))
        w.log.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(box, orient="vertical", command=w.log.yview,
                           style="inset.Vertical.TScrollbar")
        sb.grid(row=0, column=1, sticky="ns", padx=(px(4), 0))
        w.log["yscrollcommand"] = sb.set
        for tag, color in (("time", c["faint"]), ("app", c["accent"]), ("ok", c["success"]),
                           ("warn", c["warning"]), ("err", c["danger"]), ("dim", c["faint"])):
            w.log.tag_configure(tag, foreground=color)
        return page

    # ---- Settings --------------------------------------------------------
    def _build_settings(self, parent):
        ui, px, w = self.ui, self.theme.px, self.w
        page = ScrollPage(parent, self.theme)
        body = page.body
        self._page_header(body, "Settings", "How the app starts, looks and behaves.")

        card = self._card(body, "Startup")
        ui.frame(card).pack(pady=px(5))
        _, right = ui.setting_row(card, "Start with Windows",
                                  "Open in the system tray with the bridge running every "
                                  "time you sign in.", first=True)
        ui.switch(right, self.autostart_var, self._on_autostart).pack()
        _, right = ui.setting_row(card, "Start the bridge when the app opens",
                                  "No need to press Start each time.")
        ui.switch(right, self.bool_vars["auto_start_bridge"],
                  lambda: self._on_bool("auto_start_bridge")).pack()
        _, right = ui.setting_row(card, "Open minimized to the tray",
                                  "Start out of the way; click the tray icon to open the window.")
        ui.switch(right, self.bool_vars["start_minimized"],
                  lambda: self._on_bool("start_minimized")).pack()

        card = self._card(body, "Window and notifications")
        ui.frame(card).pack(pady=px(5))
        _, right = ui.setting_row(card, "Keep running in the tray when I close the window",
                                  "The X button hides the window and the bridge keeps working. "
                                  "Use Exit in the tray menu to quit.", first=True)
        ui.switch(right, self.bool_vars["close_to_tray"],
                  lambda: self._on_bool("close_to_tray")).pack()
        _, right = ui.setting_row(card, "Notify me when the controller connects or disconnects",
                                  "Shown only while the window is hidden.")
        ui.switch(right, self.bool_vars["notify_connection"],
                  lambda: self._on_bool("notify_connection")).pack()
        _, right = ui.setting_row(card, "Theme", "System follows your Windows app mode.")
        ui.segmented(right, self.theme_var, [("system", "System"), ("light", "Light"),
                                             ("dark", "Dark")], self._on_theme).pack()

        card = self._card(body, "Drivers")
        ui.frame(card).pack(pady=px(5))
        row, right = ui.setting_row(card, "ViGEmBus virtual gamepad driver (Xbox mode)", "",
                                    first=True)
        w.driver_text = ui.label(row.winfo_children()[0], "", "small", "muted",
                                 wraplength=px(430))
        w.driver_text.pack(anchor="w", pady=(px(2), 0))
        w.driver_btn = ui.button(right, "Install driver", self.install_vigembus, "Plain")
        w.driver_btn.pack()
        row, right = ui.setting_row(card, "usbip-win2 virtual USB driver (native mode)", "")
        w.usbip_text = ui.label(row.winfo_children()[0], "", "small", "muted",
                                wraplength=px(430))
        w.usbip_text.pack(anchor="w", pady=(px(2), 0))
        w.usbip_btn = ui.button(right, "Install driver", self.install_usbip, "Plain")
        w.usbip_btn.pack()

        card = self._card(body, "Updates", gap=0)
        ui.frame(card).pack(pady=px(5))
        _, right = ui.setting_row(card, "Check for updates automatically",
                                  "Looks for a newer release on GitHub when the app starts. "
                                  "Nothing about you or your PC is sent.", first=True)
        ui.switch(right, self.bool_vars["check_updates"],
                  lambda: self._on_bool("check_updates")).pack()
        row, right = ui.setting_row(card, f"You have version {__version__}", "")
        w.update_text = ui.label(row.winfo_children()[0], "", "small", "muted",
                                 wraplength=px(430))
        w.update_text.pack(anchor="w", pady=(px(2), 0))
        ui.button(right, "Check now", lambda: self.check_updates(manual=True), "Plain",
                  icon="i_refresh_text").pack()
        return page

    # ---- About -----------------------------------------------------------
    def _build_about(self, parent):
        ui, px = self.ui, self.theme.px
        page = ScrollPage(parent, self.theme)
        body = page.body
        self._page_header(body, "About", "Version, links and licenses.")
        card = ui.card(body, 22)
        card.pack(fill="x", pady=(0, px(14)))
        card.columnconfigure(1, weight=1)
        ui.icon(card, "logo_big").grid(row=0, column=0, rowspan=3, padx=(0, px(18)), sticky="n")
        ui.label(card, APP_NAME, "big").grid(row=0, column=1, sticky="w")
        ui.label(card, f"Version {__version__}", "body", "muted").grid(
            row=1, column=1, sticky="w", pady=(px(2), px(8)))
        ui.label(card, "A native Windows bridge for the Nintendo Switch 2 Pro Controller, over "
                       "USB or Bluetooth, with rumble. Games see a standard Xbox 360 "
                       "controller, or the Switch 2 Pro Controller itself.", "body", "muted",
                 wraplength=px(480)).grid(row=2, column=1, sticky="w")
        links = ui.frame(card)
        links.grid(row=3, column=1, sticky="w", pady=(px(16), 0))
        for i, (text, url) in enumerate((("Website", HOMEPAGE), ("Report a problem", ISSUES),
                                         ("Latest release", RELEASES))):
            ui.button(links, text, lambda u=url: self._open_url(u), "Plain",
                      icon="i_external_text").grid(row=0, column=i, padx=(0, px(8)))

        legal = self._card(body, "Licenses and credits", gap=0)
        ui.label(legal, "Released under the MIT License. Uses the ViGEmBus driver and "
                        "ViGEmClient by Nefarius Software Solutions, bleak for Bluetooth, and "
                        "for native mode the usbip-win2 driver (installed separately). "
                        "The Bluetooth protocol work builds on CareyScott/switch2controllerpc.",
                 "small", "muted", wraplength=px(600)).pack(anchor="w", pady=(px(4), px(8)))
        ui.label(legal, "This is an independent project. It is not affiliated with, endorsed "
                        "or sponsored by Nintendo or Microsoft. Nintendo Switch is a trademark "
                        "of Nintendo; Xbox is a trademark of Microsoft.",
                 "small", "faint", wraplength=px(600)).pack(anchor="w")
        if _notices_path():
            ui.button(legal, "Third-party notices", lambda: self._open(_notices_path()),
                      "Plain").pack(anchor="w", pady=(px(12), 0))
        return page

    # =====================================================================
    # Keeping the widgets in sync with the state
    # =====================================================================
    def show_page(self, key):
        if key not in self._builders:
            key = "home"
        self.page.set(key)
        self._ensure_page(key)
        for name, page in self.w.pages.items():
            if name == key:
                page.grid()
            else:
                page.grid_remove()
        if key == "tester":
            self._tick_tester()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def _output(self):
        """What games see: the running bridge's output, else the saved choice."""
        if self.running() and self.status.output:
            return self.status.output
        return self.settings["output"]

    def _needs_usbip(self):
        """Native mode is chosen, could use Bluetooth, and its driver is missing."""
        return (self.usbip is False and self.settings["output"] == "native"
                and self.settings["mode"] != "usb")

    def _state_summary(self):
        """(state, title, subtitle) for the hero card / tray."""
        st = self.status
        native_mode = self._output() == "native"
        if not self.running():
            if native_mode:
                return ("stopped", "Bridge is stopped",
                        "Press Start to connect your controller as a Switch 2 Pro Controller.")
            return ("stopped", "Bridge is stopped",
                    "Press Start to create the virtual Xbox 360 controller.")
        if self._stopping:
            return ("stopping", "Stopping…", "Removing the virtual controller.")
        if st.connected:
            how = "Bluetooth" if st.transport == "bluetooth" else "USB"
            if native_mode and st.transport == "bluetooth":
                return ("connected", "Controller connected",
                        "Over Bluetooth. Windows sees a Switch 2 Pro Controller on a "
                        "virtual USB cable.")
            if native_mode:
                return ("connected", "Controller connected",
                        "Over USB. Windows uses the controller directly.")
            where = f" on XInput slot {st.slot}" if st.slot is not None else ""
            return ("connected", "Controller connected",
                    f"Over {how}. Games see an Xbox 360 controller{where}.")
        mode = self.mode_var.get()
        if st.transport == "bluetooth" or mode == "bluetooth":
            hint = ("Turn the controller on (tap any button). First time: hold the sync "
                    "button until the lights chase.")
        elif mode == "usb":
            hint = "Plug the controller in with a USB-C cable."
        else:
            hint = "Plug it in over USB, or turn it on to connect over Bluetooth."
        return ("waiting", "Waiting for your controller", hint)

    def _refresh(self):
        """Push the current state into every widget that shows it."""
        w, c, on = self.w, self.theme.c, self.theme.on
        state, title, sub = self._state_summary()
        st = self.status
        running = state != "stopped"
        native_mode = self._output() == "native"
        dot = {"stopped": "gray", "stopping": "amber", "waiting": "amber",
               "connected": "green"}[state]
        short = {"stopped": "Stopped", "stopping": "Stopping…",
                 "waiting": "Waiting for controller", "connected": "Connected"}[state]

        if hasattr(w, "hero_title"):
            w.orb.config(image=on(f"orb_{dot}", "card"))
            w.hero_title.config(text=title)
            w.hero_sub.config(text=sub)
            if running:
                w.hero_btn.config(text=" Stop", style="card.HeroStop.TButton",
                                  image=self.theme.button_icon("i_stop_text", "HeroStop"))
            else:
                w.hero_btn.config(text=" Start", style="card.Hero.TButton",
                                  image=self.theme.button_icon("i_play_on", "Hero"))
            w.hero_btn.state(["disabled"] if state == "stopping" else ["!disabled"])

            value, subl = w.tiles["controller"]
            if st.connected:
                value.config(text="Connected", fg=c["success"])
                subl.config(text="Bluetooth" if st.transport == "bluetooth" else "USB")
            elif running:
                value.config(text="Searching…", fg=c["warning"])
                subl.config(text={"bluetooth": "Bluetooth", "usb": "USB"}.get(
                    st.transport, "USB or Bluetooth"))
            else:
                value.config(text="—", fg=c["text"])
                subl.config(text="Bridge not running")
            value, subl = w.tiles["pad"]
            if st.slot is not None:
                value.config(text=f"XInput {st.slot}")
                subl.config(text="Xbox 360 controller")
            elif native_mode and st.plugged:
                value.config(text="Plugged in")
                subl.config(text="Switch 2 Pro Controller")
            elif native_mode and running and st.transport == "usb":
                value.config(text="Not needed")
                subl.config(text="The cable is native")
            elif native_mode:
                value.config(text="—")
                subl.config(text="Plugged in when you start")
            else:
                value.config(text="—")
                subl.config(text="Created when you start")
            value, subl = w.tiles["rate"]
            if st.connected and st.rate is not None:
                value.config(text=f"{st.rate:.0f} Hz")
                subl.config(text="Updates per second")
            else:
                value.config(text="—")
                subl.config(text="Updates per second")
            value, subl = w.tiles["driver"]
            have = self.usbip if native_mode else self.driver
            if have is True:
                value.config(text="Ready", fg=c["success"])
            elif have is False:
                value.config(text="Not installed", fg=c["danger"])
            else:
                value.config(text="Unknown", fg=c["text"])
            subl.config(text="usbip-win2" if native_mode else "ViGEmBus")

            w.home_sub.config(text=HOME_SUBTITLE[self.settings["output"]])
            if not native_mode and not w.copy_device.winfo_manager():
                w.copy_device.pack(anchor="w", pady=(self.theme.px(10), 0))
            w.mode_help.config(text=MODE_HELP[self.mode_var.get()])
            w.output_help.config(text=OUTPUT_HELP[self.output_var.get()])
            if native_mode:
                w.guide.config(text=(
                    "For Steam, which knows the Switch 2 Pro Controller: it gets the "
                    "controller's own button names, the rear buttons and motion. Most other "
                    "games do not know this controller yet and will not see a gamepad. Use "
                    "Steam Input for those, or choose Xbox 360 controller above."))
                w.copy_device.pack_forget()      # there is no XInput device to name
            elif st.slot is not None:
                w.guide.config(text=(
                    "Steam and most PC games pick the controller up automatically. In Dolphin, "
                    f"choose XInput/{st.slot}/Gamepad as the device, then click Refresh."))
                w.copy_device.state(["!disabled"])
            else:
                w.guide.config(text=(
                    "Steam and most PC games pick the controller up automatically. Emulators "
                    "such as Dolphin list it as an XInput gamepad once the bridge is running."))
                w.copy_device.state(["disabled"])

        if hasattr(w, "side_status"):
            w.side_dot.config(image=on(f"dot_{dot}", "side"))
            w.side_status.config(text=short)

        if hasattr(w, "tester_status"):
            if state == "connected":
                w.tester_dot.config(image=on("dot_green", "card"))
                w.tester_status.config(text="Live")
            elif running:
                w.tester_dot.config(image=on("dot_amber", "card"))
                w.tester_status.config(text="Waiting for your controller")
            else:
                w.tester_dot.config(image=on("dot_gray", "card"))
                w.tester_status.config(text="Start the bridge to test your controller")

        if hasattr(w, "tester_help"):
            w.tester_help.config(text=TESTER_HELP["native" if native_mode else "xbox"])

        if hasattr(w, "mapping_note"):
            if self.settings["output"] == "native":
                w.mapping_note.pack(fill="x", pady=(0, self.theme.px(14)),
                                    before=w.mapping_first)
            else:
                w.mapping_note.pack_forget()

        if hasattr(w, "usbip_text"):
            if self.usbip_busy:
                w.usbip_text.config(text="Downloading the installer…", fg=c["muted"])
            elif self.usbip is True:
                w.usbip_text.config(text="Installed and ready.", fg=c["success"])
            elif self.usbip is False:
                w.usbip_text.config(text="Not installed. Native mode needs it to plug the "
                                         "controller in over Bluetooth.", fg=c["danger"])
            else:
                w.usbip_text.config(text="Needed for native mode over Bluetooth.",
                                    fg=c["muted"])
            w.usbip_btn.config(text="Reinstall driver" if self.usbip else "Install driver")
            w.usbip_btn.state(["disabled"] if self.usbip_busy else ["!disabled"])

        if hasattr(w, "driver_text"):
            if self.driver is True:
                w.driver_text.config(text="Installed and ready.", fg=c["success"])
            elif self.driver is False:
                w.driver_text.config(text="Not installed. The bridge needs it to create the "
                                          "virtual controller.", fg=c["danger"])
            else:
                w.driver_text.config(text="Required to create the virtual controller.",
                                     fg=c["muted"])
            w.driver_btn.config(text="Reinstall driver" if self.driver else "Install driver")
            w.driver_btn.state(["!disabled"] if _vigembus_installer() else ["disabled"])
        if hasattr(w, "update_text"):
            w.update_text.config(text=self.update_note)
        if hasattr(w, "deadzone_value"):
            w.deadzone_value.config(text=f"{self.deadzone_var.get():.0f}%")

        self._render_banners()
        self._sync_tray(short, running)

    def _render_banners(self):
        """Banners above the page: things the user should act on."""
        items = []
        if self.settings["output"] == "native":
            if self._needs_usbip():
                items.append(("usbip", self.usbip_busy))
        elif self.driver is False:
            items.append(("driver",))
        if self.problem and self.problem not in ("driver_missing", "native_driver_missing"):
            items.append(("problem", self.problem))
        if self.pending_restart and self.running():
            items.append(("restart",))
        if self.update and self.update[0] == "update":
            items.append(("update", self.update[1].get("tag", "")))
        key = tuple(items)
        if key == self._banner_key:
            return
        self._banner_key = key
        ui, px, holder = self.ui, self.theme.px, self.w.banners
        for child in holder.winfo_children():
            child.destroy()
        for i, item in enumerate(items):
            kind = item[0]
            if kind == "driver":
                actions = [("Install driver", self.install_vigembus, "Accent")] \
                    if _vigembus_installer() else []
                box = ui.banner(holder, "danger", "i_warning_red", "Driver needed",
                                "Install the ViGEmBus driver once so the app can create the "
                                "virtual controller.", actions)
            elif kind == "usbip":
                if item[1]:
                    text = "Downloading the usbip-win2 installer (26 MB)…"
                    actions = []
                else:
                    text = ("Native mode plugs the controller into Windows through the free "
                            "usbip-win2 driver. Install it once, then press Start.")
                    actions = [("Install driver", self.install_usbip, "Accent"),
                               ("Use Xbox mode", lambda: self.set_output("xbox"), "Ghost")]
                box = ui.banner(holder, "danger", "i_warning_red",
                                "Driver needed for native mode", text, actions, wrap=390)
            elif kind == "problem":
                title, text = {
                    "bleak_missing": ("Bluetooth support is missing",
                                      "Run:  python -m pip install bleak   then start again."),
                    "steam": ("Steam is holding the controller",
                              "Close Steam (or turn off its Switch controller support), then "
                              "reconnect."),
                    "native_port_busy": (
                        "Native mode could not start",
                        "Another program on this PC is using network port 3240, which the "
                        "virtual USB cable needs. Close it, then press Start."),
                    "native_attach_failed": (
                        "The usbip-win2 driver did not take the controller",
                        "If you have just installed the driver, restart Windows and try "
                        "again. The Log page has the driver's own message."),
                }.get(item[1], ("Something went wrong", "See the Log page for details."))
                box = ui.banner(holder, "warning", "i_warning_amber", title, text,
                                [("Dismiss", self._dismiss_problem, "Ghost")])
            elif kind == "restart":
                box = ui.banner(holder, "info", "i_info_accent", "Restart to apply your changes",
                                "The new settings take effect the next time the bridge starts.",
                                [("Restart now", self.restart, "Accent")])
            else:
                box = ui.banner(holder, "success", "i_check_green",
                                f"Version {item[1].lstrip('v')} is available",
                                f"You have {__version__}.",
                                [("Download", lambda: self._open_url(
                                    self.update[1].get("url") or RELEASES), "Accent")])
            box.grid(row=i, column=0, sticky="ew", pady=(px(14) if i == 0 else px(8), 0))

    def _sync_tray(self, short, running):
        if not self.tray:
            return
        state = (short, running)
        if state == self._tray_state:
            return
        self._tray_state = state
        try:
            self.tray.set_tooltip(f"{APP_SHORT} — {short}")
            self.tray.set_menu([("show", f"Open {APP_SHORT}"), None,
                                ("toggle", "Stop bridge" if running else "Start bridge"),
                                None, ("exit", "Exit")])
        except Exception:
            pass

    # =====================================================================
    # Bridge process
    # =====================================================================
    def toggle(self):
        if self.running():
            self.stop()
        else:
            self.start()

    def _command(self):
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--run-bridge"]   # frozen exe relaunches itself as the bridge
        else:
            cmd = [_python(), "-u", LAUNCH]
        mode = self.settings["mode"]
        if mode == "usb":
            cmd.append("--usb")
        elif mode == "bluetooth":
            cmd.append("--bluetooth")
        if self.settings["debug"]:
            cmd.append("--debug")
        if self.settings_file:
            cmd += ["--config", self.settings_file]
        live = self._live_reader()
        if live:
            cmd += ["--live-state", live.path]
        return cmd

    def _live_reader(self):
        """The shared file the bridge reports the controller's buttons and sticks in
        (see livestate.py), made on first use. None if it can't be set up: the Tester
        then stays at rest, and everything else works as before."""
        if self.live is None and not self._live_tried:
            self._live_tried = True
            folder = (os.path.dirname(os.path.abspath(self.settings_file))
                      if self.settings_file else settings_store.app_dir())
            try:
                self.live = livestate.Reader(os.path.join(folder, livestate.FILE_NAME))
            except Exception as e:
                self._log(f"The Tester can't show the controller ({type(e).__name__}: {e}).",
                          "warn")
        return self.live

    def start(self):
        if self.running() or self._closing:
            return
        cmd = self._command()
        flags = _CREATE_NO_WINDOW if os.name == "nt" else 0
        self.problem = None
        self.pending_restart = False
        self._stopping = False
        self.status = BridgeStatus()
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, cwd=HERE, creationflags=flags)
        except Exception as e:
            self.proc = None
            self._log(f"Could not start the bridge: {e}", "err")
            self._refresh()
            return
        native_note = ", native output" if self.settings["output"] == "native" else ""
        self._log(f"Bridge started ({self.settings['mode']} mode{native_note}).", "app")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self._refresh()

    def stop(self):
        p = self.proc
        if p and p.poll() is None:
            self._stopping = True
            self._log("Stopping the bridge…", "app")
            try:
                p.terminate()
            except Exception:
                pass
            self._refresh()

    def restart(self):
        if self.running():
            self._restart_after_stop = True
            self.stop()
        else:
            self.start()

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                self._events.put(("line", proc, line.rstrip("\n")))
        except Exception:
            pass
        self._events.put(("exit", proc))

    def _on_line(self, line):
        tag = None
        low = line.lower()
        if "live:" in line:
            tag = "dim"
        elif "error" in low or "failed" in low or "traceback" in low:
            tag = "err"
        self._log(line, tag, stamp=bool(line.strip()))
        events = self.status.feed(line)
        for ev in events:
            self._on_status_event(ev)
        if events or "live:" in line or "[launch] ===" in line:
            self._refresh()

    def _on_exit(self):
        for ev in self.status.stopped():
            self._on_status_event(ev)
        code = self.proc.poll() if self.proc else None
        self.proc = None
        was_stopping, self._stopping = self._stopping, False
        if was_stopping or code in (0, None):
            self._log("Bridge stopped.", "app")
        else:
            self._log(f"The bridge stopped unexpectedly (exit code {code}). "
                      "See the lines above for the reason.", "err")
            if self.driver is False and self.settings["output"] != "native":
                self.problem = "driver_missing"
        self.pending_restart = False
        self._refresh()
        if self._restart_after_stop and not self._closing:
            self._restart_after_stop = False
            self.start()

    def _on_status_event(self, ev):
        kind = ev[0]
        if kind == "connected":
            how = "Bluetooth" if ev[1] == "bluetooth" else "USB"
            self._log(f"Controller CONNECTED over {how} ({ev[2]})", "ok")
            self._notify("Controller connected", f"Your controller is connected over {how}.")
        elif kind == "disconnected":
            how = "Bluetooth" if ev[1] == "bluetooth" else "USB"
            self._log(f"Controller DISCONNECTED from {how} ({ev[2]})", "warn")
            if ev[2] not in ("bridge stopped", "bridge stopping", "switched transport",
                             "switched to USB", "USB cable removed"):
                self._notify("Controller disconnected",
                             "The bridge keeps running and reconnects automatically.")
        elif kind == "problem":
            self.problem = ev[1]
            if ev[1] == "driver_missing":
                self.driver = False
            elif ev[1] == "native_driver_missing":
                self.usbip = False

    def _notify(self, title, message):
        if not (self.tray and self.settings["notify_connection"]):
            return
        try:
            if self.root.state() == "withdrawn":
                self.tray.notify(title, message)
        except Exception:
            pass

    def _dismiss_problem(self):
        self.problem = None
        self._refresh()

    # =====================================================================
    # Settings
    # =====================================================================
    def _save(self, affects_bridge=False):
        settings_store.save(self.settings, self.settings_file)
        if affects_bridge and self.running():
            self.pending_restart = True
        self._refresh()

    def _on_bool(self, key):
        self.settings[key] = bool(self.bool_vars[key].get())
        self._save(affects_bridge=key in ("rumble", "debug"))

    def _on_mode(self):
        self.settings["mode"] = self.mode_var.get()
        self._save(affects_bridge=True)

    def _on_output(self):
        self.settings["output"] = self.output_var.get()
        if self.settings["output"] == "native" and self.usbip is not True:
            self.usbip = usbip_installed()
        self._save(affects_bridge=True)

    def set_output(self, name):
        self.output_var.set(name)
        self._on_output()

    def _on_theme(self):
        self.set_theme(self.theme_var.get())

    def set_theme(self, name):
        if name not in ("system", "dark", "light"):
            return
        self.settings["theme"] = name
        self.theme_var.set(name)
        settings_store.save(self.settings, self.settings_file)
        if theming.resolve_mode(name) != self.theme.mode:
            self._build()
        else:
            self._refresh()

    def _sync_mapping_widgets(self):
        mapping = self.settings["mapping"]
        for name, box in self.w.combos.items():
            box.set(remap.TARGETS[mapping[name]][0])
        self.layout_var.set(remap.preset_name(mapping))

    def _on_map(self, name):
        key = self._target_by_label.get(self.w.combos[name].get())
        if key and key != self.settings["mapping"][name]:
            self.settings["mapping"][name] = key
            self.layout_var.set(remap.preset_name(self.settings["mapping"]))
            self._save(affects_bridge=True)

    def _on_layout(self):
        choice = self.layout_var.get()
        if choice in remap.PRESETS:
            self.set_mapping(remap.PRESETS[choice])
        else:
            self._sync_mapping_widgets()     # "Custom" is a description, not an action

    def set_mapping(self, mapping):
        new = remap.clean_mapping(mapping)
        changed = new != self.settings["mapping"]
        self.settings["mapping"] = new
        self._sync_mapping_widgets()
        if changed:
            self._save(affects_bridge=True)

    def reset_mapping(self):
        changed = (self.settings["mapping"] != remap.DEFAULT_MAPPING
                   or abs(self.settings["deadzone"] - remap.DEFAULT_DEADZONE) > 1e-9
                   or not self.settings["rumble"])
        self.settings["mapping"] = dict(remap.DEFAULT_MAPPING)
        self.settings["deadzone"] = remap.DEFAULT_DEADZONE
        self.settings["rumble"] = True
        self.deadzone_var.set(round(remap.DEFAULT_DEADZONE * 100))
        self.bool_vars["rumble"].set(True)
        self._sync_mapping_widgets()
        if changed:
            self._save(affects_bridge=True)

    def _on_deadzone_drag(self, _value=None):
        if hasattr(self.w, "deadzone_value"):
            self.w.deadzone_value.config(text=f"{self.deadzone_var.get():.0f}%")

    def _on_deadzone_done(self):
        value = remap.clean_deadzone(round(self.deadzone_var.get()) / 100.0)
        self.deadzone_var.set(round(value * 100))
        if abs(value - self.settings["deadzone"]) > 1e-9:
            self.settings["deadzone"] = value
            self._save(affects_bridge=True)

    # ---- autostart -------------------------------------------------------
    def _on_autostart(self):
        want = bool(self.autostart_var.get())

        def work():
            try:
                if want:
                    autostart.install(gui=True)
                else:
                    autostart.uninstall()
                return ("autostart", want, None)
            except Exception as e:
                return ("autostart", want, str(e))
        self._run_bg(work)

    def _on_autostart_done(self, want, error):
        actual = autostart.is_installed()
        self.autostart_var.set(actual)
        if error or actual != want:
            self._log(f"Could not change the start-with-Windows setting"
                      f"{': ' + error if error else '.'}", "err")
        else:
            self._log("Start with Windows is now " + ("on." if actual else "off."), "app")

    # ---- driver ----------------------------------------------------------
    def install_vigembus(self):
        inst = _vigembus_installer()
        if inst:
            self._log("Opening the ViGEmBus driver installer…", "app")
            self._open(inst)
            self._driver_checked = 0.0

    def _data_dir(self):
        return (os.path.dirname(os.path.abspath(self.settings_file))
                if self.settings_file else settings_store.app_dir())

    def install_usbip(self):
        """Fetch the usbip-win2 installer, which native.py checks against the exact
        file this app was made for, and open it. The installer is the driver's own,
        with its own pages and the Windows permission prompt."""
        if self.usbip_busy:
            return
        self.usbip_busy = True
        self._log(f"Downloading the usbip-win2 {native.DRIVER_VERSION} installer "
                  "from its GitHub releases…", "app")
        folder = os.path.join(self._data_dir(), "drivers")
        fetch = self.download_driver

        def work():
            try:
                return ("usbip_setup", fetch(folder), None)
            except Exception as e:
                return ("usbip_setup", None, str(e) or type(e).__name__)
        self._refresh()
        self._run_bg(work)

    def _on_usbip_setup(self, path, error):
        self.usbip_busy = False
        if path:
            self._log("Opening the usbip-win2 installer. Windows will ask for permission.",
                      "app")
            self._open(path)
            self._driver_checked = 0.0
        else:
            self._log(error, "err")
            self._log("Opening the driver's download page instead.", "app")
            self._open_url(native.DRIVER_PAGE)
        self._refresh()

    def _on_focus(self, event):
        """Coming back from a driver installer: re-check without a button press."""
        if event.widget is not self.root:
            return
        want_vigem = self.driver is not True
        want_usbip = self.usbip is not True and self.settings["output"] == "native"
        if not (want_vigem or want_usbip):
            return
        now = time.monotonic()
        if now - self._driver_checked < 2.0:
            return
        self._driver_checked = now
        changed = False
        if want_vigem:
            state = driver_installed()
            if state != self.driver:
                self.driver = state
                changed = True
                if state:
                    self._log("ViGEmBus driver detected.", "ok")
                    if self.problem == "driver_missing":
                        self.problem = None
        if want_usbip:
            state = usbip_installed()
            if state != self.usbip:
                self.usbip = state
                changed = True
                if state:
                    self._log("usbip-win2 driver detected.", "ok")
                    if self.problem == "native_driver_missing":
                        self.problem = None
        if changed:
            self._refresh()

    # ---- updates ---------------------------------------------------------
    def check_updates(self, manual=False):
        if manual:
            self.update_note = "Checking…"
            self._refresh()
        self._run_bg(lambda: ("update", updates.check(), manual))

    def _on_update_result(self, result, manual):
        kind, info = result
        if kind == "update":
            self.update = result
            self.update_note = f"Version {info['tag'].lstrip('v')} is available."
            self._log(f"Update available: {info['tag']} ({info['url'] or RELEASES})", "app")
        elif kind == "current":
            self.update = result
            self.update_note = "You're up to date."
        else:
            self.update_note = "Couldn't check right now. Are you online?" if manual else ""
        self._refresh()

    # ---- helpers ---------------------------------------------------------
    def _check_stray_bridge(self):
        try:
            pids = autostart._running_pids()
        except Exception:
            pids = []
        return ("stray", pids)

    def _run_bg(self, work):
        """Run work() off the Tk thread; it returns an event tuple for the queue."""
        def runner():
            try:
                self._events.put(work())
            except Exception:
                pass
        if self.background:
            threading.Thread(target=runner, daemon=True).start()
        else:
            runner()

    def _open(self, path):
        try:
            os.startfile(path)  # noqa: S606 (Windows: opens .bat/.exe in its own window)
        except Exception as e:
            self._log(f"Could not open {os.path.basename(path)}: {e}", "err")

    def _open_url(self, url):
        try:
            webbrowser.open(url)
        except Exception as e:
            self._log(f"Could not open {url}: {e}", "err")

    def _copy_device(self):
        if self.status.slot is None:
            return
        self._clip(f"XInput/{self.status.slot}/Gamepad")
        self._log(f"Copied XInput/{self.status.slot}/Gamepad to the clipboard.", "app")

    def _clip(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception:
            pass

    # =====================================================================
    # Log
    # =====================================================================
    def _log(self, text, tag=None, stamp=True):
        entry = (time.strftime("%H:%M:%S") if stamp else "", text, tag)
        self.log_lines.append(entry)
        self._insert_log([entry])

    def _insert_log(self, entries):
        log = getattr(self.w, "log", None)
        if log is None:
            return
        at_end = log.yview()[1] >= 0.999
        log.config(state="normal")
        for stamp, text, tag in entries:
            if stamp:
                log.insert("end", stamp + "  ", ("time",))
            log.insert("end", text + "\n", (tag,) if tag else ())
        extra = int(log.index("end-1c").split(".")[0]) - LOG_LIMIT
        if extra > 0:
            log.delete("1.0", f"{extra + 1}.0")
        log.config(state="disabled")
        if at_end:
            log.see("end")

    def _refill_log(self):
        log = getattr(self.w, "log", None)
        if log is None:
            return
        log.config(state="normal")
        log.delete("1.0", "end")
        log.config(state="disabled")
        self._insert_log(list(self.log_lines))
        log.see("end")

    def log_text(self):
        return "\n".join((f"{s}  {t}" if s else t) for s, t, _ in self.log_lines) + "\n"

    def copy_log(self):
        self._clip(self.log_text())

    def clear_log(self):
        self.log_lines.clear()
        self._refill_log()

    def save_log(self, path=None):
        if path is None:
            from tkinter import filedialog
            path = filedialog.asksaveasfilename(
                parent=self.root, title="Save log", defaultextension=".txt",
                initialfile=time.strftime("switch2pro-log-%Y%m%d-%H%M%S.txt"),
                filetypes=[("Text file", "*.txt"), ("All files", "*.*")])
        if not path:
            return False
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_text())
            self._log(f"Log saved to {path}", "app")
            return True
        except Exception as e:
            self._log(f"Could not save the log: {e}", "err")
            return False

    # =====================================================================
    # Tester
    # =====================================================================
    def _tick_tester(self):
        if self._tester_job is not None:
            try:
                self.root.after_cancel(self._tester_job)
            except Exception:
                pass
            self._tester_job = None
        view = getattr(self.w, "tester", None)
        if view is None or self._closing or self.page.get() != "tester":
            return
        state = sent = None               # the controller itself / the virtual pad
        if self.running():
            if self.live:
                try:
                    state = self.live.read()
                except Exception:
                    state = None
            if self.status.slot is not None:
                if self.read_pad is None and not self._pad_reader_tried:
                    self._pad_reader_tried = True
                    self.read_pad = _make_pad_reader()
                if self.read_pad:
                    try:
                        sent = self.read_pad(self.status.slot)
                    except Exception:
                        sent = None
        view.set_state(state)
        text = "" if sent is None else "Sent to games: " + (describe_output(sent)
                                                            or "nothing pressed")
        if text != self._tester_output:
            self._tester_output = text
            self.w.tester_output.config(text=text)
        self._tester_job = self.root.after(33, self._tick_tester)

    # =====================================================================
    # Window, tray and shutdown
    # =====================================================================
    def _on_wheel(self, event):
        widget = event.widget
        if isinstance(widget, str) or self._closing:
            return                  # e.g. the combobox drop-down list
        try:
            if widget.winfo_class() in ("Text", "Listbox"):
                return
        except Exception:
            return
        if getattr(event, "num", None) == 4:
            steps = -2
        elif getattr(event, "num", None) == 5:
            steps = 2
        else:
            steps = -2 if event.delta > 0 else 2
        page = self.w.pages.get(self.page.get())
        if isinstance(page, ScrollPage):
            page.wheel(steps)

    def _on_callback_error(self, exc, val, tb):
        """A button or timer handler raised: keep running and put it in the Log."""
        import traceback
        text = "".join(traceback.format_exception(exc, val, tb))
        if sys.stderr:                    # None in a --windowed exe
            print(text, file=sys.stderr)
        if not self._closing:
            try:
                self._log(f"Internal error: {val!r} (please report this)", "err")
                for line in text.rstrip().splitlines()[-6:]:
                    self._log("    " + line, "dim", stamp=False)
            except Exception:
                pass

    def pump(self):
        """Handle everything queued by worker threads and the tray (Tk thread only)."""
        for _ in range(500):              # bounded, so a chatty bridge cannot freeze the UI
            try:
                ev = self._events.get_nowait()
            except queue.Empty:
                return
            try:
                self._handle(ev)
            except Exception as e:        # one bad event must not stop the queue
                if not self._closing:
                    self._log(f"Internal error while handling {ev[0]!r}: {e!r}", "warn")
            if self._closing:             # the window is gone (tray Exit); stop here
                return

    def _handle(self, ev):
        kind = ev[0]
        if kind == "line":
            if ev[1] is self.proc:
                self._on_line(ev[2])
        elif kind == "exit":
            if ev[1] is self.proc:
                self._on_exit()
        elif kind == "tray":
            if ev[1] == "show":
                self.show_window()
            elif ev[1] == "exit":
                self.exit_app()
            elif ev[1] == "toggle":
                self.toggle()
        elif kind == "autostart":
            self._on_autostart_done(ev[1], ev[2])
        elif kind == "update":
            self._on_update_result(ev[1], ev[2])
        elif kind == "usbip_setup":
            self._on_usbip_setup(ev[1], ev[2])
        elif kind == "stray":
            if ev[1] and not self.running():
                self._log("A bridge already appears to be running in the background "
                          "(an older autostart?). Starting another one here would "
                          "create a second virtual controller.", "warn")

    def _poll_events(self):
        self._poll_job = None
        if self._closing:
            return
        self.pump()
        self._poll_job = self.root.after(40, self._poll_events)

    def shutdown_timers(self):
        """Cancel our repeating timers (before the window is destroyed)."""
        self._closing = True
        for job in (self._poll_job, self._tester_job, self._warm_job, self._exit_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = self._tester_job = self._warm_job = self._exit_job = None

    def on_close(self):
        """Window X: hide to the tray (bridge keeps running), or quit if that's off."""
        if not (self.tray and self.settings["close_to_tray"]):
            self.exit_app()
            return
        _save_geometry(self.root)
        self.root.withdraw()
        if not os.path.exists(_tray_hint_path()):
            self.tray.notify(
                f"{APP_SHORT} is still running",
                ("The bridge keeps running in the background. " if self.running() else "")
                + "Click the tray icon to reopen, or right-click it and choose Exit to quit.")
            try:
                os.makedirs(_state_dir(), exist_ok=True)
                with open(_tray_hint_path(), "w", encoding="utf-8") as f:
                    f.write("1")
            except Exception:
                pass

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def exit_app(self):
        """Quit for real: stop the bridge, remove the tray icon, close the window."""
        if self._closing:
            return
        if self.root.state() != "withdrawn":
            _save_geometry(self.root)
        self._restart_after_stop = False
        self.stop()
        self._closing = True
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self._exit_job = self.root.after(200, self._destroy)

    def _destroy(self):
        self.shutdown_timers()
        if self.live:
            self.live.close()
            self.live = None
        theming.forget(self.root)
        self.root.destroy()


def _selftest(root, app):
    """Build every page in both themes and check the files the app ships with; used by
    CI and `--selftest` (run against the built exe too, where a file can go missing)."""
    missing = [name for name, found in (
        ("Switch2ProController.ico", _icon_path()),
        ("the logo artwork (assets/logo-N.png)", theming.logo_sizes())) if not found]
    if missing:
        raise RuntimeError("missing from this build: " + ", ".join(missing))
    for mode in ("light", "dark"):
        app.set_theme(mode)
        for key, _label, _icon in PAGES:
            app.show_page(key)
            root.update()
    app.set_output("native")                     # native mode's own texts and notes
    for key, _label, _icon in PAGES:
        app.show_page(key)
        root.update()
    app.set_output("xbox")
    app._on_line("[ble-bridge] >>> In Dolphin, choose device  XInput/1/Gamepad  <<<")
    app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
    root.update()


def main():
    # A frozen --windowed build has no console; if we were spawned with a stdout pipe
    # (the GUI's Start, or --selftest), reattach to it so our output is captured.
    if getattr(sys, "frozen", False):
        try:
            sys.stdout = os.fdopen(1, "w", buffering=1, encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
        except Exception:
            pass

    # multi-call binary: when relaunched as the bridge runner (from the GUI's Start),
    # run the bridge instead of building the window.
    if "--run-bridge" in sys.argv:
        sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--run-bridge"]
        import launch
        launch.main()
        return

    selftest = "--selftest" in sys.argv
    if os.name == "nt":
        try:    # crisp text and correct sizes on scaled displays
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:    # our own taskbar identity (icon + grouping) instead of python's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Altureus.Switch2ProBridge")
        except Exception:
            pass

    if not selftest and not tray.single_instance():
        tray.signal_running_instance(WINDOW_TITLE)   # already open: bring it forward
        return

    if selftest:
        # Never raise here: a --windowed exe answers an unhandled error with a dialog,
        # which would hang an unattended run. Print the traceback and exit 1 instead.
        try:
            import tempfile
            t0 = time.perf_counter()
            root = tk.Tk()
            root.withdraw()
            with tempfile.TemporaryDirectory() as tmp:     # never touch the user's settings
                app = App(root, make_tray=None, background=False, show=False,
                          settings_file=os.path.join(tmp, "settings.json"))
                root.update()
                first = dict(app.build_times)
                print(f"window built in {time.perf_counter() - t0:.2f} s "
                      f"(theme {first.get('theme', 0):.2f} s, "
                      f"first page {first.get('home', 0):.2f} s)")
                opened = []
                for key, _label, _icon in PAGES[1:]:        # first visit: build + lay out
                    t1 = time.perf_counter()
                    app.show_page(key)
                    root.update()
                    opened.append(f"{key} {time.perf_counter() - t1:.2f} s")
                print("first open: " + ", ".join(opened))
                _selftest(root, app)
                app._destroy()
        except Exception:
            import traceback
            print("gui selftest FAILED\n" + traceback.format_exc())
            sys.exit(1)
        print("gui selftest OK")
        return
    root = tk.Tk()
    App(root, make_tray=_make_tray, minimized="--minimized" in sys.argv,
        autostart_bridge="--start" in sys.argv)
    root.mainloop()


if __name__ == "__main__":
    main()
