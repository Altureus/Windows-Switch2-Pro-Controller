"""Tests for the control panel against a REAL Tk window.

Skipped where tkinter or a display is missing (run them with a desktop session,
or under Xvfb on Linux). The tray icon, the bridge process, autostart and the
update check are faked, so nothing here touches the real system.

    python -m unittest discover -s tests
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import _support

HAVE_TK = _support.tk_available()
if HAVE_TK:
    import tkinter as tk

    import gui
    import livestate
    import remap
    import tester


class FakeTray:
    def __init__(self, on_command):
        self.on_command = on_command
        self.notifications, self.tooltips, self.menus = [], [], []
        self.stopped = False

    def notify(self, title, message):
        self.notifications.append((title, message))
        return True

    def set_tooltip(self, text):
        self.tooltips.append(text)
        return True

    def set_menu(self, items):
        self.menus.append(list(items))

    def stop(self):
        self.stopped = True


class FakeProc:
    def __init__(self, lines=()):
        self.stdout = iter(lines)
        self.terminated = False
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 1


@unittest.skipUnless(HAVE_TK, "needs tkinter and a display")
class GuiTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings_file = os.path.join(self.tmp.name, "settings.json")
        for p in (mock.patch.dict(os.environ, {"APPDATA": self.tmp.name}),
                  # no reader threads: tests feed bridge output in by hand
                  mock.patch.object(gui.threading, "Thread"),
                  mock.patch.object(gui, "driver_installed", return_value=True),
                  mock.patch.object(gui, "usbip_installed", return_value=True),
                  mock.patch.object(gui.autostart, "is_installed", return_value=False),
                  mock.patch.object(gui.autostart, "_running_pids", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.trays = []
        self.apps = []
        self.addCleanup(self._destroy_all)

    def _destroy_all(self):
        for app in self.apps:
            try:
                app._destroy()
            except Exception:
                pass

    def make_app(self, with_tray=True, **kw):
        def make_tray(on_command):
            t = FakeTray(on_command)
            self.trays.append(t)
            return t
        root = tk.Tk()
        app = gui.App(root, make_tray=make_tray if with_tray else None,
                      settings_file=self.settings_file, background=False, scale=1.0, **kw)
        self.apps.append(app)
        root.update()
        return app

    def start(self, app, lines=()):
        """Press Start with a fake bridge process behind it."""
        self.popen = mock.patch.object(gui.subprocess, "Popen",
                                       side_effect=lambda *a, **k: FakeProc(lines))
        popen = self.popen.start()
        self.addCleanup(self.popen.stop)
        app.start()
        return popen

    def log(self, app):
        return app.log_text()

    def saved(self):
        with open(self.settings_file, encoding="utf-8") as f:
            return json.load(f)


class WindowTests(GuiTestBase):
    def test_every_page_builds_in_both_themes(self):
        app = self.make_app()
        gui._selftest(app.root, app)
        self.assertEqual(app.theme.mode, "dark")
        self.assertEqual(set(app.w.pages), {key for key, _l, _i in gui.PAGES})
        self.assertTrue(app.status.connected)
        self.assertEqual(app.settings["output"], "xbox")     # native mode was tried, then put back

    def test_selftest_fails_when_a_build_lost_its_icon_or_logo(self):
        app = self.make_app()
        with mock.patch.object(gui, "_icon_path", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Switch2ProController.ico"):
                gui._selftest(app.root, app)
        with mock.patch.object(gui.theming, "logo_sizes", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "logo artwork"):
                gui._selftest(app.root, app)

    def test_stretched_boxes_have_a_uniform_middle_and_keep_their_minimum_size(self):
        """A 9-slice image is enlarged by repeating its middle column and row, which is
        only right if the columns and rows around the middle are all the same."""
        app = self.make_app()
        t = app.theme
        self.assertIn("card", t.stretch)
        for name, (width, height) in t.stretch.items():
            ras = t.ras[name]
            cell = lambda x, y: ras.buf[(y * ras.w + x) * 4:(y * ras.w + x) * 4 + 4]  # noqa: E731
            mx, my = ras.w // 2, ras.h // 2
            if width > ras.w:
                for y in range(ras.h):
                    self.assertEqual(cell(mx - 1, y), cell(mx, y), name)
                    self.assertEqual(cell(mx + 1, y), cell(mx, y), name)
            if height > ras.h:
                for x in range(ras.w):
                    self.assertEqual(cell(x, my - 1), cell(x, my), name)
                    self.assertEqual(cell(x, my + 1), cell(x, my), name)
        self.assertGreaterEqual(t.on("card", "bg").width(), t.px(256))
        from tkinter import ttk
        card = ttk.Frame(app.root, style="Card.TFrame")
        button = ttk.Button(app.root, text="OK", style="card.Plain.TButton")
        app.root.update_idletasks()
        self.assertLess(card.winfo_reqwidth(), t.px(60))               # not the image's 256
        self.assertLess(button.winfo_reqwidth(), t.px(90))             # not the image's 128
        self.assertLess(button.winfo_reqheight(), t.px(45))

    def test_only_the_first_page_is_built_at_launch(self):
        app = self.make_app()
        self.assertEqual(set(app.w.pages), {"home"})
        self.assertIsNone(app._warm_job)               # tests run without background work
        app._warm_next()                               # one page per idle tick...
        self.assertEqual(set(app.w.pages), {"home", "mapping"})
        while app._warm_job is not None:
            app.root.after_cancel(app._warm_job)
            app._warm_next()
        self.assertEqual(list(app.w.pages), [key for key, _l, _i in gui.PAGES])
        self.assertEqual(app.page.get(), "home")       # ...without changing the page in view
        self.assertEqual(app.w.pages["home"].winfo_manager(), "grid")
        self.assertEqual(app.w.pages["mapping"].winfo_manager(), "")

    def test_a_page_opened_later_shows_what_happened_before(self):
        app = self.make_app()
        app._log("logged before the Log page existed")
        app.set_mapping(remap.POSITIONS_MAPPING)
        app.deadzone_var.set(20)
        app._on_deadzone_done()
        app.show_page("log")
        self.assertIn("logged before the Log page existed", app.w.log.get("1.0", "end"))
        app.show_page("mapping")
        self.assertEqual(app.w.combos["A"].get(), remap.TARGETS["B"][0])
        self.assertEqual(app.w.deadzone_value.cget("text"), "20%")

    def test_unknown_page_falls_back_to_home(self):
        app = self.make_app()
        app.show_page("nope")
        self.assertEqual(app.page.get(), "home")

    def test_theme_switch_keeps_the_log_and_saves_the_choice(self):
        app = self.make_app()
        app.show_page("log")
        app.set_theme("dark")
        app._log("remember me")
        app.set_theme("light")
        self.assertEqual(app.theme.mode, "light")
        self.assertEqual(app.page.get(), "log")        # still on the page you were on
        self.assertIn("remember me", app.w.log.get("1.0", "end"))
        self.assertEqual(self.saved()["theme"], "light")

    def test_settings_are_restored_next_launch(self):
        app = self.make_app()
        app.mode_var.set("bluetooth")
        app._on_mode()
        app.bool_vars["close_to_tray"].set(False)
        app._on_bool("close_to_tray")
        again = self.make_app()
        self.assertEqual(again.mode_var.get(), "bluetooth")
        self.assertFalse(again.bool_vars["close_to_tray"].get())

    def test_window_is_shown_on_a_normal_launch(self):
        app = self.make_app()
        self.assertEqual(app.root.state(), "normal")

    def test_starts_hidden_in_the_tray_when_asked(self):
        app = self.make_app(minimized=True)
        self.assertEqual(app.root.state(), "withdrawn")

    def test_start_minimized_setting_hides_the_window(self):
        app = self.make_app()
        app.bool_vars["start_minimized"].set(True)
        app._on_bool("start_minimized")
        self.assertEqual(self.make_app().root.state(), "withdrawn")

    def test_starts_on_the_taskbar_when_there_is_no_tray(self):
        app = self.make_app(with_tray=False, minimized=True)
        # "iconic" on Windows; a bare X server without a window manager says "normal".
        # Either way it must not be withdrawn, or nothing could bring it back.
        self.assertNotEqual(app.root.state(), "withdrawn")

    def test_a_failing_handler_is_logged_instead_of_lost(self):
        app = self.make_app()
        with mock.patch.object(gui.sys, "stderr", None):       # as in the windowed exe
            app.root.after(0, lambda: 1 / 0)
            app.root.update()
        self.assertIn("Internal error: ZeroDivisionError", self.log(app))

    def test_one_bad_event_does_not_stop_the_queue(self):
        app = self.make_app()
        app._events.put(("update",))               # malformed: raises inside the handler
        app._events.put(("tray", "toggle"))
        with mock.patch.object(app, "toggle") as toggle:
            app.pump()
        toggle.assert_called_once()
        self.assertIn("Internal error", self.log(app))


class CloseToTrayTests(GuiTestBase):
    def test_x_hides_to_tray_and_keeps_bridge_running(self):
        app = self.make_app()
        proc = app.proc = FakeProc()
        app.on_close()
        self.assertEqual(app.root.state(), "withdrawn")
        self.assertFalse(proc.terminated)
        self.assertFalse(app._closing)

    def test_first_close_shows_notification_once(self):
        app = self.make_app()
        app.proc = FakeProc()
        app.on_close()
        tray = self.trays[0]
        self.assertEqual(len(tray.notifications), 1)
        title, message = tray.notifications[0]
        self.assertIn("still running", title)
        self.assertIn("Exit", message)
        app.show_window()
        app.on_close()
        self.assertEqual(len(tray.notifications), 1)
        second = self.make_app()
        second.on_close()
        self.assertEqual(self.trays[1].notifications, [])

    def test_tray_commands_run_on_the_ui_thread(self):
        app = self.make_app()
        app.on_close()
        self.trays[0].on_command("show")          # as if called from the tray thread
        self.assertEqual(app.root.state(), "withdrawn")
        app.pump()
        self.assertEqual(app.root.state(), "normal")

    def test_tray_exit_stops_bridge_and_quits(self):
        app = self.make_app()
        proc = app.proc = FakeProc()
        app.on_close()
        self.trays[0].on_command("exit")
        app.pump()
        self.assertTrue(proc.terminated)
        self.assertTrue(self.trays[0].stopped)
        self.assertTrue(app._closing)

    def test_tray_menu_offers_start_then_stop(self):
        app = self.make_app()
        self.assertIn(("toggle", "Start bridge"), self.trays[0].menus[-1])
        with mock.patch.object(gui.subprocess, "Popen", return_value=FakeProc()):
            self.trays[0].on_command("toggle")
            app.pump()
        self.assertTrue(app.running())
        self.assertIn(("toggle", "Stop bridge"), self.trays[0].menus[-1])
        self.assertEqual(self.trays[0].menus[-1][-1], ("exit", "Exit"))

    def test_x_quits_when_close_to_tray_is_off_or_there_is_no_tray(self):
        app = self.make_app()
        app.bool_vars["close_to_tray"].set(False)
        app._on_bool("close_to_tray")
        proc = app.proc = FakeProc()
        app.on_close()
        self.assertTrue(proc.terminated)
        self.assertTrue(app._closing)

        other = self.make_app(with_tray=False)
        other.on_close()
        self.assertTrue(other._closing)

    def test_broken_tray_falls_back_to_quit_on_close(self):
        root = tk.Tk()

        def broken(on_command):
            raise OSError("no shell")
        app = gui.App(root, make_tray=broken, settings_file=self.settings_file,
                      background=False, scale=1.0)
        self.apps.append(app)
        self.assertIsNone(app.tray)
        self.assertIn("Tray icon unavailable", self.log(app))
        app.on_close()
        self.assertTrue(app._closing)


class BridgeTests(GuiTestBase):
    def test_start_command_follows_the_settings(self):
        app = self.make_app()
        app.mode_var.set("bluetooth")
        app._on_mode()
        app.bool_vars["debug"].set(True)
        app._on_bool("debug")
        popen = self.start(app)
        cmd = popen.call_args[0][0]
        self.assertTrue(cmd[2].endswith("launch.py"))
        self.assertIn("--bluetooth", cmd)
        self.assertIn("--debug", cmd)
        self.assertEqual(cmd[cmd.index("--config") + 1], self.settings_file)
        self.assertTrue(app.running())

    def test_connect_and_disconnect_are_logged_with_timestamps(self):
        app = self.make_app()
        self.start(app)
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        app._on_line("[ble-bridge] controller disconnected -- holding the pad, reconnecting...")
        events = [ln for ln in self.log(app).splitlines() if "Controller " in ln and "ECTED" in ln]
        self.assertEqual(len(events), 2)
        self.assertRegex(events[0], r"^\d\d:\d\d:\d\d  Controller CONNECTED over Bluetooth "
                                    r"\(AA:BB:CC:DD:EE:FF\)$")
        self.assertRegex(events[1], r"^\d\d:\d\d:\d\d  Controller DISCONNECTED from Bluetooth")
        self.assertIn("Waiting for controller", self.trays[0].tooltips[-1])

    def test_usb_connect_is_logged_too(self):
        app = self.make_app()
        self.start(app)
        app._on_line("[bridge] attached to 'Pro Controller' (report len 64). Translating.")
        self.assertIn("Controller CONNECTED over USB (Pro Controller)", self.log(app))
        self.assertIn("Connected", self.trays[0].tooltips[-1])

    def test_retry_errors_are_not_logged_as_disconnects(self):
        app = self.make_app()
        self.start(app)
        app._on_line("[ble-bridge] connection error (TimeoutError: ) -- retrying...")
        app._on_line("[ble-bridge] connection error (TimeoutError: ) -- retrying...")
        self.assertNotIn("DISCONNECTED", self.log(app))

    def test_notifications_only_while_hidden(self):
        app = self.make_app()
        self.start(app)
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        self.assertEqual(self.trays[0].notifications, [])
        os.makedirs(os.path.dirname(gui._tray_hint_path()), exist_ok=True)
        with open(gui._tray_hint_path(), "w") as f:     # the first-close hint was already shown
            f.write("1")
        app.on_close()
        app._on_line("[ble-bridge] controller disconnected -- holding the pad, reconnecting...")
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        titles = [t for t, _m in self.trays[0].notifications]
        self.assertEqual(titles, ["Controller disconnected", "Controller connected"])
        app.bool_vars["notify_connection"].set(False)
        app._on_bool("notify_connection")
        app._on_line("[ble-bridge] controller disconnected -- holding the pad, reconnecting...")
        self.assertEqual(len(self.trays[0].notifications), 2)

    def test_home_page_shows_live_status(self):
        app = self.make_app()
        self.assertEqual(app.w.hero_title.cget("text"), "Bridge is stopped")
        self.start(app)
        self.assertEqual(app.w.hero_title.cget("text"), "Waiting for your controller")
        app._on_line("[ble-bridge] >>> In Dolphin, choose device  XInput/2/Gamepad  <<<")
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        app._on_line("[ble-bridge] live:   250 reports/s (1250 total)")
        self.assertEqual(app.w.hero_title.cget("text"), "Controller connected")
        self.assertEqual(app.w.tiles["pad"][0].cget("text"), "XInput 2")
        self.assertEqual(app.w.tiles["rate"][0].cget("text"), "250 Hz")
        self.assertIn("XInput/2/Gamepad", app.w.guide.cget("text"))
        app._copy_device()
        self.assertEqual(app.root.clipboard_get(), "XInput/2/Gamepad")

    def test_stop_and_exit_of_the_process(self):
        app = self.make_app()
        self.start(app, lines=["[ble-bridge] connected to AA:BB:CC:DD:EE:FF.\n"])
        proc = app.proc
        app._reader(proc)                       # what the reader thread does
        app.pump()
        self.assertFalse(app.running())
        self.assertIn("Controller DISCONNECTED from Bluetooth (bridge stopped)", self.log(app))
        self.assertIn("Bridge stopped.", self.log(app))
        self.assertEqual(app.w.hero_title.cget("text"), "Bridge is stopped")

    def test_unexpected_exit_is_reported(self):
        app = self.make_app()
        self.start(app)
        app.proc.code = 3
        app._events.put(("exit", app.proc))
        app.pump()
        self.assertIn("stopped unexpectedly (exit code 3)", self.log(app))

    def test_restart_starts_again_after_the_old_process_ends(self):
        app = self.make_app()
        popen = self.start(app)
        first = app.proc
        app.restart()
        self.assertTrue(first.terminated)
        app._events.put(("exit", first))
        app.pump()
        self.assertEqual(popen.call_count, 2)
        self.assertTrue(app.running())

    def test_output_from_an_old_process_is_ignored(self):
        app = self.make_app()
        self.start(app)
        app._events.put(("line", FakeProc(), "[ble-bridge] connected to AA:BB:CC:DD:EE:FF."))
        app.pump()
        self.assertFalse(app.status.connected)

    def test_missing_driver_is_flagged(self):
        app = self.make_app()
        self.start(app)
        app._on_line("vigem.ViGEmError: vigem_connect failed: BUS_NOT_FOUND")
        self.assertIs(app.driver, False)
        self.assertEqual(app.w.tiles["driver"][0].cget("text"), "Not installed")
        self.assertEqual(app._banner_key[0], ("driver",))


class NativeModeTests(GuiTestBase):
    NATIVE_BLUETOOTH = (
        "[launch] output: native (Windows sees a Switch 2 Pro Controller).",
        "[launch] === No USB cable -> WIRELESS bridge (plug in to go wired). ===",
        "[ble-bridge] creating virtual Switch 2 Pro Controller (native mode)...",
        "[ble-bridge] virtual Switch 2 Pro Controller is plugged in and stays until you "
        "close this.",
        "[ble-bridge] connected to AA:BB:CC:DD:EE:FF.",
        "[ble-bridge] >>> WIRELESS INPUT LIVE -- Windows sees a Switch 2 Pro Controller. <<<",
        "[ble-bridge] live:   250 reports/s (1250 total)",
    )
    NATIVE_USB = (
        "[launch] output: native (Windows sees a Switch 2 Pro Controller).",
        "[launch] === USB cable present -> WIRED bridge (unplug to go wireless). ===",
        "[bridge] native mode: Windows uses the controller on the cable as it is.",
        "[bridge] attached to 'Switch 2 Pro Controller' (report len 64). Native mode.",
    )

    def no_usbip(self):
        patcher = mock.patch.object(gui, "usbip_installed", return_value=False)
        installed = patcher.start()
        self.addCleanup(patcher.stop)
        return installed

    def banners(self, app):
        return [item[0] for item in app._banner_key]

    def test_xbox_is_the_default_and_the_choice_is_saved(self):
        app = self.make_app()
        self.assertEqual(app.output_var.get(), "xbox")
        self.assertIn("Xbox 360 controller", app.w.home_sub.cget("text"))
        app.set_output("native")
        self.assertEqual(self.saved()["output"], "native")
        self.assertFalse(app.pending_restart)                  # the bridge is not running
        self.assertIn("as itself", app.w.home_sub.cget("text"))
        self.assertIn("as a Switch 2 Pro Controller", app.w.hero_sub.cget("text"))
        self.assertIn("usbip-win2", app.w.output_help.cget("text"))
        self.assertEqual(app.w.tiles["driver"][1].cget("text"), "usbip-win2")
        self.assertEqual(app.w.tiles["pad"][1].cget("text"), "Plugged in when you start")

    def test_changing_it_while_running_asks_for_a_restart(self):
        app = self.make_app()
        self.start(app)
        app.set_output("native")
        self.assertTrue(app.pending_restart)
        self.assertIn("restart", self.banners(app))
        # the tiles keep describing the bridge that is running, an Xbox one
        app._on_line("[ble-bridge] creating virtual Xbox 360 pad via ViGEmBus...")
        self.assertEqual(app.w.tiles["driver"][1].cget("text"), "ViGEmBus")

    def test_the_bridge_reads_the_choice_from_the_settings_file(self):
        app = self.make_app()
        app.set_output("native")
        popen = self.start(app)
        cmd = popen.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--config") + 1], self.settings_file)
        self.assertEqual(self.saved()["output"], "native")
        self.assertIn("Bridge started (auto mode, native output).", self.log(app))

    def test_home_page_over_bluetooth(self):
        app = self.make_app()
        app.set_output("native")
        self.start(app)
        for line in self.NATIVE_BLUETOOTH:
            app._on_line(line)
        self.assertEqual(app.w.hero_title.cget("text"), "Controller connected")
        self.assertIn("virtual USB cable", app.w.hero_sub.cget("text"))
        self.assertEqual(app.w.tiles["pad"][0].cget("text"), "Plugged in")
        self.assertEqual(app.w.tiles["pad"][1].cget("text"), "Switch 2 Pro Controller")
        self.assertEqual(app.w.tiles["rate"][0].cget("text"), "250 Hz")
        self.assertEqual(app.w.tiles["driver"][0].cget("text"), "Ready")
        self.assertIn("Steam", app.w.guide.cget("text"))
        self.assertNotIn("XInput", app.w.guide.cget("text"))
        self.assertEqual(app.w.copy_device.winfo_manager(), "")       # no XInput name to copy
        app._on_line("[ble-bridge] virtual pad removed.")
        self.assertEqual(app.w.tiles["pad"][0].cget("text"), "—")

    def test_home_page_on_a_cable(self):
        app = self.make_app()
        app.set_output("native")
        self.start(app)
        for line in self.NATIVE_USB:
            app._on_line(line)
        self.assertIn("Windows uses the controller directly", app.w.hero_sub.cget("text"))
        self.assertEqual(app.w.tiles["pad"][0].cget("text"), "Not needed")
        self.assertIn("Controller CONNECTED over USB (Switch 2 Pro Controller)", self.log(app))

    def test_back_to_xbox_brings_the_xinput_parts_back(self):
        app = self.make_app()
        app.set_output("native")
        app.set_output("xbox")
        self.assertEqual(app.w.copy_device.winfo_manager(), "pack")
        self.assertIn("Xbox 360", app.w.hero_sub.cget("text"))
        self.assertEqual(app.w.tiles["driver"][1].cget("text"), "ViGEmBus")

    def test_missing_driver_is_flagged_only_where_it_is_needed(self):
        self.no_usbip()
        app = self.make_app()
        self.assertEqual(self.banners(app), [])                 # Xbox mode does not need it
        app.set_output("native")
        self.assertEqual(self.banners(app), ["usbip"])
        self.assertEqual(app.w.tiles["driver"][0].cget("text"), "Not installed")
        app.mode_var.set("usb")                                 # a cable is native by itself
        app._on_mode()
        self.assertEqual(self.banners(app), [])
        app.mode_var.set("auto")
        app._on_mode()
        self.assertEqual(self.banners(app), ["usbip"])
        app.set_output("xbox")                                  # the banner's second button
        self.assertEqual(self.banners(app), [])

    def test_missing_vigembus_is_not_flagged_in_native_mode(self):
        with mock.patch.object(gui, "driver_installed", return_value=False):
            app = self.make_app()
            self.assertEqual(self.banners(app), ["driver"])
            app.set_output("native")
            self.assertEqual(self.banners(app), [])

    def test_it_is_said_at_startup_too(self):
        self.no_usbip()
        with open(self.settings_file, "w", encoding="utf-8") as f:
            json.dump({"output": "native"}, f)
        app = self.make_app()
        self.assertIn("needs the usbip-win2 driver", self.log(app))
        self.assertEqual(self.banners(app), ["usbip"])

    def test_install_downloads_the_checked_installer_and_opens_it(self):
        self.no_usbip()
        app = self.make_app()
        app.set_output("native")
        asked = []

        def fetch(folder):
            asked.append(folder)
            return os.path.join(folder, "USBip-setup.exe")
        app.download_driver = fetch
        app._open = mock.Mock()
        app.install_usbip()
        self.assertTrue(app.usbip_busy)
        self.assertEqual(app._banner_key[0], ("usbip", True))   # says it is downloading
        app.install_usbip()                                      # a second click does nothing
        app.pump()
        self.assertEqual(asked, [os.path.join(self.tmp.name, "drivers")])
        app._open.assert_called_once_with(os.path.join(self.tmp.name, "drivers",
                                                       "USBip-setup.exe"))
        self.assertFalse(app.usbip_busy)
        self.assertIn("Opening the usbip-win2 installer", self.log(app))

    def test_a_failed_download_points_to_the_drivers_page(self):
        self.no_usbip()
        app = self.make_app()
        app.set_output("native")

        def fetch(folder):
            raise gui.native.NativeError("download_mismatch", "not the file this app expects")
        app.download_driver = fetch
        app._open = mock.Mock()
        app._open_url = mock.Mock()
        app.install_usbip()
        app.pump()
        app._open.assert_not_called()                            # nothing unknown is run
        app._open_url.assert_called_once_with(gui.native.DRIVER_PAGE)
        self.assertIn("not the file this app expects", self.log(app))
        self.assertFalse(app.usbip_busy)
        self.assertEqual(self.banners(app), ["usbip"])

    def test_the_driver_is_noticed_when_you_come_back_from_its_installer(self):
        missing = self.no_usbip()
        app = self.make_app()
        app.set_output("native")
        self.assertEqual(self.banners(app), ["usbip"])
        missing.return_value = True                              # the installer has run
        app._driver_checked = 0.0
        app._on_focus(mock.Mock(widget=app.root))
        self.assertIs(app.usbip, True)
        self.assertEqual(self.banners(app), [])
        self.assertIn("usbip-win2 driver detected.", self.log(app))

    def test_native_start_problems_are_explained(self):
        app = self.make_app()
        app.set_output("native")
        self.start(app)
        app._on_line("[ble-bridge] native mode cannot start (attach_failed): The usbip-win2 "
                     "driver did not accept the controller: device busy")
        self.assertEqual(app.problem, "native_attach_failed")
        self.assertIn(("problem", "native_attach_failed"), app._banner_key)
        app._on_line("[ble-bridge] native mode cannot start (port_busy): Another program is "
                     "using network port 3240")
        self.assertIn(("problem", "native_port_busy"), app._banner_key)
        app._on_line("[ble-bridge] native mode cannot start (driver_missing): Native mode "
                     "needs the usbip-win2 driver")
        self.assertIs(app.usbip, False)
        self.assertEqual(self.banners(app), ["usbip"])           # one banner, with the button

    def test_mapping_page_says_what_does_not_apply(self):
        app = self.make_app()
        app.show_page("mapping")
        self.assertEqual(app.w.mapping_note.winfo_manager(), "")
        app.set_output("native")
        self.assertEqual(app.w.mapping_note.winfo_manager(), "pack")
        app.root.update()
        self.assertLess(app.w.mapping_note.winfo_y(), app.w.mapping_first.winfo_y())
        app.set_output("xbox")
        self.assertEqual(app.w.mapping_note.winfo_manager(), "")

    def test_tester_has_no_sent_to_games_line(self):
        app = self.make_app()
        app.set_output("native")
        app.show_page("tester")
        self.start(app)
        for line in self.NATIVE_BLUETOOTH:
            app._on_line(line)
        app._tick_tester()
        self.assertEqual(app.w.tester_status.cget("text"), "Live")
        self.assertEqual(app.w.tester_output.cget("text"), "")
        self.assertIn("exactly as it is", app.w.tester_help.cget("text"))

    def test_settings_page_lists_both_drivers(self):
        self.no_usbip()
        app = self.make_app()
        app.show_page("settings")
        self.assertEqual(app.w.driver_text.cget("text"), "Installed and ready.")
        self.assertIn("Not installed", app.w.usbip_text.cget("text"))
        self.assertEqual(app.w.usbip_btn.cget("text"), "Install driver")


class MappingTests(GuiTestBase):
    def test_preset_updates_the_grid_and_the_file(self):
        app = self.make_app()
        app.show_page("mapping")
        app.layout_var.set("positions")
        app._on_layout()
        self.assertEqual(app.w.combos["A"].get(), remap.TARGETS["B"][0])
        self.assertEqual(self.saved()["mapping"], remap.POSITIONS_MAPPING)
        self.assertFalse(app.pending_restart)          # bridge isn't running

    def test_editing_one_button_becomes_custom_and_asks_for_a_restart(self):
        app = self.make_app()
        app.proc = FakeProc()
        app.show_page("mapping")
        app.w.combos["C"].set(remap.TARGETS["GUIDE"][0])
        app._on_map("C")
        self.assertEqual(self.saved()["mapping"]["C"], "GUIDE")
        self.assertEqual(app.layout_var.get(), "custom")
        self.assertTrue(app.pending_restart)
        self.assertIn(("restart",), app._banner_key)

    def test_reset_restores_defaults(self):
        app = self.make_app()
        app.set_mapping(remap.POSITIONS_MAPPING)
        app.deadzone_var.set(20)
        app._on_deadzone_done()
        app.bool_vars["rumble"].set(False)
        app._on_bool("rumble")
        self.assertEqual(self.saved()["deadzone"], 0.2)
        self.assertFalse(self.saved()["rumble"])
        app.reset_mapping()
        saved = self.saved()
        self.assertEqual(saved["mapping"], remap.DEFAULT_MAPPING)
        self.assertEqual(saved["deadzone"], remap.DEFAULT_DEADZONE)
        self.assertTrue(saved["rumble"])
        self.assertEqual(app.layout_var.get(), "labels")


class FakeLive:
    """Stands in for livestate.Reader: hands back whatever state the test sets."""
    path = "live-state.bin"

    def __init__(self, state=None):
        self.state = state
        self.closed = False

    def read(self):
        return self.state

    def close(self):
        self.closed = True


class TesterTests(GuiTestBase):
    def running_app(self, state=None):
        app = self.make_app()
        app.proc = FakeProc()
        app.live = FakeLive(state)
        return app

    def test_lights_the_buttons_the_controller_reports(self):
        app = self.running_app({"buttons": frozenset({"A", "GL", "UP", "L3", "L", "CAPTURE"}),
                                "lx": 1.0, "ly": 0.0, "rx": 0.0, "ry": -0.5})
        app.show_page("tester")
        view = app.w.tester
        self.assertEqual(view.lit, {"A", "GL", "UP", "L3", "L", "CAPTURE"})
        on, shown = app.theme.on, lambda name: view.itemcget(view._items[name], "image")
        self.assertEqual(shown("A"), str(on("t_face_on", "tester_body")))
        self.assertEqual(shown("B"), str(on("t_face", "tester_body")))
        self.assertEqual(shown("GL"), str(on("t_grip_on", "tester_body")))
        self.assertEqual(shown("CAPTURE"), str(on("t_capture_on", "tester_body")))
        self.assertEqual(shown("L"), str(on("t_bumper_l_on", "card")))
        self.assertEqual(shown("R"), str(on("t_bumper_r", "card")))
        self.assertEqual(shown("L3"), str(app.theme.alpha("t_stick_on")))
        self.assertEqual(view.itemcget(view._items["UP"], "state"), "normal")
        self.assertEqual(view.itemcget(view._items["DOWN"], "state"), "hidden")
        # left stick fully right, right stick half way down
        self.assertEqual(view.sticks["L3"], (tester.STICK_TRAVEL, 0.0))
        self.assertEqual(view.sticks["R3"], (0.0, tester.STICK_TRAVEL / 2))
        x, y = view.coords(view._items["L3"])
        self.assertEqual((x, y), (tester.STICKS["L3"][0] + tester.STICK_TRAVEL, tester.STICKS["L3"][1]))

    def test_goes_back_to_rest_when_the_controller_goes_quiet_or_the_bridge_stops(self):
        app = self.running_app({"buttons": frozenset({"B"}), "lx": 0, "ly": 0, "rx": 0, "ry": 0})
        app.show_page("tester")
        view = app.w.tester
        self.assertEqual(view.lit, {"B"})
        app.live.state = None                       # nothing fresh from the bridge
        app._tick_tester()
        self.assertEqual(view.lit, frozenset())
        app.live.state = {"buttons": frozenset({"X"}), "lx": 0, "ly": 0, "rx": 0, "ry": 0}
        app._tick_tester()
        self.assertEqual(view.lit, {"X"})
        app.proc = None                             # bridge stopped: stale state is not shown
        app._tick_tester()
        self.assertEqual(view.lit, frozenset())

    def test_a_reader_that_fails_does_not_stop_the_tester(self):
        app = self.running_app()
        app.live.read = mock.Mock(side_effect=OSError("gone"))
        app.show_page("tester")
        self.assertEqual(app.w.tester.lit, frozenset())
        self.assertNotIn("Internal error", self.log(app))

    def test_says_what_games_are_sent(self):
        app = self.running_app()
        app.show_page("tester")
        self.assertEqual(app.w.tester_output.cget("text"), "")       # no virtual pad known yet
        app._on_line("[bridge] >>> In Dolphin, choose device  XInput/0/Gamepad  <<<")
        app._pad_reader_tried = True
        app.read_pad = lambda slot: {"buttons": 0x1000 | 0x0200, "lt": 255, "rt": 0,
                                     "lx": 32767, "ly": 0, "rx": 0, "ry": 0}
        app._tick_tester()
        self.assertEqual(app.w.tester_output.cget("text"), "Sent to games: A, RB, LT, Left stick")
        app.read_pad = lambda slot: {"buttons": 0, "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0}
        app._tick_tester()
        self.assertEqual(app.w.tester_output.cget("text"), "Sent to games: nothing pressed")

    def test_the_bridge_is_told_where_to_report_the_controller(self):
        app = self.make_app()
        cmd = app._command()
        path = cmd[cmd.index("--live-state") + 1]
        self.assertEqual(os.path.dirname(path), os.path.dirname(os.path.abspath(self.settings_file)))
        self.assertEqual(os.path.getsize(path), livestate.SIZE)
        self.assertIs(app._command()[-1], path)             # the same file every time
        # the bridge writes, the window reads
        writer = livestate.Writer(path)
        self.addCleanup(writer.close)
        writer.publish({"ZR", "MINUS"}, 0.0, 1.0, 0.0, 0.0)
        app.proc = FakeProc()
        app.show_page("tester")
        self.assertEqual(app.w.tester.lit, {"ZR", "MINUS"})
        self.assertEqual(app.w.tester.sticks["L3"], (0.0, -tester.STICK_TRAVEL))    # up
        reader = app.live
        app._destroy()
        self.assertIsNone(app.live)
        self.assertTrue(reader._map.closed)

    def test_works_without_the_shared_file(self):
        app = self.make_app()
        with mock.patch.object(gui.livestate, "Reader", side_effect=OSError("read-only disk")):
            cmd = app._command()
            self.assertNotIn("--live-state", cmd)
            self.assertNotIn("--live-state", app._command())    # and it does not keep trying
        self.assertEqual(self.log(app).count("The Tester can't show the controller"), 1)
        app.proc = FakeProc()
        app.show_page("tester")
        self.assertEqual(app.w.tester.lit, frozenset())


class LogAndUpdateTests(GuiTestBase):
    def test_copy_save_clear(self):
        app = self.make_app()
        app.show_page("log")
        app._log("hello log")
        app.copy_log()
        self.assertIn("hello log", app.root.clipboard_get())
        target = os.path.join(self.tmp.name, "out.txt")
        self.assertTrue(app.save_log(target))
        with open(target, encoding="utf-8") as f:
            self.assertIn("hello log", f.read())
        app.clear_log()
        self.assertEqual(app.w.log.get("1.0", "end").strip(), "")

    def test_log_is_capped(self):
        app = self.make_app()
        app.show_page("log")
        with mock.patch.object(gui, "LOG_LIMIT", 50):
            for i in range(120):
                app._log(f"line {i}")
        lines = int(app.w.log.index("end-1c").split(".")[0])
        self.assertLessEqual(lines, 52)
        self.assertIn("line 119", app.w.log.get("1.0", "end"))

    def test_update_available_shows_a_banner(self):
        app = self.make_app()
        with mock.patch.object(gui.updates, "check",
                               return_value=("update", {"tag": "v9.0.0", "url": "", "name": ""})):
            app.check_updates(manual=True)
            app.pump()
        self.assertIn(("update", "v9.0.0"), app._banner_key)
        app.show_page("settings")
        self.assertIn("9.0.0", app.w.update_text.cget("text"))

    def test_update_check_failure_is_quiet_unless_asked(self):
        app = self.make_app()
        with mock.patch.object(gui.updates, "check", return_value=("error", "offline")):
            app.check_updates(manual=False)
            app.pump()
            self.assertEqual(app.update_note, "")
            app.check_updates(manual=True)
            app.pump()
        self.assertIn("Couldn't check", app.update_note)

    def test_autostart_toggle(self):
        app = self.make_app()
        with mock.patch.object(gui.autostart, "install") as install, \
                mock.patch.object(gui.autostart, "is_installed", return_value=True):
            app.autostart_var.set(True)
            app._on_autostart()
            app.pump()
        install.assert_called_once_with(gui=True)
        self.assertTrue(app.autostart_var.get())
        self.assertIn("Start with Windows is now on.", self.log(app))


if __name__ == "__main__":
    unittest.main()
