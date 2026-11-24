"""Synthetic isolated-desktop tests for Play mode Slice 2 (mode switch, lossless state, Play shell, Next up, Character)."""

import json
import pytest

from test_workspace import SESSIONS, SyntheticActivities, manager_factory, settle  # noqa: F401
from wow_helper.chat import ChatError
from wow_helper.play_state import (
    PLAY_MINIMUM,
    adjacent_bounds,
    character_strip_summary,
    load_play_state,
    next_up_summary,
    pick_provider,
    read_ui_mode,
)


def test_fresh_install_defaults_to_play_mode_while_existing_dev_install_stays_intact(manager_factory, tmp_path):
    # Fresh install (no windows.json, no companion.json) starts in Play mode automatically.
    layout_path = tmp_path / "fresh" / "windows.json"
    manager = manager_factory(path=layout_path, ui_mode=None)
    assert manager.ui_mode == "play"
    assert len(manager.windows) == 1
    win = manager.windows[0]
    assert win.kind == "play_mode"
    assert win.topmost.get() is True
    settle(win.view)
    # Next up populated from synthetic fixture (turn-in comes first per quests.plan).
    assert "Turn in: Synthetic Delivery" in win.next_title_var.get()
    assert "12g 34s 56c" in win.char_strip_var.get()
    assert "12g 34s 56c gold" not in win.char_strip_var.get()
    assert "Repair: Legs 20%" in win.char_strip_var.get()
    manager.close()

    # Existing Dev windows.json without ui_mode stays in Dev mode until switched.
    dev_layout = tmp_path / "existing" / "windows.json"
    dev_mgr = manager_factory(path=dev_layout, ui_mode="dev")
    dev_mgr.windows[0].view._select_session(SESSIONS[0])
    settle(dev_mgr.windows[0].view)
    dev_mgr.windows[0].view.editor.insert("1.0", "Keep my existing Dev draft")
    dev_mgr.new_window(kind="journal")
    assert dev_mgr.save_layout()
    dev_mgr.close()

    assert read_ui_mode(dev_layout.with_name("companion.json"), dev_layout) == "dev"
    reopened = manager_factory(path=dev_layout, ui_mode=None)
    assert reopened.ui_mode == "dev"
    assert len(reopened.windows) == 2
    assert reopened.windows[0].view.editor.get("1.0", "end-1c") == "Keep my existing Dev draft"
    reopened.close()


def test_dev_play_dev_mode_round_trip_is_lossless_and_refuses_on_save_failure(manager_factory, tmp_path, monkeypatch):
    layout_path = tmp_path / "roundtrip" / "windows.json"
    manager = manager_factory(path=layout_path, ui_mode="dev")
    dev_chat = manager.windows[0]
    dev_chat.view._select_session(SESSIONS[0])
    settle(dev_chat.view)
    dev_chat.view.editor.insert("1.0", "Dev draft preserved")
    card = manager.pin_advice({"text": "Saved synthetic advice"}, "Example objective", "Example step")
    card.toggle_play()
    assert len(manager.windows) == 2

    # Save failure refuses switching and leaves Dev windows untouched.
    monkeypatch.setattr(manager, "save_layout", lambda: False)
    assert manager.switch_mode("play") is False
    assert manager.ui_mode == "dev"
    assert len(manager.windows) == 2
    monkeypatch.undo()

    # Successful Dev -> Play saves Dev windows.json and opens single Play window.
    assert manager.switch_mode("play") is True
    assert manager.ui_mode == "play"
    assert len(manager.windows) == 1
    pwin = manager.windows[0]
    settle(pwin.view)
    pwin.view.editor.insert("1.0", "Play draft preserved")
    pwin.toggle_gear_drawer()
    assert pwin.char_expanded is True
    assert manager.save_layout()

    # Switching Play -> Dev restores both Dev windows, draft, and pinned card intact.
    assert manager.switch_mode("dev") is True
    assert manager.ui_mode == "dev"
    assert len(manager.windows) == 2
    assert manager.windows[0].view.editor.get("1.0", "end-1c") == "Dev draft preserved"
    restored_card = next(w for w in manager.windows if w.kind == "play")
    assert restored_card.mode == "desk"
    assert restored_card.pin["objective"] == "Example objective"

    # Switching Dev -> Play again restores Play draft and gear drawer expansion.
    assert manager.switch_mode("play") is True
    pwin2 = manager.windows[0]
    settle(pwin2.view)
    assert pwin2.view.editor.get("1.0", "end-1c") == "Play draft preserved"
    assert pwin2.char_expanded is True
    manager.close()

    # Restart honors last chosen mode ("play") across sessions.
    restarted = manager_factory(path=layout_path, ui_mode=None)
    assert restarted.ui_mode == "play"
    assert restarted.windows[0].view.editor.get("1.0", "end-1c") == "Play draft preserved"
    restarted.close()


def test_corrupt_play_state_fails_closed_without_touching_windows_json(manager_factory, tmp_path):
    layout_path = tmp_path / "corrupt" / "windows.json"
    layout_path.parent.mkdir(parents=True)
    dev_raw = json.dumps({"version": 1, "windows": [{"id": "00000000-0000-0000-0000-000000000001", "number": 1, "kind": "chat"}]})
    layout_path.write_text(dev_raw, encoding="utf-8")
    play_path = layout_path.with_name("play.json")
    play_path.write_text("{corrupt", encoding="utf-8")

    with pytest.raises(ChatError, match="Play mode state"):
        load_play_state(play_path)
    with pytest.raises(ChatError, match="Play mode state"):
        manager_factory(path=layout_path, ui_mode="play")
    assert layout_path.read_text(encoding="utf-8") == dev_raw
    assert play_path.read_text(encoding="utf-8") == "{corrupt"


@pytest.mark.parametrize("theme", ["classic", "modern"])
def test_play_window_gear_table_empty_snapshot_and_min_size(manager_factory, tmp_path, theme):
    class MissingThenOk(SyntheticActivities):
        def __init__(self, path):
            super().__init__(path)
            self.missing = True
        def reports(self, steps, flavor):
            if self.missing:
                raise ChatError("No snapshot for this edition. Enable WoW Companion and /reload in game, then Refresh.")
            return super().reports(steps, flavor)

    act = MissingThenOk(tmp_path / "act")
    manager = manager_factory(path=tmp_path / "min" / "windows.json", activity=lambda: act, ui_mode="play")
    manager.preview_interface({"theme": theme})
    pwin = manager.windows[0]
    pwin.root.geometry(f"{PLAY_MINIMUM[0]}x{PLAY_MINIMUM[1]}+40+40")
    settle(pwin.view)
    manager.root.update()

    # Missing snapshot displays setup CTA and disables Ask how / Ask why.
    assert pwin.setup_cta_button.winfo_manager()
    assert str(pwin.ask_how_button["state"]) == "disabled"
    assert "no snapshot" in pwin.char_strip_var.get().lower()

    # Refresh after snapshot appears hides setup CTA, populates Next up & aligned gear table.
    act.missing = False
    pwin.refresh_snapshot()
    settle(pwin.view)
    manager.root.update()
    assert not pwin.setup_cta_button.winfo_manager()
    assert str(pwin.ask_how_button["state"]) == "normal"
    rows = [(pwin.gear_tree.item(i, "text"), pwin.gear_tree.item(i, "values"))
            for i in pwin.gear_tree.get_children()]
    assert ("Legs", ("12", "20% [LOW]")) in rows
    assert "900101" not in str(rows)
    assert pwin.view.send_button.winfo_ismapped()
    manager.preview_interface(None)


def test_play_state_helpers_provider_pick_adjacent_bounds_and_summaries():
    assert pick_provider(None, ["codex", "claude"]) == "codex"
    assert pick_provider("claude", ["codex", "claude"]) == "claude"
    assert pick_provider("claude", ["codex"]) == "codex"
    assert pick_provider(None, []) is None

    areas = [(0, 0, 1920, 1080)]
    play_left = {"x": 60, "y": 80, "width": 460, "height": 700}
    pop_right = adjacent_bounds(play_left, areas)
    assert pop_right["x"] >= play_left["x"] + play_left["width"]
    play_right = {"x": 1400, "y": 80, "width": 460, "height": 700}
    pop_left = adjacent_bounds(play_right, areas)
    assert pop_left["x"] + pop_left["width"] <= play_right["x"]

    unworn = character_strip_summary({
        "gold": "13s 79c", "bags": {"free": 14, "total": 20},
        "rested_percent_of_level": 45, "lowest_durability": {"slot": "chest", "percent": 100},
    })
    assert unworn == {"text": "13s 79c · Bags 14/20 free · Rested 45% · Gear OK", "warn": False}

    empty_next = next_up_summary({"plan": [], "age_seconds": 20, "warnings": []})
    assert empty_next["quest"] is None and empty_next["quest_count"] == 0
