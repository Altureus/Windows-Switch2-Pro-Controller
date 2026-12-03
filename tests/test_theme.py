import struct
import unittest
import zlib

import _support  # noqa: F401
import theme


def decode(png):
    """Minimal PNG reader for the files theme.Raster writes -> (w, h, rows of RGBA tuples)."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, chunks = 8, {}
    while pos < len(png):
        (length,), tag = struct.unpack(">I", png[pos:pos + 4]), png[pos + 4:pos + 8]
        body = png[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])
        assert crc == zlib.crc32(tag + body)
        chunks[tag] = chunks.get(tag, b"") + body
        pos += 12 + length
    w, h, depth, ctype = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    assert (depth, ctype) == (8, 6)
    raw = zlib.decompress(chunks[b"IDAT"])
    rows = []
    for y in range(h):
        line = raw[y * (w * 4 + 1):(y + 1) * (w * 4 + 1)]
        assert line[0] == 0
        rows.append([tuple(line[1 + x * 4:5 + x * 4]) for x in range(w)])
    return w, h, rows


class RasterTests(unittest.TestCase):
    def test_png_is_valid_and_sized(self):
        png = theme.Raster(12, 7).round_rect(0, 0, 12, 7, 2, "#112233").png()
        self.assertEqual(theme.png_size(png), (12, 7))
        w, h, rows = decode(png)
        self.assertEqual((w, h), (12, 7))
        self.assertEqual(rows[3][6], (0x11, 0x22, 0x33, 255))

    def test_rounded_corners_are_antialiased(self):
        _, _, rows = decode(theme.Raster(20, 20).round_rect(0, 0, 20, 20, 8, "#ffffff").png())
        self.assertEqual(rows[0][0][3], 0)             # corner pixel is transparent
        self.assertEqual(rows[10][10][3], 255)         # centre is solid
        self.assertTrue(any(0 < px[3] < 255 for px in rows[1]))   # the edge is soft

    def test_layers_composite(self):
        ras = theme.Raster(10, 10).round_rect(0, 0, 10, 10, 0, "#ff0000")
        ras.round_rect(0, 0, 10, 10, 0, "#0000ff", alpha=0.5)
        _, _, rows = decode(ras.png())
        r, g, b, a = rows[5][5]
        self.assertEqual(a, 255)
        self.assertTrue(120 <= r <= 135 and 120 <= b <= 135 and g == 0)

    def test_stretch_repeats_the_middle_and_keeps_the_edges(self):
        rows = [bytes([1, 2, 3, 4, 5]), bytes([6, 7, 8, 9, 10]), bytes([11, 12, 13, 14, 15])]
        out = theme.stretch_rows(rows, 1, 8, 5)
        self.assertEqual(out[0], bytes([1, 2, 3, 3, 3, 3, 4, 5]))
        self.assertEqual([row[0] for row in out], [1, 6, 6, 6, 11])
        self.assertEqual(theme.stretch_rows(rows, 1, 3, 2), rows)      # never shrinks

    def test_stretched_png_is_the_same_box_only_bigger(self):
        box = theme.Raster(12, 12).round_rect(0, 0, 12, 12, 4, "#336699")
        small = decode(box.png())[2]
        w, h, big = decode(box.png(stretch=(40, 30)))
        self.assertEqual((w, h), (40, 30))
        self.assertEqual(theme.png_size(box.png("#000000", stretch=(40, 30))), (40, 30))
        for y, sy in ((0, 0), (3, 3), (15, 6), (29, 11)):              # corners and edges kept
            self.assertEqual(big[y][:6], small[sy][:6])
            self.assertEqual(big[y][-6:], small[sy][-6:])
        self.assertEqual(big[15][20], (0x33, 0x66, 0x99, 255))         # middle is the fill

    def test_every_icon_draws_something(self):
        for name in theme.ICONS:
            ras = theme.draw_icon(name, 20, "#ffffff")
            self.assertGreater(sum(ras.buf[3::4]), 5.0, name)

    def test_mix_and_palettes(self):
        self.assertEqual(theme.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(set(theme.PALETTES["dark"]), set(theme.PALETTES["light"]))
        for palette in theme.PALETTES.values():
            for value in palette.values():
                self.assertRegex(value, r"^#[0-9a-f]{6}$")

    def test_resolve_mode(self):
        self.assertEqual(theme.resolve_mode("dark"), "dark")
        self.assertEqual(theme.resolve_mode("light"), "light")
        self.assertIn(theme.resolve_mode("system"), ("dark", "light"))


if __name__ == "__main__":
    unittest.main()
