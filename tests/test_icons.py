"""The app's icon and logo artwork: the files exist in every size Windows and the window
ask for, the app reads them without Pillow, and the build ships them."""
import os
import struct
import sys
import tempfile
import unittest
import zlib
from unittest import mock

import _support
import theme

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import make_icons  # noqa: E402

ICO = os.path.join(ROOT, "Switch2ProController.ico")
HAVE_TK = _support.tk_available()


def encode(width, height, pixels, bpp, method):
    """A PNG whose rows all use one filter method (0..4), to exercise the reader."""
    stride = width * bpp
    raw, prev = bytearray(), bytes(stride)
    for y in range(height):
        line = pixels[y * stride:(y + 1) * stride]
        out = bytearray(stride)
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if method == 0:
                guess = 0
            elif method == 1:
                guess = a
            elif method == 2:
                guess = b
            elif method == 3:
                guess = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                guess = a if pa <= pb and pa <= pc else b if pb <= pc else c
            out[i] = (line[i] - guess) & 255
        raw += bytes([method]) + out
        prev = line

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    head = struct.pack(">IIBBBBB", width, height, 8, 6 if bpp == 4 else 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


class ReadPngTests(unittest.TestCase):
    def test_reads_back_what_the_rasteriser_writes(self):
        png = theme.Raster(9, 5).round_rect(0, 0, 9, 5, 0, "#204060").png()
        width, height, pixels = theme.read_png(png)
        self.assertEqual((width, height, len(pixels)), (9, 5, 9 * 5 * 4))
        self.assertEqual(pixels[:4], bytes([0x20, 0x40, 0x60, 255]))

    def test_understands_every_row_filter(self):
        width, height = 7, 6
        rgba = bytes((x * 37 + y * 91 + ch * 53) & 255
                     for y in range(height) for x in range(width) for ch in range(4))
        rgb = bytes(v for i, v in enumerate(rgba) if i % 4 != 3)
        opaque = bytearray(rgba)
        opaque[3::4] = b"\xff" * (width * height)
        for method in range(5):
            with self.subTest(method=method):
                self.assertEqual(theme.read_png(encode(width, height, rgba, 4, method)),
                                 (width, height, rgba))
                self.assertEqual(theme.read_png(encode(width, height, rgb, 3, method)),
                                 (width, height, bytes(opaque)))

    def test_refuses_files_it_cannot_read(self):
        with self.assertRaises(ValueError):
            theme.read_png(b"GIF89a not a png")
        good = encode(2, 2, bytes(16), 4, 0)
        sixteen_bit = good.replace(struct.pack(">IIBB", 2, 2, 8, 6), struct.pack(">IIBB", 2, 2, 16, 6))
        with self.assertRaises(ValueError):
            theme.read_png(sixteen_bit)

    def test_raster_from_pixels_keeps_them(self):
        ras = theme.Raster.from_rgba(2, 1, bytes([255, 0, 0, 255, 0, 0, 255, 0]))
        self.assertEqual(theme.read_png(ras.png())[2], bytes([255, 0, 0, 255, 0, 0, 255, 0]))


class IconFileTests(unittest.TestCase):
    def test_icon_has_every_size_windows_asks_for(self):
        with open(ICO, "rb") as f:
            sizes = make_icons.ico_sizes(f.read())
        self.assertEqual(sorted(sizes), sorted(make_icons.ICO_SIZES))
        for wanted in (16, 20, 24, 32, 48, 256):      # tray, title bar, taskbar, Explorer
            self.assertIn(wanted, sizes)

    def test_icon_layout(self):
        solid = bytes([10, 20, 30, 255])
        data = make_icons.pack_ico([(256, solid * 256 * 256), (16, bytes(4) + solid * 255)])
        self.assertEqual(struct.unpack_from("<HHH", data, 0), (0, 1, 2))
        self.assertEqual(make_icons.ico_sizes(data), [16, 256])
        for index, size in enumerate((16, 256)):
            w, h, _colors, _res, planes, bits, length, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * index)
            self.assertEqual((w, h, planes, bits), (size & 0xFF, size & 0xFF, 1, 32))
            self.assertLessEqual(offset + length, len(data))
            blob = data[offset:offset + length]
            if size == 256:
                self.assertEqual(theme.read_png(blob)[:2], (256, 256))
            else:
                header = struct.unpack_from("<IiiHH", blob, 0)
                self.assertEqual(header, (40, 16, 32, 1, 32))       # height counts the mask too
                self.assertEqual(len(blob), 40 + 16 * 16 * 4 + 16 * 4)
                # stored bottom row first, as BGRA
                self.assertEqual(blob[40:44], bytes([30, 20, 10, 255]))
                # the one transparent pixel (top left) is the first bit of the last mask row
                self.assertEqual(blob[-4], 0x80)

    def test_small_sizes_are_thickened_and_big_ones_left_alone(self):
        self.assertGreater(make_icons.thicken_for(16), make_icons.thicken_for(32))
        self.assertGreater(make_icons.thicken_for(32), make_icons.thicken_for(64))
        self.assertEqual(make_icons.thicken_for(128), 0)

    def test_build_and_installer_use_the_icon_and_ship_the_logo(self):
        with open(os.path.join(ROOT, "build_exe.bat"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("--icon Switch2ProController.ico", script)
        self.assertIn('--add-data "Switch2ProController.ico;."', script)
        self.assertIn('--add-data "procon2/assets;assets"', script)
        with open(os.path.join(ROOT, "installer", "Switch2ProBridge.iss"), encoding="utf-8") as f:
            self.assertIn("SetupIconFile=..\\Switch2ProController.ico", f.read())


class LogoTests(unittest.TestCase):
    def test_there_is_a_logo_for_every_display_scale(self):
        self.assertEqual(theme.logo_sizes(), list(make_icons.LOGO_SIZES))
        for scale in (1.0, 1.25, 1.5, 2.0):
            for base in (36, 64):
                self.assertIn(int(round(base * scale)), theme.logo_sizes())

    def test_every_logo_file_is_a_square_tile_with_clear_corners(self):
        for size in theme.logo_sizes():
            with self.subTest(size=size):
                with open(os.path.join(theme.ASSETS, f"logo-{size}.png"), "rb") as f:
                    width, height, pixels = theme.read_png(f.read())
                self.assertEqual((width, height), (size, size))
                self.assertLess(pixels[3], 16)                              # corner
                middle = (size // 2 * size + size // 2) * 4
                self.assertEqual(pixels[middle + 3], 255)                   # centre

    def test_picks_the_largest_logo_that_fits(self):
        self.assertEqual(theme.load_logo(36).w, 36)
        self.assertEqual(theme.load_logo(40).w, 36)
        self.assertEqual(theme.load_logo(64).w, 64)
        self.assertEqual(theme.load_logo(10000).w, max(theme.logo_sizes()))
        self.assertEqual(theme.load_logo(5).w, min(theme.logo_sizes()))

    def test_missing_or_broken_artwork_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(theme.logo_sizes(empty), [])
            self.assertIsNone(theme.load_logo(36, empty))
            with open(os.path.join(empty, "logo-36.png"), "wb") as f:
                f.write(b"this is not a picture")
            self.assertIsNone(theme.load_logo(36, empty))
        self.assertIsNone(theme.load_logo(36, os.path.join(ROOT, "no-such-folder")))


@unittest.skipUnless(HAVE_TK, "needs tkinter and a display")
class ThemeLogoTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def test_the_window_logo_is_the_artwork(self):
        t = theme.Theme(self.root, "dark", 1.0)
        with open(os.path.join(theme.ASSETS, "logo-36.png"), "rb") as f:
            art = theme.read_png(f.read())[2]
        self.assertEqual((t.ras["logo"].w, t.ras["logo_big"].w), (36, 64))
        self.assertEqual(theme.read_png(t.ras["logo"].png())[2], art)
        t.on("logo", "side")                       # and it becomes an image without trouble

    def test_a_stand_in_logo_is_drawn_when_the_artwork_is_missing(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.object(theme, "ASSETS", empty):
            t = theme.Theme(self.root, "light", 1.0)
        self.assertEqual((t.ras["logo"].w, t.ras["logo_big"].w), (36, 64))
        self.assertGreater(max(t.ras["logo"].buf[3::4]), 0.9)      # something was drawn

    @unittest.skipUnless(os.name == "nt", "window icons from .ico files are a Windows thing")
    def test_windows_accepts_the_icon_file(self):
        self.root.iconbitmap(default=ICO)          # raises TclError if Tk can't read it


if __name__ == "__main__":
    unittest.main()
