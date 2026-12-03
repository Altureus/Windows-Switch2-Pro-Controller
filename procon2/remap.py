#!/usr/bin/env python3
r"""
remap.py -- which Xbox 360 control each Switch 2 Pro button drives.

Pure data + pure functions (no Windows imports) so it can be unit-tested anywhere.
The bridges call compile_mapping() once and use the result on every report.

A *mapping* is a dict  {switch_button: target}  where target is one of TARGETS:
an Xbox button, "LT"/"RT" (full trigger pull), or "NONE" (do nothing).
"""

# Switch-side buttons, in the order the app shows them.
SWITCH_BUTTONS = (
    "A", "B", "X", "Y",
    "UP", "DOWN", "LEFT", "RIGHT",
    "L", "R", "ZL", "ZR",
    "MINUS", "PLUS", "L3", "R3",
    "HOME", "CAPTURE", "C", "GL", "GR",
)

SWITCH_LABELS = {
    "A": "A", "B": "B", "X": "X", "Y": "Y",
    "UP": "D-pad up", "DOWN": "D-pad down", "LEFT": "D-pad left", "RIGHT": "D-pad right",
    "L": "L", "R": "R", "ZL": "ZL", "ZR": "ZR",
    "MINUS": "Minus (−)", "PLUS": "Plus (+)",
    "L3": "Left stick click", "R3": "Right stick click",
    "HOME": "Home", "CAPTURE": "Capture", "C": "C (GameChat)",
    "GL": "GL (rear left)", "GR": "GR (rear right)",
}

# Xbox-side targets: key -> (label, XUSB wButtons bit or None for triggers / none).
TARGETS = {
    "A": ("A", 0x1000),
    "B": ("B", 0x2000),
    "X": ("X", 0x4000),
    "Y": ("Y", 0x8000),
    "LB": ("LB (bumper)", 0x0100),
    "RB": ("RB (bumper)", 0x0200),
    "LT": ("LT (trigger)", None),
    "RT": ("RT (trigger)", None),
    "BACK": ("Back / View", 0x0020),
    "START": ("Start / Menu", 0x0010),
    "LS": ("Left stick click", 0x0040),
    "RS": ("Right stick click", 0x0080),
    "GUIDE": ("Guide button", 0x0400),
    "DPAD_UP": ("D-pad up", 0x0001),
    "DPAD_DOWN": ("D-pad down", 0x0002),
    "DPAD_LEFT": ("D-pad left", 0x0004),
    "DPAD_RIGHT": ("D-pad right", 0x0008),
    "NONE": ("Not mapped", None),
}

# The original, hardware-verified behaviour: labels match (A is A), ZL/ZR are full
# triggers, and the rear paddles act as extra right bumpers (GameCube Z in Dolphin).
DEFAULT_MAPPING = {
    "A": "A", "B": "B", "X": "X", "Y": "Y",
    "UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT",
    "L": "LB", "R": "RB", "ZL": "LT", "ZR": "RT",
    "MINUS": "BACK", "PLUS": "START", "L3": "LS", "R3": "RS",
    "HOME": "GUIDE", "CAPTURE": "NONE", "C": "NONE",
    "GL": "RB", "GR": "RB",
}

# Same, but the face buttons follow *position* instead of label: the bottom button
# is Xbox A, the right one is Xbox B, and so on (what most PC games expect).
POSITIONS_MAPPING = dict(DEFAULT_MAPPING, A="B", B="A", X="Y", Y="X")

PRESETS = {"labels": DEFAULT_MAPPING, "positions": POSITIONS_MAPPING}

DEFAULT_DEADZONE = 0.08
MAX_DEADZONE = 0.30


def clean_mapping(mapping):
    """Return a complete, valid mapping: unknown keys dropped, gaps filled from the default."""
    out = dict(DEFAULT_MAPPING)
    if isinstance(mapping, dict):
        for k, v in mapping.items():
            if k in out and isinstance(v, str) and v in TARGETS:
                out[k] = v
    return out


def clean_deadzone(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return DEFAULT_DEADZONE
    if v != v:                       # NaN
        return DEFAULT_DEADZONE
    return max(0.0, min(MAX_DEADZONE, v))


def preset_name(mapping):
    """'labels', 'positions' or 'custom' for a mapping."""
    m = clean_mapping(mapping)
    for name, preset in PRESETS.items():
        if m == preset:
            return name
    return "custom"


def compile_mapping(mapping):
    """mapping -> (buttons, left_triggers, right_triggers).

    buttons:        {switch_button: XUSB bit}  for everything mapped to an Xbox button
    left_triggers:  frozenset of switch buttons that pull LT fully
    right_triggers: frozenset of switch buttons that pull RT fully
    """
    buttons, lt, rt = {}, set(), set()
    for name, target in clean_mapping(mapping).items():
        if target == "LT":
            lt.add(name)
        elif target == "RT":
            rt.add(name)
        else:
            bit = TARGETS[target][1]
            if bit:
                buttons[name] = bit
    return buttons, frozenset(lt), frozenset(rt)
