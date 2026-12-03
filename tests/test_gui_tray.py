"""Tests for the GUI's close-to-tray behaviour and Bluetooth connection log.

Runs anywhere (no display, no Windows): tkinter is replaced by mocks and the
tray icon by a fake, so this checks the App's logic, not the Win32 tray itself.

    python -m unittest discover -s tests
"""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PROCON2 = os.path.join(os.path.dirname(HERE), "procon2")


def _fake_tk_modules():
    tk = types.ModuleType("tkinter")
    ttk = types.ModuleType("tkinter.ttk")
    for name in ("Tk", "StringVar", "BooleanVar", "Text"):
        setattr(tk, name, mock.MagicMock(name=name))
    for name in ("Frame", "Label", "Button", "Radiobutton", "Checkbutton",
                 "Separator", "Scrollbar"):
        setattr(ttk, name, mock.MagicMock(name=name))
    tk.ttk = ttk
    return {"tkinter": tk, "tkinter.ttk": ttk}


class FakeRoot:
    """Just enough of a Tk root to record what the App does to its window."""

    def __init__(self):
        self.withdrawn = False
        self.destroyed = False
        self.after_calls = []
        self.close_handler = None

    def __getattr__(self, name):          # title, iconbitmap, minsize, ...
        return mock.MagicMock(name=name)

    def protocol(self, name, fn):
        if name == "WM_DELETE_WINDOW":
            self.close_handler = fn

    def after(self, ms, fn, *args):
        self.after_calls.append((ms, fn, args))

    def run_after(self):
        calls, self.after_calls = self.after_calls, []
        for _ms, fn, args in calls:
            fn(*args)

    def withdraw(self):
        self.withdrawn = True

    def deiconify(self):
        self.withdrawn = False

    def state(self):
        return "withdrawn" if self.withdrawn else "normal"

    def geometry(self, *a):
        return "600x500+10+10"

    def destroy(self):
        self.destroyed = True


class FakeTray:
    def __init__(self, on_show, on_exit):
        self.on_show, self.on_exit = on_show, on_exit
        self.notifications = []
        self.tooltips = []
        self.stopped = False

    def notify(self, title, message):
        self.notifications.append((title, message))
        return True

    def set_tooltip(self, text):
        self.tooltips.append(text)
        return True

    def stop(self):
        self.stopped = True


class GuiTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patches = [
            mock.patch.dict(sys.modules, _fake_tk_modules()),
            mock.patch.dict(os.environ, {"APPDATA": self.tmp.name}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        sys.path.insert(0, PROCON2)
        self.addCleanup(sys.path.remove, PROCON2)
        for mod in ("gui", "tray", "autostart"):
            sys.modules.pop(mod, None)
        import gui
        self.gui = gui
        p = mock.patch.object(gui.autostart, "_running_pids", return_value=[])
        p.start()
        self.addCleanup(p.stop)
        self.trays = []

    def make_app(self, with_tray=True):
        def make_tray(on_show, on_exit):
            t = FakeTray(on_show, on_exit)
            self.trays.append(t)
            return t
        self.root = FakeRoot()
        app = self.gui.App(self.root, make_tray=make_tray if with_tray else None)
        self.logged = []
        app._append = self.logged.append
        return app

    def running_proc(self):
        p = mock.MagicMock()
        p.poll.return_value = None
        return p


class CloseToTrayTests(GuiTestBase):
    def test_x_hides_to_tray_and_keeps_bridge_running(self):
        app = self.make_app()
        proc = app.proc = self.running_proc()
        self.root.close_handler()
        self.assertTrue(self.root.withdrawn)
        self.assertFalse(self.root.destroyed)
        proc.terminate.assert_not_called()
        self.root.run_after()
        self.assertFalse(self.root.destroyed)

    def test_first_close_shows_notification_once(self):
        app = self.make_app()
        app.proc = self.running_proc()
        app.on_close()
        tray = self.trays[0]
        self.assertEqual(len(tray.notifications), 1)
        title, message = tray.notifications[0]
        self.assertIn("still running", title)
        self.assertIn("Exit", message)
        app.show_window()
        app.on_close()
        self.assertEqual(len(tray.notifications), 1)

    def test_notification_not_repeated_after_restart(self):
        self.make_app().on_close()
        app2 = self.make_app()
        app2.on_close()
        self.assertEqual(len(self.trays[0].notifications), 1)
        self.assertEqual(self.trays[1].notifications, [])

    def test_tray_click_shows_window(self):
        app = self.make_app()
        app.on_close()
        self.trays[0].on_show()       # called from the tray thread
        self.assertTrue(self.root.withdrawn)   # not touched off the Tk thread
        app._poll_events()
        self.assertFalse(self.root.withdrawn)

    def test_tray_exit_stops_bridge_and_quits(self):
        app = self.make_app()
        proc = app.proc = self.running_proc()
        app.on_close()
        self.trays[0].on_exit()
        app._poll_events()
        proc.terminate.assert_called_once()
        self.assertTrue(self.trays[0].stopped)
        self.root.run_after()
        self.assertTrue(self.root.destroyed)

    def test_without_tray_x_quits(self):
        app = self.make_app(with_tray=False)
        proc = app.proc = self.running_proc()
        app.on_close()
        proc.terminate.assert_called_once()
        self.root.run_after()
        self.assertTrue(self.root.destroyed)

    def test_tray_factory_failure_falls_back_to_quit(self):
        self.root = FakeRoot()

        def broken(on_show, on_exit):
            raise OSError("no shell")
        app = self.gui.App(self.root, make_tray=broken)
        self.assertIsNone(app.tray)
        app.on_close()
        self.root.run_after()
        self.assertTrue(self.root.destroyed)


class BluetoothLogTests(GuiTestBase):
    def test_conn_event_parsing(self):
        ce = self.gui.conn_event
        self.assertEqual(ce("[ble-bridge] connected to AA:BB:CC:DD:EE:FF."),
                         ("connected", "AA:BB:CC:DD:EE:FF"))
        self.assertEqual(
            ce("[ble-bridge] controller disconnected -- holding the pad, reconnecting...")[0],
            "disconnected")
        self.assertEqual(ce("[ble-bridge] connection error (TimeoutError: ) -- retrying...")[0],
                         "disconnected")
        self.assertEqual(ce("[launch] USB cable detected -> switching to WIRED...")[0],
                         "disconnected")
        self.assertIsNone(ce("[ble-bridge] live:   250 reports/s (1000 total)"))
        self.assertIsNone(ce("[ble-bridge] controller not seen -- still looking"))

    def test_connect_then_disconnect_is_logged(self):
        app = self.make_app()
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        app._on_line("[ble-bridge] controller disconnected -- holding the pad, reconnecting...")
        events = [l for l in self.logged if "Bluetooth controller" in l]
        self.assertEqual(len(events), 2)
        self.assertIn("CONNECTED (AA:BB:CC:DD:EE:FF)", events[0])
        self.assertIn("DISCONNECTED (controller disconnected)", events[1])
        self.assertRegex(events[0], r"\d\d:\d\d:\d\d")
        self.assertEqual(self.trays[0].tooltips[-1], "Switch 2 Pro -- controller disconnected")

    def test_retry_errors_without_connection_are_not_logged_as_disconnects(self):
        app = self.make_app()
        app._on_line("[ble-bridge] connection error (TimeoutError: ) -- retrying...")
        app._on_line("[ble-bridge] connection error (TimeoutError: ) -- retrying...")
        self.assertFalse([l for l in self.logged if "DISCONNECTED" in l])

    def test_bridge_exit_while_connected_logs_disconnect(self):
        app = self.make_app()
        app._on_line("[ble-bridge] connected to AA:BB:CC:DD:EE:FF.")
        app._on_exit()
        self.assertTrue(any("DISCONNECTED (bridge stopped)" in l for l in self.logged))
        self.assertIsNone(app.bt_connected)


class TrayModuleTests(unittest.TestCase):
    def test_tray_unavailable_off_windows(self):
        sys.path.insert(0, PROCON2)
        self.addCleanup(sys.path.remove, PROCON2)
        import tray
        if os.name == "nt":
            self.skipTest("Windows: the real tray would be shown")
        icon = tray.TrayIcon("x")
        self.assertFalse(icon.start())
        self.assertFalse(icon.notify("t", "m"))
        icon.stop()

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_notifyicondata_size_matches_win32(self):
        import ctypes
        sys.path.insert(0, PROCON2)
        self.addCleanup(sys.path.remove, PROCON2)
        import tray
        nid = tray._structs()[3]
        self.assertEqual(ctypes.sizeof(nid), 976 if ctypes.sizeof(ctypes.c_void_p) == 8 else 956)


if __name__ == "__main__":
    unittest.main()
