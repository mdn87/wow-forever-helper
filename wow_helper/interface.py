"""Live interface preferences, text size and bounded opacity for companion windows only."""

import os

from .theme import (
    DEFAULT_TEXT_SIZE,
    MAX_TEXT_SIZE,
    MIN_TEXT_SIZE,
    PALETTES,
    display_font,
    palette,
    scaled_px,
    text_size_value,
    ui_font,
)

MIN_OPACITY = 65
TEXT_SIZE_STEP = 5
INTERFACE_DEFAULTS = {"theme": "classic", "opacity": 100, "solid_when_active": True,
                      "text_size": DEFAULT_TEXT_SIZE}


def interface_settings(raw):
    raw = raw if isinstance(raw, dict) else {}
    result = dict(INTERFACE_DEFAULTS)
    if isinstance(raw.get("theme"), str) and raw["theme"] in PALETTES:
        result["theme"] = raw["theme"]
    value = raw.get("opacity")
    if type(value) is int:
        result["opacity"] = max(MIN_OPACITY, min(100, value))
    if type(raw.get("solid_when_active")) is bool:
        result["solid_when_active"] = raw["solid_when_active"]
    result["text_size"] = text_size_value(raw.get("text_size"))
    return result


def native_window_active(root):
    """Read activation without activating a window or relying on Tk widget focus."""
    if os.name != "nt":
        return None
    try:
        from .tooltip_probe import foreground_window
        foreground = foreground_window()
        return int(root.frame(), 0) == foreground if foreground else None
    except (OSError, ValueError, AttributeError):
        return None


class WindowOpacity:
    """Use Tk's supported whole-window alpha; never create transparent hit holes."""

    def __init__(self, root, settings):
        self.root, self.settings = root, settings
        self.supported = True
        self.closed = False
        self._after = None
        self._poll = None
        for event in ("<FocusIn>", "<FocusOut>", "<Map>"):
            root.bind(event, self.schedule, add="+")
        self.apply()
        self._poll = self.root.after(100, self.poll_activation)

    def poll_activation(self):
        self._poll = None
        if not self.closed:
            self.apply()
            self._poll = self.root.after(100, self.poll_activation)

    def schedule(self, _event=None):
        if not self.closed and self._after is None:
            self._after = self.root.after_idle(self.apply)

    def apply(self):
        import tkinter as tk
        if self.closed:
            return
        if self._after is not None:
            self.root.after_cancel(self._after)
            self._after = None
        settings = interface_settings(self.settings())
        try:
            # ttk popdowns exist in Tcl without Python widget objects, so
            # focus_displayof() can raise KeyError while the selector is open.
            active = native_window_active(self.root)
            if active is None:
                focused = str(self.root.tk.call("focus", "-displayof", self.root))
                active = focused == str(self.root) or focused.startswith(str(self.root) + ".")
            opacity = 100 if settings["solid_when_active"] and active else settings["opacity"]
            if abs(float(self.root.attributes("-alpha")) - opacity / 100) >= .01:
                self.root.attributes("-alpha", opacity / 100)
            self.supported = abs(float(self.root.attributes("-alpha")) - opacity / 100) < .01
            if not self.supported:
                self.root.attributes("-alpha", 1.0)
        except tk.TclError:
            self.supported = False
            try:
                self.root.attributes("-alpha", 1.0)
            except tk.TclError:
                pass

    def close(self):
        self.closed = True
        if self._poll is not None:
            self.root.after_cancel(self._poll)
            self._poll = None
        if self._after is not None:
            self.root.after_cancel(self._after)
            self._after = None


class InterfaceDialog:
    def __init__(self, manager, parent):
        import tkinter as tk
        from tkinter import ttk
        from .window_frame import setup_dialog

        self.manager = manager
        self.parent = parent
        self.root = tk.Toplevel(manager.root)
        self.root.withdraw()
        self.chrome = setup_dialog(self.root, parent, title="Interface & text size", close=self.close,
                                   minimum=(480, 640), size=(520, 780))
        colors = palette(self.root)
        surface = self.chrome.content
        body = tk.Frame(surface, bg=colors.PANEL, padx=20, pady=16)
        body.pack(fill="both", expand=True)

        def label(text, *, size=10, muted=False, pady=(0, 8), font=None):
            item = tk.Label(body, text=text, bg=colors.PANEL, fg=colors.MUTED if muted else colors.TEXT,
                            font=font or ui_font(size), anchor="w", justify="left", wraplength=scaled_px(424))
            item.pack(fill="x", pady=pady)
            return item

        label("Make it your space", font=display_font(self.root, 20))
        label("One interface for all companion windows. Preview changes here, then save.", muted=True)
        self.theme = tk.StringVar(master=self.root, value=manager.interface["theme"])
        self.opacity = tk.DoubleVar(master=self.root, value=manager.interface["opacity"])
        self.solid_when_active = tk.BooleanVar(master=self.root, value=manager.interface["solid_when_active"])
        self.text_size = tk.DoubleVar(master=self.root, value=text_size_value(manager.interface.get("text_size")))
        self.theme_buttons = {}
        for name, title, description in (
            ("modern", "Modern Synth", "Charcoal surfaces · cyan accents · clean typography"),
            ("classic", "Classic", "Dark panels · gold trim · red buttons · bright parchment text"),
        ):
            button = ttk.Radiobutton(body, text=title, variable=self.theme, value=name, command=self.preview)
            button.pack(anchor="w", pady=(8, 0))
            self.theme_buttons[name] = button
            label(description, muted=True, size=9, pady=(0, 2))

        tk.Frame(body, bg=colors.EDGE, height=1).pack(fill="x", pady=(14, 12))
        size_heading = tk.Frame(body, bg=colors.PANEL)
        size_heading.pack(fill="x")
        tk.Label(size_heading, text="Text size", font=ui_font(11), bg=colors.PANEL,
                 fg=colors.TEXT).pack(side="left")
        self.size_percent = tk.StringVar(master=self.root)
        tk.Label(size_heading, textvariable=self.size_percent, font=ui_font(11), bg=colors.PANEL,
                 fg=colors.ACCENT).pack(side="right")
        # Dragging shows the size; the windows change when the slider is released, not on every step.
        self.size_slider = ttk.Scale(body, from_=MIN_TEXT_SIZE, to=MAX_TEXT_SIZE, variable=self.text_size,
                                     command=lambda _: self.show_text_size(), orient="horizontal", takefocus=True)
        self.size_slider.pack(fill="x", pady=(10, 4))
        self.size_slider.bind("<ButtonRelease-1>", lambda _: self.set_text_size(self.text_size.get()))
        for event, step in (("<Left>", -1), ("<Right>", 1), ("<Down>", -1), ("<Up>", 1)):
            self.size_slider.bind(event, lambda _, delta=step: self.set_text_size(
                self.chosen_text_size() + delta * TEXT_SIZE_STEP))
        self.size_slider.bind("<Home>", lambda _: self.set_text_size(MIN_TEXT_SIZE))
        self.size_slider.bind("<End>", lambda _: self.set_text_size(MAX_TEXT_SIZE))
        size_legend = tk.Frame(body, bg=colors.PANEL)
        size_legend.pack(fill="x", pady=(0, 6))
        for text, side in ((f"{MIN_TEXT_SIZE}% smaller", "left"), (f"{MAX_TEXT_SIZE}% largest", "right")):
            tk.Label(size_legend, text=text, bg=colors.PANEL, fg=colors.MUTED,
                     font=ui_font(9)).pack(side=side)
        match = tk.Frame(body, bg=colors.PANEL)
        match.pack(fill="x", pady=(2, 4))
        self.match_button = ttk.Button(match, text="Match my game", command=self.match_game)
        self.match_button.pack(side="left")
        tk.Label(match, text="Reads the game's UI scale and resolution", bg=colors.PANEL, fg=colors.MUTED,
                 font=ui_font(9), anchor="w").pack(side="left", padx=(10, 0))
        self.game_status = tk.StringVar(master=self.root)
        tk.Label(body, textvariable=self.game_status, bg=colors.PANEL, fg=colors.MUTED, font=ui_font(9),
                 wraplength=scaled_px(424), justify="left", anchor="w").pack(fill="x", pady=(2, 0))
        # The explanation can run to several lines; keep the controls below it inside the window.
        self.game_status.trace_add("write", lambda *_: self.chrome.fit_content(width=True, height=True))

        tk.Frame(body, bg=colors.EDGE, height=1).pack(fill="x", pady=(14, 12))
        heading = tk.Frame(body, bg=colors.PANEL)
        heading.pack(fill="x")
        tk.Label(heading, text="Window opacity", font=ui_font(11), bg=colors.PANEL,
                 fg=colors.TEXT).pack(side="left")
        self.percent = tk.StringVar(master=self.root)
        tk.Label(heading, textvariable=self.percent, font=ui_font(11), bg=colors.PANEL,
                 fg=colors.ACCENT).pack(side="right")
        self.slider = ttk.Scale(body, from_=MIN_OPACITY, to=100, variable=self.opacity,
                                command=lambda _: self.preview(), orient="horizontal", takefocus=True)
        self.slider.pack(fill="x", pady=(12, 4))
        for event, step in (("<Left>", -1), ("<Right>", 1), ("<Down>", -1), ("<Up>", 1)):
            self.slider.bind(event, lambda _, delta=step: self.nudge(delta))
        self.slider.bind("<Home>", lambda _: self.set_opacity(MIN_OPACITY))
        self.slider.bind("<End>", lambda _: self.set_opacity(100))
        legend = tk.Frame(body, bg=colors.PANEL)
        legend.pack(fill="x", pady=(0, 8))
        for text, side in (("65% translucent", "left"), ("100% solid", "right")):
            tk.Label(legend, text=text, bg=colors.PANEL, fg=colors.MUTED,
                     font=ui_font(9)).pack(side=side)
        label("Transparency also fades text. Use 85–100% over busy backgrounds; this settings window stays solid.",
              muted=True, size=9, pady=(4, 8))
        ttk.Checkbutton(body, text="Make a window solid while I use it", variable=self.solid_when_active,
                        command=self.preview).pack(anchor="w")
        self.error = tk.StringVar(master=self.root)
        tk.Label(body, textvariable=self.error, bg=colors.PANEL, fg=colors.ACCENT,
                 wraplength=scaled_px(400), justify="left", anchor="w", font=ui_font(9)).pack(fill="x", pady=8)
        buttons = tk.Frame(surface, bg=colors.PANEL, padx=20, pady=12)
        buttons.pack(side="bottom", fill="x", before=body)
        ttk.Button(buttons, text="Reset", command=self.reset).pack(side="left")
        self.save_button = ttk.Button(buttons, text="Save", style="Primary.TButton", command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.close).pack(side="right", padx=8)
        self.percent.set(f"{round(self.opacity.get())}%")
        self.show_text_size()
        # Every control stays reachable at the largest text size the screen can hold.
        self.chrome.fit_content(width=True, height=True)
        from .window_frame import show_noactivate
        show_noactivate(self.root, allow_activate=True)
        self.chrome.apply_native()

    def values(self):
        return interface_settings({"theme": self.theme.get(), "opacity": round(self.opacity.get()),
                                   "solid_when_active": self.solid_when_active.get(),
                                   "text_size": self.chosen_text_size()})

    def chosen_text_size(self):
        """The slider position as a whole text size, in steps of TEXT_SIZE_STEP percent."""
        return text_size_value(int(round(self.text_size.get() / TEXT_SIZE_STEP)) * TEXT_SIZE_STEP)

    def show_text_size(self):
        self.size_percent.set(f"{self.chosen_text_size()}%")

    def set_text_size(self, value):
        self.text_size.set(text_size_value(int(round(float(value) / TEXT_SIZE_STEP)) * TEXT_SIZE_STEP))
        self.preview()
        return "break"

    def match_game(self):
        """Read the game's interface scale (read-only) and preview the matching text size."""
        from . import game_display
        try:
            found = game_display.read_game_text(self.root, settings_path=getattr(self.manager, "settings_path", None))
        except game_display.GameNotFound as error:
            self.game_status.set(str(error))
            return
        except OSError:
            self.game_status.set("The game folder could not be read. Check WoW setup & addon health.")
            return
        self.game_status.set(f"Text size set to {found.percent}%. {found.describe()}")
        self.set_text_size(found.percent)

    def preview(self):
        settings = self.values()
        self.percent.set(f"{settings['opacity']}%")
        self.show_text_size()
        self.manager.preview_interface(settings)
        self.error.set("Transparency is unavailable on this desktop. Windows remain solid."
                       if any(not window.opacity.supported for window in self.manager.windows) else "")

    def set_opacity(self, value):
        self.opacity.set(max(MIN_OPACITY, min(100, value)))
        self.preview()
        return "break"

    def nudge(self, delta):
        return self.set_opacity(round(self.opacity.get()) + delta)

    def reset(self):
        self.theme.set("classic")
        self.opacity.set(100)
        self.solid_when_active.set(True)
        self.text_size.set(DEFAULT_TEXT_SIZE)
        self.game_status.set("")
        self.preview()

    def save(self):
        previous = self.manager.interface
        self.manager.interface = self.values()
        if not self.manager.save_layout():
            self.manager.interface = previous
            self.error.set("Could not save. Keep settings open and try again, or cancel to restore them.")
            return
        self.close()

    def close(self):
        self.manager._interface_dialog = None
        self.manager.preview_interface(None)
        self.root.destroy()
