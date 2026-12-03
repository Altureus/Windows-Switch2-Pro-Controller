#!/usr/bin/env python3
r"""
make_icons.py -- rebuild the app's icon files from the artwork in assets/app-icon.png.

A developer tool, run by hand when the artwork changes. It needs Pillow
(python -m pip install pillow). The app itself never imports Pillow: it only reads
the files written here.

    python tools/make_icons.py

Writes
  Switch2ProController.ico    the exe, window, taskbar, tray and installer icon
  procon2/assets/logo-N.png   the logo shown inside the window, N pixels square,
                              one per display scale (theme.py picks the one it needs)

The artwork is thin white line work on a dark tile. Scaled straight down to tray size
it turns into a grey smudge, so the small sizes are redrawn from it: below 72 px the
lines are thickened a little, and at 16 and 20 px only the controller's outline is kept.
"""
import os
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARTWORK = os.path.join(ROOT, "assets", "app-icon.png")
ICO = os.path.join(ROOT, "Switch2ProController.ico")
LOGO_DIR = os.path.join(ROOT, "procon2", "assets")

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
# the logo is 36 px in the sidebar and 64 px on the About page, times the display scale
LOGO_SCALES = (0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0)
LOGO_SIZES = tuple(sorted({int(round(base * s)) for base in (36, 64) for s in LOGO_SCALES}))

OUTLINE_ONLY_UP_TO = 20      # px: at and below this, keep just the controller outline
# how far (in artwork pixels) the lines are widened on each side, by output size
THICKEN = ((16, 16), (20, 12), (24, 5), (36, 3), (48, 2), (71, 1))


def thicken_for(size):
    for limit, grow in THICKEN:
        if size <= limit:
            return grow
    return 0


# ---------------------------------------------------------------------------
# File formats (pure Python, so the tests can check them without Pillow)
# ---------------------------------------------------------------------------
def png_bytes(width, height, rgba):
    """An 8-bit RGBA PNG with unfiltered rows: theme.read_png() reads these quickly."""
    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride:(y + 1) * stride] for y in range(height))

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def _bmp_entry(size, rgba):
    """One icon image the classic way: a 32-bit bitmap, bottom row first, plus a mask."""
    stride = size * 4
    rows, mask_rows = [], []
    mask_stride = ((size + 31) // 32) * 4
    for y in range(size - 1, -1, -1):
        row = rgba[y * stride:(y + 1) * stride]
        bgra = bytearray(row)
        bgra[0::4], bgra[2::4] = row[2::4], row[0::4]
        rows.append(bytes(bgra))
        bits = bytearray(mask_stride)
        for x in range(size):
            if row[x * 4 + 3] == 0:
                bits[x >> 3] |= 0x80 >> (x & 7)
        mask_rows.append(bytes(bits))
    pixels, mask = b"".join(rows), b"".join(mask_rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + mask


def pack_ico(images):
    """images: [(size, rgba bytes)] -> the bytes of an .ico file.

    256 px is stored as PNG (what Windows expects for that size); the smaller ones as
    plain bitmaps, which every icon reader understands."""
    images = sorted(images)
    blobs = [png_bytes(size, size, rgba) if size >= 256 else _bmp_entry(size, rgba)
             for size, rgba in images]
    offset = 6 + 16 * len(images)
    out = [struct.pack("<HHH", 0, 1, len(images))]
    for (size, _rgba), blob in zip(images, blobs):
        out.append(struct.pack("<BBBBHHII", size & 0xFF, size & 0xFF, 0, 0, 1, 32,
                               len(blob), offset))
        offset += len(blob)
    return b"".join(out + blobs)


def ico_sizes(data):
    """The image sizes inside an .ico file (0 in the file means 256)."""
    _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind != 1:
        raise ValueError("not an icon file")
    return [struct.unpack_from("<B", data, 6 + 16 * i)[0] or 256 for i in range(count)]


# ---------------------------------------------------------------------------
# Drawing (needs Pillow)
# ---------------------------------------------------------------------------
class Artwork:
    def __init__(self, path=ARTWORK):
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        self._pil = (Image, ImageChops, ImageFilter)
        im = self.image = Image.open(path).convert("RGBA")
        self.alpha = im.getchannel("A")
        # the white line work
        lines = im.convert("L").point(lambda v: 255 if v > 200 else 0)
        self.lines = ImageChops.multiply(lines, self.alpha)
        # the controller's outline: the line that the top edge belongs to
        px = self.lines.load()
        cx = im.width // 2
        seed = next((cx, y) for y in range(im.height // 16, im.height // 2)
                    if px[cx, y] == 255)
        marked = self.lines.copy()
        ImageDraw.floodfill(marked, seed, 128)
        self.outline = marked.point(lambda v: 255 if v == 128 else 0)
        # the tile with the line work painted out (for the outline-only sizes)
        small = im.convert("RGB").resize((256, 256), Image.BOX)
        plain = small.filter(ImageFilter.MinFilter(25)).filter(ImageFilter.GaussianBlur(4))
        plain = plain.resize(im.size, Image.BICUBIC).convert("RGBA")
        cover = self.lines.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(2))
        self.blank = Image.composite(plain, im, cover)

    def render(self, size):
        """The icon at size x size, as RGBA bytes."""
        Image, _ImageChops, ImageFilter = self._pil
        grow = thicken_for(size)
        if size <= OUTLINE_ONLY_UP_TO:
            base, mask = self.blank, self.outline
        else:
            base, mask = self.image, self.lines
        src = base
        if grow:
            mask = mask.filter(ImageFilter.MaxFilter(grow * 2 + 1))
            mask = mask.filter(ImageFilter.GaussianBlur(1.2))
            white = Image.new("RGBA", base.size, (255, 255, 255, 255))
            src = Image.composite(white, base, mask)
        src = src.copy()
        src.putalpha(self.alpha)
        # resize with premultiplied alpha so the transparent corners don't darken the edge
        out = src.convert("RGBa").resize((size, size), Image.LANCZOS).convert("RGBA")
        return out.tobytes()


def main():
    try:
        art = Artwork()
    except ImportError:
        print("This tool needs Pillow:  python -m pip install pillow")
        return 1
    with open(ICO, "wb") as f:
        f.write(pack_ico([(size, art.render(size)) for size in ICO_SIZES]))
    print(f"wrote {os.path.relpath(ICO, ROOT)}  ({', '.join(map(str, ICO_SIZES))} px)")
    os.makedirs(LOGO_DIR, exist_ok=True)
    for name in os.listdir(LOGO_DIR):
        if name.startswith("logo-") and name.endswith(".png"):
            os.remove(os.path.join(LOGO_DIR, name))
    for size in LOGO_SIZES:
        with open(os.path.join(LOGO_DIR, f"logo-{size}.png"), "wb") as f:
            f.write(png_bytes(size, size, art.render(size)))
    print(f"wrote {len(LOGO_SIZES)} logo files to {os.path.relpath(LOGO_DIR, ROOT)}  "
          f"({', '.join(map(str, LOGO_SIZES))} px)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
