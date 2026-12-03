"""Switchable Classic and Modern Synth styles for the companion's own windows.

Classic follows the fantasy game interface it sits beside: near-black panels, gold
lettering for labels and headings, white body text, red lacquered buttons with gold
rims, and a gold-trimmed window frame. Every texture except the bundled leather is
drawn here from code; no game art is used.

Fonts come from one registry of named Tk fonts. Changing the interface text size
reconfigures those fonts, so open windows grow or shrink in place.
"""

from dataclasses import dataclass
import os
import math
from pathlib import Path
import random

BACKGROUND = "#13100c"
PANEL = BACKGROUND
TEXT = "#f4efe4"
MUTED = "#c2b597"
ACCENT = "#ffd100"
EDGE = "#a2813d"
EDITOR = "#0a0806"
TITLE = "#1f170f"
from .runtime_paths import assets_dir

ASSETS = assets_dir()
_private_font_loaded = False

# Classic hover tooltips use the game's dark navy and silver edge instead of the panel color.
CLASSIC_TOOLTIP = "#0f1124"
CLASSIC_TOOLTIP_EDGE = "#9d9daf"
# Button lettering: gold at rest, white under the pointer, as in the game's own panels.
BUTTON_TEXT = ACCENT
BUTTON_HOVER_TEXT = "#ffffff"
BUTTON_DISABLED_TEXT = "#8f887c"

MIN_TEXT_SIZE, MAX_TEXT_SIZE, DEFAULT_TEXT_SIZE = 80, 200, 100


@dataclass(frozen=True)
class Palette:
    BACKGROUND: str = BACKGROUND
    PANEL: str = PANEL
    TEXT: str = TEXT
    MUTED: str = MUTED
    ACCENT: str = ACCENT
    EDGE: str = EDGE
    EDITOR: str = EDITOR
    TITLE: str = TITLE
    SELECT: str = "#47380f"
    HOVER: str = "#701a10"
    SECONDARY: str = "#e6cc80"


PALETTES = {
    "classic": Palette(),
    "modern": Palette(BACKGROUND="#111722", PANEL="#111722", TEXT="#edf3ff",
                      MUTED="#a4b2ca", ACCENT="#80e5ed", EDGE="#35465f",
                      EDITOR="#1a2434", TITLE="#171f2e", SELECT="#304766",
                      HOVER="#293c55", SECONDARY="#b4a2ff"),
}


def palette(root):
    return PALETTES.get(getattr(root._root(), "_companion_theme", "classic"), PALETTES["classic"])


def is_modern(root):
    return palette(root) is PALETTES["modern"]


# ---------------------------------------------------------------- fonts and text size

def _owner(root=None):
    if root is not None:
        return root._root()
    import tkinter
    return tkinter._get_default_root("use a companion font")


def text_size(root=None):
    """The interface text size in percent (100 is the original size)."""
    return round(text_scale(root) * 100)


def text_scale(root=None):
    try:
        owner = _owner(root)
    except RuntimeError:
        return 1.0
    return getattr(owner, "_companion_text_scale", 1.0)


def text_size_value(raw):
    """A saved or previewed text size, kept within the supported range, in whole percent."""
    if type(raw) is not int:
        return DEFAULT_TEXT_SIZE
    return max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, raw))


def scaled(size, root=None):
    """A font size in points at the current interface text size; Tk applies the display scaling."""
    return max(1, int(size * text_scale(root) + 0.5))


# Tk's scaling at 100% Windows display scaling (96 DPI), in pixels per point.
REFERENCE_SCALING = 96 / 72


def display_scale(root=None):
    """How much larger than at 96 DPI the display draws, from Tk's scaling; 1.0 at 100%.

    Fonts follow Tk's scaling by themselves. Pixel sizes use this factor so window sizes,
    wrap widths and paddings keep their proportion to the text on a scaled display.
    """
    import tkinter
    try:
        factor = float(_owner(root).tk.call("tk", "scaling")) / REFERENCE_SCALING
    except (RuntimeError, ValueError, tkinter.TclError):
        return 1.0
    # Tk measures 96 DPI as about 1.333, a hair under 4/3.
    return 1.0 if abs(factor - 1) < 0.02 else factor


def scaled_px(pixels, root=None):
    """A pixel size at the current interface text size and display scaling."""
    return max(1, int(pixels * text_scale(root) * display_scale(root) + 0.5))


def _family(owner, role):
    if role == "mono":
        return "Consolas"
    if role == "display" and getattr(owner, "_companion_theme", "classic") != "modern":
        return getattr(owner, "_companion_font", "Georgia")
    return "Segoe UI"


def ui_font(size=10, *style, role="body", root=None):
    """A named font for `size` points in a role ("body", "display" or "mono").

    The same request returns the same font, and its size follows the interface text size,
    so every widget that uses it changes together.
    """
    from tkinter import font
    owner = _owner(root)
    registry = owner.__dict__.setdefault("_companion_fonts", {})
    weight = "bold" if "bold" in style else "normal"
    slant = "italic" if "italic" in style else "roman"
    key = (role, int(size), weight, slant)
    found = registry.get(key)
    if found is None:
        name = "companion-%s-%d-%s-%s" % key
        exists = name in font.names(owner)
        found = font.Font(root=owner, name=name, exists=exists)
        found.configure(family=_family(owner, role), size=max(6, scaled(size, owner)),
                        weight=weight, slant=slant)
        registry[key] = found
    return found


def display_font(root, size=12, *style):
    """Titles, headings, buttons and tabs: Marcellus in Classic, Segoe UI in Modern Synth."""
    return ui_font(size, *style, role="display", root=root)


def refresh_fonts(root):
    """Re-measure every companion font for the current theme, text size and Tk scaling."""
    owner = root._root()
    owner._companion_font_scaling = str(owner.tk.call("tk", "scaling"))
    for (role, size, _weight, _slant), item in getattr(owner, "_companion_fonts", {}).items():
        item.configure(family=_family(owner, role), size=max(6, scaled(size, owner)))


def _scaling_changed(owner):
    return getattr(owner, "_companion_font_scaling", None) != str(owner.tk.call("tk", "scaling"))


def _load_font(root):
    global _private_font_loaded
    if os.name == "nt" and not _private_font_loaded:
        import ctypes
        gdi32 = ctypes.WinDLL("gdi32")
        gdi32.AddFontResourceExW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        gdi32.AddFontResourceExW.restype = ctypes.c_int
        # FR_PRIVATE: available only to this process, removed by Windows on exit.
        _private_font_loaded = bool(gdi32.AddFontResourceExW(str(ASSETS / "Marcellus-Regular.ttf"), 0x10, None))
    from tkinter import font
    root._root()._companion_font = "Marcellus" if "Marcellus" in font.families(root) else "Georgia"


# ---------------------------------------------------------------- drawn textures

def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _mix(a, b, amount):
    a, b = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * amount for x, y in zip(a, b)))


# Outer edge to inner edge of the gold frame: a dark outline, a polished gold bevel,
# and a dark lip that meets the panel.
_TRIM_BANDS = ("#020100", "#5c431a", "#d8b158", "#f7df93", "#c49c46", "#8c6a28", "#4c3912",
               "#0c0906", "#2b2112")


def _trim_image(root, vertical=False, reverse=False):
    import tkinter as tk
    bands = list(_TRIM_BANDS)
    if reverse:
        # The far sides keep the outline outermost but turn the bevel into shadow.
        bands = [bands[0]] + [_mix(color, "#000000", .38) for color in bands[1:]]
    depth = len(bands)
    image = tk.PhotoImage(master=root, width=depth if vertical else 32, height=32 if vertical else depth)
    noise = random.Random(7)
    for position in range(32):
        for band, color in enumerate(bands):
            variation = noise.randrange(-9, 10) if 1 <= band <= 6 else 0
            rgb = tuple(channel + variation for channel in _rgb(color))
            target = (depth - 1 - band if reverse else band)
            image.put(_hex(rgb), to=(target, position) if vertical else (position, target))
    return image


def textures(root):
    return root._root()._companion_textures


def _icon_size(root):
    """Icons are 14 pixels at 100% and grow with the interface text size."""
    return scaled_px(14, root)


def settings_icon(root):
    """A pixel-drawn cog avoids oversized or clipped fallback-font glyphs."""
    import tkinter as tk
    owner = root._root()
    color, size = palette(root).ACCENT, _icon_size(root)
    icons = owner.__dict__.setdefault("_companion_settings_icons", {})
    if (color, size) not in icons:
        icon = tk.PhotoImage(master=root, width=size, height=size)
        center, unit = (size - 1) / 2, size / 14
        for y in range(size):
            for x in range(size):
                dx, dy = x - center, y - center
                radius = math.hypot(dx, dy) / unit
                outer = 6.5 if math.cos(8 * math.atan2(dy, dx)) > 0 else 5
                if 2.5 <= radius <= outer:
                    icon.put(color, to=(x, y))
        icons[(color, size)] = icon
    return icons[(color, size)]


_PIXEL_GLYPHS = {
    "trash": (
        "....######....",
        "....#....#....",
        "..##########..",
        "..............",
        "...########...",
        "...#......#...",
        "...#.#..#.#...",
        "...#.#..#.#...",
        "...#.#..#.#...",
        "...#.#..#.#...",
        "...#.#..#.#...",
        "...#......#...",
        "...########...",
        "..............",
    ),
    "collapse": (
        "..............",
        "......##......",
        ".....####.....",
        "....##..##....",
        "...##....##...",
        "..##......##..",
        "..............",
        "......##......",
        ".....####.....",
        "....##..##....",
        "...##....##...",
        "..##......##..",
        "..............",
        "..............",
    ),
    "pin": (
        "..............",
        ".....####.....",
        "....######....",
        "...###..###...",
        "...##....##...",
        "...##....##...",
        "...###..###...",
        "....######....",
        ".....####.....",
        "......##......",
        "......##......",
        "......##......",
        "..............",
        "..............",
    ),
    "popout": (
        "..............",
        ".......######.",
        ".........####.",
        "........##.##.",
        "..#####.##.##.",
        "..#....##..##.",
        "..#...##......",
        "..#..##....#..",
        "..#........#..",
        "..#........#..",
        "..#........#..",
        "..##########..",
        "..............",
        "..............",
    ),
    "dock": (
        "..............",
        "..##########..",
        "..#........#..",
        "..#.....##.#..",
        "..#....##..#..",
        "..#...##...#..",
        "..#.####...#..",
        "..#.###....#..",
        "..#.####...#..",
        "..#........#..",
        "..#........#..",
        "..##########..",
        "..............",
        "..............",
    ),
}


def pixel_icon(root, name):
    """A crisp accent-colored icon that never clips or falls back to missing Unicode glyphs.

    The 14x14 glyph grows with the interface text size, one grid cell to one or more pixels.
    """
    import tkinter as tk
    owner = root._root()
    color, size = palette(root).ACCENT, _icon_size(root)
    cache = owner.__dict__.setdefault("_companion_pixel_icons", {})
    key = (name, color, size)
    if key not in cache:
        grid = _PIXEL_GLYPHS[name]
        cells = len(grid)
        icon = tk.PhotoImage(master=root, width=size, height=size)
        for y in range(size):
            row = grid[y * cells // size]
            for x in range(size):
                if row[x * cells // size] == "#":
                    icon.put(color, to=(x, y))
        cache[key] = icon
    return cache[key]


def _refresh_icon(widget):
    """Give a widget showing a companion icon the icon for the current colors and text size."""
    if "image" not in widget.keys():
        return
    images = widget.tk.splitlist(widget.cget("image"))
    icons = getattr(widget._root(), "_companion_settings_icons", {}).values()
    if len(images) == 1 and str(images[0]) in {str(icon) for icon in icons}:
        widget.configure(image=settings_icon(widget))
    elif hasattr(widget, "_companion_icon_name"):
        widget.configure(image=pixel_icon(widget, widget._companion_icon_name))


# ---------------------------------------------------------------- check box and radio indicators

# Tk 9 draws clam's indicators at one size whatever the text size, so the companion draws its
# own: a dark outline, a rim, a dark well and a mark, sampled 3x3 per pixel for smooth edges.
_INDICATOR_STATES = ("off", "on", "hover", "hover_on", "disabled", "disabled_on", "mixed")
# The check mark's corners in a 13-unit box.
_CHECK_MARK = ((3.1, 6.7), (5.6, 9.3), (10.1, 3.7))


def _segment_distance(x, y, start, end):
    (ax, ay), (bx, by) = start, end
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - ax - t * dx, y - ay - t * dy)


def _indicator_colors(colors, state):
    """(outline, rim, well, mark) for one state; the mark is None when nothing is chosen."""
    hover, disabled = state.startswith("hover"), state.startswith("disabled")
    chosen = state in ("on", "hover_on", "disabled_on", "mixed")
    outline = _mix(colors.BACKGROUND, "#000000", .7)
    rim = colors.ACCENT if hover else _mix(colors.EDGE, colors.PANEL, .45) if disabled else colors.EDGE
    well = _mix(colors.EDITOR, colors.ACCENT, .14 if chosen and not disabled else .07 if hover else 0)
    mark = None
    if chosen:
        mark = (_mix(colors.ACCENT, colors.PANEL, .5) if disabled
                else _mix(colors.ACCENT, "#ffffff", .3) if hover else colors.ACCENT)
    return outline, rim, well, mark


def _indicator_pixels(kind, state, side, colors):
    """Rows of colors (None for transparent) for a `side`-pixel check box or radio."""
    outline, rim, well, mark = _indicator_colors(colors, state)
    unit, center = side / 13, side / 2

    def sample(x, y):
        if kind == "radio":
            distance = math.hypot(x - center, y - center)
            if distance > center:
                return None
            if distance > center - unit:
                return outline
            if distance > center - 2.6 * unit:
                return rim
            return mark if mark is not None and distance <= center * .42 else well
        edge = min(x, y, side - x, side - y)
        if edge < unit:
            return outline
        if edge < 2.6 * unit:
            return rim
        if mark is not None:
            u, v = x / unit, y / unit
            if state == "mixed":
                if abs(v - 6.5) <= 1.1 and 3.5 <= u <= 9.5:
                    return mark
            elif min(_segment_distance(u, v, _CHECK_MARK[i], _CHECK_MARK[i + 1]) for i in (0, 1)) <= 1.15:
                return mark
        return well

    offsets = (1 / 6, .5, 5 / 6)
    rows = []
    for y in range(side):
        row = []
        for x in range(side):
            found = [sample(x + dx, y + dy) for dy in offsets for dx in offsets]
            shown = [_rgb(color) for color in found if color is not None]
            if len(shown) < 4:
                row.append(None)
                continue
            average = tuple(sum(channel) / len(shown) for channel in zip(*shown))
            row.append(_mix(_hex(average), colors.PANEL, 1 - len(shown) / len(found)))
        rows.append(row)
    return rows


def _indicator_images(root):
    """The shared indicator images every theme's check box and radio elements point at."""
    import tkinter as tk
    owner = root._root()
    images = owner.__dict__.get("_companion_indicator_images")
    if images is None:
        images = {(kind, state): tk.PhotoImage(master=owner, width=1, height=1)
                  for kind in ("check", "radio") for state in _INDICATOR_STATES}
        owner._companion_indicator_images = images
    return images


def _draw_indicators(root):
    """Redraw the indicators for the current palette and text size, reusing earlier drawings."""
    import tkinter as tk
    owner = root._root()
    colors = palette(root)
    side = max(9, scaled_px(13, root))
    gap = scaled_px(5, root)
    key = (colors, side, gap)
    if getattr(owner, "_companion_indicator_key", None) == key:
        return
    drawn = owner.__dict__.setdefault("_companion_indicator_drawn", {})
    for (kind, state), image in _indicator_images(root).items():
        source = drawn.get((key, kind, state))
        if source is None:
            source = tk.PhotoImage(master=owner, width=side + gap, height=side)
            for y, row in enumerate(_indicator_pixels(kind, state, side, colors)):
                for x, color in enumerate(row):
                    if color is not None:
                        source.put(color, to=(x, y))
            drawn[(key, kind, state)] = source
        image.blank()
        image.configure(width=source.width(), height=source.height())
        image.tk.call(image, "copy", source)
    owner._companion_indicator_key = key


def _indicator_elements(root, style):
    """Point the active theme's check boxes and radio buttons at the drawn indicators."""
    images = _indicator_images(root)
    for kind, widget in (("check", "Checkbutton"), ("radio", "Radiobutton")):
        style.element_create(f"Companion.{kind}", "image", images[(kind, "off")],
                             ("disabled", "selected", images[(kind, "disabled_on")]),
                             ("disabled", images[(kind, "disabled")]),
                             ("alternate", images[(kind, "mixed" if kind == "check" else "off")]),
                             ("active", "selected", images[(kind, "hover_on")]),
                             ("selected", images[(kind, "on")]),
                             ("active", images[(kind, "hover")]), sticky="")
        style.layout(f"T{widget}", [(f"{widget}.padding", {"sticky": "nswe", "children": [
            (f"Companion.{kind}", {"side": "left", "sticky": ""}),
            (f"{widget}.focus", {"side": "left", "sticky": "w", "children": [
                (f"{widget}.label", {"sticky": "nswe"})]})]})])


# ---------------------------------------------------------------- hover tooltips

def tooltips_enabled(widget):
    """Return whether hover tooltips are enabled for this window (defaults True)."""
    try:
        top = widget.winfo_toplevel()
    except Exception:
        top = None
    if top is not None and hasattr(top, "_companion_tooltips_enabled"):
        return bool(top._companion_tooltips_enabled)
    try:
        owner = widget._root()
    except Exception:
        owner = None
    if owner is not None and hasattr(owner, "_companion_tooltips_enabled"):
        return bool(owner._companion_tooltips_enabled)
    return True


def hide_tooltips(root):
    """Cancel pending hover timers and destroy any open tooltip popups owned by this toplevel."""
    try:
        top = root.winfo_toplevel()
    except Exception:
        return
    hiders = getattr(top, "_companion_tooltip_hiders", None)
    if not hiders:
        return
    alive = []
    for ref, hide_fn in list(hiders):
        if ref() is not None:
            try:
                hide_fn()
            except Exception:
                pass
            alive.append((ref, hide_fn))
    top._companion_tooltip_hiders = alive


def set_tooltips_enabled(root, enabled):
    """Enable or disable hover tooltips for this toplevel; immediately dismisses active tips when OFF."""
    try:
        top = root.winfo_toplevel()
    except Exception:
        return bool(enabled)
    flag = bool(enabled)
    top._companion_tooltips_enabled = flag
    if not flag:
        hide_tooltips(top)
    return flag


def tooltip_colors(widget):
    """(background, edge, text) for a hover tooltip in the active theme."""
    colors = palette(widget)
    if is_modern(widget):
        return colors.TITLE, colors.EDGE, colors.TEXT
    return CLASSIC_TOOLTIP, CLASSIC_TOOLTIP_EDGE, "#ffffff"


def _clamp_tooltip_pos(widget, tip_w, tip_h):
    from .window_state import display_workareas

    wx = widget.winfo_rootx()
    wy = widget.winfo_rooty()
    ww = max(1, widget.winfo_width())
    wh = max(1, widget.winfo_height())
    cx, cy = wx + ww // 2, wy + wh // 2
    try:
        areas = display_workareas(widget.winfo_toplevel())
    except Exception:
        areas = [(0, 0, max(640, widget.winfo_screenwidth()), max(480, widget.winfo_screenheight()))]
    area = next((a for a in areas if a[0] <= cx < a[2] and a[1] <= cy < a[3]), areas[0])
    left, top, right, bottom = area
    x = wx
    y = wy + wh + 4
    if y + tip_h > bottom - 4:
        y = wy - tip_h - 4
    x = max(left + 4, min(x, right - tip_w - 4))
    y = max(top + 4, min(y, bottom - tip_h - 4))
    return int(x), int(y)


def attach_tooltip(widget, text_or_fn):
    """Attach a dark-themed, non-activating hover tooltip that never takes keyboard focus."""
    import tkinter as tk
    import weakref
    from .window_frame import show_noactivate

    if hasattr(widget, "_tooltip_source_ref"):
        widget._tooltip_source_ref[0] = text_or_fn
        return

    source_ref = [text_or_fn]
    state = {"tip": None, "after": None}

    def get_text():
        src = source_ref[0]
        return src() if callable(src) else str(src or "")

    def hide(_event=None):
        if state["after"] is not None:
            try:
                widget.after_cancel(state["after"])
            except Exception:
                pass
            state["after"] = None
        tip = state["tip"]
        state["tip"] = None
        if tip is not None:
            try:
                if tip.winfo_exists():
                    tip.destroy()
            except Exception:
                pass

    def show():
        state["after"] = None
        if not widget.winfo_exists() or not tooltips_enabled(widget):
            return
        msg = get_text().strip()
        if not msg:
            return
        hide()
        background, edge, foreground = tooltip_colors(widget)
        tip = tk.Toplevel(widget)
        tip._companion_tooltip = True
        tip.withdraw()
        tip.overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except Exception:
            pass
        frame = tk.Frame(tip, bg=background, padx=scaled_px(8, widget), pady=scaled_px(5, widget),
                         highlightthickness=1, highlightbackground=edge)
        frame.pack()
        tk.Label(
            frame,
            text=msg,
            bg=background,
            fg=foreground,
            font=ui_font(9, root=widget),
            wraplength=scaled_px(300, widget),
            justify="left",
        ).pack()
        tip.update_idletasks()
        tip_w = max(24, tip.winfo_reqwidth())
        tip_h = max(16, tip.winfo_reqheight())
        x, y = _clamp_tooltip_pos(widget, tip_w, tip_h)
        tip.geometry(f"+{x}+{y}")
        show_noactivate(tip, allow_activate=False)
        state["tip"] = tip

    def schedule(_event=None):
        hide()
        if not tooltips_enabled(widget):
            return
        state["after"] = widget.after(350, show)

    widget._tooltip_source_ref = source_ref
    widget._tooltip_text = get_text
    widget._tooltip_show = show
    widget._tooltip_hide = hide
    try:
        top = widget.winfo_toplevel()
        hiders = getattr(top, "_companion_tooltip_hiders", None)
        if hiders is None:
            hiders = []
            top._companion_tooltip_hiders = hiders
        hiders.append((weakref.ref(widget), hide))
    except Exception:
        pass
    widget.bind("<Enter>", schedule, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")
    widget.bind("<Destroy>", hide, add="+")


# ---------------------------------------------------------------- Classic controls

# Each button state: (face, rim light, rim, rim shadow). The face is lacquered red;
# the rim is gold, lit from above. Disabled buttons drop to worn grey.
_BUTTON_STATES = {
    "normal": ("#8a1209", "#f2cf6c", "#b8892f", "#6e4f19"),
    "active": ("#a8190d", "#ffe9a3", "#dcae4a", "#8a6522"),
    "pressed": ("#5c0905", "#a07a2e", "#866224", "#4a340f"),
    "focus": ("#8a1209", "#fff0b8", "#e8bb52", "#8a6522"),
    "disabled": ("#3b3631", "#8a8172", "#6b6458", "#3f3a33"),
    "primary": ("#9b150b", "#fff0b8", "#e3b34d", "#7d5a1d"),
    "primary_active": ("#bb1f10", "#fff6d2", "#f3c85f", "#93692a"),
    "window": ("#2a2016", "#d8b158", "#9c7835", "#5c431a"),
    "window_active": ("#3d2e1d", "#f7df93", "#c49c46", "#7a5a24"),
    "close": ("#981a0f", "#f2cf6c", "#b8892f", "#6e4f19"),
    "close_active": ("#c4261a", "#ffe9a3", "#dcae4a", "#8a6522"),
}


def _bevel_image(root, state, *, width=64, height=40):
    """A rounded, gold-rimmed button face. Its interior is even, so ttk can tile it at any size."""
    import tkinter as tk
    face, rim_light, rim, rim_dark = _BUTTON_STATES[state]
    pressed = state == "pressed"
    image = tk.PhotoImage(master=root, width=width, height=height)
    noise = random.Random(11)
    grain = [noise.uniform(-5, 5) for _ in range(width)]
    rows, clear = [], []
    for y in range(height):
        colors = []
        for x in range(width):
            edge = min(x, y, width - 1 - x, height - 1 - y)
            # The top and left rims catch the light; the bottom and right fall into shadow.
            lit = min(x, y) <= min(width - 1 - x, height - 1 - y)
            corner = min(x, width - 1 - x) + min(y, height - 1 - y)
            if corner < 2:
                clear.append((x, y))
                colors.append("#000000")
                continue
            if edge == 0 or corner == 2:
                color = "#0a0503"
            elif edge == 1:
                color = (rim_dark if pressed else rim_light) if lit else (rim_light if pressed else rim_dark)
            elif edge == 2:
                color = rim if lit else _mix(rim, "#000000", .25)
            elif edge == 3:
                color = _mix(face, "#000000", .62)
            else:
                # A lit band under the top rim and a shadow above the bottom one; even between.
                top, bottom = y - 4, height - 5 - y
                shade = 0.0
                if top < 3:
                    shade = (.32, .2, .1)[top] * (-1 if pressed else 1)
                elif bottom < 3:
                    shade = -(.34, .22, .1)[bottom] * (-1 if pressed else 1)
                side = min(x - 4, width - 5 - x)
                if side < 2:
                    shade -= (.12, .06)[side]
                base = _rgb(face)
                target = (255, 236, 180) if shade > 0 else (0, 0, 0)
                amount = abs(shade)
                color = _hex(tuple(c + (t - c) * amount + grain[x] * (1 - amount) for c, t in zip(base, target)))
            colors.append(color)
        rows.append("{" + " ".join(colors) + "}")
    image.put(" ".join(rows), to=(0, 0))
    for x, y in clear:
        image.transparency_set(x, y, True)
    return image


def _classic_images(root):
    owner = root._root()
    images = getattr(owner, "_companion_theme_images", None)
    if images:
        return images
    images = {state: _bevel_image(root, state) for state in
              ("normal", "active", "pressed", "focus", "disabled", "primary", "primary_active")}
    for state in ("window", "window_active", "close", "close_active"):
        images[state] = _bevel_image(root, state, width=22, height=22)
    images["window_pressed"] = _bevel_image(root, "pressed", width=22, height=22)
    owner._companion_theme_images = images
    return images


def _button_layout(element, padding="Button.padding", label="Button.label"):
    return [(element, {"sticky": "nswe", "children": [
        (padding, {"sticky": "nswe", "children": [(label, {"sticky": "nswe"})]})]})]


def _load_texture(root, name):
    import tkinter as tk
    path = str(ASSETS / name)
    try:
        image = tk.PhotoImage(master=root, file=path)
    except tk.TclError as error:
        # Workaround: Tk 8.6.15 occasionally fails the first decode of these
        # large PNGs with an empty error and no errorCode; an immediate reload
        # succeeded each time it was observed. A described error is real.
        if str(error):
            raise
        image = tk.PhotoImage(master=root, file=path)
    return image.subsample(3)


def _classic_theme(root):
    from tkinter import ttk
    owner = root._root()
    style = ttk.Style(root)
    _load_font(root)
    owner._companion_textures = {
        "leather": _load_texture(root, "dark-leather.png"),
        "top": _trim_image(root), "bottom": _trim_image(root, reverse=True),
        "left": _trim_image(root, vertical=True), "right": _trim_image(root, vertical=True, reverse=True),
    }
    images = _classic_images(root)
    refresh_fonts(root)
    # The border keeps the rims and corners whole when Tk tiles a face to the button's
    # size; the smaller padding is the room left around the label.
    style.element_create("Companion.button", "image", images["normal"],
                         ("disabled", images["disabled"]), ("pressed", images["pressed"]),
                         ("active", images["active"]), ("focus", images["focus"]),
                         border=7, padding=(4, 3), sticky="nswe", width=24, height=24)
    style.element_create("Companion.primary", "image", images["primary"],
                         ("disabled", images["disabled"]), ("pressed", images["pressed"]),
                         ("active", images["primary_active"]), ("focus", images["primary_active"]),
                         border=7, padding=(4, 3), sticky="nswe", width=24, height=24)
    style.element_create("Companion.window", "image", images["window"],
                         ("disabled", images["disabled"]), ("pressed", images["window_pressed"]),
                         ("active", images["window_active"]), border=5, padding=(3, 1), sticky="nswe")
    style.element_create("Companion.close", "image", images["close"],
                         ("disabled", images["disabled"]), ("pressed", images["window_pressed"]),
                         ("active", images["close_active"]), border=5, padding=(3, 1), sticky="nswe")
    style.layout("TButton", _button_layout("Companion.button"))
    style.configure("TButton", font=display_font(root, 10), foreground=BUTTON_TEXT,
                    background=BACKGROUND, width=0, anchor="center")
    style.map("TButton", foreground=[("disabled", BUTTON_DISABLED_TEXT), ("active", BUTTON_HOVER_TEXT)])
    style.layout("Primary.TButton", _button_layout("Companion.primary"))
    style.configure("Primary.TButton", font=display_font(root, 10, "bold"),
                    foreground="#fff1b8", background=BACKGROUND, width=0, anchor="center")
    style.map("Primary.TButton", foreground=[("disabled", BUTTON_DISABLED_TEXT), ("active", "#ffffff")])
    style.layout("Window.TButton", _button_layout("Companion.window"))
    style.configure("Window.TButton", font=ui_font(9, "bold", root=root), foreground=ACCENT, width=2)
    style.map("Window.TButton", foreground=[("disabled", BUTTON_DISABLED_TEXT), ("active", "#ffffff")])
    style.layout("Close.TButton", _button_layout("Companion.close"))
    style.configure("Close.TButton", font=ui_font(9, "bold", root=root), foreground="#ffffff", width=2)
    style.map("Close.TButton", foreground=[("disabled", BUTTON_DISABLED_TEXT)])
    style.configure("Agent.TButton", font=ui_font(8, root=root), width=0)
    style.configure("Touch.TButton", font=display_font(root, 11), width=0)
    style.layout("TMenubutton", [("Companion.button", {"sticky": "nswe", "children": [
        ("Menubutton.padding", {"sticky": "nswe", "children": [
            ("Menubutton.indicator", {"side": "right", "sticky": ""}),
            ("Menubutton.label", {"sticky": "nswe"})]})]})])
    style.configure("TMenubutton", font=display_font(root, 10), foreground=BUTTON_TEXT,
                    background=BACKGROUND, arrowcolor=ACCENT, width=0)
    style.map("TMenubutton", foreground=[("disabled", BUTTON_DISABLED_TEXT), ("active", BUTTON_HOVER_TEXT)])
    style.layout("Settings.TMenubutton", _button_layout("Companion.button", "Menubutton.padding",
                                                        "Menubutton.label"))
    style.configure("Settings.TMenubutton", width=0)
    # clam draws tab and page outlines in its own light grey unless all three edge colors are set.
    style.configure("TNotebook", background=PANEL, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE)
    style.configure("TNotebook.Tab", background=TITLE, foreground=MUTED, bordercolor=EDGE,
                    lightcolor=EDGE, darkcolor=EDGE, font=display_font(root, 10))
    style.map("TNotebook.Tab", background=[("selected", PANEL), ("active", "#2c2113")],
              foreground=[("selected", ACCENT), ("active", TEXT)])
    style.configure("Touch.TNotebook", background=PANEL, bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE)
    style.configure("Touch.TNotebook.Tab", background=TITLE, foreground=MUTED, bordercolor=EDGE,
                    lightcolor=EDGE, darkcolor=EDGE, font=display_font(root, 11))
    style.map("Touch.TNotebook.Tab", background=[("selected", PANEL), ("active", "#2c2113")],
              foreground=[("selected", ACCENT), ("active", TEXT)])
    style.configure("TFrame", background=PANEL)
    style.configure("TLabel", background=PANEL, foreground=TEXT)
    style.configure("TPanedwindow", background=PANEL)
    style.configure("Sash", background=PANEL, bordercolor=EDGE, lightcolor=EDGE,
                    darkcolor=BACKGROUND, gripcount=5)
    _indicator_elements(root, style)
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, background=PANEL, foreground=TEXT, font=ui_font(10, root=root), focuscolor=ACCENT)
        style.map(name, background=[("active", PANEL)], foreground=[("active", ACCENT)])
    style.configure("Horizontal.TScale", background="#c49c46", troughcolor=EDITOR, bordercolor=EDGE,
                    lightcolor="#f7df93", darkcolor="#6e4f19")
    style.map("Horizontal.TScale", background=[("active", "#e0b858")])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    font=ui_font(10, root=root), borderwidth=0,
                    bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE)
    style.map("Treeview", background=[("selected", "#47380f")], foreground=[("selected", ACCENT)])
    style.configure("Treeview.Heading", background=TITLE, foreground=TEXT, font=display_font(root, 10),
                    bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE)
    style.map("Treeview.Heading", background=[("active", TITLE)])
    for name in ("TEntry", "TSpinbox"):
        style.configure(name, foreground=TEXT, fieldbackground=EDITOR, background=TITLE,
                        bordercolor=EDGE, lightcolor=EDGE, darkcolor=BACKGROUND,
                        arrowcolor=ACCENT, insertcolor=TEXT)
        style.map(name, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", "#c49c46")])
    style.configure("TCombobox", font=ui_font(10, root=root), foreground=TEXT,
                    fieldbackground=EDITOR, background=TITLE, bordercolor=EDGE,
                    lightcolor=EDGE, darkcolor=BACKGROUND, arrowcolor=ACCENT)
    style.map("TCombobox", fieldbackground=[("readonly", EDITOR)],
              foreground=[("readonly", TEXT)], selectbackground=[("readonly", EDITOR)],
              selectforeground=[("readonly", TEXT)], background=[("active", "#3a2c18")],
              bordercolor=[("focus", ACCENT)])
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#701a10")
    root.option_add("*TCombobox*Listbox.selectForeground", ACCENT)
    # A slim dark track and a gold thumb, like the game's scroll bars.
    style.configure("Vertical.TScrollbar", background="#7a5d28", troughcolor=EDITOR,
                    bordercolor="#050403", arrowcolor=ACCENT, lightcolor="#d8b158",
                    darkcolor="#3d2c10", gripcount=0)
    style.map("Vertical.TScrollbar", background=[("pressed", "#c49c46"), ("active", "#9c7835")],
              arrowcolor=[("disabled", "#5c5446")])
    style.configure("Horizontal.TScrollbar", background="#7a5d28", troughcolor=EDITOR,
                    bordercolor="#050403", arrowcolor=ACCENT, lightcolor="#d8b158",
                    darkcolor="#3d2c10", gripcount=0)
    style.map("Horizontal.TScrollbar", background=[("pressed", "#c49c46"), ("active", "#9c7835")])
    # The waiting bar under a chat (BusyBar) otherwise keeps clam's light-grey trough.
    style.configure("Horizontal.TProgressbar", background="#c49c46", troughcolor=EDITOR,
                    bordercolor=EDGE, lightcolor="#f7df93", darkcolor="#6e4f19")


def _modern_theme(root):
    from tkinter import ttk
    style, colors = ttk.Style(root), palette(root)
    refresh_fonts(root)
    style.configure(".", font=ui_font(10, root=root), background=colors.PANEL, foreground=colors.TEXT,
                    bordercolor=colors.EDGE, lightcolor=colors.EDGE, darkcolor=colors.EDGE,
                    troughcolor=colors.EDITOR, selectbackground=colors.SELECT, selectforeground=colors.TEXT)
    style.configure("TButton", font=ui_font(9, root=root), width=0,
                    anchor="center", background=colors.EDITOR, foreground=colors.TEXT,
                    borderwidth=1, relief="flat", focusthickness=1, focuscolor=colors.ACCENT)
    style.map("TButton", background=[("disabled", colors.TITLE), ("pressed", colors.SELECT),
                                     ("active", colors.HOVER)],
              foreground=[("disabled", "#748299"), ("active", colors.ACCENT)],
              bordercolor=[("focus", colors.ACCENT), ("active", colors.ACCENT)])
    style.configure("Primary.TButton", background=colors.ACCENT, foreground="#111722")
    style.map("Primary.TButton", background=[("disabled", colors.EDITOR), ("pressed", "#54bccb"),
                                             ("active", "#a4f3f5")],
              foreground=[("disabled", "#748299"), ("!disabled", "#111722")])
    style.configure("Window.TButton", font=ui_font(9, root=root), width=2)
    style.configure("Close.TButton", font=ui_font(9, root=root), width=2)
    style.map("Close.TButton", background=[("pressed", "#a33b3b"), ("active", "#c0392b")],
              foreground=[("active", "#ffffff")])
    style.configure("Agent.TButton", font=ui_font(8, root=root), width=0)
    style.configure("Touch.TButton", font=ui_font(11, root=root), width=0)
    style.configure("TMenubutton", background=colors.EDITOR, arrowcolor=colors.ACCENT, relief="flat")
    style.map("TMenubutton", background=[("active", colors.HOVER)])
    style.layout("Settings.TMenubutton", [("Menubutton.border", {"sticky": "nswe", "children": [
        ("Menubutton.padding", {"sticky": "nswe", "children": [("Menubutton.label", {"sticky": "nswe"})]})]})])
    style.configure("Settings.TMenubutton", width=0)
    style.configure("TNotebook", background=colors.PANEL, borderwidth=0)
    style.configure("TNotebook.Tab", background=colors.TITLE, foreground=colors.MUTED,
                    font=ui_font(9, root=root))
    style.map("TNotebook.Tab", background=[("selected", colors.SELECT), ("active", colors.HOVER)],
              foreground=[("selected", colors.ACCENT), ("active", colors.TEXT)])
    style.configure("Touch.TNotebook", background=colors.PANEL, borderwidth=0)
    style.configure("Touch.TNotebook.Tab", background=colors.TITLE, foreground=colors.MUTED,
                    font=ui_font(11, root=root))
    style.map("Touch.TNotebook.Tab", background=[("selected", colors.SELECT), ("active", colors.HOVER)],
              foreground=[("selected", colors.ACCENT), ("active", colors.TEXT)])
    _indicator_elements(root, style)
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, background=colors.PANEL, foreground=colors.TEXT, focuscolor=colors.ACCENT)
        style.map(name, background=[("active", colors.PANEL)], foreground=[("active", colors.ACCENT)])
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(name, foreground=colors.TEXT, fieldbackground=colors.EDITOR,
                        background=colors.EDITOR, arrowcolor=colors.ACCENT,
                        insertcolor=colors.TEXT)
        style.map(name, fieldbackground=[("readonly", colors.EDITOR)],
                  foreground=[("readonly", colors.TEXT)], selectbackground=[("readonly", colors.SELECT)],
                  selectforeground=[("readonly", colors.TEXT)], bordercolor=[("focus", colors.ACCENT)],
                  background=[("active", colors.HOVER)])
    style.configure("Treeview", background=colors.PANEL, fieldbackground=colors.PANEL,
                    foreground=colors.TEXT, font=ui_font(10, root=root), borderwidth=0)
    style.map("Treeview", background=[("selected", colors.SELECT)], foreground=[("selected", colors.TEXT)])
    style.configure("Vertical.TScrollbar", background=colors.EDGE, troughcolor=colors.PANEL,
                    arrowcolor=colors.MUTED, borderwidth=0)
    style.map("Vertical.TScrollbar", background=[("active", colors.MUTED), ("pressed", colors.ACCENT)])
    import tkinter as tk
    thumb = tk.PhotoImage(master=root, width=16, height=20)
    thumb.put(colors.ACCENT, to=(2, 2, 14, 18))
    thumb.put(colors.TEXT, to=(4, 4, 12, 16))
    root._root()._companion_scale_thumb = thumb
    style.element_create("Modern.Scale.slider", "image", thumb, sticky="")
    style.layout("Horizontal.TScale", [("Horizontal.Scale.trough", {"sticky": "we", "children": [
        ("Modern.Scale.slider", {"side": "left", "sticky": ""})]})])
    style.configure("Horizontal.TScale", troughcolor=colors.EDITOR, borderwidth=1,
                    bordercolor=colors.EDGE, lightcolor=colors.EDGE, darkcolor=colors.EDGE)


def _style_sizes(root):
    """Paddings, row heights and indicator sizes that grow with the interface text size."""
    from tkinter import ttk
    style, px = ttk.Style(root), (lambda value: scaled_px(value, root))
    modern = is_modern(root)
    row = ui_font(10, root=root).metrics("linespace") + px(8 if modern else 9)
    style.configure("Treeview", rowheight=row)
    if modern:
        style.configure("TButton", padding=(px(8), px(3)))
        style.configure("Window.TButton", padding=(px(2), 0))
        style.configure("Close.TButton", padding=(px(2), 0))
        style.configure("Agent.TButton", padding=(px(4), px(1)))
        style.configure("Touch.TButton", padding=(px(12), px(8)))
        style.configure("TMenubutton", padding=(px(6), px(3)))
        style.configure("Settings.TMenubutton", padding=(px(5), px(2)))
        style.configure("TNotebook", tabmargins=(0, px(4), 0, px(2)))
        style.configure("TNotebook.Tab", padding=(px(10), px(5)))
        style.configure("Touch.TNotebook", tabmargins=(0, px(6), 0, px(4)))
        style.configure("Touch.TNotebook.Tab", padding=(px(14), px(9)))
        for name in ("TCheckbutton", "TRadiobutton"):
            style.configure(name, padding=(0, px(3)))
        for name in ("TEntry", "TSpinbox", "TCombobox"):
            style.configure(name, padding=px(3))
        style.configure("Vertical.TScrollbar", arrowsize=px(12))
        _draw_indicators(root)
        colors, thumb = palette(root), root._root()._companion_scale_thumb
        thumb.blank()
        thumb.configure(width=px(16), height=px(20))
        thumb.put(colors.ACCENT, to=(px(2), px(2), px(14), px(18)))
        thumb.put(colors.TEXT, to=(px(4), px(4), px(12), px(16)))
        return
    # With the image element's own padding of (4, 3), these keep the earlier Classic controls'
    # outer widths at 100%, so dialogs sized for them still fit; heights are a pixel or two less.
    style.configure("TButton", padding=(px(7), px(2)))
    style.configure("Primary.TButton", padding=(px(9), px(3)))
    style.configure("Window.TButton", padding=(px(2), 0))
    style.configure("Close.TButton", padding=(px(2), 0))
    style.configure("Agent.TButton", padding=(px(4), 0))
    style.configure("Touch.TButton", padding=(px(13), px(9)))
    style.configure("TMenubutton", padding=(px(6), px(2)))
    style.configure("Settings.TMenubutton", padding=(px(3), 0))
    style.configure("TNotebook", tabmargins=(px(3), px(2), px(3), 0))
    style.configure("TNotebook.Tab", padding=(px(10), px(3)))
    style.configure("Touch.TNotebook", tabmargins=(px(4), px(4), px(4), 0))
    style.configure("Touch.TNotebook.Tab", padding=(px(14), px(9)))
    style.configure("Sash", sashthickness=px(6))
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, padding=(0, px(2)))
    for name in ("TEntry", "TSpinbox"):
        style.configure(name, padding=px(3))
    style.configure("TCombobox", padding=px(2))
    style.configure("Vertical.TScrollbar", arrowsize=px(14))
    style.configure("Horizontal.TScrollbar", arrowsize=px(14))
    # clam sizes a slider's thickness by arrowsize and its grip by sliderlength.
    style.configure("Horizontal.TScale", arrowsize=px(14), sliderlength=px(30))
    _draw_indicators(root)


def apply_theme(root, name=None):
    """Switch in place so draft widgets, workers and sessions keep their identity."""
    from tkinter import ttk
    owner = root._root()
    old = palette(root)
    name = name if name in PALETTES else getattr(owner, "_companion_theme", "classic")
    owner._companion_theme = name
    style = ttk.Style(root)
    theme_name = "companion_" + name
    if style.theme_use() == theme_name:
        # Tk sizes a named font when it is configured; a later `tk scaling` needs a re-measure,
        # and pixel sizes follow the display scaling too.
        if _scaling_changed(owner):
            refresh_fonts(owner)
            _style_sizes(owner)
            _refresh_sizes(owner)
        return
    if theme_name not in style.theme_names():
        style.theme_create(theme_name, parent="clam")
        style.theme_use(theme_name)
        (_modern_theme if name == "modern" else _classic_theme)(root)
    else:
        style.theme_use(theme_name)
        refresh_fonts(root)
    _style_sizes(root)
    colors = palette(root)
    for option, value in (("background", colors.PANEL), ("foreground", colors.TEXT),
                          ("selectBackground", colors.SELECT), ("selectForeground", colors.TEXT)):
        root.option_add("*TCombobox*Listbox." + option, value)
    if old != colors:
        _recolor(owner, old, colors)


def apply_text_size(root, percent=None):
    """Grow or shrink every companion font, control and window minimum in place.

    Returns True when the size changed. Unsupported values fall back to the default size.
    """
    owner = root._root()
    scale = text_size_value(percent) / 100
    if abs(getattr(owner, "_companion_text_scale", 1.0) - scale) < 1e-9:
        return False
    owner._companion_text_scale = scale
    refresh_fonts(owner)
    if getattr(owner, "_companion_theme", None) is not None:
        _style_sizes(owner)
    _refresh_sizes(owner)
    return True


def _refresh_sizes(widget):
    if hasattr(widget, "_companion_appearance"):
        from .appearance import style_text
        settings, composer = widget._companion_appearance
        style_text(widget, settings, composer=composer)
    _refresh_icon(widget)
    for hook in ("_companion_theme_refresh", "_companion_text_refresh"):
        if hasattr(widget, hook):
            getattr(widget, hook)()
    for child in widget.winfo_children():
        _refresh_sizes(child)


def _recolor(widget, old, new):
    """Update native Tk controls; ttk controls inherit the active named theme."""
    mapping = {getattr(old, key): getattr(new, key) for key in old.__dataclass_fields__}
    options = widget.keys()
    for key in ("background", "foreground", "activebackground", "activeforeground", "disabledforeground",
                "highlightbackground", "highlightcolor", "insertbackground", "selectbackground",
                "selectforeground", "selectcolor"):
        if key in options:
            color = str(widget.cget(key))
            if color in mapping:
                widget.configure(**{key: mapping[color]})
    _refresh_icon(widget)
    if hasattr(widget, "_companion_appearance"):
        from .appearance import style_text
        settings, composer = widget._companion_appearance
        style_text(widget, settings, composer=composer)
    if hasattr(widget, "_companion_theme_refresh"):
        widget._companion_theme_refresh()
    for child in widget.winfo_children():
        _recolor(child, old, new)


def menu(parent):
    import tkinter as tk
    colors = palette(parent)
    return tk.Menu(parent, tearoff=False, bg=colors.PANEL, fg=colors.TEXT, activebackground=colors.HOVER,
                   activeforeground=colors.ACCENT, disabledforeground=colors.MUTED, selectcolor=colors.ACCENT,
                   font=ui_font(10, root=parent), relief="flat", borderwidth=1)


class BusyBar:
    """An indeterminate bar shown only while slow local work runs, so a pending read looks pending."""

    def __init__(self, parent, **pack):
        from tkinter import ttk
        self.bar = ttk.Progressbar(parent, mode="indeterminate")
        self.pack, self.shown = pack, False

    def set(self, busy):
        if busy and not self.shown:
            self.bar.pack(**self.pack)
            self.bar.start(15)
        elif not busy and self.shown:
            self.bar.stop()
            self.bar.pack_forget()
        self.shown = busy
