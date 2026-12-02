"""The companion's own title bar, with normal Windows resizing and taskbar behavior."""

import os

from .theme import palette, is_modern, apply_theme, display_font, textures, scaled_px, ui_font

WS_EX_NOACTIVATE = 0x08000000


def set_noactivate(root, enabled=True):
    """Toggle WS_EX_NOACTIVATE on this process's own Tk window only; never touches other apps."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    root.update_idletasks()
    handle = int(root.frame(), 0)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    if owner.value != os.getpid():
        return False
    suffix = "PtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "W"
    get_style = getattr(user32, "GetWindowLong" + suffix)
    set_style = getattr(user32, "SetWindowLong" + suffix)
    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    get_style.restype = ctypes.c_ssize_t
    set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_style.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    ex = get_style(handle, -20)  # GWL_EXSTYLE
    updated = (ex | WS_EX_NOACTIVATE) if enabled else (ex & ~WS_EX_NOACTIVATE)
    if updated != ex:
        set_style(handle, -20, updated)
        # FRAMECHANGED | NOMOVE | NOSIZE | NOZORDER | NOACTIVATE
        user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0037)
    return True


def show_noactivate(root, *, allow_activate=False):
    """Show a companion popup/dialog without taking keyboard focus away from the game."""
    if os.name != "nt":
        root.deiconify()
        return
    set_noactivate(root, True)
    root.deiconify()
    root.update_idletasks()
    if allow_activate:
        set_noactivate(root, False)


def hide_native_caption(root):
    """Change only this process's Tk window style; never install a window hook."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    root.update_idletasks()
    handle = int(root.frame(), 0)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    if owner.value != os.getpid():
        return False
    suffix = "PtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "W"
    get_style = getattr(user32, "GetWindowLong" + suffix)
    set_style = getattr(user32, "SetWindowLong" + suffix)
    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    get_style.restype = ctypes.c_ssize_t
    set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_style.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL

    def move(x, y):
        current_owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(current_owner))
        if current_owner.value != os.getpid():
            return False
        # NOSIZE | NOZORDER | NOACTIVATE. Tk's geometry path briefly recalculates
        # the old caption height even on a move, needlessly resizing the content.
        return bool(user32.SetWindowPos(handle, None, x, y, 0, 0, 0x0015))

    root._companion_move = move
    original = get_style(handle, -16)  # GWL_STYLE only; no window-procedure changes.
    # A caption requires WS_BORDER | WS_DLGFRAME. Keep WS_BORDER and the native
    # sizing/minimize/maximize styles so Tk's client-size calculations stay correct.
    if not original & 0x00400000:
        return True
    geometry = root.geometry()
    ctypes.set_last_error(0)
    if not set_style(handle, -16, original & ~0x00400000) and ctypes.get_last_error():
        return False
    # FRAMECHANGED, NOMOVE, NOSIZE, NOZORDER, NOACTIVATE: no focus or stacking change.
    if not user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0037):
        set_style(handle, -16, original)
        return False
    # Tk still uses its old caption height for the first minimum-size check.
    # Temporarily release that constraint while it measures the new client area.
    minimum = root.minsize()
    try:
        root.minsize(1, 1)
        root.geometry(geometry)
        root.update_idletasks()
    finally:
        root.minsize(*minimum)
        root.update_idletasks()
    return True


def native_frame_colors(root):
    """Tint the retained Windows sizing frame using documented DWM attributes."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    handle = int(root.frame(), 0)
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    if owner.value != os.getpid():
        return
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        colors = palette(root)
        for attribute, color in ((34, colors.EDGE), (35, colors.TITLE)):
            value = wintypes.DWORD(sum(int(color[i:i + 2], 16) << shift for i, shift in ((1, 0), (3, 8), (5, 16))))
            # Unsupported Windows versions keep their native frame colors.
            dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(value), ctypes.sizeof(value))
    except (OSError, AttributeError):
        pass


def show_maximized_without_activating(root):
    """Show a hidden window that Windows still keeps maximized, leaving the focus alone.

    Tk's wm deiconify and wm state zoomed both activate the window. SW_SHOWNA shows it in
    its current state instead, and Tk reads the new state from the window. Returns False,
    changing nothing, unless this is a hidden, maximized window of this process.
    """
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    for name in ("IsWindowVisible", "IsZoomed"):
        getattr(user32, name).argtypes = [wintypes.HWND]
        getattr(user32, name).restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    handle = int(root.frame(), 0)
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    if owner.value != os.getpid() or user32.IsWindowVisible(handle) or not user32.IsZoomed(handle):
        return False
    user32.ShowWindow(handle, 8)  # SW_SHOWNA
    root.update_idletasks()
    return root.state() == "zoomed"


def monitor_for(parent, areas):
    """Return the monitor work area containing the parent window's center, or primary."""
    if not areas:
        return None
    if parent is not None:
        try:
            top = parent.winfo_toplevel()
            if top.winfo_exists() and top.winfo_width() > 1:
                cx = top.winfo_x() + top.winfo_width() // 2
                cy = top.winfo_y() + top.winfo_height() // 2
                found = next((a for a in areas if a[0] <= cx < a[2] and a[1] <= cy < a[3]), None)
                if found is not None:
                    return found
        except Exception:
            pass
    return areas[0]


def dialog_geometry(root, parent, size, minimum):
    """Compute parent-relative dialog bounds clamped to the parent's monitor."""
    from .window_state import display_workareas, window_bounds
    width, height = size
    areas = display_workareas(root)
    area = monitor_for(parent, areas)
    raw = {"width": width, "height": height}
    if parent is not None:
        try:
            top = parent.winfo_toplevel()
            if top.winfo_exists() and top.winfo_width() > 1:
                raw["x"] = top.winfo_x() + 24
                raw["y"] = top.winfo_y() + 24
        except Exception:
            pass
    bounds = window_bounds(raw, [area] if area is not None else areas, minimum)
    return f"{bounds['width']}x{bounds['height']}+{bounds['x']}+{bounds['y']}"


def scaled_minimum(root, minimum):
    """A window minimum at the interface text size, never larger than the screen allows."""
    width, height = minimum
    room_w = max(width, root.winfo_screenwidth() - 40)
    room_h = max(height, root.winfo_screenheight() - 80)
    return min(scaled_px(width, root), room_w), min(scaled_px(height, root), room_h)


def setup_dialog(root, parent, *, title, close, minimum=(440, 480), size=(640, 620), bind_escape=True):
    """Configure consistent transient, topmost, close, Escape, chrome, and parent-monitor placement."""
    root.title(title)
    parent_top = None
    if parent is not None:
        try:
            candidate = parent.winfo_toplevel()
            if candidate.winfo_exists() and candidate is not root._root():
                parent_top = candidate
        except Exception:
            parent_top = None
    if parent_top is not None:
        try:
            root.transient(parent_top)
        except Exception:
            pass
        try:
            root.attributes("-topmost", bool(parent_top.attributes("-topmost")))
        except Exception:
            pass
    root.protocol("WM_DELETE_WINDOW", close)
    if bind_escape:
        root.bind("<Escape>", lambda _event: close())
    chrome = WindowFrame(root, title=title, close=close, minimum=minimum)
    chrome.place(dialog_geometry(root, parent_top, scaled_minimum(root, size), chrome.minimum))
    return chrome


# Corner brackets on the Classic frame: how far each reaches along its two edges.
_BRACKET = 30


class WindowFrame:
    def __init__(self, root, *, title="WoW Companion", close=None, minimum=(440, 580)):
        import tkinter as tk
        from tkinter import ttk

        apply_theme(root)
        self.root = root
        root._companion_theme_refresh = self.refresh_theme
        self.base_minimum = tuple(minimum)
        self._fit_height = 0
        self._content_fit = None
        self.minimum = scaled_minimum(root, self.base_minimum)
        self.drag_start = None
        self.native_caption_hidden = False
        self._shown_state = None
        root.configure(bg=palette(self.root).BACKGROUND)
        root.minsize(*self.minimum)
        self.shell = tk.Canvas(root, bg=palette(self.root).BACKGROUND, highlightthickness=0, borderwidth=0)
        self.shell.pack(fill="both", expand=True)
        self.shell.bind("<Configure>", self._draw_frame)
        inner = self.inner = tk.Frame(self.shell, bg=palette(self.root).BACKGROUND)
        inner.pack(fill="both", expand=True, padx=9, pady=9)
        self.titlebar = tk.Canvas(inner, bg=palette(self.root).TITLE, height=30, borderwidth=0,
                                  highlightthickness=1, highlightbackground=palette(self.root).EDGE, cursor="fleur")
        self.titlebar.pack(fill="x")
        self.close_button = ttk.Button(self.titlebar, text="×", style="Close.TButton",
                                        command=close or root.destroy)
        self.close_button.pack(side="right", padx=(3, 5), pady=3)
        self.maximize_button = ttk.Button(self.titlebar, text="□", style="Window.TButton", command=self.maximize)
        self.maximize_button.pack(side="right", padx=(3, 0), pady=3)
        if os.name != "nt":
            self.maximize_button.configure(state="disabled")
        self.minimize_button = ttk.Button(self.titlebar, text="−", style="Window.TButton", command=root.iconify)
        self.minimize_button.pack(side="right", padx=(3, 0), pady=3)
        self.caption = tk.StringVar(master=root, value=title)
        self.title_font = display_font(root, 13)
        self.caption.trace_add("write", self._draw_title)
        self.titlebar.bind("<Configure>", self._draw_title)
        self.titlebar.bind("<ButtonPress-1>", lambda event: self.begin(event, "move"))
        self.titlebar.bind("<B1-Motion>", self.drag)
        self.titlebar.bind("<ButtonRelease-1>", self.end)
        self.titlebar.bind("<Double-Button-1>", self.maximize)
        bottom = tk.Frame(inner, bg=palette(self.root).BACKGROUND, height=12)
        bottom.pack(side="bottom", fill="x")
        self.grip = tk.Label(bottom, text="◢", bg=palette(self.root).BACKGROUND, fg=palette(self.root).EDGE,
                             font=ui_font(11, root=root), cursor="bottom_right_corner", padx=2)
        self.grip.pack(side="right")
        self.grip.bind("<ButtonPress-1>", lambda event: self.begin(event, "resize"))
        self.grip.bind("<B1-Motion>", self.drag)
        self.grip.bind("<ButtonRelease-1>", self.end)
        self.content = tk.Frame(inner, bg=palette(self.root).BACKGROUND)
        self.content.pack(fill="both", expand=True)
        root.bind("<Configure>", self._state_changed, add="+")
        self.refresh_theme()

    def refresh_theme(self):
        modern = is_modern(self.root)
        depth = 2 if modern else textures(self.root)["top"].height()
        self.inner.pack_configure(padx=depth, pady=depth)
        linespace = self.title_font.metrics("linespace")
        self.titlebar.configure(height=max(34, linespace + 14) if modern else max(30, linespace + 10),
                                highlightthickness=0 if modern else 1)
        self._apply_minimum()
        self._draw_frame()
        self._draw_title()
        if self.native_caption_hidden:
            native_frame_colors(self.root)

    def set_minimum(self, minimum):
        """Change the unscaled minimum; the window keeps it at every text size."""
        self.base_minimum = tuple(minimum)
        self._apply_minimum()

    def fit_content(self, *, width=True, height=False):
        """Keep the minimum at least the size the content asks for, at every text size and theme.

        For rows that cannot wrap or scroll, such as a notebook's tab labels or a short dialog's
        fields: text grows a little faster than the text size when font sizes round up, so a
        hand-measured minimum alone can cut them. Never larger than the screen.
        """
        self._content_fit = (width, height)
        self._apply_minimum()

    def _apply_minimum(self):
        width, height = scaled_minimum(self.root, self.base_minimum)
        if self._content_fit is not None:
            fit_width, fit_height = self._content_fit
            self.root.update_idletasks()
            if fit_width:
                width = max(width, min(self.root.winfo_reqwidth(), self.root.winfo_screenwidth() - 40))
            if fit_height:
                height = max(height, min(self.root.winfo_reqheight(), self.root.winfo_screenheight() - 80))
        self.minimum = (width, max(height, self._fit_height))
        self.root.minsize(*self.minimum)
        if self.root.state() == "normal" and self.root.winfo_ismapped():
            current_w, current_h = self.root.winfo_width(), self.root.winfo_height()
            if current_w < self.minimum[0] or current_h < self.minimum[1]:
                self.place(f"{max(current_w, self.minimum[0])}x{max(current_h, self.minimum[1])}")

    def _draw_frame(self, _event=None):
        width, height = self.shell.winfo_width(), self.shell.winfo_height()
        self.shell.delete("trim")
        if is_modern(self.root):
            self.shell.create_rectangle(0, 0, width - 1, height - 1, outline=palette(self.root).EDGE, tags="trim")
            self.shell.create_line(1, 1, width * .62, 1, fill=palette(self.root).ACCENT, tags="trim")
            self.shell.create_line(width * .62, 1, width - 1, 1, fill=palette(self.root).SECONDARY, tags="trim")
            return
        material = textures(self.root)
        depth = material["top"].height()
        for x in range(0, width, 32):
            self.shell.create_image(x, 0, image=material["top"], anchor="nw", tags="trim")
            self.shell.create_image(x, height - depth, image=material["bottom"], anchor="nw", tags="trim")
        for y in range(0, height, 32):
            self.shell.create_image(0, y, image=material["left"], anchor="nw", tags="trim")
            self.shell.create_image(width - depth, y, image=material["right"], anchor="nw", tags="trim")
        if width > 4 * _BRACKET and height > 4 * _BRACKET:
            for corner in ((0, 0, 1, 1), (width - 1, 0, -1, 1), (0, height - 1, 1, -1),
                           (width - 1, height - 1, -1, -1)):
                self._draw_bracket(depth, *corner)

    def _draw_bracket(self, depth, x, y, dx, dy):
        """A brighter gold plate over the trim at one corner, with a rivet where its arms meet."""
        canvas, reach = self.shell, _BRACKET
        far_x, far_y = x + dx * reach, y + dy * reach
        inner_x, inner_y = x + dx * (depth - 1), y + dy * (depth - 1)
        for (x0, y0), (x1, y1) in (((x, y), (far_x, inner_y)), ((x, y), (inner_x, far_y))):
            left, top, right, bottom = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
            canvas.create_rectangle(left, top, right, bottom, fill="#d8b158", outline="#020100", tags="trim")
            canvas.create_rectangle(left + 2, top + 2, right - 2, bottom - 2,
                                    fill="#f1d27c", outline="#8c6a28", tags="trim")
        center_x, center_y = x + dx * (depth // 2), y + dy * (depth // 2)
        canvas.create_oval(center_x - 3, center_y - 3, center_x + 3, center_y + 3,
                           fill="#5c431a", outline="#020100", tags="trim")
        canvas.create_oval(center_x - 1, center_y - 2, center_x + 1, center_y, fill="#fff3c4", outline="",
                           tags="trim")

    def _draw_title(self, *_):
        width, height = self.titlebar.winfo_width(), self.titlebar.winfo_height()
        if width <= 1:
            return
        self.titlebar.delete("decoration")
        modern = is_modern(self.root)
        if not modern:
            leather = textures(self.root)["leather"]
            for x in range(0, width, leather.width()):
                self.titlebar.create_image(x, 0, image=leather, anchor="nw", tags="decoration")
        controls = sum(button.winfo_reqwidth() for button in
                       (self.close_button, self.maximize_button, self.minimize_button)) + 14
        available = max(1, width - controls - 24)
        caption = self.caption.get()
        if self.title_font.measure(caption) > available:
            while caption and self.title_font.measure(caption + "…") > available:
                caption = caption[:-1]
            caption += "…"
        if modern:
            self.titlebar.create_rectangle(12, 12, 15, 22, fill=palette(self.root).ACCENT, outline="", tags="decoration")
            self.titlebar.create_text(24, height / 2, text=caption, font=self.title_font,
                                      anchor="w", fill=palette(self.root).TEXT, tags="decoration")
            return
        x, y = 12 + available / 2, height / 2
        half = self.title_font.measure(caption) / 2
        # Thin gold rules with a diamond at their inner ends frame the title when there is room.
        gap, end = 12, 18
        if available - 2 * half > 2 * (gap + end + 16):
            for side in (-1, 1):
                start = x + side * (half + gap)
                stop = 12 + end if side < 0 else 12 + available - end
                self.titlebar.create_line(start + side * 6, y, stop, y, fill="#8c6a28", width=1, tags="decoration")
                self.titlebar.create_polygon(start, y - 4, start + 4, y, start, y + 4, start - 4, y,
                                             fill="#d8b158", outline="#020100", tags="decoration")
        # A one-pixel black outline keeps the gold lettering crisp on the grained leather.
        for offset_x, offset_y in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            self.titlebar.create_text(x + offset_x, y + offset_y, text=caption, font=self.title_font,
                                      fill="#000000", tags="decoration")
        self.titlebar.create_text(x, y, text=caption, font=self.title_font, fill=palette(self.root).ACCENT,
                                  tags="decoration")

    def apply_native(self):
        self.native_caption_hidden = hide_native_caption(self.root)
        if self.native_caption_hidden:
            native_frame_colors(self.root)

    def place(self, geometry):
        """Restore a client size without Tk's obsolete native caption minimum."""
        minimum = self.root.minsize()
        try:
            if self.native_caption_hidden:
                self.root.minsize(1, 1)
            self.root.geometry(geometry)
            self.root.update_idletasks()
        finally:
            self.root.minsize(*minimum)
            self.root.update_idletasks()

    def fit_text(self, text, *, lines=None):
        """Keep `text` tall enough for `lines` lines of its own font, or for all of its content.

        The window's minimum height rises with a larger font (never above the screen) and falls
        back to the dialog's own minimum, and a window shorter than the new minimum grows.
        Returns the check so a caller can rerun it after changing the font or content.
        """
        from tkinter import font

        def fit(_event=None):
            if not text.winfo_ismapped() or self.root.state() == "zoomed":
                return
            inset = 2 * sum(int(text.cget(option)) for option in ("pady", "borderwidth", "highlightthickness"))
            if lines is None:
                wanted = int(text.tk.call(text._w, "count", "-update", "-ypixels", "1.0", "end"))
            else:
                wanted = lines * font.Font(root=text, font=text.cget("font")).metrics("linespace")
            height = self.root.winfo_height() + wanted + inset - text.winfo_height()
            height = min(height, self.root.winfo_screenheight() - 80)
            base = scaled_minimum(self.root, self.base_minimum)[1]
            fitted = height if height > base else 0
            if fitted != self._fit_height or self.minimum[1] != max(base, fitted):
                self._fit_height = fitted
                self.minimum = (self.minimum[0], max(base, fitted))
                self.root.minsize(*self.minimum)
            if self.root.winfo_height() < self.minimum[1]:
                self.root.geometry(f"{self.root.winfo_width()}x{self.minimum[1]}")

        text.bind("<Configure>", fit, add="+")
        return fit

    def maximize(self, _event=None):
        self.drag_start = None
        if self.root.state() == "zoomed":
            self.root.state("normal")
        elif os.name == "nt":
            self.root.state("zoomed")

    def _state_changed(self, event):
        if event.widget is self.root:
            state = self.root.state()
            if state != self._shown_state:
                self._shown_state = state
                self.maximize_button.configure(text="❐" if state == "zoomed" else "□")

    def begin(self, event, kind):
        state = self.root.state()
        if state == "zoomed" and kind == "move":
            width = max(1, self.root.winfo_width())
            ratio = max(0.1, min(0.9, (event.x_root - self.root.winfo_x()) / width))
            self.drag_start = ("unzoom", event.x_root, event.y_root, ratio, 0, 0, 0)
            return
        if state != "normal":
            return
        self.drag_start = (kind, event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y(),
                           self.root.winfo_width(), self.root.winfo_height())

    def drag(self, event):
        if not self.drag_start:
            return
        kind, mx, my, x, y, width, height = self.drag_start
        dx, dy = event.x_root - mx, event.y_root - my
        if kind == "unzoom":
            if abs(dx) + abs(dy) < 5:
                return
            ratio = x
            self.root.state("normal")
            self.root.update_idletasks()
            new_w = max(self.minimum[0], self.root.winfo_width())
            new_h = max(self.minimum[1], self.root.winfo_height())
            nx = round(event.x_root - new_w * ratio)
            ny = max(0, event.y_root - 16)
            self.drag_start = ("move", event.x_root, event.y_root, nx, ny, new_w, new_h)
            move = getattr(self.root, "_companion_move", None)
            if move and move(nx, ny):
                return
            self.root.geometry(f"+{nx}+{ny}")
            return
        if kind == "move":
            x, y = x + dx, y + dy
            move = getattr(self.root, "_companion_move", None)
            if move and move(x, y):
                return
            self.root.geometry(f"+{x}+{y}")
        else:
            width = max(self.minimum[0], width + dx)
            height = max(self.minimum[1], height + dy)
            self.place(f"{width}x{height}+{x}+{y}")

    def end(self, _event=None):
        self.drag_start = None
