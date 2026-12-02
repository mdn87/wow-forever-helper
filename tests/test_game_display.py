"""How large the game draws its text, worked out from synthetic settings, snapshots and sizes only.

No game folder, game window or real Config.wtf is read: every file here is written by the test.
"""

import re
import shutil
from pathlib import Path

import pytest

from wow_helper import game_display
from wow_helper.game_display import GameNotFound, read_game_text, read_ui_cvars, snapshot_display, suggest
from wow_helper.savedvars import parse

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOT = FIXTURES / "savedvariables_check.lua"   # synthetic addon 0.4.3 snapshot with a display table

# Synthetic Config.wtf lines, hand-written for tests and not taken from a game client.
CONFIG = "\n".join([
    'SET accountName "synthetic@example.com"',
    'SET uiscale "0.75"',
    'SET useUiScale "1"',
    'SET gxWindowedResolution "2560x1440"',
    'SET gxMaximize "1"',
    'SET gxFullscreenResolution "{}"'.format("9" * 40),
    'SET portal "XX"',
    "",
])


class Recording:
    """Stands in for the value pattern and remembers every line whose value was parsed."""

    def __init__(self, pattern):
        self.pattern, self.lines = pattern, []

    def match(self, line):
        self.lines.append(line)
        return self.pattern.match(line)


def test_only_allowlisted_settings_are_read_and_other_values_are_never_parsed(tmp_path, monkeypatch):
    config = tmp_path / "Config.wtf"
    config.write_text(CONFIG, encoding="utf-8")
    recording = Recording(game_display._VALUE)
    monkeypatch.setattr(game_display, "_VALUE", recording)
    assert read_ui_cvars(config) == {"uiScale": "0.75", "useUiScale": "1",
                                     "gxWindowedResolution": "2560x1440", "gxMaximize": "1"}
    assert recording.lines and not any(re.search("account|portal", line, re.I) for line in recording.lines)


def test_a_missing_or_oversized_settings_file_reads_as_empty(tmp_path):
    assert read_ui_cvars(tmp_path / "missing.wtf") == {}
    large = tmp_path / "Config.wtf"
    large.write_text('SET uiScale "0.75"\n' + "#" * game_display.MAX_CONFIG_BYTES, encoding="utf-8")
    assert read_ui_cvars(large) == {}


def test_the_snapshot_display_table_keeps_only_sane_numbers():
    parsed = parse(SNAPSHOT.read_text(encoding="utf-8"))
    assert snapshot_display(parsed) == {"uiScale": 1.0, "useUiScale": False, "effectiveScale": 0.8999999761581421,
                                        "physicalWidth": 2560.0, "physicalHeight": 1440.0, "chatFontSize": 14.0,
                                        "chatScale": 0.8999999761581421}
    odd = {"WoWCompanionDB": {"display": {"effectiveScale": 50, "chatFontSize": "big", "physicalHeight": True,
                                          "useUiScale": "1", "uiScale": "0.8"}}}
    assert snapshot_display(odd) == {"uiScale": 0.8}
    assert snapshot_display({"WoWCompanionDB": {"display": []}}) == snapshot_display([]) == {}


def test_the_addon_scale_and_chat_text_give_an_exact_match():
    found = suggest(tk_pixels_per_point=4 / 3, height=1440, height_source="game window",
                    display={"effectiveScale": .9, "chatFontSize": 14, "chatScale": .9},
                    cvars={"useUiScale": "1", "uiScale": "0.5"}, edition="Classic Forever")
    assert (found.percent, found.scale_source, found.reference, found.estimated) == (160, "addon", "chat", False)
    assert round(found.game_pixels, 3) == 23.625 and round(found.companion_pixels, 3) == 14.667


def test_a_scaled_chat_frame_counts_its_own_scale():
    found = suggest(tk_pixels_per_point=4 / 3, height=1440, height_source="game window",
                    display={"effectiveScale": .9, "chatFontSize": 14, "chatScale": 1.08})
    assert found.percent == 195 and found.reference_units == 14


def test_the_settings_scale_applies_only_when_use_ui_scale_is_on():
    on = suggest(tk_pixels_per_point=4 / 3, height=1080, height_source="settings",
                 cvars={"useUiScale": "1", "uiScale": "0.75"}, edition="Classic Era")
    assert (on.percent, on.scale_source, on.reference) == (95, "settings", "interface")
    assert on.describe() == (
        "Classic Era draws its interface at UI scale 0.75 (from the game settings) on a 1080-pixel-tall "
        "screen (from the game's resolution setting). Its interface text is about 13 pixels tall; "
        "the companion's is 13 pixels at 100%.")
    off = suggest(tk_pixels_per_point=4 / 3, height=1080, height_source="settings",
                  cvars={"useUiScale": "0", "uiScale": "0.75"})
    assert off.scale_source == "automatic" and off.estimated and off.percent == 125


def test_sizes_outside_the_range_are_capped_and_say_so():
    tall = suggest(tk_pixels_per_point=4 / 3, height=1728, height_source="game window", edition="Classic Forever")
    assert tall.percent == 200 and round(tall.ratio, 3) == 2.025
    assert tall.describe() == (
        "Classic Forever draws its interface at an automatic UI scale (taken as 1.00) on a 1728-pixel-tall "
        "game window. Its interface text is about 27 pixels tall; the companion's is 13 pixels at 100%. "
        "Matching it needs more than 200%, the largest size. Estimated: update and enable the companion addon, "
        "then /reload, to read the game's exact scale.")
    short = suggest(tk_pixels_per_point=4 / 3, height=600, height_source="screen")
    assert short.percent == 80 and "needs less than 80%" in short.describe()
    assert "(the game window was not found)" in short.describe()


class FakeRoot:
    """Only what the reader asks of a Tk root: the Tk scaling and the screen height."""

    def __init__(self):
        self.tk = self

    def call(self, *args):
        assert args == ("tk", "scaling")
        return 4 / 3

    def winfo_screenheight(self):
        return 900


@pytest.fixture
def install(tmp_path):
    wtf = tmp_path / "World of Warcraft" / "_forever_" / "WTF"
    saved = wtf / "Account" / "000000000" / "SavedVariables"
    saved.mkdir(parents=True)
    (wtf / "Config.wtf").write_text(CONFIG, encoding="utf-8")
    shutil.copyfile(SNAPSHOT, saved / "WoWCompanion.lua")
    return tmp_path / "World of Warcraft"


def roots_of(*paths):
    return lambda _configured=None: list(paths)


def test_the_game_window_height_and_addon_scale_come_first(install, tmp_path):
    asked = []

    def window(flavor):
        asked.append(flavor)
        return 1600

    found = read_game_text(FakeRoot(), roots_fn=roots_of(install), window_height=window)
    assert asked == ["_forever_"]
    assert (found.percent, found.height, found.height_source, found.scale_source) == (180, 1600, "game window", "addon")
    assert found.edition == "Classic Forever" and str(tmp_path) not in found.describe()


def test_without_the_game_window_the_addon_screen_size_is_used(install):
    found = read_game_text(FakeRoot(), roots_fn=roots_of(install), window_height=lambda _flavor: None)
    assert (found.height, found.height_source, found.percent) == (1440, "addon", 160)


def test_without_a_snapshot_the_settings_file_supplies_scale_and_resolution(install):
    for snapshot in install.glob("_forever_/WTF/Account/*/SavedVariables/WoWCompanion.lua"):
        snapshot.unlink()
    found = read_game_text(FakeRoot(), roots_fn=roots_of(install), window_height=lambda _flavor: None)
    assert (found.scale_source, found.height_source, found.height, found.percent) == ("settings", "settings", 1440, 125)
    (install / "_forever_" / "WTF" / "Config.wtf").write_text('SET useUiScale "0"\n', encoding="utf-8")
    found = read_game_text(FakeRoot(), roots_fn=roots_of(install), window_height=lambda _flavor: None)
    assert (found.scale_source, found.height_source, found.height) == ("automatic", "screen", 900)


def test_no_install_or_no_played_edition_says_so_without_a_path(install, tmp_path):
    with pytest.raises(GameNotFound, match="^No WoW install was found") as none:
        read_game_text(FakeRoot(), roots_fn=roots_of(), window_height=lambda _flavor: None)
    shutil.rmtree(install / "_forever_" / "WTF")
    with pytest.raises(GameNotFound, match="^No played WoW edition was found") as unplayed:
        read_game_text(FakeRoot(), roots_fn=roots_of(install), window_height=lambda _flavor: None)
    for error in (none.value, unplayed.value):
        assert str(tmp_path) not in str(error)


def test_the_window_height_is_none_when_the_game_is_not_running(monkeypatch):
    from wow_helper import screen_capture
    from wow_helper.chat import ChatError

    def no_game(_flavor):
        raise ChatError("Synthetic: no game window")

    monkeypatch.setattr(screen_capture, "game_window", no_game)
    assert game_display.game_window_height("_forever_") is None
