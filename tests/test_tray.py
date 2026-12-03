import ctypes
import os
import unittest
from unittest import mock

import _support  # noqa: F401
import autostart
import tray


class TrayModuleTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows: the real tray would be shown")
    def test_tray_unavailable_off_windows(self):
        icon = tray.TrayIcon("x")
        self.assertFalse(icon.start())
        self.assertFalse(icon.notify("t", "m"))
        self.assertFalse(icon.set_tooltip("t"))
        icon.set_menu([("show", "Open"), None, ("exit", "Exit")])
        icon.stop()
        self.assertTrue(tray.single_instance())
        self.assertFalse(tray.signal_running_instance("x"))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_notifyicondata_size_matches_win32(self):
        nid = tray._structs()[3]
        self.assertEqual(ctypes.sizeof(nid), 976 if ctypes.sizeof(ctypes.c_void_p) == 8 else 956)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_real_tray_icon_starts_and_stops(self):
        seen = []
        icon = tray.TrayIcon("Switch 2 Pro Bridge test", on_command=seen.append)
        if not icon.start():
            self.skipTest("no shell notification area in this session")
        try:
            self.assertTrue(icon.set_tooltip("Switch 2 Pro Bridge test 2"))
            icon.set_menu([("show", "Open"), None, ("toggle", "Start bridge"), None, ("exit", "Exit")])
            self.assertTrue(tray.signal_running_instance())      # posts "show" to our window
            for _ in range(50):
                if seen:
                    break
                import time
                time.sleep(0.05)
            self.assertEqual(seen, ["show"])
        finally:
            icon.stop()
        self.assertFalse(icon._ok)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_single_instance_mutex(self):
        with mock.patch.object(tray, "MUTEX_NAME", "Switch2ProBridge.Test.%d" % os.getpid()):
            self.assertTrue(tray.single_instance())
            self.assertFalse(tray.single_instance())


class AutostartCommandTests(unittest.TestCase):
    def test_bare_bridge_shortcut_is_unchanged(self):
        target, args, workdir = autostart._command(gui=False)
        self.assertEqual(target, autostart._pythonw())
        self.assertEqual(args, f'"{autostart.LAUNCHER}"')
        self.assertEqual(workdir, autostart.HERE)

    def test_gui_shortcut_starts_in_the_tray_with_the_bridge(self):
        target, args, _ = autostart._command(gui=True)
        self.assertEqual(target, autostart._pythonw())
        self.assertIn("gui.py", args)
        self.assertIn("--minimized", args)
        self.assertIn("--start", args)

    def test_packaged_exe_relaunches_itself(self):
        exe = os.path.join(os.sep, "apps", "Switch2ProBridge.exe")
        with mock.patch.object(autostart.sys, "frozen", True, create=True), \
                mock.patch.object(autostart.sys, "executable", exe):
            for gui in (False, True):
                target, args, workdir = autostart._command(gui=gui)
                self.assertEqual(target, exe)
                self.assertEqual(args, "--minimized --start")
                self.assertEqual(workdir, os.path.dirname(exe))

    def test_install_writes_the_shortcut_command(self):
        done = mock.Mock(returncode=0, stderr="")
        with mock.patch.dict(os.environ, {"APPDATA": os.path.join(os.sep, "tmp", "appdata")}), \
                mock.patch.object(autostart, "_powershell", return_value=done) as ps, \
                mock.patch("builtins.print"):
            self.assertTrue(autostart.install(gui=True))
        script = ps.call_args[0][0]
        self.assertIn("--minimized --start", script)
        self.assertIn("Switch 2 Pro Bridge.lnk", script)

    def test_install_reports_failure(self):
        failed = mock.Mock(returncode=1, stderr="denied")
        with mock.patch.dict(os.environ, {"APPDATA": os.path.join(os.sep, "tmp", "appdata")}), \
                mock.patch.object(autostart, "_powershell", return_value=failed), \
                mock.patch("builtins.print"):
            self.assertFalse(autostart.install(gui=True))


if __name__ == "__main__":
    unittest.main()
