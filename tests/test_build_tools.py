"""The build helpers: the exe's version resource must follow procon2/version.py."""
import ast
import os
import sys
import unittest

import _support  # noqa: F401
import version

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import make_version_info  # noqa: E402


class VersionInfoTests(unittest.TestCase):
    def test_quad(self):
        self.assertEqual(make_version_info.quad("1.2.3"), (1, 2, 3, 0))
        self.assertEqual(make_version_info.quad("2.0"), (2, 0, 0, 0))
        self.assertEqual(make_version_info.quad("1.4.0rc2"), (1, 4, 0, 0))
        self.assertEqual(make_version_info.quad("1.2.3.4.5"), (1, 2, 3, 4))

    def test_resource_carries_the_app_version_and_name(self):
        text = make_version_info.render()
        self.assertIn(f"'ProductVersion', '{version.__version__}'", text)
        self.assertIn(f"'ProductName', '{version.APP_NAME}'", text)
        self.assertIn(f"filevers={make_version_info.quad(version.__version__)}", text)
        ast.parse(text)                    # PyInstaller evaluates it as Python

    def test_build_script_lists_every_module(self):
        """A module missing from --hidden-import only fails in the built exe."""
        with open(os.path.join(ROOT, "build_exe.bat"), encoding="utf-8") as f:
            script = f.read()
        modules = sorted(f[:-3] for f in os.listdir(os.path.join(ROOT, "procon2"))
                         if f.endswith(".py") and f != "gui.py")
        missing = [m for m in modules if f"--hidden-import {m} " not in script
                   and f"--hidden-import {m}\n" not in script]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
