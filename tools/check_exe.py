"""Smoke-test the built exe: run its --selftest the way the app runs its own bridge.

    python tools/check_exe.py [dist\\Switch2ProBridge.exe]

The exe is started with a stdout pipe (exactly how the control panel starts the
bridge child), must print "gui selftest OK" and exit 0. On failure this prints what
it can find out about the file, so a broken build explains itself in the CI log.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.join(ROOT, "dist", "Switch2ProBridge.exe")
OK_LINE = "gui selftest OK"


def describe(path):
    """A few facts about the exe file (never raises)."""
    lines = []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(2)
        lines.append(f"size: {size:,} bytes, starts with {head!r}")
    except OSError as e:
        return [f"cannot read {path}: {e}"]
    try:
        import pefile                      # installed with PyInstaller on Windows
        pe = pefile.PE(path, fast_load=True)
        opt = pe.OPTIONAL_HEADER
        lines.append(f"machine: {pe.FILE_HEADER.Machine:#06x}, subsystem: {opt.Subsystem}, "
                     f"subsystem version: {opt.MajorSubsystemVersion}.{opt.MinorSubsystemVersion}, "
                     f"os version: {opt.MajorOperatingSystemVersion}.{opt.MinorOperatingSystemVersion}, "
                     f"sections: {len(pe.sections)}, overlay: {len(pe.get_overlay() or b''):,} bytes")
        pe.close()
    except Exception as e:                 # pefile missing, or not a PE file at all
        lines.append(f"PE header not read: {type(e).__name__}: {e}")
    return lines


def run(path, timeout=180):
    """-> (ok, report text)."""
    if not os.path.isfile(path):
        return False, f"{path} does not exist; run build_exe.bat first."
    try:
        r = subprocess.run([path, "--selftest"], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout} s (an error dialog waiting for a click?)"
    except OSError as e:
        return False, f"could not start the exe: {e}"
    out = r.stdout.decode("utf-8", "replace")
    ok = r.returncode == 0 and OK_LINE in out
    return ok, f"exit code {r.returncode}\n{out.strip()}"


def main(argv):
    path = os.path.abspath(argv[1] if len(argv) > 1 else DEFAULT)
    ok, report = run(path)
    print(report)
    if not ok:
        print("\nEXE CHECK FAILED: " + path)
        for line in describe(path):
            print("  " + line)
        return 1
    print("exe check OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
