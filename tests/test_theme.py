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

    def test_filling_the_solid_middle_in_runs_changes_no_pixel(self):
        """round_rect and circle fill their fully covered pixels in one go per row; the
        result must match working every pixel out from the shape, exactly."""
        import random
        rnd = random.Random(11)
        for _ in range(150):
            w, h = rnd.randint(1, 36), rnd.randint(1, 36)
            fast, slow = theme.Raster(w, h), theme.Raster(w, h)
            for _layer in range(3):
                color = "#%06x" % rnd.randrange(1 << 24)
                alpha = rnd.choice((1.0, 1.0, 0.5))
                if rnd.random() < 0.5:
                    x0, y0 = rnd.uniform(-3, w / 2), rnd.uniform(-3, h / 2)
                    x1, y1 = rnd.uniform(w / 2, w + 3), rnd.uniform(h / 2, h + 3)
                    r = rnd.choice((0, 0.3, 2, 5.5, 30))
                    fast.round_rect(x0, y0, x1, y1, r, color, alpha)
                    r = max(0.0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
                    slow.fill(theme.sd_round_rect(x0, y0, x1, y1, r), color, alpha)
                else:
                    cx, cy, r = rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(0.2, 25)
                    fast.circle(cx, cy, r, color, alpha)
                    slow.fill(theme.sd_circle(cx, cy, r), color, alpha)
            self.assertEqual(fast.buf, slow.buf)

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


class BigShapeTests(unittest.TestCase):
    """The run-filled polygon drawing used for the tester's controller body."""
    SQUARE = [(2.0, 3.0), (12.0, 3.0), (12.0, 9.0), (2.0, 9.0)]

    def test_coverage_of_a_pixel_aligned_box_is_exact(self):
        rows = theme.polygon_coverage(self.SQUARE, 16, 12)
        self.assertEqual(len(rows), 12)
        self.assertEqual([row is None for row in rows], [True] * 3 + [False] * 6 + [True] * 3)
        for row in rows[3:9]:
            self.assertEqual(row, bytes(2) + b"\xff" * 10 + bytes(4))

    def test_edges_between_pixels_are_soft_and_the_area_is_right(self):
        half = [(2.5, 3.5), (12.5, 3.5), (12.5, 9.5), (2.5, 9.5)]
        rows = theme.polygon_coverage(half, 16, 12)
        self.assertTrue(120 <= rows[5][2] <= 135 and 120 <= rows[5][12] <= 135)   # half covered
        self.assertEqual(rows[5][7], 255)
        self.assertAlmostEqual(sum(sum(r) for r in rows if r) / 255.0, 60.0, delta=1.5)
        import math
        circle = [(50 + 40 * math.cos(i / 96 * 2 * math.pi), 50 + 40 * math.sin(i / 96 * 2 * math.pi))
                  for i in range(96)]
        area = sum(sum(r) for r in theme.polygon_coverage(circle, 100, 100) if r) / 255.0
        self.assertAlmostEqual(area, math.pi * 40 * 40, delta=20)

    def test_either_winding_and_shapes_off_the_canvas(self):
        forward = theme.polygon_coverage(self.SQUARE, 16, 12)
        self.assertEqual(theme.polygon_coverage(self.SQUARE[::-1], 16, 12), forward)
        big = [(-50.0, -50.0), (50.0, -50.0), (50.0, 50.0), (-50.0, 50.0)]
        self.assertEqual(theme.polygon_coverage(big, 8, 4), [b"\xff" * 8] * 4)
        outside = [(20.0, 20.0), (30.0, 20.0), (30.0, 30.0)]
        self.assertEqual(theme.polygon_coverage(outside, 8, 4), [None] * 4)

    def test_a_dent_gives_two_runs_on_one_row(self):
        """Like the gap between the controller's grips."""
        shape = [(1.0, 1.0), (15.0, 1.0), (15.0, 11.0), (10.0, 11.0), (10.0, 5.0),
                 (6.0, 5.0), (6.0, 11.0), (1.0, 11.0)]
        rows = theme.polygon_coverage(shape, 16, 12)
        self.assertEqual(rows[8], bytes(1) + b"\xff" * 5 + bytes(4) + b"\xff" * 5 + bytes(1))
        self.assertEqual(rows[3], bytes(1) + b"\xff" * 14 + bytes(1))

    def test_outline_layers_flatten_onto_the_backdrop(self):
        inner = [(3.0, 4.0), (11.0, 4.0), (11.0, 8.0), (3.0, 8.0)]
        shape = theme.Outline(16, 12).polygon(self.SQUARE, "#ff0000").polygon(inner, "#0000ff")
        rows = shape.rows("#102030")
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0], bytes([0x10, 0x20, 0x30]) * 16)                 # untouched row
        self.assertEqual(rows[5][0:3], bytes([0x10, 0x20, 0x30]))                 # outside
        self.assertEqual(rows[5][2 * 3:3 * 3], bytes([255, 0, 0]))                # the border
        self.assertEqual(rows[5][7 * 3:8 * 3], bytes([0, 0, 255]))                # the fill
        png = shape.png("#102030")
        self.assertEqual(theme.png_size(png), (16, 12))
        width, height, pixels = theme.read_png(png)
        self.assertEqual(pixels[(5 * 16 + 7) * 4:(5 * 16 + 7) * 4 + 4], bytes([0, 0, 255, 255]))
        with self.assertRaises(ValueError):
            shape.png()                                   # there is no see-through version

    def test_soft_edge_blends_with_what_is_under_it(self):
        half = [(2.5, 0.0), (10.0, 0.0), (10.0, 4.0), (2.5, 4.0)]
        row = theme.Outline(12, 4).polygon(half, "#ffffff").rows("#000000")[1]
        self.assertTrue(120 <= row[2 * 3] <= 135)
        self.assertEqual(row[5 * 3], 255)

    def test_inset_moves_the_outline_inwards_whichever_way_round(self):
        for square in (self.SQUARE, self.SQUARE[::-1]):
            inner = theme.inset_polygon(square, 1.0)
            xs, ys = [p[0] for p in inner], [p[1] for p in inner]
            self.assertTrue(2.0 < min(xs) and max(xs) < 12.0 and 3.0 < min(ys) and max(ys) < 9.0)
        import math
        circle = [(50 + 40 * math.cos(i / 96 * 2 * math.pi), 50 + 40 * math.sin(i / 96 * 2 * math.pi))
                  for i in range(96)]
        for x, y in theme.inset_polygon(circle, 3.0):       # a smooth outline moves in evenly
            self.assertAlmostEqual(math.hypot(x - 50, y - 50), 37.0, delta=0.05)

    def test_smooth_curve_goes_through_its_points_and_keeps_straight_runs_straight(self):
        guide = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0)]
        curve = theme.smooth_closed(guide, 8)
        self.assertEqual(len(curve), len(guide) * 8)
        for i, point in enumerate(guide):
            self.assertEqual(curve[i * 8], point)
        for x, y in curve[8:16]:                         # between two points with straight
            self.assertAlmostEqual(y, 0.0, places=6)     # neighbours on both sides
            self.assertTrue(10.0 <= x <= 20.0)

    def test_convex_glyph(self):
        for triangle in ([(1.0, 9.0), (9.0, 9.0), (5.0, 1.0)], [(5.0, 1.0), (9.0, 9.0), (1.0, 9.0)]):
            ras = theme.Raster(10, 10).convex(triangle, "#ffffff")
            alpha = lambda x, y: ras.buf[(y * 10 + x) * 4 + 3]   # noqa: E731
            self.assertEqual(alpha(5, 6), 1.0)
            self.assertEqual(alpha(0, 0), 0.0)
            self.assertEqual(alpha(9, 2), 0.0)


if __name__ == "__main__":
    unittest.main()
