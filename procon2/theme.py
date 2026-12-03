#!/usr/bin/env python3
r"""
theme.py -- the control panel's look: colours, fonts and a custom ttk theme.

Everything is drawn at runtime with a tiny pure-Python anti-aliased rasteriser
(rounded rectangles, circles and line strokes -> PNG -> tk.PhotoImage), so the
app gets rounded cards, pill buttons, toggle switches and crisp icons at any
display scale with NO third-party packages. The only image files are the app logo
(procon2/assets, made from the artwork by tools/make_icons.py).

    theme = Theme(root, "dark", scale)     # builds shapes + ttk styles
    theme.c["accent"], theme.font("title"), theme.px(12)
    theme.on("dot_green", "card")          # that shape, flattened onto the card colour

Images are flattened onto the colour they sit on (so they are fully opaque) wherever
that colour is known, because Tk draws opaque images far faster than soft-alpha ones.
"""
import base64
import itertools
import math
import os
import re
import struct
import zlib

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------
PALETTES = {
    "dark": {
        "bg": "#0f1216", "side": "#0a0c10", "card": "#171b22", "card_border": "#252b35",
        "inset": "#0e1116", "inset_border": "#1f252e",
        "text": "#e9ecf1", "muted": "#9aa4b5", "faint": "#6b7587",
        "accent": "#4f8cff", "accent_hover": "#6b9fff", "accent_press": "#3e77e3",
        "on_accent": "#ffffff", "accent_soft": "#182742",
        "control": "#222933", "control_hover": "#2b3340", "control_press": "#1c222b",
        "control_border": "#353e4c",
        "success": "#3fb950", "warning": "#e3b341", "danger": "#f85149",
        "warning_soft": "#2e2710", "danger_soft": "#311719", "success_soft": "#12281a",
        "nav_sel": "#1a2230", "nav_hover": "#12161d",
        "switch_off": "#2a323e", "knob_off": "#9aa4b5",
        "scroll": "#2f3743", "scroll_hover": "#414b5a",
        "log_text": "#cdd6e3",
    },
    "light": {
        "bg": "#f3f5f8", "side": "#e8ebf1", "card": "#ffffff", "card_border": "#dce1e9",
        "inset": "#f5f6f9", "inset_border": "#e3e7ee",
        "text": "#1a1f29", "muted": "#5a6475", "faint": "#8791a3",
        "accent": "#2f6fed", "accent_hover": "#4a84f3", "accent_press": "#245bcb",
        "on_accent": "#ffffff", "accent_soft": "#e4edfd",
        "control": "#f5f6f9", "control_hover": "#eceff4", "control_press": "#e1e5ec",
        "control_border": "#cdd4de",
        "success": "#1a7f37", "warning": "#9a6700", "danger": "#cf222e",
        "warning_soft": "#fff6d9", "danger_soft": "#ffe9e9", "success_soft": "#e2f5e7",
        "nav_sel": "#ffffff", "nav_hover": "#dde2ea",
        "switch_off": "#d3d9e2", "knob_off": "#ffffff",
        "scroll": "#c5ccd7", "scroll_hover": "#a9b2c0",
        "log_text": "#2a313d",
    },
}


def hex_rgb(color):
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(a, b, t):
    """Blend hex colours: t=0 -> a, t=1 -> b."""
    ra, ga, ba = hex_rgb(a)
    rb, gb, bb = hex_rgb(b)
    return "#%02x%02x%02x" % (round(ra + (rb - ra) * t), round(ga + (gb - ga) * t),
                              round(ba + (bb - ba) * t))


def system_mode():
    """'dark' or 'light' from the Windows "app mode" setting (dark if unknown)."""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            winreg.CloseKey(key)
        return "light" if value else "dark"
    except Exception:
        return "dark"


def resolve_mode(setting):
    return setting if setting in ("dark", "light") else system_mode()


# ---------------------------------------------------------------------------
# A tiny anti-aliased rasteriser (signed-distance shapes -> RGBA -> PNG)
# ---------------------------------------------------------------------------
def sd_round_rect(x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    hx, hy = (x1 - x0) / 2.0 - r, (y1 - y0) / 2.0 - r

    def sdf(px, py):
        dx, dy = abs(px - cx) - hx, abs(py - cy) - hy
        ox, oy = (dx if dx > 0 else 0.0), (dy if dy > 0 else 0.0)
        return math.sqrt(ox * ox + oy * oy) + min(max(dx, dy), 0.0) - r
    return sdf


def sd_circle(cx, cy, r):
    def sdf(px, py):
        return math.hypot(px - cx, py - cy) - r
    return sdf


def sd_segment(x1, y1, x2, y2, half_width):
    dx, dy = x2 - x1, y2 - y1
    len2 = dx * dx + dy * dy

    def sdf(px, py):
        if len2 == 0:
            return math.hypot(px - x1, py - y1) - half_width
        t = ((px - x1) * dx + (py - y1) * dy) / len2
        t = 0.0 if t < 0 else 1.0 if t > 1 else t
        return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)) - half_width
    return sdf


def sd_outline(sdf, width):
    """The band of `width` just inside a shape's edge."""
    def out(px, py):
        d = sdf(px, py)
        return max(d, -d - width)
    return out


def sd_convex(points):
    """A convex polygon (corners in either order). Exact inside and along the edges,
    which is all a small glyph needs."""
    area = sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]))
    sign = 1.0 if area > 0 else -1.0
    edges = []
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        length = math.hypot(bx - ax, by - ay) or 1.0
        edges.append((ax, ay, sign * (by - ay) / length, -sign * (bx - ax) / length))

    def sdf(px, py):
        return max((px - ax) * nx + (py - ay) * ny for ax, ay, nx, ny in edges)
    return sdf


def _png_file(rows, color_type):
    """PNG bytes from finished rows (color_type 2 = RGB, 6 = RGBA), 8 bits per channel."""
    bpp = 4 if color_type == 6 else 3
    width, height = len(rows[0]) // bpp, len(rows)
    raw = b"".join(b"\x00" + row for row in rows)       # filter byte 0: none

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1))
            + chunk(b"IEND", b""))


def stretch_rows(rows, bpp, width, height):
    """Enlarge a 9-slice image (rows of `bpp`-byte pixels) to at least width x height
    by repeating its middle column and middle row.

    ttk fills the middle of a 9-slice element by TILING the image's centre. Our
    rounded boxes are drawn as small as possible, which leaves a centre only a few
    pixels across: a single card then costs tens of thousands of tiny draws on every
    repaint. A big centre takes a handful. The stretched image draws exactly the same."""
    have = len(rows[0]) // bpp
    if width > have:
        mid = (have // 2) * bpp
        pad = width - have
        rows = [row[:mid] + row[mid:mid + bpp] * pad + row[mid:] for row in rows]
    if height > len(rows):
        mid = len(rows) // 2
        rows = rows[:mid] + [rows[mid]] * (height - len(rows)) + rows[mid:]
    return rows


class Raster:
    """An RGBA canvas you fill with signed-distance shapes, then export as PNG."""

    def __init__(self, width, height):
        self.w, self.h = max(1, int(width)), max(1, int(height))
        self.buf = [0.0] * (self.w * self.h * 4)     # straight (non-premultiplied) RGBA 0..1

    @classmethod
    def from_rgba(cls, width, height, data):
        """A Raster holding existing pixels (RGBA bytes, row by row)."""
        ras = cls(width, height)
        ras.buf = [v / 255.0 for v in data[:ras.w * ras.h * 4]]
        return ras

    def fill(self, sdf, color, alpha=1.0, box=None, inside=None):
        """Paint a signed-distance shape. `inside(py)` may name, for the pixel row centred
        on py, the run of pixels (first, end) that the shape covers completely: those are
        filled in one go and only the pixels around them are worked out one by one."""
        r, g, b = (v / 255.0 for v in hex_rgb(color))
        x0, y0, x1, y1 = box or (0, 0, self.w, self.h)
        x0, y0 = max(0, int(math.floor(x0))), max(0, int(math.floor(y0)))
        x1, y1 = min(self.w, int(math.ceil(x1))), min(self.h, int(math.ceil(y1)))
        buf, w = self.buf, self.w
        if inside is None or alpha < 1.0:
            runs = ((y, ((x0, x1),)) for y in range(y0, y1))
        else:
            solid = [r, g, b, 1.0]
            runs = []
            for y in range(y0, y1):
                first, end = inside(y + 0.5)
                first, end = max(x0, first), min(x1, end)
                if end > first:
                    buf[(y * w + first) * 4:(y * w + end) * 4] = solid * (end - first)
                    runs.append((y, ((x0, first), (end, x1))))
                else:
                    runs.append((y, ((x0, x1),)))
        for y, spans in runs:
            py = y + 0.5
            for xa, xb in spans:
                i = (y * w + xa) * 4
                for x in range(xa, xb):
                    cov = 0.5 - sdf(x + 0.5, py)
                    if cov > 0.0:
                        sa = (1.0 if cov > 1.0 else cov) * alpha
                        da = buf[i + 3]
                        oa = sa + da * (1.0 - sa)
                        if oa > 0.0:
                            k = da * (1.0 - sa)
                            buf[i] = (r * sa + buf[i] * k) / oa
                            buf[i + 1] = (g * sa + buf[i + 1] * k) / oa
                            buf[i + 2] = (b * sa + buf[i + 2] * k) / oa
                            buf[i + 3] = oa
                    i += 4
        return self

    # -- convenience shapes ---------------------------------------------------
    def round_rect(self, x0, y0, x1, y1, r, color, alpha=1.0):
        r = max(0.0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
        # completely covered pixels: centres inside the box drawn half a pixel smaller
        top, bottom, rr = y0 + 0.5, y1 - 0.5, max(0.0, r - 0.5)

        def inside(py):
            if py < top or py > bottom:
                return 0, 0
            t = max(top + rr - py, py - (bottom - rr), 0.0)      # how far into a corner
            cut = rr - math.sqrt(max(0.0, rr * rr - t * t))
            return int(math.ceil(x0 + cut + 1e-9)), int(math.floor(x1 - cut - 1e-9))
        return self.fill(sd_round_rect(x0, y0, x1, y1, r), color, alpha, (x0, y0, x1, y1), inside)

    def round_rect_outline(self, x0, y0, x1, y1, r, width, color, alpha=1.0):
        r = max(0.0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
        return self.fill(sd_outline(sd_round_rect(x0, y0, x1, y1, r), width), color, alpha,
                         (x0, y0, x1, y1))

    def circle(self, cx, cy, r, color, alpha=1.0):
        rr = r - 0.5                                 # centres this close are fully covered

        def inside(py):
            dy = abs(py - cy)
            if dy >= rr:
                return 0, 0
            half = math.sqrt(rr * rr - dy * dy)
            return (int(math.ceil(cx - half - 0.5 + 1e-9)),
                    int(math.floor(cx + half - 0.5 - 1e-9)) + 1)
        return self.fill(sd_circle(cx, cy, r), color, alpha,
                         (cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), inside)

    def circle_outline(self, cx, cy, r, width, color, alpha=1.0):
        return self.fill(sd_outline(sd_circle(cx, cy, r), width), color, alpha,
                         (cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1))

    def line(self, x1, y1, x2, y2, width, color, alpha=1.0):
        hw = width / 2.0
        return self.fill(sd_segment(x1, y1, x2, y2, hw), color, alpha,
                         (min(x1, x2) - hw - 1, min(y1, y2) - hw - 1,
                          max(x1, x2) + hw + 1, max(y1, y2) + hw + 1))

    def polyline(self, points, width, color, alpha=1.0):
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            self.line(ax, ay, bx, by, width, color, alpha)
        return self

    def convex(self, points, color, alpha=1.0):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return self.fill(sd_convex(points), color, alpha,
                         (min(xs) - 1, min(ys) - 1, max(xs) + 1, max(ys) + 1))

    # -- export ---------------------------------------------------------------
    def png(self, backdrop=None, stretch=None):
        """PNG bytes. With a backdrop colour the image is flattened onto it and written
        fully opaque (RGB) -- opaque images take Tk's fast drawing path, while images
        with soft alpha make it read the screen back for every draw.

        stretch=(width, height) enlarges a 9-slice image by repeating its middle column
        and row (see stretch_rows)."""
        rows = []
        buf, w = self.buf, self.w
        if backdrop is None:
            for y in range(self.h):
                row = buf[y * w * 4:(y + 1) * w * 4]
                rows.append(bytes(min(255, max(0, int(v * 255.0 + 0.5))) for v in row))
            color_type, bpp = 6, 4
        else:
            # This runs for every pixel of every image at startup, so the two common
            # cases (untouched pixel, fully covered pixel) skip the blending maths.
            back = bytes(hex_rgb(backdrop))
            br, bg, bb = (v / 255.0 for v in back)
            for y in range(self.h):
                raw = bytearray()
                i = y * w * 4
                for _x in range(w):
                    a = buf[i + 3]
                    if a <= 0.0:
                        raw += back
                    elif a >= 1.0:
                        raw.append(int(buf[i] * 255.0 + 0.5))
                        raw.append(int(buf[i + 1] * 255.0 + 0.5))
                        raw.append(int(buf[i + 2] * 255.0 + 0.5))
                    else:
                        k = 1.0 - a
                        raw.append(int((buf[i] * a + br * k) * 255.0 + 0.5))
                        raw.append(int((buf[i + 1] * a + bg * k) * 255.0 + 0.5))
                        raw.append(int((buf[i + 2] * a + bb * k) * 255.0 + 0.5))
                    i += 4
                rows.append(bytes(raw))
            color_type, bpp = 2, 3
        if stretch:
            rows = stretch_rows(rows, bpp, *stretch)
        return _png_file(rows, color_type)

    def stamp(self, other, ox, oy):
        """Composite another Raster onto this one at (ox, oy)."""
        for y in range(other.h):
            for x in range(other.w):
                j = (y * other.w + x) * 4
                sa = other.buf[j + 3]
                if sa <= 0.0 or not (0 <= x + ox < self.w and 0 <= y + oy < self.h):
                    continue
                i = ((y + oy) * self.w + x + ox) * 4
                da = self.buf[i + 3]
                oa = sa + da * (1.0 - sa)
                k = da * (1.0 - sa)
                for ch in range(3):
                    self.buf[i + ch] = (other.buf[j + ch] * sa + self.buf[i + ch] * k) / oa
                self.buf[i + 3] = oa
        return self


# ---------------------------------------------------------------------------
# Big smooth shapes (the tester's controller body)
# ---------------------------------------------------------------------------
def smooth_closed(points, steps=8):
    """A closed curve through `points` (Catmull-Rom), as a polygon with `steps` corners
    per stretch. Points in a straight line stay a straight line."""
    n = len(points)
    out = []
    for i in range(n):
        (x0, y0), (x1, y1) = points[i - 1], points[i]
        (x2, y2), (x3, y3) = points[(i + 1) % n], points[(i + 2) % n]
        for k in range(steps):
            t = k / steps
            t2, t3 = t * t, t * t * t
            out.append((
                0.5 * (2 * x1 + (x2 - x0) * t + (2 * x0 - 5 * x1 + 4 * x2 - x3) * t2
                       + (3 * x1 - x0 - 3 * x2 + x3) * t3),
                0.5 * (2 * y1 + (y2 - y0) * t + (2 * y0 - 5 * y1 + 4 * y2 - y3) * t2
                       + (3 * y1 - y0 - 3 * y2 + y3) * t3)))
    return out


def inset_polygon(points, distance):
    """The polygon moved inwards by `distance` all round (for smooth outlines)."""
    n = len(points)
    area = sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]))
    sign = 1.0 if area > 0 else -1.0
    out = []
    for i in range(n):
        (ax, ay), (bx, by), (cx, cy) = points[i - 1], points[i], points[(i + 1) % n]
        dx, dy = cx - ax, cy - ay               # direction of travel through this corner
        length = math.hypot(dx, dy) or 1.0
        out.append((bx - sign * dy / length * distance, by + sign * dx / length * distance))
    return out


_SUB, _UNIT = 15, 17         # 15 sample lines per pixel row; 15 * 17 = 255 = fully covered
_FULL = re.compile(b"\xff+")
_PART = re.compile(b"[\x01-\xfe]+")


def polygon_coverage(points, width, height):
    """How much of each pixel a polygon covers: one row of bytes (0..255) per pixel row,
    or None for a row it does not touch. Edges come out anti-aliased."""
    lines = height * _SUB
    crossings = [None] * lines
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        if y0 == y1:
            continue
        if y0 > y1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        first = max(0, int(math.ceil(y0 * _SUB - 0.5)))
        last = min(lines, int(math.ceil(y1 * _SUB - 0.5)))
        slope = (x1 - x0) / (y1 - y0)
        for k in range(first, last):
            x = x0 + ((k + 0.5) / _SUB - y0) * slope
            if crossings[k] is None:
                crossings[k] = [x]
            else:
                crossings[k].append(x)
    rows = []
    limit = float(width)
    for y in range(height):
        acc = None
        for k in range(y * _SUB, (y + 1) * _SUB):
            xs = crossings[k]
            if xs is None:
                continue
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                xa, xb = xs[i], xs[i + 1]
                xa = 0.0 if xa < 0.0 else limit if xa > limit else xa
                xb = 0.0 if xb < 0.0 else limit if xb > limit else xb
                if xb <= xa:
                    continue
                if acc is None:
                    acc = [0] * (width + 2)
                ia = int(xa)
                fa = int((xa - ia) * _UNIT + 0.5)
                acc[ia] += _UNIT - fa
                acc[ia + 1] += fa
                ib = int(xb)
                fb = int((xb - ib) * _UNIT + 0.5)
                acc[ib] -= _UNIT - fb
                acc[ib + 1] -= fb
        rows.append(None if acc is None else bytes(itertools.accumulate(acc))[:width])
    return rows


class Outline:
    """A large filled shape, drawn straight to an opaque image.

    Raster keeps four numbers per pixel and visits every pixel in Python: fine for a
    button, far too slow for a shape half the size of the window. Here only the pixels
    on an edge are worked out one by one; the rest is filled in runs."""

    def __init__(self, width, height):
        self.w, self.h = max(1, int(width)), max(1, int(height))
        self.layers = []                    # (coverage rows, rgb bytes), bottom layer first

    def polygon(self, points, color):
        self.layers.append((polygon_coverage(points, self.w, self.h), bytes(hex_rgb(color))))
        return self

    def rows(self, backdrop):
        """The finished image as RGB rows, on the backdrop colour."""
        back = bytes(hex_rgb(backdrop)) * self.w
        out = []
        for y in range(self.h):
            row = None
            for cover, rgb in self.layers:
                line = cover[y]
                if line is None:
                    continue
                if row is None:
                    row = bytearray(back)
                for m in _FULL.finditer(line):
                    a, b = m.span()
                    row[a * 3:b * 3] = rgb * (b - a)
                r, g, bl = rgb
                for m in _PART.finditer(line):
                    for x in range(*m.span()):
                        k = line[x]
                        i = x * 3
                        row[i] = (row[i] * (255 - k) + r * k + 127) // 255
                        row[i + 1] = (row[i + 1] * (255 - k) + g * k + 127) // 255
                        row[i + 2] = (row[i + 2] * (255 - k) + bl * k + 127) // 255
            out.append(back if row is None else bytes(row))
        return out

    def png(self, backdrop=None, stretch=None):
        """PNG bytes, always opaque (so there must be a backdrop colour)."""
        if backdrop is None:
            raise ValueError("an Outline is drawn onto a backdrop colour")
        return _png_file(self.rows(backdrop), 2)


def png_size(data):
    """(width, height) of PNG bytes -- used by the tests."""
    return struct.unpack(">II", data[16:24])


def read_png(data):
    """Decode a PNG into (width, height, RGBA bytes).

    Reads what tools/make_icons.py and ordinary image editors write for small artwork:
    8 bits per channel, RGB or RGBA, not interlaced."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, head = 8, [], None
    while pos + 8 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, pos)
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat.append(body)
        elif tag == b"IEND":
            break
    if head is None:
        raise ValueError("PNG has no header")
    width, height, depth, kind, _compression, _filter, interlace = head
    if depth != 8 or kind not in (2, 6) or interlace:
        raise ValueError("unsupported PNG (need 8-bit RGB or RGBA, not interlaced)")
    bpp = 4 if kind == 6 else 3
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat))
    if len(raw) != (stride + 1) * height:
        raise ValueError("PNG data is the wrong size")
    rows, prev = [], bytes(stride)
    for y in range(height):
        start = y * (stride + 1)
        method = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        if method == 1:                                   # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif method == 2:                                 # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif method == 3:                                 # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif method == 4:                                 # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif method != 0:
            raise ValueError("bad PNG filter")
        prev = bytes(line)
        rows.append(prev)
    pixels = b"".join(rows)
    if bpp == 3:
        rgba = bytearray(b"\xff" * (width * height * 4))
        rgba[0::4], rgba[1::4], rgba[2::4] = pixels[0::3], pixels[1::3], pixels[2::3]
        pixels = bytes(rgba)
    return width, height, pixels


# ---------------------------------------------------------------------------
# The app logo: artwork files, one per display scale (see tools/make_icons.py)
# ---------------------------------------------------------------------------
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_LOGO_FILE = re.compile(r"^logo-(\d+)\.png$")


def logo_sizes(folder=None):
    """The pixel sizes the logo artwork comes in, smallest first."""
    try:
        names = os.listdir(folder or ASSETS)
    except OSError:
        return []
    return sorted(int(m.group(1)) for m in map(_LOGO_FILE.match, names) if m)


def load_logo(size, folder=None):
    """The logo artwork as a Raster: `size` px square, or the largest size we have that
    still fits. None when there is no usable artwork (the caller draws a stand-in)."""
    folder = folder or ASSETS
    sizes = logo_sizes(folder)
    if not sizes:
        return None
    best = max((s for s in sizes if s <= size), default=sizes[0])
    try:
        with open(os.path.join(folder, f"logo-{best}.png"), "rb") as f:
            width, height, pixels = read_png(f.read())
    except (OSError, ValueError, zlib.error, struct.error):
        return None
    return Raster.from_rgba(width, height, pixels)


# ---------------------------------------------------------------------------
# Icons: stroke drawings on a 20x20 design grid
# ---------------------------------------------------------------------------
# Each icon is a list of primitives:
#   ("l", x1, y1, x2, y2)          line
#   ("p", [(x, y), ...])           polyline
#   ("c", cx, cy, r)               circle outline
#   ("d", cx, cy, r)               filled dot
#   ("r", x0, y0, x1, y1, radius)  rounded-rectangle outline
ICONS = {
    "home": [("p", [(3, 9.5), (10, 3.5), (17, 9.5)]),
             ("p", [(5, 8.5), (5, 16.5), (15, 16.5), (15, 8.5)])],
    "gamepad": [("r", 2, 5.5, 18, 14.5, 4.5), ("l", 5.2, 10, 8.2, 10), ("l", 6.7, 8.5, 6.7, 11.5),
                ("d", 12.6, 11.1, 0.95), ("d", 14.8, 8.9, 0.95)],
    "pulse": [("p", [(2, 10), (6, 10), (8.2, 4.5), (11.8, 15.5), (14, 10), (18, 10)])],
    "list": [("l", 7, 5, 17, 5), ("l", 7, 10, 17, 10), ("l", 7, 15, 17, 15),
             ("d", 3.5, 5, 1.0), ("d", 3.5, 10, 1.0), ("d", 3.5, 15, 1.0)],
    "sliders": [("l", 3, 6, 9.5, 6), ("l", 14, 6, 17, 6), ("c", 11.8, 6, 2.2),
                ("l", 3, 14, 6, 14), ("l", 10.5, 14, 17, 14), ("c", 8.2, 14, 2.2)],
    "info": [("c", 10, 10, 7.5), ("d", 10, 6.6, 1.0), ("l", 10, 9.6, 10, 14)],
    "check": [("p", [(4.5, 10.5), (8.5, 14.5), (15.5, 6)])],
    "warning": [("p", [(10, 3), (18, 16.5), (2, 16.5), (10, 3)]), ("l", 10, 8, 10, 12),
                ("d", 10, 14.3, 0.9)],
    "chevron_down": [("p", [(5.5, 8), (10, 12.5), (14.5, 8)])],
    "copy": [("r", 7, 7, 16.5, 16.5, 2), ("p", [(13, 4.5), (13, 3.5), (3.5, 3.5), (3.5, 13), (4.5, 13)])],
    "save": [("p", [(10, 3.5), (10, 12.5)]), ("p", [(6.5, 9.5), (10, 13), (13.5, 9.5)]),
             ("p", [(3.5, 13), (3.5, 16.5), (16.5, 16.5), (16.5, 13)])],
    "trash": [("l", 4, 6, 16, 6), ("p", [(8, 6), (8, 3.5), (12, 3.5), (12, 6)]),
              ("p", [(5.5, 6), (6.5, 16.5), (13.5, 16.5), (14.5, 6)])],
    "refresh": [("p", [(16, 10), (15.2, 13.2), (12.9, 15.5), (10, 16.3), (7, 15.5), (4.8, 13.2),
                       (4, 10), (4.8, 6.8), (7, 4.5), (10, 3.7), (12.9, 4.5), (15, 6.5)]),
                ("p", [(15.5, 3), (15.2, 6.7), (11.6, 6.4)])],
    "external": [("p", [(8.5, 5), (4, 5), (4, 16), (15, 16), (15, 11.5)]),
                 ("l", 9.5, 10.5, 16.5, 3.5), ("p", [(11.5, 3.5), (16.5, 3.5), (16.5, 8.5)])],
    "usb": [("l", 10, 3, 10, 14), ("p", [(7.5, 5.5), (10, 3), (12.5, 5.5)]), ("d", 10, 16, 1.6),
            ("p", [(10, 11), (6, 9), (6, 7)]), ("p", [(10, 12.5), (14, 10.5), (14, 8.5)])],
    "bluetooth": [("p", [(5.5, 6.5), (14, 13.5), (10, 17), (10, 3), (14, 6.5), (5.5, 13.5)])],
    "play": [("p", [(6.5, 4), (15.5, 10), (6.5, 16), (6.5, 4)])],
    "stop": [("r", 5, 5, 15, 15, 2)],
}


def draw_icon(name, size, color, stroke=1.6):
    """Rasterise ICONS[name] into a size x size Raster."""
    k = size / 20.0
    w = max(1.0, stroke * k)
    ras = Raster(size, size)
    for prim in ICONS[name]:
        kind = prim[0]
        if kind == "l":
            ras.line(prim[1] * k, prim[2] * k, prim[3] * k, prim[4] * k, w, color)
        elif kind == "p":
            ras.polyline([(x * k, y * k) for x, y in prim[1]], w, color)
        elif kind == "c":
            ras.circle_outline(prim[1] * k, prim[2] * k, prim[3] * k + w / 2.0, w, color)
        elif kind == "d":
            ras.circle(prim[1] * k, prim[2] * k, prim[3] * k * 1.15, color)
        elif kind == "r":
            ras.round_rect_outline(prim[1] * k - w / 2.0, prim[2] * k - w / 2.0,
                                   prim[3] * k + w / 2.0, prim[4] * k + w / 2.0,
                                   prim[5] * k + w / 2.0, w, color)
    return ras


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------
_UI_FONTS = ("Segoe UI", "Inter", "Helvetica Neue", "DejaVu Sans")
_UI_BOLD_FONTS = ("Segoe UI Semibold", "Inter SemiBold", "Inter", "DejaVu Sans")
_MONO_FONTS = ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "Courier New")

# kind -> (design pixel size, bold?)
# Sizes (design px) the 9-slice boxes are enlarged to when they become images; see
# stretch_rows(). Big enough that a control is one or two draws and a card a handful.
CONTROL_GROW = (128, 48)
PANEL_GROW = (256, 256)

_FONT_KINDS = {
    "title": (22, True), "heading": (15, True), "subheading": (13, True),
    "body": (13, False), "bold": (13, True), "small": (12, False), "tiny": (11, False),
    "caps": (10, True), "big": (20, True), "huge": (26, True), "mono": (12, False),
    "button": (13, True), "nav": (13, False),
}


def _pick(families, wanted):
    lowered = {f.lower(): f for f in families}
    for name in wanted:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return wanted[-1]


# ---------------------------------------------------------------------------
# The theme
# ---------------------------------------------------------------------------
def get_theme(root, mode, scale):
    """The Theme for (mode, scale), built once per Tk root, and made current."""
    cache = root.__dict__.setdefault("_s2pro_themes", {})   # dies with the root
    key = (mode, round(scale, 3))
    theme = cache.get(key)
    if theme is None:
        theme = cache[key] = Theme(root, mode, scale)
    theme.use()
    return theme


def forget(root):
    """Drop the themes cached for a root that is about to be destroyed."""
    root.__dict__.pop("_s2pro_themes", None)


class _Shapes(dict):
    """name -> a drawn shape. A shape can instead be registered in `later` as a function;
    it is then drawn the first time something asks for it."""

    def __init__(self):
        super().__init__()
        self.later = {}

    def __missing__(self, name):
        shape = self[name] = self.later.pop(name)()
        return shape


class Theme:
    SURFACES = ("bg", "card", "side", "inset")
    SOFT = ("accent_soft", "warning_soft", "danger_soft", "success_soft")

    # button kind -> (image prefix, text colour, disabled text colour, font, padding)
    BUTTONS = {
        "Plain": ("btn", "text", "faint", "button", (14, 7)),
        "Accent": ("accent", "on_accent", "on_accent_dim", "button", (14, 7)),
        "Danger": ("danger", "on_accent", "on_accent_dim", "button", (14, 7)),
        "Ghost": ("ghost", "muted", "faint", "small", (10, 6)),
        "Hero": ("accent", "on_accent", "on_accent_dim", "button", (22, 11)),
        "HeroStop": ("btn", "text", "faint", "button", (22, 11)),
    }
    # the colour inside a button in each state (None = whatever it sits on); icons
    # placed on a button are flattened onto these
    BUTTON_FILLS = {
        "btn": ("control", "control_hover", "control_press", "control_disabled"),
        "accent": ("accent", "accent_hover", "accent_press", "accent_disabled"),
        "danger": ("danger", "danger_hover", "danger_press", "accent_disabled"),
        "ghost": (None, "control_hover", "control_press", None),
    }
    # which surfaces each button kind is used on
    BUTTON_SURFACES = {
        "Plain": ("card", "bg"), "Accent": ("card",) + SOFT, "Danger": ("card",),
        "Ghost": ("card",) + SOFT, "Hero": ("card",), "HeroStop": ("card",),
    }

    def __init__(self, root, mode, scale=1.0):
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import ttk
        self._tk, self._ttk = tk, ttk
        self.root = root
        self.mode = mode if mode in PALETTES else "dark"
        c = self.c = dict(PALETTES[self.mode])
        c["control_disabled"] = mix(c["control"], c["card"], 0.5)
        c["accent_disabled"] = mix(c["accent"], c["card"], 0.6)
        c["danger_hover"] = mix(c["danger"], "#ffffff", 0.12)
        c["danger_press"] = mix(c["danger"], "#000000", 0.12)
        c["on_accent_dim"] = mix(c["on_accent"], c["accent"], 0.4)
        c["tester_body"] = mix(c["card"], c["inset"], 0.6)
        c["tester_edge"] = mix(c["card_border"], c["control_border"], 0.7)
        self.s = max(0.75, float(scale))
        self.ras = _Shapes()      # name -> Raster (the source shapes)
        self.stretch = {}         # name -> (width, height) a 9-slice shape is enlarged to
        self._photos = {}         # (name, backdrop colour or None) -> PhotoImage
        self.name = f"s2pro-{self.mode}-{round(self.s * 100)}"

        families = tkfont.families(root)
        self._ui = _pick(families, _UI_FONTS)
        self._ui_bold = _pick(families, _UI_BOLD_FONTS)
        self._bold_is_family = "semi" in self._ui_bold.lower()
        self._mono = _pick(families, _MONO_FONTS)

        self._build_shapes()
        self._build_styles()

    # -- helpers --------------------------------------------------------------
    def px(self, n):
        """Design pixels -> device pixels."""
        return int(round(n * self.s))

    def font(self, kind="body"):
        size, bold = _FONT_KINDS[kind]
        px = -max(8, int(round(size * self.s)))
        if kind == "mono":
            return (self._mono, px)
        if bold:
            return (self._ui_bold, px) if self._bold_is_family else (self._ui_bold, px, "bold")
        return (self._ui, px)

    def use(self):
        style = self._ttk.Style(self.root)
        style.theme_use(self.name)
        c = self.c
        # classic-widget defaults + the combobox drop-down list
        self.root.configure(background=c["bg"])
        for opt, val in (("*TCombobox*Listbox.background", c["card"]),
                         ("*TCombobox*Listbox.foreground", c["text"]),
                         ("*TCombobox*Listbox.selectBackground", c["accent"]),
                         ("*TCombobox*Listbox.selectForeground", c["on_accent"]),
                         ("*TCombobox*Listbox.font", self.font("body")),
                         ("*TCombobox*Listbox.borderWidth", 0),
                         ("*TCombobox*Listbox.highlightThickness", 0)):
            self.root.option_add(opt, val, 80)

    def on(self, name, backdrop):
        """The shape `name` as an opaque image flattened onto `backdrop` (a palette key
        or a hex colour). Cached, so asking again is free."""
        color = self.c.get(backdrop, backdrop)
        key = (name, color)
        photo = self._photos.get(key)
        if photo is None:
            photo = self._photos[key] = self._tk.PhotoImage(
                master=self.root, data=base64.b64encode(
                    self.ras[name].png(color, stretch=self.stretch.get(name))))
        return photo

    def alpha(self, name):
        """The shape with its soft edges kept (for the few things that move over others)."""
        key = (name, None)
        photo = self._photos.get(key)
        if photo is None:
            photo = self._photos[key] = self._tk.PhotoImage(
                master=self.root, data=base64.b64encode(self.ras[name].png()))
        return photo

    def button_icon(self, icon, kind="Plain", surface="card"):
        """An image spec for an icon on a button: one flattened image per button state."""
        prefix = self.BUTTONS[kind][0]
        normal, hover, press, disabled = (f or surface for f in self.BUTTON_FILLS[prefix])
        base = icon
        for suffix in ("_text", "_on", "_accent"):
            if base.endswith(suffix):
                base = base[:-len(suffix)]
        dim = base + "_dim"
        return (self.on(icon, normal), "disabled", self.on(dim, disabled),
                "pressed", self.on(icon, press), "active", self.on(icon, hover))

    def nav_icon(self, icon):
        """Sidebar icon: muted normally, accent when its page is selected."""
        return (self.on(f"i_{icon}", "side"), "selected", self.on(f"i_{icon}_accent", "nav_sel"),
                "active", self.on(f"i_{icon}_text", "nav_hover"))

    # -- shapes ---------------------------------------------------------------
    def _box(self, key, fill, border=None, radius=8, alpha=1.0, size=None, grow=CONTROL_GROW):
        """A stretchable (9-slice) rounded box. It is drawn small and enlarged to `grow`
        (design px) when it becomes an image, so ttk has a big centre to fill with."""
        r = self.px(radius)
        n = size or (2 * r + self.px(6))
        self.stretch[key] = (self.px(grow[0]), self.px(grow[1]))
        ras = Raster(n, n)
        bw = max(1, self.px(1))
        if border and fill:
            ras.round_rect(0, 0, n, n, r, border, alpha)
            ras.round_rect(bw, bw, n - bw, n - bw, max(0, r - bw), fill, alpha)
        elif border:
            ras.round_rect_outline(0, 0, n, n, r, bw, border, alpha)
        elif fill:
            ras.round_rect(0, 0, n, n, r, fill, alpha)
        self.ras[key] = ras
        return ras

    def _build_shapes(self):
        c, px, ras = self.c, self.px, self.ras

        # cards and banners
        self._box("card", c["card"], c["card_border"], 12, grow=PANEL_GROW)
        self._box("inset", c["inset"], c["inset_border"], 9, grow=PANEL_GROW)
        for kind, tint in (("info", "accent"), ("warning", "warning"), ("danger", "danger"),
                           ("success", "success")):
            soft = c[f"{'accent' if kind == 'info' else kind}_soft"]
            self._box(f"banner_{kind}", soft, mix(soft, c[tint], 0.35), 10, grow=PANEL_GROW)

        # buttons
        border = c["control_border"]
        self._box("btn", c["control"], border, 8)
        self._box("btn_hover", c["control_hover"], border, 8)
        self._box("btn_press", c["control_press"], border, 8)
        self._box("btn_disabled", c["control_disabled"], mix(border, c["card"], 0.5), 8)
        for name in ("accent", "danger"):
            self._box(name, c[name], None, 8)
            self._box(f"{name}_hover", c[f"{name}_hover"], None, 8)
            self._box(f"{name}_press", c[f"{name}_press"], None, 8)
        self._box("accent_disabled", c["accent_disabled"], None, 8)
        self._box("danger_disabled", c["accent_disabled"], None, 8)
        self._box("ghost", None, None, 8)
        self._box("ghost_hover", c["control_hover"], None, 8)
        self._box("ghost_press", c["control_press"], None, 8)
        self._box("ghost_disabled", None, None, 8)

        # segmented control + navigation
        self._box("seg_track", c["inset"], c["inset_border"], 10, grow=PANEL_GROW)
        self._box("seg", None, None, 7)
        self._box("seg_hover", mix(c["inset"], c["control_hover"], 0.7), None, 7)
        self._box("seg_sel", c["accent"], None, 7)
        n = px(8) * 2 + px(22)          # all three nav images share one size (9-slice)
        self._box("nav", None, None, 8, size=n)
        self._box("nav_hover", c["nav_hover"], None, 8, size=n)
        sel = Raster(n, n).round_rect(0, 0, n, n, px(8), c["nav_sel"])
        if self.mode == "light":
            sel = Raster(n, n).round_rect(0, 0, n, n, px(8), c["card_border"])
            sel.round_rect(px(1), px(1), n - px(1), n - px(1), px(7), c["nav_sel"])
        sel.round_rect(0, px(9), px(3), n - px(9), px(1.5), c["accent"])
        ras["nav_sel"] = sel
        self.stretch["nav_sel"] = self.stretch["nav"]

        # combobox field
        self._box("field", c["control"], border, 7)
        self._box("field_hover", c["control_hover"], border, 7)
        self._box("field_focus", c["control"], c["accent"], 7)

        # toggle switch (track 40x22, knob 16)
        w, h = px(40), px(22)
        for key, track, knob in (
                ("switch_off", c["switch_off"], c["knob_off"]),
                ("switch_off_hover", mix(c["switch_off"], c["text"], 0.10), c["knob_off"]),
                ("switch_on", c["accent"], "#ffffff"),
                ("switch_on_hover", c["accent_hover"], "#ffffff"),
                ("switch_disabled", mix(c["switch_off"], c["card"], 0.5),
                 mix(c["knob_off"], c["card"], 0.5))):
            shape = Raster(w, h).round_rect(0, 0, w, h, h / 2.0, track)
            kx = (w - h / 2.0) if "_on" in key else h / 2.0
            shape.circle(kx, h / 2.0, h / 2.0 - px(3), knob)
            ras[key] = shape

        # slider (dead zone)
        tw, th = px(16), px(4)
        ras["trough"] = Raster(tw, th).round_rect(0, 0, tw, th, th / 2.0, c["switch_off"])
        self.stretch["trough"] = (px(CONTROL_GROW[0]), 0)      # sideways only
        k = px(18)
        for key, ring in (("slider", c["accent"]), ("slider_hover", c["accent_hover"]),
                          ("slider_press", c["accent_press"])):
            shape = Raster(k, k).circle(k / 2.0, k / 2.0, k / 2.0, ring)
            shape.circle(k / 2.0, k / 2.0, k / 2.0 - px(4.5), "#ffffff")
            ras[key] = shape

        # scrollbar thumb (vertical pill)
        sw, sh = px(8), px(24)
        for key, col in (("thumb", c["scroll"]), ("thumb_hover", c["scroll_hover"])):
            ras[key] = Raster(sw, sh).round_rect(px(1), 0, sw - px(1), sh, px(3), col)

        # status dots and the big status orb
        d = px(10)
        for key, col in (("dot_gray", c["faint"]), ("dot_green", c["success"]),
                         ("dot_amber", c["warning"]), ("dot_red", c["danger"]),
                         ("dot_blue", c["accent"])):
            n = d + px(6)
            shape = Raster(n, n).circle(n / 2.0, n / 2.0, d / 2.0 + px(3), col, 0.22)
            ras[key] = shape.circle(n / 2.0, n / 2.0, d / 2.0, col)
        big = px(44)
        for key, col in (("orb_gray", c["faint"]), ("orb_green", c["success"]),
                         ("orb_amber", c["warning"])):
            shape = Raster(big, big).circle(big / 2.0, big / 2.0, big / 2.0, col, 0.16)
            shape.circle(big / 2.0, big / 2.0, big / 2.0 - px(8), col, 0.30)
            ras[key] = shape.circle(big / 2.0, big / 2.0, px(7), col)

        # icons, in the colours they are used in
        size = px(20)
        dim = mix(c["faint"], c["card"], 0.35)
        for name in ICONS:
            ras[f"i_{name}"] = draw_icon(name, size, c["muted"])
            ras[f"i_{name}_text"] = draw_icon(name, size, c["text"])
            ras[f"i_{name}_accent"] = draw_icon(name, size, c["accent"])
            ras[f"i_{name}_dim"] = draw_icon(name, size, dim)
        for name in ("play", "stop", "refresh", "check"):
            ras[f"i_{name}_on"] = draw_icon(name, size, c["on_accent"], 1.9)
        ras["i_warning_amber"] = draw_icon("warning", size, c["warning"], 1.8)
        ras["i_warning_red"] = draw_icon("warning", size, c["danger"], 1.8)
        ras["i_check_green"] = draw_icon("check", size, c["success"], 1.8)
        ras["i_chevron"] = draw_icon("chevron_down", px(14), c["muted"], 2.0)

        # app logo: the artwork in procon2/assets; if it is missing, an accent tile with
        # a white gamepad stands in
        for key, tile, radius, glyph, stroke in (("logo", 36, 10, 24, 1.7),
                                                 ("logo_big", 64, 18, 44, 1.6)):
            n = px(tile)
            art = load_logo(n)
            if art is not None:
                ras[key] = art
                continue
            shape = Raster(n, n).round_rect(0, 0, n, n, px(radius), c["accent"])
            shape.round_rect(0, 0, n, n / 2.0, px(radius), "#ffffff", 0.08)
            icon = draw_icon("gamepad", px(glyph), "#ffffff", stroke)
            ras[key] = shape.stamp(icon, (n - icon.w) // 2, (n - icon.h) // 2)

    # -- ttk styles -----------------------------------------------------------
    def _build_styles(self):
        style = self._ttk.Style(self.root)
        if self.name in style.theme_names():
            return
        style.theme_create(self.name, parent="clam")
        previous = style.theme_use()
        style.theme_use(self.name)
        try:
            self._define_styles(style)
        finally:
            try:
                style.theme_use(previous)
            except Exception:
                pass

    def _slice(self, name, wanted):
        """A 9-slice border that always leaves a stretchable middle in the image."""
        ras = self.ras[name]
        limit = (min(ras.w, ras.h) - 2) // 2
        if isinstance(wanted, tuple):
            left, top, right, bottom = wanted
            return (min(left, (ras.w - 2) // 2), min(top, (ras.h - 2) // 2),
                    min(right, (ras.w - 2) // 2), min(bottom, (ras.h - 2) // 2))
        return max(0, min(wanted, limit))

    def _nine(self, name, wanted):
        """element_create options for a 9-slice image: the border, and a minimum size
        equal to the small drawing (the stretched image must not become the minimum)."""
        ras = self.ras[name]
        return {"border": self._slice(name, wanted), "width": ras.w, "height": ras.h}

    def _define_styles(self, style):
        c, px, on = self.c, self.px, self.on
        el = style.element_create

        style.configure(".", background=c["bg"], foreground=c["text"], font=self.font("body"),
                        borderwidth=0, focuscolor=c["accent"], troughcolor=c["inset"],
                        selectbackground=c["accent"], selectforeground=c["on_accent"],
                        insertcolor=c["text"], fieldbackground=c["control"])

        # frames ---------------------------------------------------------------
        for surf in self.SURFACES:
            style.configure(f"{surf}.TFrame", background=c[surf])
        style.configure("TFrame", background=c["bg"])

        def panel(name, shape, backdrop, border):
            el(f"{name}.bg", "image", on(shape, backdrop), padding=0, sticky="nsew",
               **self._nine(shape, px(border)))
            style.layout(f"{name}.TFrame", [(f"{name}.bg", {"sticky": "nsew"})])
            style.configure(f"{name}.TFrame", background=c[backdrop])

        panel("Card", "card", "bg", 13)
        panel("Inset", "inset", "card", 10)
        panel("SegTrack", "seg_track", "card", 11)
        for kind in ("info", "warning", "danger", "success"):
            panel(f"Banner{kind}", f"banner_{kind}", "bg", 11)

        # buttons: one set of images per (kind, surface it sits on) ------------
        for kind, (prefix, fg, fg_off, font, pad) in self.BUTTONS.items():
            for surf in self.BUTTON_SURFACES[kind]:
                name = f"{surf}.{kind}"
                el(f"{name}.bg", "image", on(prefix, surf),
                   ("disabled", on(f"{prefix}_disabled", surf)),
                   ("pressed", on(f"{prefix}_press", surf)),
                   ("active", on(f"{prefix}_hover", surf)),
                   padding=0, sticky="nsew", **self._nine(prefix, px(9)))
                style.layout(f"{name}.TButton", [
                    (f"{name}.bg", {"sticky": "nsew", "children": [
                        ("Button.padding", {"sticky": "nsew", "children": [
                            ("Button.label", {"sticky": "nsew"})]})]})])
                style.configure(f"{name}.TButton", foreground=c[fg], font=self.font(font),
                                padding=(px(pad[0]), px(pad[1])), anchor="center",
                                background=c[surf])
                style.map(f"{name}.TButton", foreground=[("disabled", c[fg_off])])
        style.layout("TButton", style.layout("card.Plain.TButton"))
        style.configure("TButton", foreground=c["text"], font=self.font("button"),
                        padding=(px(14), px(7)), anchor="center", background=c["card"])

        # toggle switch (always on a card) -------------------------------------
        el("Switch.indicator", "image", on("switch_off", "card"),
           ("disabled", on("switch_disabled", "card")),
           ("selected", "active", on("switch_on_hover", "card")),
           ("selected", on("switch_on", "card")),
           ("active", on("switch_off_hover", "card")), sticky="")
        style.layout("Switch.TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nsew", "children": [
                ("Switch.indicator", {"side": "right", "sticky": ""}),
                ("Checkbutton.label", {"side": "left", "sticky": "w"})]})])
        style.configure("Switch.TCheckbutton", background=c["card"], foreground=c["text"],
                        font=self.font("body"), padding=0)

        # segmented control (inside a SegTrack) --------------------------------
        el("Seg.bg", "image", on("seg", "inset"),
           ("selected", on("seg_sel", "inset")), ("active", on("seg_hover", "inset")),
           padding=0, sticky="nsew", **self._nine("seg", px(8)))
        style.layout("Seg.TRadiobutton", [
            ("Seg.bg", {"sticky": "nsew", "children": [
                ("Radiobutton.padding", {"sticky": "nsew", "children": [
                    ("Radiobutton.label", {"sticky": ""})]})]})])
        style.configure("Seg.TRadiobutton", background=c["inset"], foreground=c["muted"],
                        font=self.font("bold"), padding=(px(14), px(6)), anchor="center")
        style.map("Seg.TRadiobutton",
                  foreground=[("selected", c["on_accent"]), ("active", c["text"])])

        # sidebar navigation ---------------------------------------------------
        el("Nav.bg", "image", on("nav", "side"),
           ("selected", on("nav_sel", "side")), ("active", on("nav_hover", "side")),
           padding=0, sticky="nsew", **self._nine("nav", (px(10), px(12), px(10), px(12))))
        style.layout("Nav.TRadiobutton", [
            ("Nav.bg", {"sticky": "nsew", "children": [
                ("Radiobutton.padding", {"sticky": "nsew", "children": [
                    ("Radiobutton.label", {"sticky": "w"})]})]})])
        style.configure("Nav.TRadiobutton", background=c["side"], foreground=c["muted"],
                        font=self.font("nav"), padding=(px(12), px(9)), anchor="w")
        style.map("Nav.TRadiobutton",
                  foreground=[("selected", c["text"]), ("active", c["text"])],
                  font=[("selected", self.font("bold"))])

        # combobox (always on a card) ------------------------------------------
        el("Field.bg", "image", on("field", "card"),
           ("focus", on("field_focus", "card")), ("active", on("field_hover", "card")),
           padding=0, sticky="nsew", **self._nine("field", px(8)))
        el("Field.arrow", "image", on("i_chevron", "control"),
           ("focus", on("i_chevron", "control")), ("active", on("i_chevron", "control_hover")),
           sticky="")
        style.layout("TCombobox", [
            ("Field.bg", {"sticky": "nsew", "children": [
                ("Field.arrow", {"side": "right", "sticky": ""}),
                ("Combobox.padding", {"sticky": "nsew", "children": [
                    ("Combobox.textarea", {"sticky": "nsew"})]})]})])
        style.configure("TCombobox", background=c["card"], foreground=c["text"],
                        fieldbackground=c["control"], selectbackground=c["control"],
                        selectforeground=c["text"], padding=(px(9), px(5), px(8), px(5)),
                        arrowsize=px(14))
        style.map("TCombobox",
                  fieldbackground=[("readonly", "focus", c["control"]),
                                   ("readonly", "active", c["control_hover"]),
                                   ("readonly", c["control"])],
                  selectbackground=[("readonly", "focus", c["control"]),
                                    ("readonly", "active", c["control_hover"]),
                                    ("readonly", c["control"])],
                  selectforeground=[("readonly", c["text"])],
                  foreground=[("disabled", c["faint"])])

        # slider (always on a card) --------------------------------------------
        el("Slider.trough", "image", on("trough", "card"),
           padding=0, sticky="ew", **self._nine("trough", (px(6), 0, px(6), 0)))
        el("Slider.slider", "image", on("slider", "card"),
           ("pressed", on("slider_press", "card")), ("active", on("slider_hover", "card")),
           sticky="")
        style.layout("Horizontal.TScale", [
            ("Slider.trough", {"sticky": "ew", "children": [
                ("Slider.slider", {"side": "left", "sticky": ""})]})])
        style.configure("Horizontal.TScale", background=c["card"])

        # scrollbars: a pill on an invisible trough ----------------------------
        for surf in ("bg", "inset"):
            el(f"{surf}Pill.thumb", "image", on("thumb", surf),
               ("active", on("thumb_hover", surf)), ("pressed", on("thumb_hover", surf)),
               border=self._slice("thumb", (0, px(5), 0, px(5))), padding=0, sticky="ns")
            name = f"{surf}.Vertical.TScrollbar"
            style.layout(name, [
                ("Scrollbar.trough", {"sticky": "ns", "children": [
                    (f"{surf}Pill.thumb", {"expand": "1", "sticky": "ns"})]})])
            # every colour the trough could draw with is the surface colour
            style.configure(name, background=c[surf], troughcolor=c[surf], bordercolor=c[surf],
                            lightcolor=c[surf], darkcolor=c[surf], borderwidth=0, relief="flat",
                            arrowsize=0, gripcount=0)
        style.layout("Vertical.TScrollbar", style.layout("bg.Vertical.TScrollbar"))
        style.configure("Vertical.TScrollbar", background=c["bg"], troughcolor=c["bg"],
                        bordercolor=c["bg"], lightcolor=c["bg"], darkcolor=c["bg"],
                        borderwidth=0, relief="flat", arrowsize=0, gripcount=0)

        # separators -----------------------------------------------------------
        style.configure("TSeparator", background=c["card_border"])
