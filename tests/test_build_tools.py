"""The build helpers: the exe's version resource must follow procon2/version.py."""
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _support  # noqa: F401
import version

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import check_exe  # noqa: E402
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


class BatchFileTests(unittest.TestCase):
    def test_echo_lines_do_not_redirect(self):
        """`echo Done -> dist\\app.exe` writes "Done -" over the exe: escape as ^> or reword."""
        bad = []
        for name in sorted(os.listdir(ROOT)):
            if not name.lower().endswith(".bat"):
                continue
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                for number, line in enumerate(f, 1):
                    text = line.strip()
                    if not text.lower().startswith(("echo ", "rem ")):
                        continue
                    unescaped = re.sub(r"\^.", "", text)          # drop ^> ^< ^| ^&
                    unescaped = re.sub(r'"[^"]*"', "", unescaped)   # and quoted text
                    if re.search(r"[<>|&]", unescaped):
                        bad.append(f"{name}:{number}: {text}")
        self.assertEqual(bad, [])


class CheckExeTests(unittest.TestCase):
    def test_missing_exe_fails_with_a_hint(self):
        ok, report = check_exe.run(os.path.join(ROOT, "dist", "no-such-file.exe"))
        self.assertFalse(ok)
        self.assertIn("build_exe.bat", report)

    def test_describe_never_raises(self):
        self.assertIn("cannot read", check_exe.describe(os.path.join(ROOT, "nope.exe"))[0])
        self.assertIn("size:", check_exe.describe(os.path.abspath(__file__))[0])   # not a PE file

    def test_a_program_that_reports_ok_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "fake.py")
            with open(script, "w", encoding="utf-8") as f:
                f.write(f"print({check_exe.OK_LINE!r})\n")
            real_run = subprocess.run
            # run the script through this interpreter in place of the exe
            with mock.patch.object(check_exe.subprocess, "run",
                                   side_effect=lambda cmd, **kw: real_run([sys.executable, script], **kw)):
                ok, report = check_exe.run(script)
        self.assertTrue(ok, report)
        self.assertIn("exit code 0", report)


if __name__ == "__main__":
    unittest.main()
