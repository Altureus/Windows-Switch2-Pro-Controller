"""Shared helpers for the test suite."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROCON2 = os.path.join(ROOT, "procon2")
if PROCON2 not in sys.path:
    sys.path.insert(0, PROCON2)


def tk_available():
    """True if a real Tk window can be created here (tkinter present and a display)."""
    try:
        import tkinter
        root = tkinter.Tk()
        root.destroy()
        return True
    except Exception:
        return False
