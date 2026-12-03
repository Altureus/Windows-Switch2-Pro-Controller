#!/usr/bin/env python3
r"""
settings.py -- the app's saved preferences (%APPDATA%\Switch2ProBridge\settings.json).

Shared by the control panel (gui.py) and the bridge launcher (launch.py), so the
button mapping, dead zone and rumble choice apply however the bridge is started.
Anything missing or malformed in the file falls back to its default.
"""
import json
import os

import remap

APP_DIR_NAME = "Switch2ProBridge"

DEFAULTS = {
    # connection
    "mode": "auto",                 # auto | usb | bluetooth
    "output": "xbox",               # xbox | native: what games see (see native.py)
    "debug": False,
    # app behaviour
    "theme": "system",              # system | dark | light
    "close_to_tray": True,
    "start_minimized": False,
    "auto_start_bridge": False,
    "notify_connection": True,
    "check_updates": True,
    # controller
    "mapping": dict(remap.DEFAULT_MAPPING),
    "deadzone": remap.DEFAULT_DEADZONE,
    "rumble": True,
}

_CHOICES = {
    "mode": ("auto", "usb", "bluetooth"),
    "output": ("xbox", "native"),
    "theme": ("system", "dark", "light"),
}


def app_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_DIR_NAME)


def path():
    return os.path.join(app_dir(), "settings.json")


def clean(data):
    """Any object -> a complete, valid settings dict."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    if not isinstance(data, dict):
        return out
    for key, default in DEFAULTS.items():
        if key not in data:
            continue
        val = data[key]
        if key == "mapping":
            out[key] = remap.clean_mapping(val)
        elif key == "deadzone":
            out[key] = remap.clean_deadzone(val)
        elif key in _CHOICES:
            if val in _CHOICES[key]:
                out[key] = val
        elif isinstance(default, bool):
            if isinstance(val, bool):
                out[key] = val
    return out


def load(file=None):
    try:
        with open(file or path(), encoding="utf-8") as f:
            return clean(json.load(f))
    except Exception:
        return clean(None)


def save(data, file=None):
    """Write settings atomically. Returns True on success."""
    target = file or path()
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean(data), f, indent=2, sort_keys=True)
        os.replace(tmp, target)
        return True
    except Exception:
        return False
