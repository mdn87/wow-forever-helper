"""How large the game draws its interface text, so the companion can size its own text to match.

The game lays out its interface in units: the screen is 768 units tall at an effective scale of
1.0, so one unit is ``render height / 768 * effective scale`` pixels. Three read-only sources,
each optional, describe that scale. Nothing is written to the game folder and nothing read
here is printed or logged.

1. The companion addon's snapshot ``display`` table (addon 0.4.3 and later). The addon reads
   the effective interface scale, the render size and the chat font size inside the game.
2. The edition's ``WTF/Config.wtf``, read line by line. Only the names in ``UI_CVARS`` are kept;
   every other line, including the account name, is skipped without its value being parsed.
3. The game window's client height (a window size query, no game input), or else the screen.

With "Use UI Scale" off the game picks its own scale from the resolution, which only the
addon can read; without it that scale is taken as 1.0 and the result is marked as estimated.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re

from . import wtf

UI_CVARS = ("uiScale", "useUiScale", "gxWindowedResolution", "gxFullscreenResolution", "gxMaximize")
MAX_CONFIG_BYTES = 1_000_000
REFERENCE_HEIGHT = 768
# The game's normal interface text is 12 units tall; the companion's body text is 10 points.
GAME_BODY_UNITS, COMPANION_BODY_POINTS = 12, 10
# Chat text compares with the companion's own chat text, 11 points by default.
COMPANION_CHAT_POINTS = 11
STEP = 5

_NAME = re.compile(r"\s*SET\s+([A-Za-z0-9_]{1,64})\s")
_VALUE = re.compile(r'\s*SET\s+[A-Za-z0-9_]+\s+"([^"\r\n]{0,32})"\s*$')
_RESOLUTION = re.compile(r"(\d{3,5})\s*x\s*(\d{3,5})")


def read_ui_cvars(path):
    """The allowlisted interface settings in one Config.wtf, as strings; {} when unreadable."""
    allowed = {name.casefold(): name for name in UI_CVARS}
    found = {}
    try:
        path = Path(path)
        if path.stat().st_size > MAX_CONFIG_BYTES:
            return {}
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                name = _NAME.match(line)
                if name is None or name.group(1).casefold() not in allowed:
                    continue
                value = _VALUE.match(line)
                if value is not None:
                    found[allowed[name.group(1).casefold()]] = value.group(1)
    except OSError:
        return {}
    return found


def _number(value, low, high):
    if type(value) in (int, float) and low <= value <= high:
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if low <= number <= high else None
    return None


def snapshot_display(parsed):
    """The addon's `display` table from a parsed snapshot, keeping only sane numbers."""
    db = parsed.get("WoWCompanionDB") if isinstance(parsed, dict) else None
    raw = db.get("display") if isinstance(db, dict) else None
    if not isinstance(raw, dict):
        return {}
    display = {}
    for key, low, high in (("effectiveScale", .2, 4), ("uiScale", .2, 4), ("physicalHeight", 200, 20000),
                           ("physicalWidth", 200, 40000), ("chatFontSize", 4, 64), ("chatScale", .2, 4)):
        number = _number(raw.get(key), low, high)
        if number is not None:
            display[key] = number
    if type(raw.get("useUiScale")) is bool:
        display["useUiScale"] = raw["useUiScale"]
    return display


@dataclass(frozen=True)
class GameText:
    """A suggested companion text size and how it was worked out."""

    percent: int
    ratio: float
    pixels_per_unit: float
    scale: float
    scale_source: str      # "addon", "settings" or "automatic"
    height: int
    height_source: str     # "game window", "addon", "settings" or "screen"
    reference: str         # "chat" or "interface"
    reference_units: float
    game_pixels: float
    companion_pixels: float
    edition: str

    @property
    def estimated(self):
        return self.scale_source == "automatic"

    def describe(self):
        """A path-free explanation of the suggestion, for the Interface dialog."""
        from .theme import MAX_TEXT_SIZE, MIN_TEXT_SIZE
        what = f"chat text (size {self.reference_units:g})" if self.reference == "chat" else "interface text"
        scale = {"addon": f"UI scale {self.scale:.2f} (read by the addon)",
                 "settings": f"UI scale {self.scale:.2f} (from the game settings)"}.get(
                     self.scale_source, "an automatic UI scale (taken as 1.00)")
        surface = {"game window": "game window",
                   "addon": "screen (read by the addon)",
                   "settings": "screen (from the game's resolution setting)"}.get(
                       self.height_source, "screen (the game window was not found)")
        sentences = [
            f"{self.edition} draws its interface at {scale} on a {self.height}-pixel-tall {surface}.",
            f"Its {what} is about {self.game_pixels:.0f} pixels tall; "
            f"the companion's is {self.companion_pixels:.0f} pixels at 100%.",
        ]
        if self.ratio * 100 > MAX_TEXT_SIZE:
            sentences.append(f"Matching it needs more than {MAX_TEXT_SIZE}%, the largest size.")
        elif self.ratio * 100 < MIN_TEXT_SIZE:
            sentences.append(f"Matching it needs less than {MIN_TEXT_SIZE}%, the smallest size.")
        if self.estimated:
            sentences.append("Estimated: update and enable the companion addon, then /reload, "
                             "to read the game's exact scale.")
        return " ".join(sentences)


def suggest(*, tk_pixels_per_point, height, height_source, display=None, cvars=None, edition="WoW"):
    """Work out the companion text size that matches the game's text, from already-read values."""
    display, cvars = display or {}, cvars or {}
    if "effectiveScale" in display:
        scale, scale_source = display["effectiveScale"], "addon"
    elif cvars.get("useUiScale") == "1" and _number(cvars.get("uiScale"), .2, 4) is not None:
        scale, scale_source = _number(cvars["uiScale"], .2, 4), "settings"
    else:
        scale, scale_source = 1.0, "automatic"
    pixels_per_unit = height / REFERENCE_HEIGHT * scale
    if "chatFontSize" in display:
        units = display["chatFontSize"] * display.get("chatScale", scale) / scale
        reference, points = "chat", COMPANION_CHAT_POINTS
    else:
        units, reference, points = GAME_BODY_UNITS, "interface", COMPANION_BODY_POINTS
    game_pixels = units * pixels_per_unit
    companion_pixels = points * tk_pixels_per_point
    ratio = game_pixels / companion_pixels
    percent = int(round(ratio * 100 / STEP) * STEP)
    from .theme import MAX_TEXT_SIZE, MIN_TEXT_SIZE
    return GameText(percent=max(MIN_TEXT_SIZE, min(MAX_TEXT_SIZE, percent)), ratio=ratio,
                    pixels_per_unit=pixels_per_unit, scale=scale, scale_source=scale_source,
                    height=int(height), height_source=height_source, reference=reference,
                    reference_units=display.get("chatFontSize", units), game_pixels=game_pixels,
                    companion_pixels=companion_pixels, edition=edition)


def game_window_height(flavor):
    """The client height of the edition's one visible game window, or None."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    from .chat import ChatError
    from .screen_capture import game_window
    try:
        window = game_window(flavor)
    except (ChatError, OSError):
        return None
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetClientRect.restype = wintypes.BOOL
    rect = wintypes.RECT()
    if not user.GetClientRect(window, ctypes.byref(rect)):
        return None
    height = rect.bottom - rect.top
    return height if height >= 200 else None


def _resolution_height(cvars):
    for name in ("gxWindowedResolution", "gxFullscreenResolution"):
        match = _RESOLUTION.fullmatch(cvars.get(name, "").strip())
        if match:
            return int(match.group(2))
    return None


class GameNotFound(Exception):
    """No game install or edition to read. The message is safe to show and holds no path."""


def read_game_text(root, *, settings_path=None, roots_fn=wtf.roots, window_height=game_window_height):
    """Read the newest edition's interface scale and suggest a companion text size.

    Raises GameNotFound with a path-free reason when there is no install to read.
    """
    from .savedvars import SavedVariablesError, read_stable
    configured = wtf.load_settings(settings_path).get("wow_root") if settings_path else None
    install_roots = roots_fn(configured)
    if not install_roots:
        raise GameNotFound("No WoW install was found. Set the game folder in WoW setup & addon health.")
    newest = wtf.newest(install_roots)
    display = {}
    if newest is not None:
        flavor, path = newest
        try:
            parsed, _ = read_stable(path, wait=0.2)
        except SavedVariablesError:
            parsed = {}
        display = snapshot_display(parsed)
        config = Path(path).parents[3] / "Config.wtf"
    else:
        candidates = [(folder.name, folder / "WTF" / "Config.wtf") for install in install_roots
                      for folder in wtf.flavors(install) if (folder / "WTF" / "Config.wtf").is_file()]
        if not candidates:
            raise GameNotFound("No played WoW edition was found to read.")
        preferred = [item for item in candidates if item[0] == "_forever_"] or candidates
        flavor, config = preferred[0]
    cvars = read_ui_cvars(config)
    height, source = window_height(flavor), "game window"
    if height is None and "physicalHeight" in display:
        height, source = int(display["physicalHeight"]), "addon"
    if height is None:
        height, source = _resolution_height(cvars), "settings"
    if height is None:
        height, source = root.winfo_screenheight(), "screen"
    return suggest(tk_pixels_per_point=float(root.tk.call("tk", "scaling")), height=height,
                   height_source=source, display=display, cvars=cvars,
                   edition=wtf.edition_label(flavor))
