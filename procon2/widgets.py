#!/usr/bin/env python3
r"""
widgets.py -- small building blocks for the control panel (gui.py).

UI           factory for themed labels, cards, buttons, switches, segmented controls
ScrollPage   a page whose content scrolls when the window is too short for it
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

    def banner(self, parent, kind, icon, title, text, actions=(), wrap=470):
        """kind: info | warning | danger | success. actions: [(label, command, style)].
        wrap: the text's line width; make it narrower for more than one action."""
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
                     anchor="w", justify="left", wraplength=self.px(wrap)).grid(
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
