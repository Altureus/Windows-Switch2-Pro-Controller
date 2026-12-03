#!/usr/bin/env python3
r"""
livestate.py -- lets the control panel see what the controller is doing right now.

The bridge runs as its own process. It writes the controller's current buttons and
stick positions into one small file that both processes map into memory, and the
control panel's Tester reads it about 30 times a second. Each write replaces the
last, so the file never grows past 28 bytes. Pure standard library.

    writer = livestate.Writer(path)                  # in the bridge
    writer.publish({"A", "ZR"}, lx, ly, rx, ry)      # sticks -1.0 .. 1.0

    reader = livestate.Reader(path)                  # in the control panel
    reader.read()   # {"buttons": frozenset, "lx": ..} or None when nothing is fresh
"""
import mmap
import os
import struct
import time

# every button on the controller, in the order of their bits in the file
BUTTONS = ("A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT",
           "L", "R", "ZL", "ZR", "MINUS", "PLUS", "L3", "R3",
           "HOME", "CAPTURE", "C", "GL", "GR")
_BIT = {name: 1 << i for i, name in enumerate(BUTTONS)}

MAGIC = b"S2P1"
_FORMAT = "<4sIIhhhhd"          # magic, write count, buttons, lx, ly, rx, ry, time written
SIZE = struct.calcsize(_FORMAT)
STALE_AFTER = 0.5               # seconds without a write before the picture goes neutral
FILE_NAME = "live-state.bin"


def _axis(value):
    value = -1.0 if value < -1.0 else 1.0 if value > 1.0 else value
    return int(round(value * 32767))


class Writer:
    """The bridge's side. Raises OSError if the file can't be opened or mapped."""

    def __init__(self, path):
        try:
            big_enough = os.path.getsize(path) >= SIZE
        except OSError:
            big_enough = False
        if not big_enough:                       # running without the control panel
            with open(path, "wb") as f:
                f.write(bytes(SIZE))
        self._file = open(path, "r+b")
        try:
            self._map = mmap.mmap(self._file.fileno(), SIZE)
        except Exception:
            self._file.close()
            raise
        self._count = 0

    def publish(self, buttons, lx, ly, rx, ry):
        mask = 0
        for name in buttons:
            mask |= _BIT.get(name, 0)
        self._count = (self._count + 1) & 0xFFFFFFFF
        struct.pack_into(_FORMAT, self._map, 0, MAGIC, self._count, mask,
                         _axis(lx), _axis(ly), _axis(rx), _axis(ry), time.time())

    def clear(self):
        """The controller went away: stop showing its last state."""
        self._map[:SIZE] = bytes(SIZE)

    def close(self):
        for thing in (self._map, self._file):
            try:
                thing.close()
            except Exception:
                pass


class Reader:
    """The control panel's side. Creates the file. Raises OSError if that fails."""

    def __init__(self, path):
        self.path = path
        try:
            right_size = os.path.getsize(path) == SIZE
        except OSError:
            right_size = False
        if not right_size:        # (an old file is reused: Windows won't shrink a mapped file)
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as f:
                f.write(bytes(SIZE))
        self._file = open(path, "rb")
        try:
            self._map = mmap.mmap(self._file.fileno(), SIZE, access=mmap.ACCESS_READ)
        except Exception:
            self._file.close()
            raise

    def read(self, now=None):
        """The controller's state, or None if the bridge hasn't written one lately."""
        raw = self._map[:SIZE]
        for _ in range(3):                       # a write may land halfway through a read
            again = self._map[:SIZE]
            if again == raw:
                break
            raw = again
        magic, _count, mask, lx, ly, rx, ry, written = struct.unpack(_FORMAT, raw)
        age = (time.time() if now is None else now) - written
        if magic != MAGIC or not 0.0 <= age + 0.25 < STALE_AFTER + 0.25:
            return None
        return {"buttons": frozenset(name for name, bit in _BIT.items() if mask & bit),
                "lx": lx / 32767.0, "ly": ly / 32767.0,
                "rx": rx / 32767.0, "ry": ry / 32767.0}

    def close(self):
        for thing in (self._map, self._file):
            try:
                thing.close()
            except Exception:
                pass
