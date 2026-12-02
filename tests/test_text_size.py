"""Interface text size: named fonts, window minimums, saved chat colors and the Interface dialog.

Synthetic windows and settings only. The game reader is replaced, so no game folder is read.
"""

import json

import pytest

from test_workspace import manager_factory, settle  # noqa: F401
from wow_helper import game_display
from wow_helper.appearance import DEFAULTS, appearance_font, appearance_settings
from wow_helper.theme import apply_text_size, display_font, scaled_px, text_size, ui_font


@pytest.fixture
def text_root(desktop):
    tk, root = desktop
    yield tk, root
    apply_text_size(root, 100)


def test_named_fonts_follow_the_text_size_together(text_root):
    _tk, root = text_root
    body = ui_font(10, root=root)
    bold = ui_font(10, "bold", root=root)
    assert ui_font(10, root=root) is body and bold is not body
    assert apply_text_size(root, 150) is True
    assert (body.cget("size"), bold.cget("size"), text_size(root), scaled_px(404, root)) == (15, 15, 150, 606)
    assert bold.cget("weight") == "bold"
    assert apply_text_size(root, 150) is False


@pytest.mark.parametrize("raw, expected", [(999, 200), (10, 80), ("150", 100), (None, 100), (True, 100)])
def test_unsupported_text_sizes_are_bounded_or_fall_back(text_root, raw, expected):
    _tk, root = text_root
    apply_text_size(root, 120)
    apply_text_size(root, raw)
    assert text_size(root) == expected
    assert ui_font(10, root=root).cget("size") == round(10 * expected / 100)


def test_display_font_is_the_serif_face_in_classic_and_segoe_in_modern(text_root):
    from wow_helper.theme import apply_theme
    _tk, root = text_root
    heading = display_font(root, 13)
    try:
        apply_theme(root, "modern")
        assert heading.actual("family") == "Segoe UI"
        apply_theme(root, "classic")
        assert heading.actual("family") in {"Marcellus", "Georgia"}
    finally:
        apply_theme(root, "classic")


def test_window_minimums_grow_with_the_text_size_and_the_window_follows(text_root):
    from wow_helper.window_frame import WindowFrame
    tk, parent = text_root
    top = tk.Toplevel(parent)
    try:
        chrome = WindowFrame(top, title="Synthetic", minimum=(300, 200))
        chrome.place("300x200+40+40")
        top.update()
        assert tuple(top.minsize()) == (300, 200)
        apply_text_size(parent, 150)
        top.update()
        assert tuple(top.minsize()) == (450, 300) == chrome.minimum
        assert (top.winfo_width(), top.winfo_height()) >= (450, 300)
        apply_text_size(parent, 100)
        assert tuple(top.minsize()) == (300, 200)
    finally:
        top.destroy()


def test_check_boxes_radio_buttons_and_icons_grow_with_the_text(text_root):
    from tkinter import ttk
    from wow_helper.theme import _indicator_images, apply_theme, pixel_icon, settings_icon
    tk, root = text_root
    apply_theme(root, "classic")
    check, radio = ttk.Checkbutton(root, text="Synthetic"), ttk.Radiobutton(root, text="Synthetic")
    try:
        checked = _indicator_images(root)[("check", "on")]
        assert (checked.width(), checked.height()) == (18, 13)
        assert (settings_icon(root).width(), pixel_icon(root, "trash").height()) == (14, 14)
        root.update_idletasks()
        heights = check.winfo_reqheight(), radio.winfo_reqheight()
        apply_text_size(root, 200)
        root.update_idletasks()
        assert (checked.width(), checked.height()) == (36, 26)
        assert (settings_icon(root).width(), pixel_icon(root, "trash").height()) == (28, 28)
        assert check.winfo_reqheight() > 1.8 * heights[0] and radio.winfo_reqheight() > 1.8 * heights[1]
        # The box keeps a gold rim, a transparent margin before the label, and a gold mark when chosen.
        assert checked.get(3, 13) == (162, 129, 61) and checked.transparency_get(31, 13)
        assert checked.get(12, 15)[2] < 60 and checked.get(12, 15)[0] > 200
        apply_theme(root, "modern")
        assert checked.get(3, 13) == (53, 70, 95)
    finally:
        apply_theme(root, "classic")
        check.destroy()
        radio.destroy()


def test_an_icon_button_gets_the_larger_icon_when_the_text_grows(text_root):
    from tkinter import ttk
    from wow_helper.theme import pixel_icon, settings_icon
    tk, root = text_root
    cog = ttk.Button(root, image=settings_icon(root))
    trash = ttk.Button(root, image=pixel_icon(root, "trash"))
    trash._companion_icon_name = "trash"
    try:
        apply_text_size(root, 150)
        assert str(cog.cget("image")[0]) == str(settings_icon(root)) and settings_icon(root).width() == 21
        assert str(trash.cget("image")[0]) == str(pixel_icon(root, "trash"))
    finally:
        cog.destroy()
        trash.destroy()


def test_chat_text_keeps_its_chosen_points_at_the_interface_text_size(text_root):
    tk, root = text_root
    widget = tk.Text(root)
    try:
        apply_text_size(root, 150)
        assert appearance_font({"font_family": "Segoe UI", "font_size": 11}, widget) == ("Segoe UI", 17)
    finally:
        widget.destroy()


def test_a_window_saved_with_the_old_classic_colors_follows_the_interface_again():
    colors = ("background", "text", "user_text")
    old = {"background": "#252321", "text": "#EEE2C8", "user_text": "#ffda55", "font_size": 13}
    settings = appearance_settings(old)
    assert settings["use_theme_colors"] is True and settings["font_size"] == 13
    assert {key: settings[key] for key in colors} == {key: DEFAULTS[key] for key in colors}
    chosen = appearance_settings({**old, "text": "#ffffff"})
    assert chosen["use_theme_colors"] is False and chosen["background"] == "#252321"


def _matched(*_args, **_kwargs):
    return game_display.suggest(tk_pixels_per_point=4 / 3, height=1440, height_source="game window",
                                display={"effectiveScale": .9, "chatFontSize": 14, "chatScale": .9},
                                edition="Classic Forever")


def test_interface_dialog_previews_text_size_on_release_matches_the_game_and_saves(
        manager_factory, tmp_path, monkeypatch):  # noqa: F811
    manager = manager_factory()
    window = manager.windows[0]
    try:
        manager.show_interface(window)
        dialog = manager._interface_dialog
        dialog.root.update()
        assert dialog.size_percent.get() == "100%"
        assert dialog.root.title() == "Interface & text size"

        # Dragging only shows the size; releasing the slider applies it to every window.
        dialog.text_size.set(147.3)
        dialog.show_text_size()
        assert dialog.size_percent.get() == "145%" and text_size(manager.root) == 100
        dialog.size_slider.event_generate("<ButtonRelease-1>", x=4, y=4)
        dialog.root.update()
        assert text_size(manager.root) == 145 and dialog.text_size.get() == 145
        assert manager.interface["text_size"] == 100  # previewed, not saved

        monkeypatch.setattr(game_display, "read_game_text", _matched)
        dialog.match_button.invoke()
        assert dialog.chosen_text_size() == 160 and text_size(manager.root) == 160
        assert dialog.game_status.get() == (
            "Text size set to 160%. Classic Forever draws its interface at UI scale 0.90 (read by the addon) "
            "on a 1440-pixel-tall game window. Its chat text (size 14) is about 24 pixels tall; "
            "the companion's is 15 pixels at 100%.")

        def missing(*_args, **_kwargs):
            raise game_display.GameNotFound("No WoW install was found. Set the game folder in WoW setup & addon health.")

        monkeypatch.setattr(game_display, "read_game_text", missing)
        dialog.match_button.invoke()
        assert dialog.game_status.get().startswith("No WoW install was found.")
        assert text_size(manager.root) == 160

        dialog.reset()
        assert dialog.size_percent.get() == "100%" and dialog.game_status.get() == ""
        assert text_size(manager.root) == 100

        dialog.set_text_size(182)
        dialog.save_button.invoke()
        assert manager._interface_dialog is None
        assert manager.interface["text_size"] == 180 and text_size(manager.root) == 180
        saved = json.loads((tmp_path / "windows.json").read_text(encoding="utf-8"))
        assert saved["interface"]["text_size"] == 180
    finally:
        apply_text_size(manager.root, 100)


def test_cancel_restores_the_saved_text_size(manager_factory):  # noqa: F811
    manager = manager_factory()
    try:
        manager.show_interface(manager.windows[0])
        dialog = manager._interface_dialog
        dialog.set_text_size(130)
        assert text_size(manager.root) == 130
        dialog.close()
        assert text_size(manager.root) == 100 and manager.interface["text_size"] == 100
    finally:
        apply_text_size(manager.root, 100)
