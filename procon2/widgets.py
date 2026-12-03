#!/usr/bin/env python3
r"""
widgets.py -- small building blocks for the control panel (gui.py).

UI           factory for themed labels, cards, buttons, switches, segmented controls
ScrollPage   a page whose content scrolls when the window is too short for it
TesterView   the live controller diagram on the Tester page
"""
import tkinter as tk
from tkinter import ttk


class UI:
    """Widget factory bound to one Theme. `surface` is what the widget sits on
    ("bg" page, "card", "side" sidebar, "inset") so its background matches."""

    def __init__(self, theme):
        self.t = theme
        self.c = theme.c
        self.px = theme.px

    # -- containers -----------------------------------------------------------
    def frame(self, parent, surface="card", **kw):
        return tk.Frame(parent, bg=self.c[surface], bd=0, highlightthickness=0, **kw)

    def card(self, parent, pad=18, style="Card.TFrame"):
        return ttk.Frame(parent, style=style, padding=self.px(pad))

    def separator(self, parent, surface="card"):
        return tk.Frame(parent, bg=self.c["card_border"], height=max(1, self.px(1)), bd=0)

    # -- text -----------------------------------------------------------------
    def label(self, parent, text="", kind="body", color="text", surface="card", **kw):
        kw.setdefault("anchor", "w")
        kw.setdefault("justify", "left")
        return tk.Label(parent, text=text, font=self.t.font(kind), fg=self.c.get(color, color),
                        bg=self.c[surface], bd=0, padx=0, pady=0, **kw)

    def icon(self, parent, name, surface="card"):
        return tk.Label(parent, image=self.t.on(name, surface), bg=self.c[surface], bd=0)

    # -- controls -------------------------------------------------------------
    def button(self, parent, text, command, kind="Plain", surface="card", icon=None, **kw):
        if icon:
            # one image per button state, each flattened onto that state's fill colour
            # (a disabled-state image also stops Tk from stippling the icon)
            kw.update(image=self.t.button_icon(icon, kind, surface), compound="left")
            text = " " + text if text else text
        return ttk.Button(parent, text=text, command=command, style=f"{surface}.{kind}.TButton",
                          takefocus=False, **kw)

    def switch(self, parent, variable, command=None, surface="card"):
        return ttk.Checkbutton(parent, variable=variable, command=command, takefocus=False,
                               style=f"{surface}.Switch.TCheckbutton")

    def segmented(self, parent, variable, options, command=None):
        """options: [(value, label), ...]. Returns the track frame."""
        track = ttk.Frame(parent, style="SegTrack.TFrame", padding=self.px(4))
        for i, (value, text) in enumerate(options):
            ttk.Radiobutton(track, text=text, value=value, variable=variable, command=command,
                            style="Seg.TRadiobutton", takefocus=False).grid(
                row=0, column=i, sticky="nsew", padx=(0 if i == 0 else self.px(2), 0))
        return track

    def combo(self, parent, values, width=18):
        box = ttk.Combobox(parent, values=values, state="readonly", width=width,
                           font=self.t.font("body"), takefocus=False)
        # keep the field from showing a "selected text" highlight after picking
        def tidy(_event):
            box.selection_clear()
            box.winfo_toplevel().focus_set()

        box.bind("<<ComboboxSelected>>", tidy, add="+")
        return box

    # -- composites -----------------------------------------------------------
    def setting_row(self, parent, title, description, first=False):
        """A settings line: title + description on the left, room for a control on
        the right. Returns (row_frame, right_frame)."""
        if not first:
            self.separator(parent).pack(fill="x", pady=self.px(12))
        row = self.frame(parent)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        left = self.frame(row)
        left.grid(row=0, column=0, sticky="w")
        self.label(left, title, "bold").pack(anchor="w")
        if description:
            self.label(left, description, "small", "muted", wraplength=self.px(430)).pack(
                anchor="w", pady=(self.px(2), 0))
        right = self.frame(row)
        right.grid(row=0, column=1, sticky="e", padx=(self.px(16), 0))
        return row, right

    def banner(self, parent, kind, icon, title, text, actions=()):
        """kind: info | warning | danger | success. actions: [(label, command, style)]."""
        soft = {"info": "accent_soft", "warning": "warning_soft", "danger": "danger_soft",
                "success": "success_soft"}[kind]
        c = self.c
        box = ttk.Frame(parent, style=f"Banner{kind}.TFrame",
                        padding=(self.px(14), self.px(10)))
        box.columnconfigure(1, weight=1)
        tk.Label(box, image=self.t.on(icon, soft), bg=c[soft], bd=0).grid(
            row=0, column=0, rowspan=2, sticky="n", padx=(0, self.px(10)), pady=self.px(1))
        tk.Label(box, text=title, font=self.t.font("bold"), fg=c["text"], bg=c[soft], bd=0,
                 anchor="w").grid(row=0, column=1, sticky="w")
        if text:
            tk.Label(box, text=text, font=self.t.font("small"), fg=c["muted"], bg=c[soft], bd=0,
                     anchor="w", justify="left", wraplength=self.px(470)).grid(
                row=1, column=1, sticky="w")
        col = 2
        for label, command, style in actions:
            ttk.Button(box, text=label, command=command, takefocus=False,
                       style=f"{soft}.{style}.TButton").grid(row=0, column=col, rowspan=2,
                                                      padx=(self.px(8), 0))
            col += 1
        return box


class ScrollPage(tk.Frame):
    """A page that scrolls vertically when its content doesn't fit. Put content in .body."""

    def __init__(self, parent, theme, pad=(28, 22)):
        c, px = theme.c, theme.px
        super().__init__(parent, bg=c["bg"], bd=0, highlightthickness=0)
        self._needs_scroll = False
        self.canvas = tk.Canvas(self, bg=c["bg"], bd=0, highlightthickness=0,
                                yscrollincrement=px(28))
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                                 style="bg.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, minsize=px(12))      # reserved, so content never reflows
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns", pady=px(6))
        self.vsb.grid_remove()
        self._outer = tk.Frame(self.canvas, bg=c["bg"], bd=0)
        self.body = tk.Frame(self._outer, bg=c["bg"], bd=0)
        self.body.pack(fill="both", expand=True, padx=(px(pad[0]), px(pad[0] - 12)), pady=px(pad[1]))
        self._win = self.canvas.create_window(0, 0, window=self._outer, anchor="nw")
        self._outer.bind("<Configure>", self._sync)
        self.canvas.bind("<Configure>", self._sync_width)

    def _sync(self, _event=None):
        self.canvas.configure(scrollregion=(0, 0, self._outer.winfo_reqwidth(),
                                            self._outer.winfo_reqheight()))

    def _sync_width(self, event):
        self.canvas.itemconfigure(self._win, width=event.width)

    def _on_scroll(self, lo, hi):
        self.vsb.set(lo, hi)
        needs = not (float(lo) <= 0.0 and float(hi) >= 1.0)
        if needs != self._needs_scroll:
            self._needs_scroll = needs
            if needs:
                self.vsb.grid()
            else:
                self.vsb.grid_remove()
                self.canvas.yview_moveto(0)

    def wheel(self, steps):
        if self._needs_scroll:
            self.canvas.yview_scroll(steps, "units")


# XUSB wButtons bits (what the virtual Xbox 360 pad reports)
XB = {"DPAD_UP": 0x0001, "DPAD_DOWN": 0x0002, "DPAD_LEFT": 0x0004, "DPAD_RIGHT": 0x0008,
      "START": 0x0010, "BACK": 0x0020, "LS": 0x0040, "RS": 0x0080, "LB": 0x0100, "RB": 0x0200,
      "GUIDE": 0x0400, "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000}

NEUTRAL = {"buttons": 0, "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0}


class TesterView(tk.Canvas):
    """A live diagram of the virtual Xbox 360 pad: buttons light up, sticks move."""

    W, H = 640, 316          # design size
    STICK_TRAVEL = 24
    BODY = (56, 84, 584, 300, 56)      # x0, y0, x1, y1, corner radius

    # key -> (image, x, y, label, label_dy)   (design coordinates, centre of the piece)
    PIECES = {
        "LT": ("t_bar", 140, 24, "LT", 0), "LB": ("t_bar", 140, 56, "LB", 0),
        "RT": ("t_bar", 500, 24, "RT", 0), "RB": ("t_bar", 500, 56, "RB", 0),
        "DPAD_UP": ("t_dpad", 234, 205, "", 0), "DPAD_DOWN": ("t_dpad", 234, 259, "", 0),
        "DPAD_LEFT": ("t_dpad", 207, 232, "", 0), "DPAD_RIGHT": ("t_dpad", 261, 232, "", 0),
        "Y": ("t_round", 500, 122, "Y", 0), "A": ("t_round", 500, 196, "A", 0),
        "X": ("t_round", 463, 159, "X", 0), "B": ("t_round", 537, 159, "B", 0),
        "BACK": ("t_small", 284, 150, "Back", 22), "GUIDE": ("t_small", 320, 150, "Guide", 22),
        "START": ("t_small", 356, 150, "Start", 22),
    }
    STICKS = {"L": (140, 160, "LS", "lx", "ly"), "R": (406, 232, "RS", "rx", "ry")}

    def __init__(self, parent, theme):
        self.t = theme
        c, px = theme.c, theme.px
        super().__init__(parent, width=px(self.W), height=px(self.H), bg=c["card"], bd=0,
                         highlightthickness=0)
        self._items, self._labels, self._sticks = {}, {}, {}
        self._last = None
        self._draw_body()
        for key, (image, x, y, text, dy) in self.PIECES.items():
            self._items[key] = (self.create_image(px(x), px(y), image=self._piece(image)), image)
            if text:
                small = dy != 0
                self._labels[key] = self.create_text(
                    px(x), px(y + dy), text=text,
                    font=theme.font("tiny" if small else "bold"),
                    fill=c["faint"] if small else c["muted"])
        for key, (x, y, _btn, _ax, _ay) in self.STICKS.items():
            self.create_image(px(x), px(y), image=theme.on("t_ring", "tester_body"))
            self._sticks[key] = self.create_image(px(x), px(y), image=theme.alpha("t_stick"))
        self.set_state(None)

    def _piece(self, image):
        """Bars sit above the body (on the card); everything else is on the body."""
        return self.t.on(image, "card" if image.startswith("t_bar") else "tester_body")

    def _draw_body(self):
        """The controller outline: rounded corners are images, the rest plain rectangles."""
        t, px = self.t, self.t.px
        x0, y0, x1, y1, r = (px(v) for v in self.BODY)
        fill, edge = t.c["tester_body"], t.c["card_border"]
        bw = max(1, px(1.5))
        self.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline="")
        self.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill, outline="")
        self.create_rectangle(x0 + r, y0, x1 - r, y0 + bw, fill=edge, outline="")
        self.create_rectangle(x0 + r, y1 - bw, x1 - r, y1, fill=edge, outline="")
        self.create_rectangle(x0, y0 + r, x0 + bw, y1 - r, fill=edge, outline="")
        self.create_rectangle(x1 - bw, y0 + r, x1, y1 - r, fill=edge, outline="")
        for key, x, y in (("t_body_nw", x0, y0), ("t_body_ne", x1 - r, y0),
                          ("t_body_sw", x0, y1 - r), ("t_body_se", x1 - r, y1 - r)):
            self.create_image(x, y, image=t.on(key, "card"), anchor="nw")

    def set_state(self, state):
        """state: an xinput.read_slot() dict, or None when there's nothing to show."""
        s = state or NEUTRAL
        key = (s["buttons"], s["lt"] > 30, s["rt"] > 30,
               s["lx"] >> 9, s["ly"] >> 9, s["rx"] >> 9, s["ry"] >> 9)
        if key == self._last:
            return
        self._last = key
        c, px = self.t.c, self.t.px
        buttons = s["buttons"]
        for name, (item, image) in self._items.items():
            if name == "LT":
                on = s["lt"] > 30
            elif name == "RT":
                on = s["rt"] > 30
            else:
                on = bool(buttons & XB[name])
            self.itemconfigure(item, image=self._piece(image + ("_on" if on else "")))
            label = self._labels.get(name)
            if label and image != "t_small":
                self.itemconfigure(label, fill=c["on_accent"] if on else c["muted"])
        for key, (x, y, btn, ax, ay) in self.STICKS.items():
            dx = max(-1.0, min(1.0, s[ax] / 32767.0)) * self.STICK_TRAVEL
            dy = -max(-1.0, min(1.0, s[ay] / 32767.0)) * self.STICK_TRAVEL
            item = self._sticks[key]
            self.coords(item, px(x + dx), px(y + dy))
            self.itemconfigure(item, image=self.t.alpha(
                "t_stick_on" if buttons & XB[btn] else "t_stick"))
