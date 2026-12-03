"""The Tester's controller picture: its layout, and how it lights up."""
import unittest

import _support
import livestate
import theme

HAVE_TK = _support.tk_available()
if HAVE_TK:
    import tkinter as tk

    import tester


@unittest.skipUnless(HAVE_TK, "needs tkinter and a display")
class LayoutTests(unittest.TestCase):
    def test_there_is_a_piece_for_every_button_on_the_controller(self):
        self.assertEqual(tester.NAMES, set(livestate.BUTTONS))

    def test_outline_is_closed_symmetric_and_inside_the_canvas(self):
        points = tester.body_points()
        self.assertEqual(len(points), 2 * len(tester.BODY_LEFT) - 2)
        self.assertEqual(len(set(points)), len(points))
        for x, y in points:
            self.assertIn((round(tester.W - x, 1), y), [(round(px, 1), py) for px, py in points])
            self.assertTrue(0 < x < tester.W and 0 < y < tester.H)
        curve = theme.smooth_closed(points, 10)
        self.assertTrue(all(0 < x < tester.W and 0 < y < tester.H for x, y in curve))

    def test_pieces_sit_on_the_body_and_do_not_overlap(self):
        """Each button's centre is inside the outline (triggers sit above it), and no two
        round pieces touch."""
        cover = theme.polygon_coverage(theme.smooth_closed(tester.body_points(), 10),
                                       tester.W, tester.H)
        for name, (shape, x, y, _text, _font) in tester.BUTTONS.items():
            inside = cover[int(y)] is not None and cover[int(y)][int(x)] == 255
            self.assertEqual(inside, shape != "t_trigger", name)
        for name, (x, y, _ax, _ay) in tester.STICKS.items():
            self.assertEqual(cover[int(y)][int(x)], 255, name)
        self.assertEqual(cover[tester.DPAD[1]][tester.DPAD[0]], 255)
        radius = {"t_face": 20, "t_minus": 12, "t_plus": 12, "t_home": 12, "t_capture": 13,
                  "t_c": 13, "t_grip": 21, "t_trigger": 30}
        discs = [(x, y, radius[shape], name) for name, (shape, x, y, _t, _f) in tester.BUTTONS.items()]
        discs += [(x, y, 42, name) for name, (x, y, _ax, _ay) in tester.STICKS.items()]
        discs.append((tester.DPAD[0], tester.DPAD[1], tester.DPAD_SIZE / 2, "D-pad"))
        for i, (ax, ay, ar, a) in enumerate(discs):
            for bx, by, br, b in discs[i + 1:]:
                self.assertGreater(((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5, ar + br - 0.5, (a, b))

    def test_describes_what_the_virtual_pad_sends(self):
        rest = {"buttons": 0, "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0}
        self.assertEqual(tester.describe_output(None), "")
        self.assertEqual(tester.describe_output(rest), "")
        self.assertEqual(tester.describe_output(dict(rest, buttons=0x1000 | 0x0001, rt=255)),
                         "A, D-pad up, RT")
        self.assertEqual(tester.describe_output(dict(rest, lx=-20000, ry=9000)),
                         "Left stick, Right stick")
        self.assertEqual(tester.describe_output(dict(rest, lx=300, lt=10)), "")
        self.assertEqual(len({bit for _name, bit in tester.XBOX_BUTTONS}), 15)


@unittest.skipUnless(HAVE_TK, "needs tkinter and a display")
class ViewTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def view(self, mode="dark", scale=1.0):
        t = theme.Theme(self.root, mode, scale)
        return t, tester.TesterView(self.root, t)

    def test_draws_in_both_themes_and_at_other_scales(self):
        for mode, scale in (("dark", 1.0), ("light", 1.0), ("dark", 1.5), ("light", 0.75)):
            with self.subTest(mode=mode, scale=scale):
                t, view = self.view(mode, scale)
                self.assertEqual(int(view.cget("width")), t.px(tester.W))
                body = t.ras["t_body"]
                self.assertEqual(theme.png_size(body.png(t.c["card"])), (body.w, body.h))
                x0, y0 = body.origin
                self.assertTrue(0 <= x0 and x0 + body.w <= t.px(tester.W))
                self.assertTrue(0 <= y0 and y0 + body.h <= t.px(tester.H))
                view.set_state({"buttons": tester.NAMES, "lx": 1, "ly": 1, "rx": -1, "ry": -1})
                self.assertEqual(view.lit, tester.NAMES)       # every lit image can be made
                view.destroy()

    def test_body_is_filled_edged_and_see_through_outside(self):
        t, _view = self.view()
        body = t.ras["t_body"]
        rows = body.rows(t.c["card"])
        x0, y0 = body.origin
        rgb = lambda x, y: tuple(rows[y - y0][(x - x0) * 3:(x - x0) * 3 + 3])   # noqa: E731
        self.assertEqual(rgb(320, 150), theme.hex_rgb(t.c["tester_body"]))      # middle
        self.assertEqual(rgb(320, 340), theme.hex_rgb(t.c["card"]))             # between the grips
        self.assertEqual(rgb(75, 70), theme.hex_rgb(t.c["card"]))               # outside a corner
        self.assertEqual(rgb(110, 350), theme.hex_rgb(t.c["tester_body"]))      # left grip
        self.assertEqual(rgb(530, 350), theme.hex_rgb(t.c["tester_body"]))      # right grip
        # down through the top edge: card, then the edge line (lighter than both), then body
        column = [rgb(320, y) for y in range(y0, y0 + 6)]
        self.assertEqual(column[0], theme.hex_rgb(t.c["card"]))
        self.assertEqual(column[-1], theme.hex_rgb(t.c["tester_body"]))
        edge = theme.hex_rgb(t.c["tester_edge"])
        self.assertTrue(any(sum(abs(a - b) for a, b in zip(pixel, edge)) < 30 for pixel in column))

    def test_shoulder_patch_matches_the_body_beneath_it(self):
        """The patch is drawn over the body, so wherever it shows body it must be identical."""
        t, _view = self.view()
        body, patch = t.ras["t_body"], t.ras["t_bumper_l"]
        body_rows, patch_rows = body.rows(t.c["card"]), patch.rows(t.c["card"])
        (bx, by), (px0, py0) = body.origin, patch.origin
        y = py0 + patch.h - 2                                   # a row near the patch's bottom
        self.assertGreaterEqual(y, by)
        ours = patch_rows[y - py0]
        theirs = body_rows[y - by][(px0 - bx) * 3:(px0 - bx + patch.w) * 3]
        self.assertEqual(ours, theirs)
        lit = t.ras["t_bumper_l_on"].rows(t.c["card"])
        self.assertEqual(lit[-2], ours)                         # lighting it changes only the button
        self.assertNotEqual(lit[4], patch_rows[4])

    def test_lights_only_what_changed_and_ignores_unknown_names(self):
        _t, view = self.view()
        calls = []
        for name in list(view._lights):
            real = view._lights[name]
            view._lights[name] = lambda on, name=name, real=real: (calls.append((name, on)), real(on))
        view.set_state({"buttons": {"A", "TURBO"}, "lx": 0, "ly": 0, "rx": 0, "ry": 0})
        view.set_state({"buttons": {"A", "B"}, "lx": 0, "ly": 0, "rx": 0, "ry": 0})
        view.set_state({"buttons": {"B"}, "lx": 0, "ly": 0, "rx": 0, "ry": 0})
        view.set_state(None)
        self.assertEqual(calls, [("A", True), ("B", True), ("A", False), ("B", False)])

    def test_stick_caps_stay_inside_their_wells(self):
        _t, view = self.view()
        view.set_state({"buttons": (), "lx": 1.0, "ly": 1.0, "rx": -5.0, "ry": 0.0})
        dx, dy = view.sticks["L3"]
        self.assertAlmostEqual((dx * dx + dy * dy) ** 0.5, tester.STICK_TRAVEL, delta=0.5)
        self.assertLess(dy, 0)                                  # up on the stick is up on screen
        self.assertEqual(view.sticks["R3"], (-tester.STICK_TRAVEL, 0.0))
        view.set_state(None)
        self.assertEqual(view.sticks, {"L3": (0.0, 0.0), "R3": (0.0, 0.0)})


if __name__ == "__main__":
    unittest.main()
