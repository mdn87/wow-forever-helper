"""Synthetic isolated-desktop tests for Play mode Slice 4 (Quests docked/pop-out, quest targeting chip, quick questions)."""

import json
from pathlib import Path

from test_workspace import CreatingService, manager_factory, settle  # noqa: F401
from wow_helper.play_quests import group_quests, quick_questions_for


def _rects_overlap(a, b):
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


def test_quests_drawer_popout_non_overlapping_and_dock_roundtrip(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "quests" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    settle(pwin.view)

    # Drawer starts closed; clicking Quests opens docked drawer with priority groups.
    assert not pwin.quests_drawer_open
    assert not pwin.quests_panel.frame.winfo_manager()
    pwin.toggle_quests()
    assert pwin.quests_drawer_open
    assert pwin.quests_panel.frame.winfo_manager()
    top_groups = pwin.quests_panel.tree.get_children()
    assert len(top_groups) >= 2
    # Nearby pickups group (when present) starts collapsed by default.
    if "grp-pickups" in top_groups:
        assert not pwin.quests_panel.tree.item("grp-pickups", "open")

    # Pop out opens adjacent non-overlapping window inheriting topmost and closes drawer.
    popout = pwin.pop_out_quests()
    assert not pwin.quests_drawer_open
    assert not pwin.quests_panel.frame.winfo_manager()
    assert popout is not None and not popout.closed
    assert bool(popout.root.attributes("-topmost")) == pwin.topmost.get()
    assert not _rects_overlap(pwin.capture_bounds(), popout.bounds)

    # Persistence remembers popped-out state across restart.
    assert manager.save_layout()
    snap = json.loads((tmp_path / "quests" / "play.json").read_text(encoding="utf-8"))
    assert snap["quests_popout_open"] is True
    assert snap["quests_drawer_open"] is False

    # Dock brings Quests cleanly back into the main Play window.
    pwin.dock_quests()
    assert pwin.quests_popout is None
    assert pwin.quests_drawer_open
    assert pwin.quests_panel.frame.winfo_manager()

    # Toggling topmost propagates to pop-out when open.
    popout2 = pwin.pop_out_quests()
    pwin.topmost.set(False)
    pwin.set_topmost()
    assert not bool(popout2.root.attributes("-topmost"))

    # Closing pop-out preserves unsent composer draft and targeted quest chip.
    pwin.view.editor.insert("1.0", "Unsent question draft")
    pwin.target_next_quest()
    assert pwin.view.quest_target is not None
    popout2.close()
    assert pwin.quests_popout is None
    assert pwin.view.editor.get("1.0", "end-1c") == "Unsent question draft"
    assert pwin.view.quest_target is not None
    manager.close()


def test_clicking_quest_targets_chip_without_auto_research_and_bundles_context(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "target" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    # Open docked Quests and select an active in-progress quest (no web research / no agent sends on click!).
    pwin.open_quests_drawer()
    all_items = list(pwin.quests_panel._items.items())
    active_iid, active_quest = next((iid, q) for iid, q in all_items if q.get("action") == "finish")
    pwin.quests_panel.tree.selection_set(active_iid)
    pwin.quests_panel._on_tree_select()

    # Zero agent sends or web research happened from clicking a quest.
    assert view.service.sent == []
    assert view.service.created == []
    assert view.quest_target is not None
    assert view.target_bar.winfo_manager()
    assert view.target_chip_var.get() == f"About: {active_quest['title']}"
    assert [b.cget("text") for b in view.quick_buttons] == ["How do I finish this?", "Where do I go?", "Watch-outs?"]

    # Clicking a quick-question button sends explicitly with quest_context and preserves unsent draft.
    view.editor.insert("1.0", "My own follow-up draft")
    view.quick_buttons[0].invoke()
    settle(view)
    assert len(view.service.sent) == 1
    assert view.editor.get("1.0", "end-1c") == "My own follow-up draft"
    bundles = sorted((tmp_path / "activities" / "prepared").glob("*.json"))
    assert len(bundles) == 1
    packet = json.loads(bundles[0].read_text(encoding="utf-8"))
    assert packet["reports"]["quest_context"]["data"]["quest"]["title"] == active_quest["title"]
    assert packet["reports"]["quest_context"]["data"]["edition"] == "Classic Forever"

    # Pressing Send on the composer while targeted bundles quest_context and clears composer on delivery,
    # while keeping the target chip active for follow-up questions.
    view.send()
    settle(view)
    assert len(view.service.sent) == 2
    assert view.editor.get("1.0", "end-1c") == ""
    assert view.quest_target is not None
    assert view.target_chip_var.get() == f"About: {active_quest['title']}"

    # Clicking [×] removes chip and hides target bar.
    view.target_clear_button.invoke()
    assert view.quest_target is None
    assert not view.target_bar.winfo_manager()
    assert view.quick_buttons == []
    manager.close()


def test_turn_in_quick_questions_and_refresh_reconciliation(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "reconcile" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    # Target the top quest (Synthetic Delivery, which is ready to turn in).
    pwin.target_next_quest()
    assert view.quest_target["quest"]["title"] == "Synthetic Delivery"
    assert [b.cget("text") for b in view.quick_buttons] == ["Where do I turn this in?", "Follow-up quests?"]

    # Simulate Refresh where Synthetic Delivery has updated notes -> chip stays and updates in place.
    updated_quests = json.loads(json.dumps(pwin.quest_report))
    updated_quests["data"]["plan"][0]["notes"] = ["updated objective note"]
    pwin._apply_reports({"quests": updated_quests, "character": pwin.char_report})
    assert view.quest_target is not None
    assert view.quest_target["quest"]["notes"] == ["updated objective note"]

    # Simulate Refresh where Synthetic Delivery was turned in and is gone -> chip clears with a quiet notice.
    turned_in = json.loads(json.dumps(pwin.quest_report))
    turned_in["data"]["plan"] = [q for q in turned_in["data"]["plan"] if q["title"] != "Synthetic Delivery"]
    pwin._apply_reports({"quests": turned_in, "character": pwin.char_report})
    assert view.quest_target is None
    assert not view.target_bar.winfo_manager()
    assert "Synthetic Delivery" in pwin.notice.get()
    manager.close()


def test_group_quests_and_quick_questions_helpers():
    sample = {
        "player": {"zone": "Testvale"},
        "plan": [
            {"action": "turn in", "title": "Synthetic Turnin", "zone": "Testvale", "remaining": []},
            {"action": "finish", "title": "Synthetic Zone Quest", "zone": "Testvale", "remaining": ["3/8"]},
            {"action": "finish", "title": "Synthetic Far Quest", "zone": "Otherzone", "remaining": ["1/4"]},
        ],
        "available": [{"id": 9001, "title": "Synthetic Pickup", "x": 42.5, "y": 51.0, "link": "https://www.wowhead.com/classic/quest=9001"}],
    }
    groups = group_quests(sample)
    assert [g[0] for g in groups] == ["ready", "zone", "progress", "pickups"]
    assert groups[3][2] is False  # Nearby pickups collapsed by default
    assert len(quick_questions_for(sample["plan"][0])) == 2
    assert len(quick_questions_for(sample["plan"][1])) == 3
    assert len(quick_questions_for({"action": "pickup", "title": "Synthetic Pickup"})) == 2
