"""Synthetic isolated-desktop tests for Play mode PR 1 (copy, freshness, gear table, Pinned-card labels)."""

import json
from pathlib import Path
import time

import pytest

from test_handsfree import create_with_factory, say
from test_workspace import SESSIONS, SyntheticActivities, manager_factory, settle  # noqa: F401
from wow_helper import character, check, quests, wtf
from wow_helper.savedvars import parse
from wow_helper.setup_health_ui import SetupHealthDialog, run_snapshot_check


def test_edition_labels_replace_raw_folder_names_in_notices_and_reports(manager_factory, tmp_path):
    assert wtf.edition_label("_forever_") == "Classic Forever"
    assert wtf.edition_label("_classic_beta_") == "Classic Forever"
    assert wtf.edition_label("_classic_") == "Classic"
    assert wtf.edition_label("_classic_era_") == "Classic Era"
    assert wtf.edition_label("_retail_") == "Retail"
    assert wtf.edition_label("_custom_") == "_custom_"
    assert wtf.edition_label("") == "Unknown"
    assert wtf.edition_label(None) == "Unknown"

    missing_msg = run_snapshot_check([tmp_path], "_forever_")
    assert "Classic Forever" in missing_msg
    assert "_forever_" not in missing_msg

    wow_root = tmp_path / "SyntheticWoW"
    (wow_root / "_forever_" / "WTF").mkdir(parents=True)
    manager = manager_factory()
    window = manager.windows[0]
    settle(window.view)
    dialog = manager._setup_health_dialog = SetupHealthDialog(
        manager, window, settings_path=tmp_path / "companion.json", assist_path=tmp_path / "assist.sqlite",
        roots_fn=lambda _cfg=None: [wow_root],
        install_fn=lambda _roots, only=None: ["_forever_"],
    )
    manager.root.update()
    dialog.edition.set("Classic Forever")
    dialog.install_button.invoke()
    deadline = time.monotonic() + 4
    while dialog.future is not None and time.monotonic() < deadline:
        manager.root.update()
        time.sleep(0.02)
    manager.root.update()
    notice = dialog.notice.get()
    assert "Classic Forever" in notice
    assert "_forever_" not in notice
    dialog.close()


def test_character_copy_omits_redundant_gold_and_unworn_most_worn():
    # Silver/copper only + 100% durability: no "gold" suffix and no "most worn item 100%".
    parsed = parse(
        'WoWCompanionDB = { ["player"] = { ["level"] = 12, ["xp"] = 100, ["xpMax"] = 1000 }, '
        '["character"] = { ["money"] = 1379, ["bags"] = { ["free"] = 14, ["total"] = 20 }, '
        '["gear"] = { { ["slot"] = 5, ["id"] = 900101, ["ilvl"] = 15, ["durability"] = 50, ["durabilityMax"] = 50 } } } }'
    )
    status = character.report(parsed, 1000, now=1030)
    text = character.as_text(status)
    assert "13s 79c" in text
    assert "13s 79c gold" not in text
    assert "most worn item" not in text
    assert "gear at 100% durability" in text

    # Real 0c wallet reads cleanly without "0c gold".
    empty_wallet = parse(
        'WoWCompanionDB = { ["player"] = { ["xp"] = 100, ["xpMax"] = 1000 }, ["character"] = { ["money"] = 0 } }'
    )
    zero_text = character.as_text(character.report(empty_wallet, 1000, now=1030))
    assert "0c" in zero_text and "0c gold" not in zero_text


def test_stale_snapshot_age_is_not_stated_twice(manager_factory, tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "savedvariables_check.lua"
    parsed = parse(fixture.read_text(encoding="utf-8"))
    stale_now = 1000 + 30 * 60

    q_text = quests.as_text(quests.report(quests.load(parsed), 1000, flavor="_forever_", now=stale_now))
    assert q_text.count("30 minutes") == 1
    assert "Snapshot is stale; /reload in game for current quests." in q_text

    c_text = character.as_text(character.report(parsed, 1000, flavor="_forever_", now=stale_now))
    assert c_text.count("30 minutes") == 1
    assert "Snapshot is stale; /reload in game for current status." in c_text

    chk_text = check.as_text(check.report(parsed, 1000, flavor="_forever_", now=stale_now, interfaces=[16001, 120001]))
    assert chk_text.count("30 minutes") == 1
    assert "(Classic Forever)" in chk_text and "_forever_" not in chk_text

    class StaleActivities(SyntheticActivities):
        def reports(self, steps, flavor):
            self.calls.append((list(steps), flavor))
            data = quests.report(quests.load(parsed), 1000, flavor=flavor, now=stale_now)
            return {"quests": {"snapshot_at": 1000, "data": data, "text": quests.as_text(data)}}

    manager = manager_factory(activity=lambda: StaleActivities(tmp_path))
    qwin = manager.new_window(kind="quests")
    settle(qwin.view)
    notice = qwin.view.activity_notice.get()
    assert notice.count("30 minutes") == 1
    assert "1800s" not in notice
    assert "/reload in game" in notice


@pytest.mark.parametrize("theme", ["classic", "modern"])
def test_character_gear_table_is_aligned_clickable_handles_empty_and_theme_switch(
    manager_factory, tmp_path, monkeypatch, theme
):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    payloads = [
        [
            {"slot": "head", "id": 900101, "ilvl": 16, "durability_percent": 100,
             "link": "https://www.wowhead.com/classic/item=900101"},
            {"slot": "feet", "id": 900105, "ilvl": 14, "durability_percent": 0,
             "link": "javascript:alert(1)"},
        ],
        [],
    ]

    class GearActivities(SyntheticActivities):
        def reports(self, steps, flavor):
            gear = payloads.pop(0) if payloads else []
            return {"character": {"snapshot_at": 1000, "data": {"age_seconds": 30, "gear": gear, "warnings": []},
                                  "text": "Character status from just now: 13s 79c."}}

    manager = manager_factory(activity=lambda: GearActivities(tmp_path))
    manager.preview_interface({"theme": theme})
    cwin = manager.new_window(kind="character")
    cview = cwin.view
    settle(cview)

    iids = cview.gear_tree.get_children()
    assert len(iids) == 2
    assert cview.gear_tree.item(iids[0], "text") == "Head"
    assert cview.gear_tree.item(iids[0], "values") == ("16", "100%")
    assert cview.gear_tree.item(iids[1], "text") == "Feet"
    assert cview.gear_tree.item(iids[1], "values") == ("14", "Broken [LOW]")
    assert "low" in cview.gear_tree.item(iids[1], "tags")
    assert "900101" not in str(cview.gear_tree.item(iids[0]))
    assert "Repair check: low durability (<35%) on Feet." == cview.gear_repair_notice.get()

    # Double-clicking valid https link opens it; unsafe javascript: link is ignored.
    cview.gear_tree.selection_set(iids[0])
    cview._open_gear_link()
    cview.gear_tree.selection_set(iids[1])
    cview._open_gear_link()
    assert opened == ["https://www.wowhead.com/classic/item=900101"]

    # Refreshing with empty gear clears repair notice and renders empty state cleanly.
    cview.refresh_panel()
    settle(cview)
    empty_iids = cview.gear_tree.get_children()
    assert len(empty_iids) == 1
    assert "No equipped gear" in cview.gear_tree.item(empty_iids[0], "text")
    assert cview.gear_repair_notice.get() == ""
    manager.preview_interface(None)


def test_pinned_card_reconciled_labels_preserve_disk_format_and_voice_commands(manager_factory, tmp_path):
    from wow_helper.handsfree import HandsFree
    from wow_helper.voice_bridge import VoiceBridge

    def hf_factory(manager):
        return HandsFree(manager, bridge_factory=lambda: VoiceBridge(tmp_path / "bridge"))

    manager = create_with_factory(manager_factory, hf_factory)
    window = manager.windows[0]
    view = window.view
    view._select_session(SESSIONS[0])
    settle(view)
    manager.handsfree.connect(window)

    # New label works via hands-free voice, and legacy "pin selected reply to play" alias also works.
    res = say(manager, tmp_path / "bridge", "pin selected reply to play")
    assert res["status"] == "done"
    assert view._pin_dialog is not None
    assert view._pin_dialog.chrome.caption.get() == "Pin advice card"
    view._pin_dialog.objective.set("Example goal")
    view._pin_dialog.next_step.set("Example step")
    # Legacy "press pin to play" maps cleanly to "Pin card".
    press = say(manager, tmp_path / "bridge", "press pin to play")
    assert press["status"] == "done"
    manager.root.update()
    assert view._pin_dialog is None

    card = manager.windows[-1]
    assert card.kind == "play" and card.mode == "play"
    assert card.caption == "Pinned card · Compact"
    assert card.card.expand.cget("text") == "Expand"
    card.toggle_play()
    manager.root.update()
    assert card.mode == "desk"
    assert card.caption == "Pinned card · Expanded"
    assert card.card.expand.cget("text") == "Compact"

    # Saved windows.json still writes backward-compatible kind="play" and mode="desk".
    assert manager.save_layout()
    saved = json.loads((tmp_path / "windows.json").read_text(encoding="utf-8"))
    saved_card = next(w for w in saved["windows"] if w["kind"] == "play")
    assert saved_card["mode"] == "desk"
    manager.handsfree.disconnect()
