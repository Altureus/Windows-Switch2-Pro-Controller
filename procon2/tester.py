#!/usr/bin/env python3
r"""
tester.py -- the live controller picture on the Tester page.

A front view of the controller in the app's own style: the button you press lights
up and the sticks move. Every position below is in design pixels (the size at 100 %
display scale) on a 640 x 400 canvas; the theme scales them.

    view = TesterView(parent, theme)
    view.set_state({"buttons": {"A", "ZR"}, "lx": 0.4, "ly": 0.0, "rx": 0.0, "ry": -1.0})
    view.set_state(None)          # nothing to show: everything at rest
"""
import math
import tkinter as tk

from theme import Outline, Raster, draw_icon, inset_polygon, mix, smooth_closed

W, H = 640, 400
STICK_TRAVEL = 16             # how far a stick cap moves from centre
STICK_STEPS = 64              # stick positions are rounded to this many steps each way

NEUTRAL = {"buttons": (), "lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0}

# The body's outline: the left half, from the top centre round to the bottom centre.
# The right half is its mirror image. A smooth curve is drawn through these points.
BODY_LEFT = (
    (320.0, 60.3), (244.0, 60.3), (168.6, 60.3), (138.2, 63.2), (119.9, 79.2),
    (110.0, 108.1), (99.0, 142.9), (87.4, 183.5), (77.3, 227.0), (70.6, 270.5),
    (68.0, 314.0), (71.8, 351.8), (84.5, 377.8), (106.3, 390.3), (130.9, 388.9),
    (152.7, 374.9), (168.6, 353.2), (183.1, 331.4), (200.5, 314.0), (226.6, 303.0),
    (267.2, 296.1), (320.0, 293.2),
)
# The left shoulder button, which shows above the body's top corner. Its lower points
# are inside the body: the body is drawn over that part.
BUMPER_LEFT = (
    (118.7, 84.9), (123.7, 67.5), (133.8, 53.6), (148.3, 43.8), (168.6, 40.6),
    (212.1, 40.6), (223.7, 45.8), (231.0, 58.8), (226.6, 76.2), (128.0, 93.7),
)

# name -> (shape, x, y, label, font)        x, y = centre of the piece
BUTTONS = {
    "ZL": ("t_trigger", 177, 22, "ZL", "caps"), "ZR": ("t_trigger", 463, 22, "ZR", "caps"),
    "X": ("t_face", 450, 113, "X", "bold"), "Y": ("t_face", 410, 148, "Y", "bold"),
    "A": ("t_face", 490, 148, "A", "bold"), "B": ("t_face", 450, 183, "B", "bold"),
    "MINUS": ("t_minus", 260, 108, "", ""), "PLUS": ("t_plus", 380, 108, "", ""),
    "CAPTURE": ("t_capture", 290, 148, "", ""), "HOME": ("t_home", 350, 148, "", ""),
    "C": ("t_c", 320, 258, "C", "caps"),
    "GL": ("t_grip", 127, 326, "GL", "caps"), "GR": ("t_grip", 513, 326, "GR", "caps"),
}
# name -> (shape, label x, label y, label)   the shape carries its own position
BUMPERS = {"L": ("t_bumper_l", 177, 50, "L"), "R": ("t_bumper_r", 463, 50, "R")}
DPAD = (248, 219)
DPAD_SIZE, DPAD_ARM = 82, 26
DPAD_ARMS = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
# stick click -> (x, y, x axis, y axis)
STICKS = {"L3": (186, 146, "lx", "ly"), "R3": (385, 210, "rx", "ry")}

NAMES = frozenset(BUTTONS) | frozenset(BUMPERS) | frozenset(DPAD_ARMS) | frozenset(STICKS)
LIT_BUTTONS = tuple(sorted({shape + "_on" for shape, *_rest in BUTTONS.values()}))

# What the virtual Xbox 360 pad reports (XUSB wButtons bits), in the order we name them.
XBOX_BUTTONS = (
    ("A", 0x1000), ("B", 0x2000), ("X", 0x4000), ("Y", 0x8000), ("LB", 0x0100), ("RB", 0x0200),
    ("Back", 0x0020), ("Start", 0x0010), ("Guide", 0x0400),
    ("Left stick click", 0x0040), ("Right stick click", 0x0080),
    ("D-pad up", 0x0001), ("D-pad down", 0x0002), ("D-pad left", 0x0004), ("D-pad right", 0x0008),
)
STICK_MOVED = 8000            # of 32767: below this a stick counts as at rest


def describe_output(pad):
    """What games are being sent, in words, from an xinput.read_slot() reading:
    "A, RB, LT, Left stick". Empty when nothing is pressed (or there is no reading)."""
    if not pad:
        return ""
    parts = [name for name, bit in XBOX_BUTTONS if pad["buttons"] & bit]
    if pad["lt"] > 30:
        parts.append("LT")
    if pad["rt"] > 30:
        parts.append("RT")
    if max(abs(pad["lx"]), abs(pad["ly"])) > STICK_MOVED:
        parts.append("Left stick")
    if max(abs(pad["rx"]), abs(pad["ry"])) > STICK_MOVED:
        parts.append("Right stick")
    return ", ".join(parts)


def _mirror(points):
    return [(W - x, y) for x, y in points]


def body_points():
    """The whole outline's guide points, in order round the shape."""
    left = list(BODY_LEFT)
    return left + _mirror(left[1:-1])[::-1]


def _device(points, scale):
    return [(x * scale, y * scale) for x, y in points]


def _box(points, width, height):
    """Whole-pixel bounds of the points, with a pixel to spare, kept inside the canvas."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (max(0, int(min(xs)) - 1), max(0, int(min(ys)) - 1),
            min(width, int(max(xs)) + 2), min(height, int(max(ys)) + 2))


def _moved(points, dx, dy):
    return [(x - dx, y - dy) for x, y in points]


def _big_shapes(theme):
    """The body now, and a function that draws a shoulder button when it is needed.

    Each shoulder button is a patch that also carries the piece of body it sits on, so
    every image stays fully opaque (which is what Tk draws quickly)."""
    c, s = theme.c, theme.s
    line = max(1.0, 1.5 * s)
    outer = smooth_closed(_device(body_points(), s), 10)
    inner = inset_polygon(outer, line)
    width, height = theme.px(W), theme.px(H)

    x0, y0, x1, y1 = _box(outer, width, height)
    body = Outline(x1 - x0, y1 - y0)
    body.polygon(_moved(outer, x0, y0), c["tester_edge"])
    body.polygon(_moved(inner, x0, y0), c["tester_body"])
    body.origin = (x0, y0)

    def bumper(guide, lit):
        edge = smooth_closed(_device(guide, s), 8)
        bx0, by0, bx1, by1 = _box(edge, width, height)
        patch = Outline(bx1 - bx0, by1 - by0)
        patch.polygon(_moved(edge, bx0, by0), c["accent" if lit else "control_border"])
        patch.polygon(_moved(inset_polygon(edge, line), bx0, by0),
                      c["accent" if lit else "control"])
        patch.polygon(_moved(outer, bx0, by0), c["tester_edge"])
        patch.polygon(_moved(inner, bx0, by0), c["tester_body"])
        patch.origin = (bx0, by0)
        return patch

    return body, bumper


def _button(n, radius, line, border, fill, height=None):
    """A rounded button face, n wide: a border with the fill inside it."""
    h = height or n
    if border == fill:
        return Raster(n, h).round_rect(0, 0, n, h, radius, fill)
    ras = Raster(n, h).round_rect(0, 0, n, h, radius, border)
    return ras.round_rect(line, line, n - line, h - line, max(0, radius - line), fill)


def _colors(theme, lit):
    """(border, fill, ink) of a piece at rest or lit."""
    c = theme.c
    return ((c["accent"], c["accent"], c["on_accent"]) if lit
            else (c["control_border"], c["control"], c["muted"]))


def _button_pieces(theme, lit):
    """Every plain button, at rest or lit: {shape name: Raster}."""
    px, s = theme.px, theme.s
    line = max(1, px(1.5))
    border, fill, ink = _colors(theme, lit)
    suffix = "_on" if lit else ""
    shapes = {}
    n = px(40)
    shapes["t_face" + suffix] = _button(n, n / 2.0, line, border, fill)
    shapes["t_trigger" + suffix] = _button(px(60), px(8), line, border, fill, px(20))
    shapes["t_grip" + suffix] = _button(px(40), px(8), line, border, fill, px(22))
    shapes["t_c" + suffix] = _button(px(22), px(6), line, border, fill)

    # the small round ones carry their own symbol
    n = px(24)
    mid, arm, stroke = n / 2.0, 4.6 * s, max(1.5, 2.0 * s)
    minus = _button(n, n / 2.0, line, border, fill)
    shapes["t_minus" + suffix] = minus.line(mid - arm, mid, mid + arm, mid, stroke, ink)
    plus = _button(n, n / 2.0, line, border, fill)
    plus.line(mid - arm, mid, mid + arm, mid, stroke, ink)
    shapes["t_plus" + suffix] = plus.line(mid, mid - arm, mid, mid + arm, stroke, ink)
    home = _button(n, n / 2.0, line, border, fill)
    glyph = draw_icon("home", px(14), ink, 2.2)
    shapes["t_home" + suffix] = home.stamp(glyph, (n - glyph.w) // 2, (n - glyph.h) // 2 - 1)
    n = px(22)
    capture = _button(n, px(6), line, border, fill)
    shapes["t_capture" + suffix] = capture.circle_outline(
        n / 2.0, n / 2.0, 5.2 * s, max(1.2, 1.6 * s), ink)
    return shapes


def _dpad_sizes(theme):
    """(arm width, arm length beyond the middle, corner radius) in device pixels."""
    arm = theme.px(DPAD_ARM)
    return arm, (theme.px(DPAD_SIZE) - arm) // 2, theme.px(6)


def _dpad_cross(theme):
    """The whole D-pad at rest: one cross with an arrow on each arm."""
    arm, reach, r = _dpad_sizes(theme)
    line = max(1, theme.px(1.5))
    border, fill, ink = _colors(theme, False)
    n = 2 * reach + arm
    cross = Raster(n, n)
    cross.round_rect(reach, 0, reach + arm, n, r, border)
    cross.round_rect(0, reach, n, reach + arm, r, border)
    cross.round_rect(reach + line, line, reach + arm - line, n - line, r - line, fill)
    cross.round_rect(line, reach + line, n - line, reach + arm - line, r - line, fill)
    for dx, dy in DPAD_ARMS.values():
        cross.convex(_arrow(n / 2.0 + dx * (n / 2.0 - reach * 0.52),
                            n / 2.0 + dy * (n / 2.0 - reach * 0.52), dx, dy, theme.s), ink)
    return cross


def _dpad_arm(theme, name):
    """One arm of the D-pad, lit. It is laid over the cross while that way is pressed."""
    arm, reach, r = _dpad_sizes(theme)
    dx, dy = DPAD_ARMS[name]
    w, h = (arm, reach) if dx == 0 else (reach, arm)
    piece = Raster(w, h)
    # a rounded bar that runs off the inner end, so only the outer corners are round
    piece.round_rect(-r * 2 if dx > 0 else 0, -r * 2 if dy > 0 else 0,
                     w + (r * 2 if dx < 0 else 0), h + (r * 2 if dy < 0 else 0),
                     r, theme.c["accent"])
    return piece.convex(_arrow(w / 2.0 + dx * (reach * 0.48 - w / 2.0) if dx else w / 2.0,
                               h / 2.0 + dy * (reach * 0.48 - h / 2.0) if dy else h / 2.0,
                               dx, dy, theme.s), theme.c["on_accent"])


def _stick_well(theme):
    n = theme.px(84)
    well = Raster(n, n).circle(n / 2.0, n / 2.0, n / 2.0, theme.c["control_border"])
    return well.circle(n / 2.0, n / 2.0, n / 2.0 - max(1, theme.px(1.5)), theme.c["inset"])


def _stick_cap(theme, lit):
    c, n = theme.c, theme.px(46)
    fill = c["accent"] if lit else c["muted"]
    groove = mix(c["accent"], "#ffffff", 0.45) if lit else mix(c["muted"], c["inset"], 0.45)
    cap = Raster(n, n).circle(n / 2.0, n / 2.0, n / 2.0, fill)
    return cap.circle_outline(n / 2.0, n / 2.0, n * 0.30, max(1.2, 1.6 * theme.s), groove)


def _arrow(x, y, dx, dy, scale):
    """A small triangle centred on (x, y) pointing along (dx, dy)."""
    half, tip, back = 3.6 * scale, 2.9 * scale, 2.3 * scale
    if dx == 0:
        return [(x, y + dy * tip), (x - half, y - dy * back), (x + half, y - dy * back)]
    return [(x + dx * tip, y), (x - dx * back, y - half), (x - dx * back, y + half)]


def ensure_shapes(theme):
    """Draw the tester's pieces for this theme, once, when a tester is first built.

    Only what shows at rest is drawn now. The lit versions are drawn the first time a
    button is pressed, which keeps the page quick to open."""
    ras = theme.ras
    if "t_body" in ras:
        return
    ras.update(_button_pieces(theme, False))
    ras["t_dpad"] = _dpad_cross(theme)
    ras["t_ring"] = _stick_well(theme)
    ras["t_stick"] = _stick_cap(theme, False)
    body, bumper = _big_shapes(theme)
    ras["t_bumper_l"] = bumper(BUMPER_LEFT, False)
    ras["t_bumper_r"] = bumper(_mirror(BUMPER_LEFT), False)
    ras["t_body"] = body

    def lit_button(name):
        made = _button_pieces(theme, True)          # all of them at once: they share work
        for key in made:
            ras.later.pop(key, None)
        ras.update(made)
        return made[name]

    for name in LIT_BUTTONS:
        ras.later[name] = lambda name=name: lit_button(name)
    for name in DPAD_ARMS:
        ras.later["t_dpad_" + name.lower()] = lambda name=name: _dpad_arm(theme, name)
    ras.later["t_stick_on"] = lambda: _stick_cap(theme, True)
    ras.later["t_bumper_l_on"] = lambda: bumper(BUMPER_LEFT, True)
    ras.later["t_bumper_r_on"] = lambda: bumper(_mirror(BUMPER_LEFT), True)


class TesterView(tk.Canvas):
    """The live picture of the controller: buttons light up, sticks move."""

    def __init__(self, parent, theme):
        self.t = theme
        c, px = theme.c, theme.px
        super().__init__(parent, width=px(W), height=px(H), bg=c["card"], bd=0,
                         highlightthickness=0)
        ensure_shapes(theme)
        self.lit = frozenset()            # names of the buttons shown lit right now
        self.sticks = {}                  # "L3"/"R3" -> (dx, dy) in design px from centre
        self._lights = {}                 # name -> function(on)
        self._items = {}                  # name -> the canvas image that shows it
        self._stick_key = None

        body = theme.ras["t_body"]
        self.create_image(*body.origin, image=theme.on("t_body", "card"), anchor="nw")
        for name, (shape, lx, ly, text) in BUMPERS.items():
            item = self.create_image(*theme.ras[shape].origin, image=theme.on(shape, "card"),
                                     anchor="nw")
            label = self._label(lx, ly, text, "bold")
            self._items[name] = item
            self._lights[name] = self._swap(item, shape, "card", label)

        for name, (shape, x, y, text, font) in BUTTONS.items():
            backdrop = "card" if shape == "t_trigger" else "tester_body"
            item = self.create_image(px(x), px(y), image=theme.on(shape, backdrop))
            label = self._label(x, y, text, font) if text else None
            self._items[name] = item
            self._lights[name] = self._swap(item, shape, backdrop, label)

        x, y = DPAD
        self.create_image(px(x), px(y), image=theme.on("t_dpad", "tester_body"))
        arm, reach, _r = _dpad_sizes(theme)
        offset = (arm + reach) / 2.0                 # from the middle to an arm's centre
        for name, (dx, dy) in DPAD_ARMS.items():
            item = self.create_image(px(x) + dx * offset, px(y) + dy * offset, state="hidden")
            self._items[name] = item
            self._lights[name] = self._show(item, "t_dpad_" + name.lower())

        for name, (x, y, _ax, _ay) in STICKS.items():
            self.create_image(px(x), px(y), image=theme.on("t_ring", "tester_body"))
            cap = self._items[name] = self.create_image(px(x), px(y),
                                                        image=theme.alpha("t_stick"))
            self._lights[name] = self._cap(cap)
        self.set_state(None)

    # -- how each kind of piece lights up -------------------------------------
    def _label(self, x, y, text, font):
        return self.create_text(self.t.px(x), self.t.px(y), text=text, font=self.t.font(font),
                                fill=self.t.c["muted"])

    def _swap(self, item, shape, backdrop, label=None):
        def light(on):
            self.itemconfigure(item, image=self.t.on(shape + ("_on" if on else ""), backdrop))
            if label is not None:
                self.itemconfigure(label, fill=self.t.c["on_accent" if on else "muted"])
        return light

    def _show(self, item, shape):
        def light(on):
            if on:
                self.itemconfigure(item, image=self.t.on(shape, "tester_body"), state="normal")
            else:
                self.itemconfigure(item, state="hidden")
        return light

    def _cap(self, item):
        return lambda on: self.itemconfigure(
            item, image=self.t.alpha("t_stick_on" if on else "t_stick"))

    # -- public ---------------------------------------------------------------
    def set_state(self, state):
        """state: {"buttons": names, "lx", "ly", "rx", "ry": -1..1} (see livestate.py),
        or None when there is nothing to show."""
        s = state or NEUTRAL
        lit = frozenset(s["buttons"]) & NAMES
        for name in lit ^ self.lit:
            self._lights[name](name in lit)
        self.lit = lit

        key = []
        for _x, _y, ax, ay in STICKS.values():
            vx, vy = s[ax], s[ay]
            reach = max(1.0, math.hypot(vx, vy))     # keep the cap inside its round well
            key += [int(round(vx / reach * STICK_STEPS)), int(round(vy / reach * STICK_STEPS))]
        key = tuple(key)
        if key == self._stick_key:
            return
        self._stick_key = key
        px = self.t.px
        for i, (name, (x, y, _ax, _ay)) in enumerate(STICKS.items()):
            dx = key[2 * i] / STICK_STEPS * STICK_TRAVEL
            dy = -key[2 * i + 1] / STICK_STEPS * STICK_TRAVEL      # up on the stick is up here
            self.sticks[name] = (dx, dy)
            self.coords(self._items[name], px(x + dx), px(y + dy))
