"""Synthetic tests for Active Companion state, NarrativeState provenance, DiscoveryStore, telemetry, and MCP tools."""

import io
import json
from pathlib import Path
import time

from wow_helper import wtf
from wow_helper.active_state import (
    ActiveSessionStore,
    DiscoveryStore,
    NarrativeState,
    default_active_config,
    effective_preset,
    load_active_config,
    sanitize_discovery,
    save_active_config,
    session_review,
)
from wow_helper.active_tools import ActiveToolRuntime, serve_active_tools

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def test_config_presets_defaults_and_safety_bounds(tmp_path):
    cfg_path = tmp_path / "active-companion.json"
    cfg = load_active_config(cfg_path)
    # Fresh installs start in Beginner Mode (Balanced preset, tooltips ON, larger default bounds).
    assert cfg["provider"] == "claude"
    assert cfg["model"] == "sonnet"
    assert cfg["advanced_mode"] is False
    assert cfg["show_tooltips"] is True
    assert cfg["preset"] == "balanced"
    assert cfg["frame_retention"] == "full_session"
    assert cfg["bounds"]["width"] == 600 and cfg["bounds"]["height"] == 840

    # Beginner Mode always enforces Balanced non-destructively even if overrides are present.
    cfg["overrides"] = {"capture_interval_sec": 2, "max_concurrent_subagents": 99, "hourly_subagent_cap": 999}
    beginner_preset = effective_preset(cfg)
    assert beginner_preset["capture_interval_sec"] == 30
    assert beginner_preset["max_concurrent_subagents"] == 1
    assert beginner_preset["hourly_subagent_cap"] == 10

    # In Advanced Mode, Go Crazy + custom overrides apply with hard safety bounds clamped.
    cfg["advanced_mode"] = True
    cfg["preset"] = "go_crazy"
    clamped = effective_preset(cfg)
    assert clamped["capture_interval_sec"] == 15
    assert clamped["max_concurrent_subagents"] == 5
    assert clamped["hourly_subagent_cap"] == 60

    cfg["overrides"] = {}
    go_crazy = effective_preset(cfg)
    assert go_crazy["capture_interval_sec"] == 30
    assert go_crazy["max_concurrent_subagents"] == 3
    assert go_crazy["hourly_subagent_cap"] == 30

    cfg["privacy_masks"] = [[0.0, 0.7, 0.35, 0.98], [0.5, 0.5, 0.5, 0.5]]  # second invalid (zero area)
    saved = save_active_config(cfg, cfg_path)
    assert saved["privacy_masks"] == [[0.0, 0.7, 0.35, 0.98]]
    reloaded = load_active_config(cfg_path)
    assert reloaded["privacy_masks"] == [[0.0, 0.7, 0.35, 0.98]]


def test_legacy_v1_config_migration_and_non_destructive_beginner_mode(tmp_path):
    # 1. Fresh install writes explicit advanced_mode=False so second launch stays Beginner!
    fresh_path = tmp_path / "fresh.json"
    fresh = save_active_config(load_active_config(fresh_path), fresh_path)
    assert fresh["advanced_mode"] is False
    assert load_active_config(fresh_path)["advanced_mode"] is False

    # 2. Existing v1 config lacking advanced_mode migrates to Advanced Mode preserving all fields!
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps({
        "version": 1,
        "preset": "go_crazy",
        "waypoint_mode": "tomtom",
        "combat_log_enabled": True,
        "topmost": False,
        "bounds": {"x": 120, "y": 90, "width": 520, "height": 760},
        "privacy_masks": [[0.0, 0.75, 0.3, 0.99]],
        "overrides": {"hourly_subagent_cap": 18},
    }), encoding="utf-8")
    migrated = load_active_config(legacy_path)
    assert migrated["advanced_mode"] is True
    assert migrated["show_tooltips"] is True
    assert migrated["preset"] == "go_crazy"
    assert migrated["waypoint_mode"] == "tomtom"
    assert migrated["combat_log_enabled"] is True
    assert migrated["topmost"] is False
    assert migrated["bounds"] == {"x": 120, "y": 90, "width": 520, "height": 760}
    assert migrated["privacy_masks"] == [[0.0, 0.75, 0.3, 0.99]]
    assert migrated["overrides"] == {"hourly_subagent_cap": 18}

    # 3. Minimal legacy v1 config omitting both advanced_mode and preset keeps legacy go_crazy default.
    minimal_legacy = tmp_path / "legacy-min.json"
    minimal_legacy.write_text(json.dumps({"version": 1}), encoding="utf-8")
    mig_min = load_active_config(minimal_legacy)
    assert mig_min["advanced_mode"] is True
    assert mig_min["preset"] == "go_crazy"

    # 4. Non-destructive Beginner toggle preserves saved preset & overrides for return to Advanced.
    migrated["advanced_mode"] = False
    assert effective_preset(migrated)["label"] == "Balanced"
    assert migrated["preset"] == "go_crazy"
    assert migrated["overrides"] == {"hourly_subagent_cap": 18}
    migrated["advanced_mode"] = True
    assert effective_preset(migrated)["hourly_subagent_cap"] == 18


def test_narrative_state_provenance_and_transitions():
    now = time.time()
    nar = NarrativeState(edition="_forever_")
    # Fresh verified snapshot sets level, class, zone, bags, durability.
    q_report = {
        "snapshot_at": now - 30,
        "data": {
            "age_seconds": 30,
            "player": {"level": 24, "class": "MAGE", "zone": "Testvale", "subzone": "North Camp"},
            "plan": [{"title": "Synthetic Delivery", "action": "turn in"}],
        },
    }
    c_report = {
        "snapshot_at": now - 30,
        "data": {
            "gold": "13s 79c",
            "bags": {"free": 2, "total": 20},
            "rested_percent_of_level": 45,
            "lowest_durability": {"slot": "legs", "percent": 20},
        },
    }
    nar.merge_snapshot(q_report, c_report, now=now)
    ribbon = nar.context_ribbon_text(now=now)
    assert "Classic Forever" in ribbon
    assert "Lvl 24 Mage" in ribbon
    assert "Testvale" in ribbon
    assert "⚠ Bags 2/20" in ribbon
    assert "Low durability: Legs 20%" in ribbon

    # Lower-confidence vision guess must NOT overwrite fresh verified snapshot level!
    transitions = nar.merge_vision(
        {
            "screen_type": "gameplay",
            "zone_hint": "Testvale",
            "character_hints": {"level": 99, "player_class": "WARRIOR", "role": "dps"},
            "activity_summary": "Fighting wolves near the road.",
            "confidence": "high",
        },
        now=now + 30,
    )
    assert nar.data["character"]["level"] == 24
    assert nar.data["character"]["player_class"] == "Mage"
    assert nar.data["character"]["role"] == "dps"
    assert transitions == []

    # Zone transition & dungeon transition trigger structured events!
    t2 = nar.merge_vision(
        {
            "screen_type": "dungeon",
            "zone_hint": "Synthetic Crypt",
            "activity_summary": "Entered Synthetic Crypt with party.",
            "confidence": "high",
        },
        now=now + 60,
    )
    kinds = [t["kind"] for t in t2]
    assert "dungeon_entered" in kinds
    assert "zone_changed" in kinds

    # Two consecutive low-confidence observations raise low_confidence transition.
    nar.merge_vision({"screen_type": "unknown", "confidence": "low", "needs_clarification": "Heading to dungeon?"}, now=now + 90)
    t4 = nar.merge_vision({"screen_type": "unknown", "confidence": "low", "needs_clarification": "Heading to dungeon?"}, now=now + 120)
    assert any(t["kind"] == "low_confidence" for t in t4)


def test_discovery_deduplication_and_session_review_telemetry(tmp_path):
    store = ActiveSessionStore(tmp_path / "sessions")
    meta = store.create(edition="_forever_", name="Synthetic Evening Run")
    sid = meta["id"]

    disc = DiscoveryStore(store.session_dir(sid), store.root)
    cand = sanitize_discovery(
        {
            "category": "rares",
            "zone": "Testvale",
            "title": "Synthetic Frostfang",
            "why_for_you": "Drops an intellect cloth belt upgrade for level 24 Mage.",
            "location_hint": "North ridge",
            "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=99999", "javascript:alert(1)"],
        }
    )
    assert cand is not None
    assert cand["sources"] == ["https://www.wowhead.com/classic/npc=99999"]
    assert disc.add(cand) is not None
    # Duplicate within same session rejected.
    assert disc.add(cand) is None
    assert len(disc.active()) == 1

    # Dismissing persists across a brand-new session!
    disc.mark(cand["id"], "dismissed")
    assert disc.active() == []
    meta2 = store.create(edition="_forever_", name="Next Evening Run")
    disc2 = DiscoveryStore(store.session_dir(meta2["id"]), store.root)
    assert disc2.add(cand) is None

    # Calibration telemetry aggregates path-free stats.
    store.append_trace(sid, "observer_tick")
    store.append_trace(sid, "diff_skipped")
    store.append_trace(sid, "vision_done")
    store.append_trace(sid, "subagent_dispatched", category="rares")
    store.append_trace(sid, "discovery_surfaced", category="rares")
    store.append_trace(sid, "tell_me_more", category="rares")
    review = session_review(tmp_path / "sessions", sid)
    assert review["sessions_reviewed"] == 1
    assert review["observer_ticks"] == 1
    assert review["frames_skipped_unchanged"] == 1
    assert review["by_category"]["rares"]["engaged"] == 1


def test_active_tools_runtime_and_stdio_mcp_protocol(tmp_path):
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(default_active_config(), cfg_path)

    store = ActiveSessionStore(tmp_path / "sessions")
    meta = store.create(edition="_forever_", name="Synthetic MCP Session")
    sid = meta["id"]

    runtime = ActiveToolRuntime(
        store, sid, settings_path=settings_path, config_path=cfg_path,
        journal_storage=tmp_path / "chat", roots_fn=lambda _c=None: [wow_root],
    )
    q = runtime.call("get_quest_plan")
    assert "Synthetic Delivery" in q["text"]
    c = runtime.call("get_character_summary")
    assert "12g 34s 56c" in c["text"]
    cmds = runtime.call("search_command_library", {"query": "sharpening"})
    assert cmds["count"] >= 1
    saved = runtime.call("save_session_note", {"text": "Synthetic note from MCP"})
    assert saved["status"] == "saved"
    notes = runtime.call("list_journal_notes")
    assert any("Synthetic note from MCP" in e["text"] for e in notes["entries"])

    # Stdio MCP JSON-RPC round trip.
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
        }},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "get_narrative_state", "arguments": {},
        }},
    ]
    stdin = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
    stdout = io.BytesIO()
    auth_val = "syn" + "-auth"
    rc = serve_active_tools(
        tmp_path / "sessions", sid, settings_path=settings_path, config_path=cfg_path,
        journal_storage=tmp_path / "chat", source=stdin, target=stdout, token=auth_val,
    )
    assert rc == 0
    replies = [json.loads(line) for line in stdout.getvalue().decode("utf-8").splitlines() if line.strip()]
    assert len(replies) == 3
    assert replies[1]["result"]["tools"][0]["name"] == "get_narrative_state"
    assert replies[2]["result"]["isError"] is False
    payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert payload["session_name"] == "Synthetic MCP Session"



def test_combat_log_digest_is_not_an_agent_tool_even_when_reading_is_enabled(tmp_path):
    # AGENTS.md: the player reviews the exact digest text before one explicit Send, so the agent
    # must never pull a fresh combat log digest by itself, even with combat log reading turned on.
    from wow_helper.active_tools import COMPANION_TOOLS
    from wow_helper.published_tools import ProtocolError
    import pytest

    names = {spec["name"] for spec in COMPANION_TOOLS}
    assert not any("fight" in name or "combat" in name for name in names)

    cfg = default_active_config()
    cfg["combat_log_enabled"] = True
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(cfg, cfg_path)
    store = ActiveSessionStore(tmp_path / "sessions")
    sid = store.create(edition="_forever_", name="Synthetic Digest Session")["id"]
    runtime = ActiveToolRuntime(store, sid, settings_path=tmp_path / "companion.json", config_path=cfg_path,
                                journal_storage=tmp_path / "chat", roots_fn=lambda _c=None: [])
    with pytest.raises(ProtocolError):
        runtime.call("read_last_fight_digest")

def test_discovery_store_pin_persistence_and_eviction_keeps_pinned(tmp_path):
    from wow_helper.active_state import MAX_DISCOVERIES
    sdir = tmp_path / "sessions" / "00000000-0000-0000-0000-000000000002"
    sdir.mkdir(parents=True)
    store = DiscoveryStore(sdir, tmp_path / "sessions")
    first = store.add(sanitize_discovery({
        "category": "rares", "zone": "Testvale", "title": "Synthetic Pinned Rare",
        "why_for_you": "Worth keeping pinned at top.",
    }))
    assert first["pinned"] is False
    toggled = store.toggle_pin(first["id"])
    assert toggled["pinned"] is True and toggled["pinned_at"] is not None

    # Fill past MAX_DISCOVERIES with unpinned finds: pinned item must survive trimming.
    for i in range(MAX_DISCOVERIES + 5):
        store.add(sanitize_discovery({
            "category": "quest_synergy", "zone": "Testvale", "title": f"Synthetic Hook {i}",
            "why_for_you": f"Filler discovery #{i}.",
        }))
    reloaded = DiscoveryStore(sdir, tmp_path / "sessions")
    active = reloaded.active()
    assert len(active) == MAX_DISCOVERIES
    pinned_items = [item for item in active if item["id"] == first["id"]]
    assert len(pinned_items) == 1 and pinned_items[0]["pinned"] is True

    # Dismissing clears pin and suppresses cross-session.
    dismissed = reloaded.mark(first["id"], "dismissed")
    assert dismissed["pinned"] is False
    assert all(item["id"] != first["id"] for item in reloaded.active())


def test_discovery_semantic_dedupe_clear_unpinned_and_thread_safe_trace(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    sdir = tmp_path / "sessions" / "00000000-0000-0000-0000-000000000003"
    sdir.mkdir(parents=True)
    store = DiscoveryStore(sdir, tmp_path / "sessions")

    # 1. URL entity dedupe catches differently phrased titles pointing to the same NPC/quest URL.
    kept = store.add(sanitize_discovery({
        "category": "rares", "zone": "Testvale", "subject": "Synthetic Spineclaw",
        "title": "Synthetic Spineclaw (level 12 rare): drops a belt",
        "why_for_you": "Good caster upgrade.", "sources": ["https://www.wowhead.com/classic/npc=91001"],
    }))
    assert kept is not None
    dup_by_url = store.add(sanitize_discovery({
        "category": "rares", "zone": "East Testvale", "subject": "Different Name",
        "title": "Completely reworded rare near river",
        "why_for_you": "Same NPC URL.", "sources": ["https://www.wowhead.com/forever/npc=91001/spineclaw"],
    }))
    assert dup_by_url is None

    # 2. Subject & title-overlap dedupe catches rephrased class quests even without shared URLs.
    q1 = store.add(sanitize_discovery({
        "category": "class_loot", "zone": "Testvale", "subject": "Tome of Testing",
        "title": "Level 12 class quest: Tome of Testing unlocks Recovery",
        "why_for_you": "Important spell.",
    }))
    assert q1 is not None
    assert store.add(sanitize_discovery({
        "category": "class_loot", "zone": "Test City / Testvale",
        "title": "Finish Tome of Testing to learn Recovery at level 12",
        "why_for_you": "Paraphrased duplicate.",
    })) is None

    # 3. Distinct discovery is accepted and can be pinned while others are bulk-cleared.
    pinned_item = store.add(sanitize_discovery({
        "category": "professions", "zone": "Testvale", "subject": "Master Tinker",
        "title": "Master Tinker trainer sells blueprint",
        "why_for_you": "Useful recipe.",
    }))
    assert pinned_item is not None
    store.toggle_pin(pinned_item["id"])
    assert len(store.active()) == 3

    cleared = store.clear_unpinned()
    assert cleared == 2
    remaining = store.active()
    assert len(remaining) == 1 and remaining[0]["id"] == pinned_item["id"]

    # Cleared entities stay suppressed in a brand-new session (even with a different title).
    sdir2 = tmp_path / "sessions" / "00000000-0000-0000-0000-000000000004"
    sdir2.mkdir(parents=True)
    store2 = DiscoveryStore(sdir2, tmp_path / "sessions")
    assert store2.add(sanitize_discovery({
        "category": "rares", "zone": "Testvale",
        "title": "Re-discovered rare with same npc id",
        "why_for_you": "Should stay suppressed.",
        "sources": ["https://www.wowhead.com/classic/npc=91001"],
    })) is None

    # 4. Dismissed key store retains >500 keys (up to 2000).
    for idx in range(600):
        store2.dismissed.add(f"synthetic-dismissed-{idx:04d}")
    store2._save_dismissed()
    reloaded2 = DiscoveryStore(sdir2, tmp_path / "sessions")
    assert len(reloaded2.dismissed) >= 600

    # 5. Subzone ping-pong guard in NarrativeState.merge_vision.
    now = time.time()
    nar = NarrativeState(edition="_forever_")
    nar.merge_snapshot(
        {"snapshot_at": now, "data": {"age_seconds": 5, "player": {"level": 12, "class": "PALADIN", "zone": "Test City", "subzone": "Market Ward"}, "plan": []}},
        None, now=now,
    )
    t_sub = nar.merge_vision({
        "screen_type": "gameplay", "zone_hint": "Market Ward", "subzone_hint": "Market Ward",
        "activity_summary": "Walking across Market Ward.", "confidence": "high",
    }, now=now + 30)
    assert t_sub == []
    assert nar.data["character"]["zone"] == "Test City"
    assert nar.data["character"]["subzone"] == "Market Ward"

    # 6. Concurrent append_trace writes produce zero malformed JSON lines.
    sess_store = ActiveSessionStore(tmp_path / "sessions")
    meta = sess_store.create(edition="_forever_", name="Concurrent Trace Check")
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda i: sess_store.append_trace(meta["id"], "observer_tick", seq=i), range(80)))
    trace_lines = (sess_store.session_dir(meta["id"]) / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(trace_lines) == 80
    assert all(json.loads(line)["kind"] == "observer_tick" for line in trace_lines)


def test_waypoint_coords_and_wpin_vs_tomtom_formatting(tmp_path):
    from wow_helper.active_state import format_waypoint_command, sanitize_coords

    assert sanitize_coords({"coord_x": 63.24, "coord_y": 72.18}) == {"x": 63.2, "y": 72.2}
    assert sanitize_coords({"coords": {"x": 10, "y": 20}}) == {"x": 10.0, "y": 20.0}
    assert sanitize_coords({"location_hint": "Near tower around 63, 72"}) == {"x": 63.0, "y": 72.0}
    assert sanitize_coords({"why_for_you": "Found at (48.2, 35.6) in the ruins"}) == {"x": 48.2, "y": 35.6}
    assert sanitize_coords({"why_for_you": "Progress 2/5, level 10-12"}) is None
    assert sanitize_coords({"coord_x": None, "coord_y": 50}) is None
    assert sanitize_coords({"coord_x": 105, "coord_y": 50}) is None
    assert sanitize_coords({"coord_x": True, "coord_y": 50}) is None

    item1 = sanitize_discovery({
        "category": "rares", "zone": "Testvale", "subject": "Synthetic Frostfang",
        "title": "Synthetic Frostfang (level 12 rare)", "why_for_you": "Drops belt.",
        "coord_x": 48.2, "coord_y": 35.6,
    })
    item2 = sanitize_discovery({
        "category": "prep_keep", "zone": "Otherfield", "subject": "Vendor | Semi;colon\nSafe",
        "title": "Vendor stop", "why_for_you": "Buy recipe.",
        "coord_x": 12.5, "coord_y": 88.0,
    })
    item_no_coords = sanitize_discovery({
        "category": "prep_keep", "zone": "Testvale", "subject": "Keep 10 Cloth",
        "title": "Keep 10 Cloth", "why_for_you": "Needed at level 12.",
    })
    assert item1["coords"] == {"x": 48.2, "y": 35.6}
    assert item_no_coords["coords"] is None

    # Default /wpin mode: omits current zone, includes remote zone, joins batches on 1 line with ';', strips unsafe chars.
    assert format_waypoint_command(item1, mode="wpin", current_zone="Testvale") == "/wpin 48.2 35.6 Synthetic Frostfang"
    batch_wpin = format_waypoint_command([item1, item2, item_no_coords], mode="wpin", current_zone="Testvale")
    assert batch_wpin == "/wpin 48.2 35.6 Synthetic Frostfang ; Otherfield 12.5 88.0 Vendor Semi colon Safe"
    assert "\n" not in batch_wpin and "|" not in batch_wpin

    # TomTom override mode: emits /way <Zone> <x> <y> <label> per line.
    assert format_waypoint_command(item1, mode="tomtom", current_zone="Testvale") == "/way Testvale 48.2 35.6 Synthetic Frostfang"
    batch_tt = format_waypoint_command([item1, item2], mode="tomtom", current_zone="Testvale")
    assert batch_tt == "/way Testvale 48.2 35.6 Synthetic Frostfang\n/way Otherfield 12.5 88.0 Vendor Semi colon Safe"
    assert format_waypoint_command([item_no_coords], mode="wpin") is None

    # waypoint_mode persists in active-companion.json config (default wpin, supports tomtom override).
    cfg_path = tmp_path / "active-companion.json"
    cfg = load_active_config(cfg_path)
    assert cfg["waypoint_mode"] == "wpin"
    cfg["waypoint_mode"] = "tomtom"
    save_active_config(cfg, cfg_path)
    assert load_active_config(cfg_path)["waypoint_mode"] == "tomtom"


def test_player_coords_proximity_bearings_and_zone_clearing():
    from wow_helper.active_state import discovery_proximity

    player_xy = {"x": 50.0, "y": 50.0}
    north = {"zone": "Testvale", "coords": {"x": 50.0, "y": 42.0}}
    east = {"zone": "Testvale", "coords": {"x": 56.0, "y": 50.0}}
    south = {"zone": "Testvale", "coords": {"x": 50.0, "y": 60.0}}
    far_sw = {"zone": "Testvale", "coords": {"x": 20.0, "y": 80.0}}
    right_here = {"zone": "Testvale", "coords": {"x": 50.5, "y": 49.5}}
    other_zone = {"zone": "Otherfield", "coords": {"x": 51.0, "y": 50.0}}

    pn = discovery_proximity(north, "Testvale", player_xy)
    assert pn["nearby"] is True and pn["bearing"] == "N" and pn["distance"] == 8.0
    assert pn["dx"] == 0.0 and pn["dy"] == -8.0 and pn["delta"] == "x 0, y -8.0"
    assert pn["badge"] == "NEARBY · x 0, y -8.0 (N)"
    pe = discovery_proximity(east, "Testvale", player_xy)
    assert pe["bearing"] == "E" and pe["delta"] == "x +6.0, y 0"
    assert discovery_proximity(south, "Testvale", player_xy)["bearing"] == "S"
    pf = discovery_proximity(far_sw, "Testvale", player_xy)
    assert pf["nearby"] is False and pf["bearing"] == "SW" and pf["badge"] == "x -30.0, y +30.0 (SW)"
    pr = discovery_proximity(right_here, "Testvale", player_xy)
    assert pr["bearing"] == "here" and pr["badge"] == "NEARBY · right here (x +0.5, y -0.5)"
    assert discovery_proximity(other_zone, "Testvale", player_xy) is None

    # NarrativeState stores live coords from Vision, renders them in ribbon, and clears on zone/dungeon change.
    now = time.time()
    nar = NarrativeState(edition="_forever_")
    nar.merge_vision({
        "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": "North Camp",
        "player_coord_x": 63.2, "player_coord_y": 72.1,
        "activity_summary": "Exploring.", "confidence": "high",
    }, now=now)
    assert nar.data["character"]["coords"]["x"] == 63.2
    assert nar.data["character"]["coords"]["y"] == 72.1
    assert "Testvale (63.2, 72.1)" in nar.context_ribbon_text(now=now)

    nar.merge_vision({
        "screen_type": "gameplay", "zone_hint": "Otherfield", "subzone_hint": None,
        "player_coord_x": None, "player_coord_y": None,
        "activity_summary": "Crossed border.", "confidence": "high",
    }, now=now + 30)
    assert nar.data["character"]["coords"] is None


def test_discovery_difficulty_colors_level_extraction_and_range_gate(tmp_path):
    from wow_helper.active_state import (
        difficulty_color,
        discovery_difficulty,
        is_discovery_in_level_range,
        sanitize_target_level,
    )

    # WoW quest difficulty tiers relative to a synthetic level 13 character:
    assert discovery_difficulty({"target_level": 5}, 13)["tier"] == "gray"
    assert discovery_difficulty({"target_level": 9}, 13)["tier"] == "green"
    assert discovery_difficulty({"target_level": 13}, 13)["tier"] == "yellow"
    assert discovery_difficulty({"target_level": 16}, 13)["tier"] == "orange"
    red_diff = discovery_difficulty({"target_level": 18}, 13)
    assert red_diff["tier"] == "red" and red_diff["out_of_range"] is True
    assert red_diff["badge"] == "Lv 18"
    assert difficulty_color("green") == "#4cd964"
    assert difficulty_color("yellow") == "#ffd100"
    assert difficulty_color("orange") == "#ff8b38"
    assert difficulty_color("red") == "#ff4d4d"
    assert difficulty_color("gray") == "#9a958b"
    assert difficulty_color("unknown") is None

    # Safe target_level extraction: structured wins, title fallback works, player phrasing in why_for_you is ignored!
    assert sanitize_target_level({"target_level": 15, "title": "Synthetic Mob (Level 22 Rare)"}) == 15
    assert sanitize_target_level({"title": "Synthetic Hound (Level 18 Rare)", "why_for_you": "Drops loot."}) == 18
    assert sanitize_target_level({"title": "Synthetic Belt", "why_for_you": "Upgrade for level 24 Mage."}) is None
    assert sanitize_target_level({"title": "Synthetic Chain", "why_for_you": "Level 20 quest starter in camp."}) == 20

    # Incoming range guardrail drops > +5 above player level while keeping attainable and utility items.
    assert is_discovery_in_level_range({"target_level": 16}, 13) is True
    assert is_discovery_in_level_range({"target_level": 18}, 13) is True
    assert is_discovery_in_level_range({"target_level": 19}, 13) is False
    assert is_discovery_in_level_range({"target_level": 26}, 13) is False
    assert is_discovery_in_level_range({"target_level": None}, 13) is True

    # New Scouts window/filter config fields persist cleanly across save/load.
    cfg_path = tmp_path / "scouts-cfg.json"
    cfg = load_active_config(cfg_path)
    assert cfg["scouts_detached"] is False
    assert cfg["scouts_hide_red"] is True
    assert cfg["scouts_bounds"] is None
    cfg["scouts_detached"] = True
    cfg["scouts_hide_red"] = False
    cfg["scouts_bounds"] = {"x": 700, "y": 40, "width": 400, "height": 560}
    save_active_config(cfg, cfg_path)
    reloaded = load_active_config(cfg_path)
    assert reloaded["scouts_detached"] is True
    assert reloaded["scouts_hide_red"] is False
    assert reloaded["scouts_bounds"] == {"x": 700, "y": 40, "width": 400, "height": 560}


def test_discovery_auto_falloff_zone_distance_hysteresis_trivial_and_relog(tmp_path):
    sdir = tmp_path / "sessions" / "00000000-0000-0000-0000-000000000009"
    sdir.mkdir(parents=True)
    store = DiscoveryStore(sdir, tmp_path / "sessions")
    now = 1_700_000_000.0

    local_card = store.add(sanitize_discovery({
        "category": "local_nearby", "zone": "Testvale", "subject": "Camp Chest",
        "title": "Camp Chest", "why_for_you": "Close chest.", "coord_x": 20.0, "coord_y": 20.0,
        "target_level": 12,
    }))
    zone_card = store.add(sanitize_discovery({
        "category": "rares", "zone": "Testvale", "subject": "Ridge Wolf",
        "title": "Ridge Wolf", "why_for_you": "Drops leather belt.", "coord_x": 20.0, "coord_y": 20.0,
        "target_level": 12,
    }))
    low_card = store.add(sanitize_discovery({
        "category": "quest_synergy", "zone": "Testvale", "subject": "Starter Boar",
        "title": "Starter Boar", "why_for_you": "Early quest.", "coord_x": 22.0, "coord_y": 22.0,
        "target_level": 7,
    }))
    pinned_card = store.add(sanitize_discovery({
        "category": "class_loot", "zone": "Testvale", "subject": "Starred Shield",
        "title": "Starred Shield", "why_for_you": "Keep across zones.", "coord_x": 10.0, "coord_y": 10.0,
        "target_level": 12,
    }))
    store.toggle_pin(pinned_card["id"])
    for item in store.items:
        item["created_at"] = now

    # 1. Moving 40 units away (> 32 local falloff, <= 45 zone falloff): local_card falls off, zone_card stays!
    r1 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 60.0, "y": 20.0}, player_level=12, now=now + 60)
    assert [e["id"] for e in r1["expired"]] == [local_card["id"]]
    assert r1["expired"][0]["reason"] == "out_of_range"
    active_ids = {d["id"] for d in store.active()}
    assert local_card["id"] not in active_ids
    assert zone_card["id"] in active_ids and pinned_card["id"] in active_ids
    assert not store.dismissed  # Auto-expired cards are NOT permanently blacklisted!

    # 2. Moving 55 units away (> 45 zone falloff): zone_card falls off too; pinned stays!
    r2 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 75.0, "y": 20.0}, player_level=12, now=now + 120)
    assert zone_card["id"] in {e["id"] for e in r2["expired"]}
    assert pinned_card["id"] in {d["id"] for d in store.active()}

    # 3. Hysteresis: walking back to distance 28 (> 22 local revive, <= 32 zone revive) revives zone cards only!
    r3 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 48.0, "y": 20.0}, player_level=12, now=now + 180)
    assert {r["id"] for r in r3["revived"]} == {zone_card["id"], low_card["id"]}
    assert local_card["id"] not in {d["id"] for d in store.active()}

    # Walking back to distance 15 (<= 22) revives local_card cleanly!
    r4 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 35.0, "y": 20.0}, player_level=12, now=now + 200)
    assert local_card["id"] in {r["id"] for r in r4["revived"]}

    # 4. Changing zones expires all unpinned Testvale cards while keeping starred/pinned card!
    r5 = store.reconcile_location(player_zone="Synthetic City", player_coords={"x": 50.0, "y": 50.0}, player_level=12, now=now + 300)
    assert {d["id"] for d in store.active()} == {pinned_card["id"]}
    assert all(e["reason"] == "zone_changed" for e in r5["expired"])

    # Returning to Testvale within 1 hour revives them, EXCEPT trivial Gray level-7 card when player is level 15!
    r6 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 25.0, "y": 20.0}, player_level=15, now=now + 400)
    revived_ids = {r["id"] for r in r6["revived"]}
    assert local_card["id"] in revived_ids and zone_card["id"] in revived_ids
    assert low_card["id"] not in revived_ids  # Level 7 is Gray at level 15 -> stays expired!

    # 5. Character switch expires unpinned cards permanently (never revived on return)!
    r7 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 25.0, "y": 20.0}, player_level=15, character_switched=True, now=now + 500)
    assert {d["id"] for d in store.active()} == {pinned_card["id"]}
    assert all(e["reason"] == "character_switched" for e in r7["expired"])
    r8 = store.reconcile_location(player_zone="Testvale", player_coords={"x": 25.0, "y": 20.0}, player_level=15, now=now + 520)
    assert r8["revived"] == []
