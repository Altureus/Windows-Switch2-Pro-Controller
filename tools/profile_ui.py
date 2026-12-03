"""Where does the control panel's build time go on THIS machine?

    python tools/profile_ui.py

Opens the real window with throw-away settings, times how long each page takes to
build, lay out and paint, then times batches of each kind of widget. Tk is much
slower on some systems than others, so measure where it matters before optimising.
"""
import cProfile
import os
import pstats
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "procon2"))


def clock(fn):
    t = time.perf_counter()
    fn()
    return (time.perf_counter() - t) * 1000.0


def pages(root, app, gui):
    print("page         build   layout    paint   (ms)")
    for key, _label, _icon in gui.PAGES[1:]:
        build = clock(lambda: app._ensure_page(key))
        layout = clock(root.update_idletasks)
        paint = clock(lambda: (app.show_page(key), root.update()))
        print(f"{key:10} {build:7.0f}  {layout:7.0f}  {paint:7.0f}")
    again = clock(lambda: (app.show_page("mapping"), root.update()))
    print(f"mapping again (already built): {again:.0f} ms")


def batches(root, app, tk, ttk):
    ui, t = app.ui, app.theme
    values = ["First choice", "Second choice", "Third choice"]
    kinds = [
        ("tk.Frame", lambda p: tk.Frame(p, bg=t.c["card"], width=40, height=8)),
        ("tk.Label default font", lambda p: tk.Label(p, text="Left stick click")),
        ("label body", lambda p: ui.label(p, "Left stick click")),
        ("label bold", lambda p: ui.label(p, "Left stick click", "bold")),
        ("label wrapped", lambda p: ui.label(p, "How far a stick must move before it registers. "
                                             "Raise it if the camera drifts.", "small", "muted",
                                             wraplength=t.px(300))),
        ("card frame", lambda p: ui.card(p, 4)),
        ("button", lambda p: ui.button(p, "Reset", lambda: None)),
        ("switch", lambda p: ui.switch(p, tk.BooleanVar(p))),
        ("combobox", lambda p: ui.combo(p, values)),
        ("combobox no font", lambda p: ttk.Combobox(p, values=values, state="readonly", width=18)),
        ("ttk.Label", lambda p: ttk.Label(p, text="Left stick click")),
        ("setting row", lambda p: ui.setting_row(p, "Start minimized", "Open in the tray.")[0]),
    ]
    n = 20
    print(f"\nbatches of {n}      create   layout+paint   (ms per widget)")
    for name, make in kinds:
        top = tk.Toplevel(root, bg=t.c["card"])
        top.geometry("+40+40")
        root.update()
        made = []

        def create():
            for _ in range(n):
                w = make(top)
                if not w.winfo_manager():
                    w.pack(anchor="w")
                made.append(w)

        create_ms = clock(create)
        paint_ms = clock(root.update)
        print(f"{name:22} {create_ms / n:7.1f}   {paint_ms / n:7.1f}")
        top.destroy()
        root.update()


def main():
    import tkinter as tk
    from tkinter import ttk

    import gui

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["APPDATA"] = tmp
        t0 = time.perf_counter()
        root = tk.Tk()
        tk_ms = (time.perf_counter() - t0) * 1000.0
        app = gui.App(root, make_tray=None, background=False,
                      settings_file=os.path.join(tmp, "settings.json"))
        built_ms = (time.perf_counter() - t0) * 1000.0
        root.update()
        shown_ms = (time.perf_counter() - t0) * 1000.0
        print(f"Tk {root.tk.call('info', 'patchlevel')}, scale {app.scale:.2f}, "
              f"fonts: {app.theme._ui} / {app.theme._ui_bold} / {app.theme._mono}")
        print(f"tk.Tk() {tk_ms:.0f} ms, app built at {built_ms:.0f} ms, first paint at {shown_ms:.0f} ms "
              f"(theme {app.build_times['theme'] * 1000:.0f} ms)")

        profile = cProfile.Profile()
        profile.enable()
        app._ensure_page("mapping")
        app.show_page("mapping")
        root.update()
        profile.disable()
        app.show_page("home")
        root.update()
        del app.w.pages["mapping"]          # measure it again, unprofiled, below
        app.w.combos.clear()

        pages(root, app, gui)
        batches(root, app, tk, ttk)

        print("\nMapping page, first open, by cumulative time:")
        stats = pstats.Stats(profile, stream=sys.stdout)
        stats.sort_stats("cumulative").print_stats(18)
        app._destroy()


if __name__ == "__main__":
    main()
