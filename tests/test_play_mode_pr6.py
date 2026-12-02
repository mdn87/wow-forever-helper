"""Synthetic isolated-desktop tests for Play mode Slice 6 (hands-free voice parity, live theme & min-size polish)."""

import json

from test_workspace import CreatingService, manager_factory, settle  # noqa: F401
from wow_helper.handsfree import HandsFree
from wow_helper.play_state import PLAY_MINIMUM
from wow_helper.voice_bridge import VoiceBridge, write_request


def _say(manager, bridge_root, text):
    request_id = write_request(text, storage=bridge_root)
    assert request_id, "bridge binding must be live"
    manager.handsfree.poll()
    # Voice mode switches run after_idle. Settle the replacement views, not a
    # disposed view whose polling callback was cancelled during the switch.
    manager.root.update()
    for view in (w.view for w in manager.windows if w.view):
        settle(view)
    manager.root.update()
    path = bridge_root / "results" / f"{request_id}.json"
    assert path.is_file(), f"Missing bridge result for {request_id}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_play_mode_handsfree_voice_commands_and_targeted_chat(manager_factory, tmp_path):
    bridge_root = tmp_path / "voice-bridge"

    manager = manager_factory(
        path=tmp_path / "hf_play" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
        handsfree_factory=lambda m: HandsFree(m, bridge_factory=lambda: VoiceBridge(bridge_root)),
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    manager.handsfree.connect(pwin)
    assert manager.handsfree.connected

    # 1. "what's next" speaks Next up locally without calling any AI provider.
    res = _say(manager, bridge_root, "what's next")
    assert res["status"] == "done"
    assert "Synthetic Delivery" in res["detail"]
    assert view.service.sent == []

    # 2. "pop out quests" opens the non-overlapping Quests pop-out, and it is NOT treated as a blocking dialog.
    res = _say(manager, bridge_root, "pop out quests")
    assert res["status"] == "done"
    assert pwin.quests_popout is not None and not pwin.quests_popout.closed
    assert manager.handsfree.interpreter().dialog() is None

    # 3. "target quest Synthetic Delivery" sets the composer chip; spoken question auto-creates session & bundles context!
    res = _say(manager, bridge_root, "target quest Synthetic Delivery")
    assert res["status"] == "done"
    assert view.quest_target is not None
    assert view.quest_target["quest"]["title"] == "Synthetic Delivery"

    res = _say(manager, bridge_root, "Where do I hand this in quickly?")
    assert res["status"] == "sent"
    assert len(view.service.sent) == 1
    assert "Synthetic Delivery" in view.service.sent[0][1]

    # 4. "clear quest" removes chip; "dock quests" & "hide quests" control Quests UI.
    res = _say(manager, bridge_root, "clear quest")
    assert res["status"] == "done"
    assert view.quest_target is None

    res = _say(manager, bridge_root, "dock quests")
    assert res["status"] == "done"
    assert pwin.quests_popout is None
    assert pwin.quests_drawer_open

    res = _say(manager, bridge_root, "hide quests")
    assert res["status"] == "done"
    assert not pwin.quests_drawer_open

    # 5. "open journal" opens Play's JournalSheetDialog (NOT a second Dev workspace window), and "close" closes it.
    res = _say(manager, bridge_root, "open journal")
    assert res["status"] == "done"
    assert view._journal_sheet is not None and not view._journal_sheet.closed
    assert len(manager.windows) == 1

    res = _say(manager, bridge_root, "close")
    assert res["status"] == "done"
    assert view._journal_sheet is None

    # 6. "open screen adviser" opens Play's ScreenAdviserDialog without extra workspace windows.
    res = _say(manager, bridge_root, "open screen adviser")
    assert res["status"] == "done"
    assert view._screen_dialog is not None
    assert len(manager.windows) == 1
    view._screen_dialog.close()

    # 7. "switch to dev mode" and back "switch to play mode" keep hands-free voice connected!
    res = _say(manager, bridge_root, "switch to dev mode")
    assert res["status"] == "done"
    assert manager.ui_mode == "dev"
    assert manager.handsfree.connected

    res = _say(manager, bridge_root, "switch to play mode")
    assert res["status"] == "done"
    assert manager.ui_mode == "play"
    assert manager.handsfree.connected
    manager.close()


def test_play_mode_live_theme_switching_and_minimum_size(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "theme" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex", "claude"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    # Open pop-out, target a quest, and open both Play dialogs while resizing to minimum size.
    pwin.target_next_quest()
    popout = pwin.pop_out_quests()
    screen = view.show_screen_adviser()
    sheet = view.show_journal_sheet()

    pwin.bounds = {"x": 60, "y": 60, "width": PLAY_MINIMUM[0], "height": PLAY_MINIMUM[1]}
    pwin._place()
    pwin.root.update()

    # Live switch to Modern Synth and back to Classic with all Play surfaces open.
    manager.preview_interface({"theme": "modern", "opacity": 90, "opaque_active": True})
    pwin.root.update()
    assert pwin.view.send_button.winfo_ismapped()
    assert pwin.view.provider_icon.canvas.winfo_ismapped()
    assert pwin.quests_button.winfo_ismapped()
    assert popout.panel.tree.winfo_ismapped()

    manager.preview_interface({"theme": "classic", "opacity": 100, "opaque_active": False})
    pwin.root.update()
    assert pwin.view.send_button.winfo_ismapped()

    sheet.close()
    screen.close()
    popout.close()
    manager.close()
