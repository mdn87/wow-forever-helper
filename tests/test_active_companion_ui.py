"""Synthetic isolated-desktop UI, voice, dialog, theme, and CLI tests for the Active Agentic Companion."""

import json
from pathlib import Path
import time

from PIL import Image
import pytest

from test_active_companion_engine import FakeRunner
from wow_helper import __main__ as cli, wtf
from wow_helper.active_state import ACTIVE_MINIMUM, session_review
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.handsfree import HandsFree
from wow_helper.voice_bridge import VoiceBridge, write_request

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def _pump(win, *, steps=20, delay=0.02):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def _say(manager, bridge_root, text):
    rid = write_request(text, storage=bridge_root)
    assert rid, "voice bridge binding must be live"
    manager.handsfree.poll()
    _pump(manager.window, steps=8, delay=0.015)
    path = bridge_root / "results" / f"{rid}.json"
    assert path.is_file()
    return json.loads(path.read_text(encoding="utf-8"))


def test_active_window_kickoff_chat_observing_discoveries_dialogs_and_themes(desktop, tmp_path):
    tk, parent = desktop
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    frames = [
        Image.new("RGB", (160, 90), (40, 80, 120)),
        Image.new("RGB", (160, 90), (180, 120, 40)),
    ]
    runner = FakeRunner(
        vision_deltas=[{
            "screen_type": "gameplay", "zone_hint": "Testvale",
            "character_hints": {"level": 24, "player_class": "Mage", "role": "dps"},
            "activity_summary": "Clearing road toward north ruins.",
            "visible_quests_or_targets": ["Synthetic Delivery"],
            "confidence": "high", "needs_clarification": None,
        }],
        discoveries=[[{
            "category": "rares", "zone": "Testvale", "title": "Synthetic Frostfang",
            "why_for_you": "Drops an intellect cloth belt upgrade for level 24 Mage.",
            "location_hint": "North ruins", "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=91234"],
        }]],
    )
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        capture_fn=lambda _flavor: frames.pop(0) if frames else Image.new("RGB", (160, 90), (90, 90, 90)),
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "active.lock",
    )
    win = manager.window
    _pump(win, steps=15)

    # 1. Single window opens paused, shows Kickoff banner & Context Ribbon with snapshot facts.
    assert len(manager.windows) == 1
    assert win.engine.armed is False
    assert "Kickoff ready" in win.transcript.get("1.0", "end-1c")
    assert "Classic Forever" in win.ribbon_var.get()
    assert "Testvale" in win.ribbon_var.get()

    # 2. Player sends a normal question -> Claude Sonnet replies & reply bar appears.
    win.editor.insert("1.0", "Should I train spells before leaving Testvale?")
    assert win.send_composer() is True
    _pump(win, steps=15)
    assert "Sonnet reply" in win.transcript.get("1.0", "end-1c")
    assert win.reply_bar.winfo_manager()
    win.save_last_reply_note()
    assert "Saved reply" in win.status.get()

    # 3. Arm observing + trigger visual observation + scout nearby -> Scout card renders!
    win.toggle_observing()
    assert win.engine.armed is True
    assert "Pause" in win.observe_button.cget("text")
    win.snap_once()
    _pump(win, steps=15)
    win.scout_nearby_now()
    _pump(win, steps=15)
    assert len(win._discovery_widgets) >= 1
    assert win.cards_frame.winfo_manager()

    # 4. Privacy mask dialog, Session switch dialog, Calibration review dialog, and live theme switch.
    win.show_privacy_masks()
    assert win._mask_dialog is not None
    win._mask_dialog.masks = [[0.0, 0.7, 0.35, 1.0]]
    win._mask_dialog.save()
    assert win._mask_dialog is None
    assert len(win.engine.config["privacy_masks"]) == 1

    win.show_sessions()
    assert win._sessions_dialog is not None
    cur_vals = win._sessions_dialog.tree.item(win.engine.meta["id"], "values")
    assert "Lvl 12 Warrior · Testvale" in cur_vals[0]
    win._sessions_dialog.close()

    win.show_session_review()
    assert win._review_dialog is not None
    assert "Sessions reviewed:" in win._review_dialog.box.get("1.0", "end-1c")
    win._review_dialog.close()

    # Minimum size + Modern Synth <-> Classic live switch.
    win.bounds = {"x": 60, "y": 60, "width": ACTIVE_MINIMUM[0], "height": ACTIVE_MINIMUM[1]}
    win._place()
    manager.preview_interface({"theme": "modern", "opacity": 92, "opaque_active": True})
    win.root.update()
    assert win.send_button.winfo_ismapped()
    assert win.observe_button.winfo_ismapped()
    manager.preview_interface({"theme": "classic", "opacity": 100, "opaque_active": False})
    win.root.update()

    manager.close()


def test_active_companion_handsfree_voice_and_cli_routing(desktop, tmp_path, monkeypatch, capsys):
    tk, parent = desktop
    bridge_root = tmp_path / "voice-bridge"
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    runner = FakeRunner(discoveries=[[{
        "category": "rares", "zone": "Testvale", "title": "Synthetic Moonfang",
        "why_for_you": "Drops a ring upgrade for your level.",
        "location_hint": "West ridge", "confidence": "high",
        "sources": ["https://www.wowhead.com/classic/npc=91999"],
    }]])
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
        handsfree_factory=lambda m: HandsFree(m, bridge_factory=lambda: VoiceBridge(bridge_root)),
        lock_path=tmp_path / "hf-active.lock",
    )
    win = manager.window
    _pump(win, steps=10)
    manager.handsfree.connect(win)

    # Voice: resume observing, scout nearby, ask what's nearby, tell me more, dismiss, pause!
    res = _say(manager, bridge_root, "start observing")
    assert res["status"] == "done"
    assert win.engine.armed is True

    win.scout_nearby_now()
    _pump(win, steps=12)
    res = _say(manager, bridge_root, "what did you find")
    assert res["status"] == "done"
    assert "Synthetic Moonfang" in res["detail"]

    res = _say(manager, bridge_root, "tell me more")
    assert res["status"] == "done"
    _pump(win, steps=12)
    assert any("Synthetic Moonfang" in m for m in win._reply_messages) or "Synthetic Moonfang" in win.transcript.get("1.0", "end-1c")

    res = _say(manager, bridge_root, "dismiss discovery")
    assert res["status"] == "done"
    assert win.engine.discoveries.active() == []

    from wow_helper.active_state import sanitize_discovery
    win.engine.discoveries.add(sanitize_discovery({
        "category": "rares", "zone": "Testvale", "title": "Synthetic Bulk Target",
        "why_for_you": "Cleared by voice.",
    }))
    res = _say(manager, bridge_root, "clear scouts")
    assert res["status"] == "done"
    assert "Cleared 1" in res["detail"]
    assert win.engine.discoveries.active() == []

    res = _say(manager, bridge_root, "balanced mode")
    assert res["status"] == "rejected"
    assert "Advanced mode" in res["detail"]

    res = _say(manager, bridge_root, "turn on advanced mode")
    assert res["status"] == "done"
    assert win.engine.advanced_mode is True

    res = _say(manager, bridge_root, "go crazy mode")
    assert res["status"] == "done"
    assert win.engine.config["preset"] == "go_crazy"

    res = _say(manager, bridge_root, "balanced mode")
    assert res["status"] == "done"
    assert win.engine.config["preset"] == "balanced"

    res = _say(manager, bridge_root, "pause companion")
    assert res["status"] == "done"
    assert win.engine.armed is False

    # Regular spoken question sends straight to Claude Sonnet!
    res = _say(manager, bridge_root, "Where is the nearest flight master?")
    assert res["status"] == "sent"
    manager.close()

    # CLI routing: `chat` -> active_window.launch_active; `chat --legacy` -> chat_window.launch; `session-review` works.
    called = []
    monkeypatch.setattr("wow_helper.active_window.launch_active", lambda **kw: called.append(("active", kw)))
    monkeypatch.setattr("wow_helper.chat_window.launch", lambda **kw: called.append(("legacy", kw)))
    assert cli.main(["chat"]) == 0
    assert cli.main(["chat", "--legacy"]) == 0
    assert [c[0] for c in called] == ["active", "legacy"]

    monkeypatch.setattr("wow_helper.active_state.ACTIVE_ROOT", tmp_path / "sessions")
    rc = cli.main(["session-review"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["sessions_reviewed"] >= 1


def test_scout_cards_scrollable_collapsible_pinnable_and_font_synced(desktop, tmp_path):
    from tkinter import font as tkfont
    from wow_helper.active_state import sanitize_discovery

    tk, parent = desktop
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=FakeRunner(),
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "cards-ui.lock",
    )
    win = manager.window
    try:
        _pump(win, steps=10)
        # Switch to Advanced mode to verify uncapped 12-15 card scrolling/anchoring/TomTom flow.
        win.set_advanced_mode(True)
        win.root.update()

        # 1. Add 12 synthetic discoveries -> ALL 12 render (no 3-card cutoff), all start collapsed, viewport is capped + scrollable.
        added_ids = []
        for idx in range(12):
            saved = win.engine.discoveries.add(sanitize_discovery({
                "category": "rares" if idx % 2 == 0 else "class_loot",
                "zone": "Testvale",
                "subject": f"Synthetic Entity {idx:02d}",
                "title": f"Synthetic Discovery {idx:02d}",
                "why_for_you": f"Helpful detail for synthetic find {idx:02d}.",
                "location_hint": f"Grid {idx}, {idx}",
                "coord_x": 10.0 + idx if idx % 2 == 0 else None,
                "coord_y": 20.0 + idx if idx % 2 == 0 else None,
                "sources": [f"https://www.wowhead.com/classic/npc={90001 + idx}"],
            }))
            added_ids.append(saved["id"])
        win._render_discoveries(preserve_scroll=False)
        win.root.update()

        assert len(win._discovery_widgets) == 12
        assert len(win._discovery_body_labels) == 0  # New arrivals start collapsed!
        assert "Scouts (12)" in win._cards_header_var.get()
        assert int(win._cards_canvas.cget("height")) <= win._max_cards_viewport_height()
        assert win._cards_scrollbar.winfo_manager()  # Scrollbar active when 12 rows exceed cap.

        # 2. Expand one card, verify its body is selectable tk.Text and matches chat font size.
        reading_id = added_ids[8]
        win.toggle_discovery_card(reading_id)
        win.root.update()
        assert reading_id in win._expanded_discoveries
        assert len(win._discovery_body_labels) == 1
        body_widget = win._discovery_body_labels[0]
        assert isinstance(body_widget, tk.Text)
        assert bool(body_widget.cget("exportselection"))
        body_widget.tag_add("sel", "1.0", "1.7")
        assert body_widget.get("sel.first", "sel.last") == "Helpful"
        body_font_size = abs(tkfont.Font(font=body_widget.cget("font")).cget("size"))
        assert body_font_size == win.view.appearance["font_size"]

        # Record visual offset of the card currently being read.
        old_scroll_h = max(1, win._cards_inner.winfo_reqheight())
        old_top_px = win._cards_canvas.yview()[0] * old_scroll_h
        old_visual_offset = win._discovery_widget_map[reading_id].winfo_y() - old_top_px

        # 3. Three new arrivals land in the background -> arrive collapsed, reading card stays expanded and anchored in place!
        for idx in range(12, 15):
            win.engine.discoveries.add(sanitize_discovery({
                "category": "quest_synergy",
                "zone": "Testvale",
                "subject": f"Synthetic Arrival {idx:02d}",
                "title": f"Synthetic Arrival {idx:02d}",
                "why_for_you": f"Fresh background find {idx:02d}.",
            }))
        win._render_discoveries(preserve_scroll=True)
        win.root.update()

        assert len(win._discovery_widgets) == 15
        assert win._expanded_discoveries == {reading_id}
        assert len(win._discovery_body_labels) == 1
        new_scroll_h = max(1, win._cards_inner.winfo_reqheight())
        new_top_px = win._cards_canvas.yview()[0] * new_scroll_h
        new_visual_offset = win._discovery_widget_map[reading_id].winfo_y() - new_top_px
        assert abs(new_visual_offset - old_visual_offset) <= 4.0

        # 4. Pin an older mappable card -> moves to top, shows pinned count AND icon-only header buttons!
        oldest_id = added_ids[0]
        win.toggle_discovery_pin(oldest_id)
        _pump(win, steps=6)
        assert win._discovery_order[0] == oldest_id
        assert "1 pinned" in win._cards_header_var.get()
        assert win._copy_pinned_pins_btn.winfo_manager()
        assert win._copy_pinned_pins_btn.cget("text") == ""
        assert win._clear_unpinned_btn.cget("text") == ""
        assert win._collapse_all_btn.cget("text") == ""
        assert "/wpin" in win._copy_pinned_pins_btn._tooltip_text()

        # Copy pinned /wpin generates /wpin command; switching Map pins override to TomTom switches to /way!
        copied_wpin = win.copy_pinned_waypoints()
        assert copied_wpin == "/wpin 10.0 20.0 Synthetic Entity 00"
        win.set_waypoint_mode("tomtom")
        win.root.update()
        assert "/way" in win._copy_pinned_pins_btn._tooltip_text()
        copied_way = win.copy_pinned_waypoints()
        assert copied_way == "/way Testvale 10.0 20.0 Synthetic Entity 00"
        win.set_waypoint_mode("wpin")
        win.root.update()

        # 4b. Moving near card idx=2 (12.0, 22.0) highlights it as NEARBY and bubbles closest-first below pinned!
        near_id = added_ids[2]
        second_near_id = added_ids[4]
        win.engine.narrative.data["character"]["zone"] = "Testvale"
        win.engine.narrative.data["character"]["coords"] = {"x": 12.2, "y": 22.0, "updated_at": time.time()}
        win._handle_engine_event({"kind": "narrative_updated"})
        win.root.update()
        assert win._discovery_order[0] == oldest_id       # Pinned stays #1
        assert win._discovery_order[1] == near_id         # Closest unpinned nearby (0.2u) bubbles to #2!
        assert win._discovery_order[2] == second_near_id  # Next closest nearby (2.7u) is #3!
        assert "nearby" in win._cards_header_var.get()
        assert "(12.2, 22.0)" in win.ribbon_var.get()

        # 5. Chat appearance font-size change updates Scout cards immediately!
        win.view.set_appearance({**win.view.appearance, "font_size": 14})
        win.root.update()
        updated_body_size = abs(tkfont.Font(font=win._discovery_body_labels[0].cget("font")).cget("size"))
        assert updated_body_size == 14

        # 6. Collapsing the Scout drawer hides the list down to a 1-line bar so chat gets maximum height!
        win.toggle_scouts_drawer()
        win.root.update()
        assert win._scouts_collapsed is True
        assert not win._cards_scroll_host.winfo_manager()
        assert win._cards_header_var.get().startswith("▸ Scouts")
        assert win.transcript.winfo_height() > win.cards_frame.winfo_height()

        # 7. Clicking Clear unpinned opens dark-themed, non-activating ThemedConfirmDialog (no native white messagebox)!
        assert win._clear_unpinned_btn.winfo_manager()
        win.clear_unpinned_discoveries()
        win.root.update()
        assert win._confirm_dialog is not None and not win._confirm_dialog.closed
        assert "Clear 14 unpinned" in win._confirm_dialog.notice.get()
        # On Windows, confirm dialog carries WS_EX_NOACTIVATE so clicking it never steals keyboard focus from WoW!
        import ctypes, os
        if os.name == "nt":
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            ex = u32.GetWindowLongPtrW(int(win._confirm_dialog.root.frame(), 0), -20)
            assert bool(ex & 0x08000000)
        win._confirm_dialog.close()
        assert win._confirm_dialog is None
        assert len(win.engine.discoveries.active()) == 15

        # Confirming via ThemedConfirmDialog clears all unpinned while preserving pinned!
        win.clear_unpinned_discoveries()
        win.root.update()
        win._confirm_dialog.confirm_button.invoke()
        win.root.update()
        assert win._confirm_dialog is None
        remaining = win.engine.discoveries.active()
        assert len(remaining) == 1 and remaining[0]["id"] == oldest_id
        assert not win._clear_unpinned_btn.winfo_manager()
        assert "1 pinned kept" in win.status.get()
    finally:
        manager.close()


def _menu_labels(menu):
    out = []
    end = menu.index("end")
    for idx in range(0 if end is None else end + 1):
        kind = menu.type(idx)
        if kind in ("command", "checkbutton", "radiobutton", "cascade"):
            out.append(str(menu.entrycget(idx, "label")))
    return out


def test_beginner_mode_cutline_coach_soft_cap_smart_focus_and_live_roundtrip(desktop, tmp_path):
    from wow_helper.active_state import BEGINNER_SCOUT_SOFT_CAP, sanitize_discovery

    tk, parent = desktop
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=FakeRunner(),
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "beginner-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=8)
        # 1. Fresh launch starts in Beginner Mode with hidden Mask, visible Snap, and Beginner Settings menu.
        assert win.engine.advanced_mode is False
        assert win.engine.show_tooltips is True
        assert not win.mask_button.winfo_manager()
        assert win.snap_button.winfo_manager()
        top = _menu_labels(win.options_menu)
        assert len(top) == 9
        assert top[1:6] == ["Game & setup", "Voice & gear", "Scouts & privacy", "Appearance", "Modes & help"]
        labels = [label for menu in win._settings_groups.values() for label in _menu_labels(menu)]
        assert labels[0] == "WoW setup & addon health…"
        assert "Live gear compare…  Ctrl+Alt+F9" in labels
        assert "Voice input…  Keypad -" in labels
        assert "Hands-free voice (Lugos Voice)…" in labels
        assert "Privacy mask regions…" in labels
        assert "Show tooltips & tips" in labels
        assert "Advanced mode" in labels
        for hidden_label in (
            "Research mode", "Map pins",
            "Switch / resume session…", "New Play session",
            "Session calibration review…", "Scout nearby now",
            "Allow post-fight combat log tool",
        ):
            assert hidden_label not in labels

        # 2. With a snapshot, the player can get advice without turning the observer on.
        assert not win._coach_frame.winfo_manager()
        win.next_button.invoke()
        win.root.update()
        assert win.play.mode == "next" and win.play.frame.winfo_ismapped()
        assert not win.engine.armed and not win.editor.get("1.0", "end-1c")
        win.set_tooltips_enabled(False)
        win.root.update()
        assert not win._coach_frame.winfo_manager() and win.play.frame.winfo_ismapped()
        win.set_tooltips_enabled(True)
        win.next_button.invoke()
        win.observe_button.invoke()
        win.root.update()
        assert win.play.frame is None and win.engine.armed

        # 3. Beginner 10-card soft cap + mid-read stability + truthful Clear counts.
        ids = []
        for idx in range(14):
            saved = win.engine.discoveries.add(sanitize_discovery({
                "category": "rares", "zone": "Testvale",
                "subject": f"Far Rare {idx:02d}", "title": f"Far Rare {idx:02d}",
                "why_for_you": f"Detail {idx:02d}.",
                "coord_x": 60.0 + idx * 2.0, "coord_y": 60.0 + idx * 2.0,
                "sources": [f"https://www.wowhead.com/classic/npc={96000 + idx}"],
            }))
            ids.append(saved["id"])
        # Also add an out-of-zone card at identical coords to verify zone gating!
        out_zone = win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "OtherZone",
            "subject": "Wrong Zone Rare", "title": "Wrong Zone Rare",
            "why_for_you": "Should never highlight as nearby.",
            "coord_x": 15.0, "coord_y": 15.0,
            "sources": ["https://www.wowhead.com/classic/npc=96999"],
        }))
        win._render_discoveries(preserve_scroll=False)
        win.root.update()
        assert len(win._discovery_widgets) == BEGINNER_SCOUT_SOFT_CAP
        assert "10 of 15" in win._cards_header_var.get()
        assert win._scouts_footer is not None

        # Expanding card #10 keeps it visible even when 2 newer cards arrive!
        tenth_id = win._discovery_order[-1]
        win.toggle_discovery_card(tenth_id)
        for idx in range(2):
            win.engine.discoveries.add(sanitize_discovery({
                "category": "quest_synergy", "zone": "Testvale",
                "subject": f"Fresh Arrival {idx}", "title": f"Fresh Arrival {idx}",
                "why_for_you": "Fresh detail.",
                "sources": [f"https://www.wowhead.com/classic/quest={96500 + idx}"],
            }))
        win._render_discoveries(preserve_scroll=True)
        assert tenth_id in win._discovery_order
        assert tenth_id in win._expanded_discoveries

        # Clear unpinned confirmation truthfully counts ALL active unpinned cards (including hidden ones)!
        win.clear_unpinned_discoveries()
        win.root.update()
        assert "Clear 17 unpinned" in win._confirm_dialog.notice.get()
        assert "hidden older" in win._confirm_dialog.notice.get()
        win._confirm_dialog.close()

        # 4. Uncapped simultaneous Smart Focus highlights + closer distance wins priority + pinned protected!
        for idx in range(4):
            win.toggle_discovery_pin(ids[idx])
        nearby_ids = []
        for idx in range(8):
            saved = win.engine.discoveries.add(sanitize_discovery({
                "category": "class_loot", "zone": "Testvale",
                "subject": f"Near Target {idx:02d}", "title": f"Near Target {idx:02d}",
                "why_for_you": "Right next to you.",
                "coord_x": 15.0 + idx * 1.1, "coord_y": 15.0,
                "sources": [f"https://www.wowhead.com/classic/item={97000 + idx}"],
            }))
            nearby_ids.append(saved["id"])
        win.engine.narrative.data["character"]["zone"] = "Testvale"
        win.engine.narrative.data["character"]["coords"] = {"x": 15.0, "y": 15.0, "updated_at": time.time()}
        win._handle_engine_event({"kind": "narrative_updated"})
        win.root.update()

        # All 4 pinned + all 8 nearby must ALL render simultaneously (no highlight cap!) + out_zone NOT nearby.
        for pid in ids[:4]:
            assert pid in win._discovery_order
        for nid in nearby_ids:
            assert nid in win._discovery_order
            assert win._discovery_proximity[nid]["nearby"] is True
        assert win._discovery_proximity.get(out_zone["id"]) is None
        # Closest unpinned nearby cards strictly follow ascending Euclidean distance!
        near_positions = [win._discovery_order.index(nid) for nid in nearby_ids]
        assert near_positions == sorted(near_positions)

        # 5. Live round-trip Beginner -> Advanced -> Beginner preserves menu indices, submenus, toolbar order, and masks!
        from types import SimpleNamespace
        preset_menu_obj = win.preset_menu
        edition_menu_obj = win.edition_menu
        waypoint_menu_obj = win.waypoint_menu
        manager.access = SimpleNamespace(
            available=True, shortcut="Ctrl+Alt+W", restart_handle=object(), close=lambda: None,
        )

        win.set_advanced_mode(True)
        win.engine.set_preset("go_crazy")
        win.engine.set_privacy_masks([[0.0, 0.7, 0.3, 0.99]])
        win.refresh_menu()
        win.root.update()
        assert win.preset_menu is preset_menu_obj
        assert win.edition_menu is edition_menu_obj
        assert win.waypoint_menu is waypoint_menu_obj
        assert win.mask_button.winfo_manager()
        assert win.snap_button.winfo_manager()
        assert not win._coach_frame.winfo_manager()
        assert str(win.options_menu.entrycget(win.hide_menu_index, "state")) == "normal"
        assert str(win.options_menu.entrycget(win.restart_menu_index, "state")) == "normal"
        # Toolbar order: Mask packed before Observe button.
        bar_children = list(win.toolbar.pack_slaves())
        assert bar_children.index(win.mask_button) < bar_children.index(win.observe_button)

        # Return to Beginner -> masks & saved go_crazy preserved, Snap stays visible, menu rebuilds cleanly!
        win.set_advanced_mode(False)
        win.refresh_menu()
        win.root.update()
        assert not win.mask_button.winfo_manager()
        assert win.snap_button.winfo_manager()
        assert win.engine.config["preset"] == "go_crazy"
        assert win.engine.preset()["label"] == "Balanced"
        assert len(win.engine.config["privacy_masks"]) == 1
        assert str(win.options_menu.entrycget(win.hide_menu_index, "state")) == "normal"
        assert str(win.options_menu.entrycget(win.restart_menu_index, "state")) == "normal"

        # Live Modern Synth <-> Classic theme switch recolors Coach strip and Smart Focus cards cleanly!
        manager.preview_interface({"theme": "modern", "opacity": 95, "solid_when_active": True})
        win.root.update()
        manager.preview_interface({"theme": "classic", "opacity": 100, "solid_when_active": True})
        win.root.update()
    finally:
        manager.close()


def test_beginner_handsfree_voice_refusals_mode_switch_tooltips_and_bugfixes(desktop, tmp_path):
    from wow_helper.active_state import ADVANCED_MODE_REFUSAL, sanitize_discovery
    from wow_helper.voice_commands import Interpreter

    tk, parent = desktop
    bridge_root = tmp_path / "voice-bridge"
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    runner = FakeRunner()
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
        handsfree_factory=lambda m: HandsFree(m, bridge_factory=lambda: VoiceBridge(bridge_root)),
        lock_path=tmp_path / "hf-beginner.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        manager.handsfree.connect(win)
        assert win.engine.advanced_mode is False
        initial_calls = len(runner.calls)

        # 1. Every Advanced-only spoken utterance returns the EXACT Decision #4 refusal and NEVER leaks to chat!
        advanced_only_phrases = [
            "press mask",
            "go crazy",
            "quiet mode",
            "balanced mode",
            "scout nearby now",
            "open session calibration review",
            "open switch session",
            "open new play session",
            "turn on combat log",
            "open combat log",
            "turn on tomtom",
            "open map pins",
            "open research mode",
            "session calibration review",
        ]
        for phrase in advanced_only_phrases:
            res = _say(manager, bridge_root, phrase)
            assert res["status"] == "rejected", f"Expected rejected for {phrase!r}, got {res}"
            assert res["detail"] == ADVANCED_MODE_REFUSAL, f"Wrong refusal for {phrase!r}: {res['detail']!r}"
        assert len(runner.calls) == initial_calls

        # Even with commands_only=True, Advanced-only utterances STILL return the exact Advanced-mode refusal!
        manager.handsfree.set_commands_only(True)
        res = _say(manager, bridge_root, "open session calibration review")
        assert res["status"] == "rejected" and res["detail"] == ADVANCED_MODE_REFUSAL
        manager.handsfree.set_commands_only(False)

        # Spoken "take a snap" works in Beginner mode and stages locally without sending!
        snap_res = _say(manager, bridge_root, "take a snap")
        assert snap_res["status"] == "done" and "not sent" in snap_res["detail"].lower()
        assert len(runner.calls) == initial_calls

        # 2. Beginner-retained features & new helpers succeed!
        assert _say(manager, bridge_root, "refresh snapshot")["status"] == "done"
        coach_res = _say(manager, bridge_root, "read coach tip")
        assert coach_res["status"] == "done" and "Smart Focus" in coach_res["detail"]
        assert _say(manager, bridge_root, "hide scouts")["status"] == "done"
        assert win._scouts_collapsed is True
        assert _say(manager, bridge_root, "show scouts")["status"] == "done"
        assert win._scouts_collapsed is False

        # Live gear compare, Voice input, Hands-free voice remain reachable in Beginner mode,
        # AND read_reply still works even AFTER opening GearDialog (which mutates view.selected)!
        win._append_chat_line("assistant", "Synthetic advice reply for readback.")
        assert _say(manager, bridge_root, "open live gear compare")["status"] == "done"
        _pump(win, steps=6)
        assert _say(manager, bridge_root, "close")["status"] == "done"
        _pump(win, steps=4)
        rr = _say(manager, bridge_root, "read the reply")
        assert rr["status"] == "done" and "Synthetic advice reply" in rr["detail"]

        # 3. Smart Focus spoken ordering + dismiss protects starred cards!
        pinned_far = win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Testvale", "subject": "Starred Far Rare",
            "title": "Starred Far Rare", "why_for_you": "Kept starred.",
            "coord_x": 85.0, "coord_y": 85.0,
            "sources": ["https://www.wowhead.com/classic/npc=98001"],
        }))
        win.toggle_discovery_pin(pinned_far["id"])
        close_unpinned = win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Testvale", "subject": "Closest Unpinned Rare",
            "title": "Closest Unpinned Rare", "why_for_you": "Right beside you.",
            "coord_x": 16.0, "coord_y": 15.0,
            "sources": ["https://www.wowhead.com/classic/npc=98002"],
        }))
        win.engine.narrative.data["character"]["zone"] = "Testvale"
        win.engine.narrative.data["character"]["coords"] = {"x": 15.0, "y": 15.0, "updated_at": time.time()}
        win._render_discoveries(preserve_scroll=False)

        near_res = _say(manager, bridge_root, "what's nearby")
        assert near_res["status"] == "done" and "Closest Unpinned Rare" in near_res["detail"]
        assert "NEARBY" in near_res["detail"]
        dis_res = _say(manager, bridge_root, "dismiss discovery")
        assert dis_res["status"] == "done" and "Closest Unpinned Rare" in dis_res["detail"]
        # Starred card stays safe; dismissing again refuses cleanly!
        remaining_ids = [d["id"] for d in win.engine.discoveries.active()]
        assert remaining_ids == [pinned_far["id"]]
        assert _say(manager, bridge_root, "dismiss discovery")["status"] == "rejected"

        # 4. Ordinary sentences must NEVER crash with AttributeError or false-refuse!
        for chat_phrase in (
            "go to the trainer",
            "choose healing or dps",
            "should I go crazy on pull",
            "show tips for Testvale",
            "talk to the flight master",
        ):
            res = _say(manager, bridge_root, chat_phrase)
            assert res["status"] == "sent", f"Expected sent chat for {chat_phrase!r}, got {res}"

        # 5. Tooltip Toplevel never hijacks Interpreter.dialog(); voice tooltip toggle destroys live popup + hides Coach!
        win.observe_button._tooltip_show()
        win.root.update()
        interp = Interpreter(manager, win)
        assert interp.dialog() is None  # Tooltip Toplevel ignored!
        assert _say(manager, bridge_root, "turn off tooltips")["status"] == "done"
        assert win.engine.show_tooltips is False
        assert not win._coach_frame.winfo_manager()
        assert not [w for w in win.observe_button.winfo_children() if getattr(w, "_companion_tooltip", False)]
        assert _say(manager, bridge_root, "turn on tooltips")["status"] == "done"
        assert win.engine.show_tooltips is True

        # 6. Synchronous mode flip: go crazy (refused) -> turn on advanced mode -> go crazy (succeeds immediately)!
        assert _say(manager, bridge_root, "go crazy")["status"] == "rejected"
        assert _say(manager, bridge_root, "turn on advanced mode")["status"] == "done"
        assert win.engine.advanced_mode is True
        assert _say(manager, bridge_root, "go crazy")["status"] == "done"
        assert win.engine.config["preset"] == "go_crazy"
        # Open an Advanced dialog, switch back to Beginner mode, and confirm "close" still closes it cleanly!
        win.show_privacy_masks()
        win.root.update()
        assert win._mask_dialog is not None
        assert _say(manager, bridge_root, "switch to beginner mode")["status"] == "done"
        assert win.engine.advanced_mode is False
        assert _say(manager, bridge_root, "close")["status"] == "done"
        _pump(win, steps=4)
        assert win._mask_dialog is None
        assert _say(manager, bridge_root, "go crazy")["status"] == "rejected"
    finally:
        manager.close()


def test_scouts_popout_window_difficulty_colors_red_filter_and_narrow_layout(desktop, tmp_path):
    from wow_helper.active_state import difficulty_color, sanitize_discovery

    tk, parent = desktop
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=FakeRunner(),
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "scouts-popout.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        win.engine.narrative.data["character"]["level"] = 13
        win.engine.narrative.data["character"]["zone"] = "Testvale"

        d_green = win.engine.discoveries.add(sanitize_discovery({
            "category": "quest_synergy", "zone": "Testvale", "subject": "Easy Camp Quest",
            "title": "Easy Camp Quest", "why_for_you": "Quick turn-in.", "target_level": 9,
            "coord_x": 35.0, "coord_y": 40.0,
        }))
        d_yellow = win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Testvale", "subject": "On-Level Wolf",
            "title": "On-Level Wolf", "why_for_you": "Right at your level.", "target_level": 13,
            "coord_x": 45.0, "coord_y": 50.0,
        }))
        d_orange = win.engine.discoveries.add(sanitize_discovery({
            "category": "class_loot", "zone": "Testvale", "subject": "Tough Shield Quest",
            "title": "Tough Shield Quest", "why_for_you": "Hard but doable.", "target_level": 16,
            "coord_x": 55.0, "coord_y": 60.0,
        }))
        d_red = win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Testvale", "subject": "Overlevel Drake",
            "title": "Overlevel Drake (Level 18 Rare)", "why_for_you": "Too high right now.", "target_level": 18,
            "coord_x": 65.0, "coord_y": 70.0,
        }))

        win._render_discoveries(preserve_scroll=False)
        win.root.update()

        # 1. Red (+5) card is hidden by default with 1-click Show all bar; Yellow/Green/Orange color-coded!
        assert win._hidden_red_count == 1
        assert len(win._discovery_widgets) == 3
        assert d_red["id"] not in win._discovery_order
        assert win._scouts_red_footer is not None
        assert "1 red hidden" in win._cards_header_var.get()
        title_colors = {lbl.cget("text"): lbl.cget("fg") for lbl in win._discovery_title_labels}
        assert any("[Lv 13]" in t and fg == difficulty_color("yellow") for t, fg in title_colors.items())
        assert any("[Lv 9]" in t and fg == difficulty_color("green") for t, fg in title_colors.items())
        assert any("[Lv 16]" in t and fg == difficulty_color("orange") for t, fg in title_colors.items())

        # Narrow-width safety: title label stays strictly to the left of right-side action buttons!
        win.bounds = {"x": 60, "y": 60, "width": ACTIVE_MINIMUM[0], "height": ACTIVE_MINIMUM[1]}
        win._place()
        win.root.update()
        for lbl in win._discovery_title_labels:
            hdr = lbl.master
            actions = next(ch for ch in hdr.winfo_children() if ch is not lbl)
            assert lbl.winfo_x() + lbl.winfo_width() <= actions.winfo_x() + 1

        # 2. Show all reveals Red card sorted last and colored Red!
        win.set_scouts_hide_red(False)
        win.root.update()
        assert win._hidden_red_count == 0
        assert len(win._discovery_widgets) == 4
        assert win._discovery_order[-1] == d_red["id"]
        assert any("[Lv 18]" in lbl.cget("text") and lbl.cget("fg") == difficulty_color("red") for lbl in win._discovery_title_labels)

        # 3. Re-enabling hide_red then dinging to level 14 turns Lvl 18 from Red to Orange automatically!
        win.set_scouts_hide_red(True)
        win.root.update()
        assert win._hidden_red_count == 1
        win.engine.narrative.data["character"]["level"] = 14
        win._handle_engine_event({"kind": "narrative_updated"})
        win.root.update()
        assert win._hidden_red_count == 0
        assert len(win._discovery_widgets) == 4
        assert any("[Lv 18]" in lbl.cget("text") and lbl.cget("fg") == difficulty_color("orange") for lbl in win._discovery_title_labels)

        # 4. Pop out Scouts into separate ScoutsWindow -> main chat reclaims 100% space + toolbar button appears!
        win.set_scouts_detached(True)
        win.root.update()
        assert win.engine.scouts_detached is True
        assert not win.cards_frame.winfo_manager()
        assert win.scouts_toggle_button.winfo_manager()
        assert win._scouts_window is not None and win._scouts_window.visible is True
        assert len(win._discovery_widgets) == 4
        assert all(w.master is win._scouts_window.inner for w in win._discovery_widgets)

        # Live theme switch updates ScoutsWindow cleanly; hide/toggle works; Simple Chat hides & restores it!
        manager.preview_interface({"theme": "modern", "opacity": 92, "opaque_active": True})
        win.root.update()
        manager.preview_interface({"theme": "classic", "opacity": 100, "opaque_active": False})
        win.root.update()

        assert win.toggle_scouts_window() is False
        assert win._scouts_window.visible is False
        assert win.toggle_scouts_window() is True
        assert win._scouts_window.visible is True

        # 5. Dock back into main window -> closes ScoutsWindow and renders all 4 cards inline again!
        # Scouts button stays visible on the Quick-Action bar so Scouts is always 1 click away!
        win.set_scouts_detached(False)
        win.root.update()
        assert win._scouts_window is None
        assert win.scouts_toggle_button.winfo_manager()
        assert win.next_button.winfo_manager()
        assert win.sync_button.winfo_manager()
        assert win.prep_button.winfo_manager()
        assert win.cards_frame.winfo_manager()
        assert len(win._discovery_widgets) == 4
        assert all(w.master is win._cards_inner for w in win._discovery_widgets)

        # 6. Pop out again, then verify Simple Chat hides ScoutsWindow & action_bar (keeping Commands in simple_bar) and restores them on exit!
        win.set_scouts_detached(True)
        win.root.update()
        assert win._scouts_window is not None and win._scouts_window.visible is True
        win.set_simple_mode(True)
        win.root.update()
        assert win._scouts_window.visible is False
        assert not win.scouts_toggle_button.winfo_manager()
        assert win.simple_commands_button.winfo_manager()
        win.set_simple_mode(False)
        win.root.update()
        assert win._scouts_window.visible is True
        assert win.scouts_toggle_button.winfo_manager()

        # 6b. Even at 0 scouts while docked, clicking Scouts on the main bar reveals the Scouts panel with Scout now!
        win.set_scouts_detached(False)
        win.root.update()
        assert len(win.engine.discoveries.active()) == 0
        assert not win.cards_frame.winfo_manager()
        assert win.toggle_scouts_panel() is True
        win.root.update()
        assert win.cards_frame.winfo_manager()
        assert win._scouts_empty_label is not None
        assert win.toggle_scouts_panel() is False
        win.root.update()

        # 7. Command library reachable from Settings menu AND `/commands <query>` in chat; Search online drafts cleanly!
        assert "Command library…" in _menu_labels(win._settings_groups["Game & setup"])
        assert win.send_text("/commands flicker") is True
        _pump(win, steps=6)
        dlg = manager._command_library_dialog
        assert dlg is not None and dlg.root.winfo_exists()
        assert dlg.query.get() == "flicker"
        assert any(m.key == "ResampleSharpness" for m in dlg.matches)
        dlg.research()
        win.root.update()
        assert "flicker" in win.editor.get("1.0", "end-1c").lower()
        dlg.close()
        assert manager._command_library_dialog is None

        # 8. Collapsible Q&A turn cards: 2 turns -> Collapse older collapses Turn 1 (elide=True) & Ctrl+F auto-expands it!
        win.send_text("First synthetic question about Testvale?")
        _pump(win, steps=12)
        win.send_text("Second synthetic question about gear?")
        _pump(win, steps=12)
        cards_with_body = [c for c in win._turn_cards if c["has_body"]]
        assert len(cards_with_body) >= 2
        assert win.collapse_turns_btn.winfo_manager()
        assert str(win.collapse_turns_btn.cget("text")) == "Collapse older"
        win.toggle_older_turns()
        win.root.update()
        older_card = cards_with_body[0]
        latest_card = cards_with_body[-1]
        assert older_card["collapsed"] is True
        assert latest_card["collapsed"] is False
        assert bool(int(win.transcript.tag_cget(older_card["body_tag"], "elide"))) is True
        assert str(win.collapse_turns_btn.cget("text")) == "Expand all"
        # Ctrl+F matching text inside a collapsed turn auto-expands it!
        win.show_find()
        win.find_query.set("Command library")
        win.root.update()
        assert older_card["collapsed"] is False
        assert bool(int(win.transcript.tag_cget(older_card["body_tag"], "elide"))) is False
        win.hide_find()
    finally:
        manager.close()


def test_transcript_sticky_bottom_and_force_byos(desktop, tmp_path):
    from wow_helper.active_state import load_active_config, save_active_config

    tk, parent = desktop
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    # 1. Start from a saved sponsored config and confirm force_byos="auto" switches cleanly to BYOS (claude).
    cfg_path = tmp_path / "active-companion.json"
    cfg = load_active_config(cfg_path)
    cfg["access_mode"] = "sponsored"
    cfg["provider"] = "api"
    save_active_config(cfg, cfg_path)

    long_reply = (
        "Head east across Testvale Ridge and check the marked camp near the bridge.\n\n"
        "- Turn in the first quest at Synthetic Outpost before grabbing the follow-up.\n"
        "- Keep a spare bag slot open for the wrapped reward line that stretches across several lines in a narrow pane.\n"
        "- Final bottom line marker: STICKY_BOTTOM_SENTINEL."
    )
    class LongReplyRunner(FakeRunner):
        def run_turn(self, **kwargs):
            prompt = kwargs.get("prompt", "")
            if "final question" in prompt.lower():
                return {
                    "native_id": "00000000-0000-0000-0000-000000000000",
                    "text": "Short confirmed answer at the very end.\n\nSecond wrapped paragraph ending with FINAL_SENTINEL.",
                    "structured": None,
                }
            if "long wrapped" in prompt.lower():
                return {
                    "native_id": "00000000-0000-0000-0000-000000000000",
                    "text": long_reply,
                    "structured": None,
                }
            return super().run_turn(**kwargs)

    runner = LongReplyRunner()
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=cfg_path,
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "sticky-scroll.lock",
        force_byos="auto",
        run_kickoff=False,
    )
    win = manager.window
    try:
        assert win.engine.access_mode == "byos"
        assert win.engine.config["provider"] == "claude"

        # Use a compact height so several wrapped turns genuinely overflow the viewport.
        win.bounds = {"x": 60, "y": 60, "width": 440, "height": 420}
        win._place()
        _pump(win, steps=6)

        for idx in range(5):
            assert win.send_text(f"Question {idx}: give me a long wrapped route through Testvale Ridge?") is True
            _pump(win, steps=12)

        first, last = win.transcript.yview()
        assert first > 0.0, "Expected transcript to overflow viewport vertically"
        assert last >= 0.99, f"Expected transcript pinned to bottom after wrapped replies, got {(first, last)}"

        # Shrinking transcript via busy_bar + multi-line editor growth keeps bottom pinned!
        win._handle_engine_event({"kind": "main_busy", "busy": True})
        win.editor.insert("1.0", "line 1\nline 2\nline 3\nline 4\nline 5")
        win._resize_editor()
        win.root.update()
        _pump(win, steps=4)
        _, last_shrunk = win.transcript.yview()
        assert last_shrunk >= 0.99, f"Expected sticky bottom after busy_bar + editor growth, got {win.transcript.yview()}"
        win._handle_engine_event({"kind": "main_busy", "busy": False})
        win.editor.delete("1.0", "end")
        win._resize_editor()
        _pump(win, steps=4)

        # User scrolls up -> unsticks; background note must NOT yank them back to the bottom!
        win._on_transcript_scrollbar("moveto", "0.0")
        win.root.update()
        assert win._transcript_stick_bottom is False
        assert win.transcript.yview()[0] == 0.0
        win._append_chat_line("companion_note", "Background note while reading older history.")
        win.root.update()
        assert win.transcript.yview()[0] == 0.0
        assert win._transcript_stick_bottom is False

        # Submitting a new question re-engages sticky-bottom and shows the new question + reply at bottom!
        assert win.send_text("My final question with extra wrapped words so it spans multiple visual lines in chat?") is True
        _pump(win, steps=12)
        assert win._transcript_stick_bottom is True
        _, last_after = win.transcript.yview()
        assert last_after >= 0.99, f"Expected re-pinned bottom after new question, got {win.transcript.yview()}"
        assert "FINAL_SENTINEL" in win.transcript.get("1.0", "end-1c")
    finally:
        manager.close()

    # 2. force_byos="auto" preserves an explicit non-claude BYOS provider (e.g. codex).
    cfg2 = load_active_config(cfg_path)
    cfg2["access_mode"] = "byos"
    cfg2["provider"] = "codex"
    save_active_config(cfg2, cfg_path)
    root2 = tk.Toplevel(parent)
    root2.withdraw()
    manager2 = ActiveCompanionManager(
        root2,
        session_root=tmp_path / "sessions2",
        config_path=cfg_path,
        settings_path=settings_path,
        journal_storage=tmp_path / "chat2",
        runner=FakeRunner(),
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "sticky-scroll-2.lock",
        force_byos="auto",
        run_kickoff=False,
    )
    try:
        assert manager2.engine.access_mode == "byos"
        assert manager2.engine.config["provider"] == "codex"
    finally:
        manager2.close()
