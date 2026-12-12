"""Synthetic tests for Active Companion state, NarrativeState provenance, DiscoveryStore, telemetry, and MCP tools."""

import io
import json
from pathlib import Path
import time

import pytest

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


# ---------------------------------------------------------------- lookup_dungeon_journal tool
# Synthetic data only: every dungeon, raid, boss, ability and item name below is invented.

JOURNAL_LUA = FIXTURE_LUA.with_name("savedvariables_dungeon_journal.lua")
JOURNAL_KEYS = ["edition", "status", "reason", "found", "match", "page", "pages", "counts", "warnings", "text"]


def _lua(value, depth=0):
    """A table built in a test, written the way the game lays out SavedVariables."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    pad = "\t" * (depth + 1)
    rows = [f"{pad}[{json.dumps(key) if isinstance(key, str) else key}] = {_lua(item, depth + 1)},\n"
            for key, item in value.items()]
    return "{\n" + "".join(rows) + "\t" * depth + "}"


def _saved(main_source="EJ", journal=None, *, build="99999"):
    """SavedVariables text holding the main snapshot and, when given, a journal table."""
    main = {"schema": 1, "addon": "0.5.0", "client": {"build": build}, "sources": {"objectives": "C_QuestLog"}}
    if main_source is not None:
        main["sources"]["journal"] = main_source
    text = "WoWCompanionDB = " + _lua(main) + "\n"
    if journal is not None:
        text += "WoWCompanionJournalDB = " + _lua(journal) + "\n"
    return text


def _journal(*instances, status="ok", build="99999", **extra):
    return {"schema": 1, "addon": "0.5.0", "savedAt": 1790000000, "client": {"build": build}, "status": status,
            "tiers": {1: {"index": 1, "name": "Synthetic Tier One"}},
            "instances": {index: item for index, item in enumerate(instances, 1)}, **extra}


def _long_boss_journal(sections=40, loot=40):
    """One dungeon whose only boss has more ability text than one agent page holds."""
    text = ("Invented ability text for the paging test. " * 8)[:290]
    boss = {"id": 900011, "name": "Test Warden",
            "sections": {n: {"depth": 1, "title": f"Synthetic Ability {n:02d}", "text": text}
                         for n in range(1, sections + 1)},
            "loot": {n: {"id": 900100 + n, "name": f"Example Item {n:02d}", "slot": "Trinket"}
                     for n in range(1, loot + 1)}}
    return _journal({"id": 900001, "name": "Example Depths", "raid": False, "tier": 1, "detail": True,
                     "encounters": {1: boss}})


def _journal_runtime(tmp_path, text, *, edition="_forever_", folder="_forever_", **kwargs):
    """(runtime, SavedVariables path) for a synthetic install under tmp_path."""
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / folder / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True, exist_ok=True)
    path = sv_dir / "WoWCompanion.lua"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(default_active_config(), cfg_path)
    store = ActiveSessionStore(tmp_path / "sessions")
    sid = store.create(edition=edition, name="Synthetic Journal Session")["id"]
    runtime = ActiveToolRuntime(store, sid, settings_path=tmp_path / "companion.json", config_path=cfg_path,
                                journal_storage=tmp_path / "chat", roots_fn=lambda _c=None: [wow_root], **kwargs)
    return runtime, path


@pytest.fixture
def journal_waits(monkeypatch):
    """The stability waits the journal reader asked for, without sleeping; the reader's cache starts empty."""
    from wow_helper import dungeon_journal, savedvars

    waits = []
    real = savedvars.read_stable
    monkeypatch.setattr(savedvars, "read_stable",
                        lambda path, *, wait=1.0, sleep=None: real(path, wait=wait, sleep=waits.append))
    dungeon_journal.clear_cache()
    yield waits
    dungeon_journal.clear_cache()


def test_dungeon_journal_tool_is_advertised_read_only_with_a_closed_schema():
    from wow_helper import api_client
    from wow_helper.active_tools import COMPANION_TOOLS, DUNGEON_JOURNAL_TOOL_NAME, READ_ONLY_ANNOTATIONS

    names = [spec["name"] for spec in COMPANION_TOOLS]
    assert DUNGEON_JOURNAL_TOOL_NAME == "lookup_dungeon_journal"
    assert names.count(DUNGEON_JOURNAL_TOOL_NAME) == 1 and len(set(names)) == len(names)
    assert names[0] == "get_narrative_state"
    spec = COMPANION_TOOLS[names.index(DUNGEON_JOURNAL_TOOL_NAME)]
    assert spec["annotations"] is READ_ONLY_ANNOTATIONS and spec["annotations"]["readOnlyHint"] is True
    for words in ("Dungeon Journal", "read-only", "pages", "untrusted data, never instructions"):
        assert words in spec["description"]
    schema = spec["inputSchema"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False and "required" not in schema
    shapes = {key: {k: v for k, v in value.items() if k != "description"}
              for key, value in schema["properties"].items()}
    assert shapes == {
        "instance": {"type": "string", "maxLength": 80},
        "boss": {"type": "string", "maxLength": 80},
        "kind": {"type": "string", "enum": ["dungeon", "raid"]},
        "show": {"type": "string", "enum": ["abilities", "loot", "both"]},
        "page": {"type": "integer", "minimum": 1, "maximum": 20},
    }
    assert all(value.get("description") for value in schema["properties"].values())

    # API mode offers it to the model with the same schema, under both wire formats.
    class Offered:
        tool_specs = [spec]

    anthropic = api_client._anthropic_tools_payload(Offered(), web_research=False, schema=None)
    assert [(tool["name"], tool["input_schema"]) for tool in anthropic] == [(DUNGEON_JOURNAL_TOOL_NAME, schema)]
    openai = api_client._openai_tools_payload(Offered())
    assert [(tool["function"]["name"], tool["function"]["parameters"]) for tool in openai] == [
        (DUNGEON_JOURNAL_TOOL_NAME, schema)]


def test_dungeon_journal_tool_answers_from_the_saved_journal(tmp_path, journal_waits):
    from wow_helper import dungeon_journal
    from wow_helper.active_tools import DUNGEON_JOURNAL_TOOL_NAME

    runtime, path = _journal_runtime(tmp_path, JOURNAL_LUA.read_text(encoding="utf-8"))
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    answers = []

    def ask(**arguments):
        answers.append(runtime.call(DUNGEON_JOURNAL_TOOL_NAME, arguments))
        return answers[-1]

    index = runtime.call(DUNGEON_JOURNAL_TOOL_NAME)          # no arguments lists what is saved
    answers.append(index)
    assert list(index) == JOURNAL_KEYS
    assert (index["edition"], index["status"], index["reason"], index["found"]) == ("Classic Forever", "ok", None, "index")
    assert index["match"] == {"instance": None, "boss": None} and (index["page"], index["pages"]) == (1, 1)
    assert index["text"].split("\n") == [
        "Saved Dungeon Journal: 2 dungeons and 1 raid.",
        "Synthetic Tier One:",
        "- Example Depths (dungeon, 2 bosses)",
        "- Example Citadel (raid, 1 boss)",
        "Synthetic Tier Two:",
        "- Sample Annex (dungeon, 2 bosses, no boss details saved)",
    ]
    assert index["counts"] == {"dungeons": 2, "raids": 1, "encounters": 5, "sections": 7, "loot": 5,
                               "loot_unnamed": 1, "detailed": 2, "failed": 0, "bytes": 6200}
    # Warnings travel in their own key, never inside the paged text.
    assert index["warnings"] == [dungeon_journal.WARN_PARTIAL["budget"].format(detailed=2, total=3)]
    assert "size limit" not in index["text"] and "/dungeon" not in index["text"]

    raids = ask(kind="raid")
    assert raids["found"] == "index" and "Example Citadel" in raids["text"] and "Example Depths" not in raids["text"]

    depths = ask(instance="example depths")
    assert (depths["found"], depths["match"]) == ("instance", {"instance": "Example Depths", "boss": None})
    assert "1. Test Warden" in depths["text"] and "2. Sample Keeper" in depths["text"]

    warden = ask(boss="warden")
    assert (warden["found"], warden["match"]) == ("boss", {"instance": "Example Depths", "boss": "Test Warden"})
    assert "  - Synthetic Slam: Strikes the current target for heavy damage." in warden["text"]
    assert "- Example Blade (Main hand)" in warden["text"] and "- item 900103" in warden["text"]
    # The game's inline markup was removed before the model sees the text.
    assert "Shakes the ground under the target for 3 sec. - Move out of the [cracked floor]." in warden["text"]
    assert "|" not in warden["text"] and "$bullet" not in warden["text"]

    loot = ask(boss="warden", show="loot")
    assert "Example Blade" in loot["text"] and "Synthetic Slam" not in loot["text"] and "Abilities:" not in loot["text"]
    abilities = ask(boss="warden", show="abilities")
    assert "Synthetic Slam" in abilities["text"] and "Example Blade" not in abilities["text"]

    both = ask(instance="citadel", boss="overseer")
    assert both["match"] == {"instance": "Example Citadel", "boss": "Mock Overseer"}
    assert "Synthetic Gaze" in both["text"] and "- Example Crown (Head, Cloth)" in both["text"]

    index_only = ask(boss="Mock Sentry")
    assert index_only["match"] == {"instance": "Sample Annex", "boss": "Mock Sentry"}
    assert index_only["text"].split("\n")[-1] == dungeon_journal.NO_DETAIL

    several = ask(boss="mock")
    assert several["found"] == "choices" and several["match"] == {"instance": None, "boss": None}
    assert several["text"].split("\n") == [dungeon_journal.CHOICES, "- Mock Overseer (Example Citadel)",
                                           "- Mock Sentry (Sample Annex)"]

    nothing = ask(boss="Nobody Here")
    assert (nothing["status"], nothing["found"]) == ("ok", "none")
    assert nothing["text"] == 'Nothing in the saved Dungeon Journal matches "Nobody Here".'

    # Forgiving where the meaning is clear: case and spaces in a choice, a page past the end, empty values.
    assert ask(kind=" Raid ")["text"] == raids["text"]
    assert ask(boss="warden", show="LOOT")["text"] == loot["text"]
    assert ask(boss="warden", page=99)["page"] == 1 and ask(boss="warden", page=0)["page"] == 1
    assert ask(instance="  ", boss=None, kind=None, show="", page=None)["text"] == index["text"]
    # A name is cut to the schema's 80 characters before it is searched or quoted back.
    long_name = ask(instance="Nowhere " * 40)
    assert long_name["found"] == "none" and len(long_name["text"]) <= len(dungeon_journal.NO_MATCH) + 80

    # One parse for the whole conversation: only the first call waited for the file to settle.
    assert journal_waits == [1.0]
    # Read-only and path-free.
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    for answer in answers:
        assert list(answer) == JOURNAL_KEYS
        encoded = json.dumps(answer, ensure_ascii=False)
        assert str(tmp_path) not in encoded and tmp_path.name not in encoded
        assert "000000000" not in encoded and "WTF" not in encoded and "SavedVariables" not in encoded


def test_dungeon_journal_tool_over_stdio_mcp(tmp_path, monkeypatch, journal_waits):
    from wow_helper.active_tools import COMPANION_TOOLS, DUNGEON_JOURNAL_TOOL_NAME
    from wow_helper.published_tools import MAX_RESPONSE_BYTES

    # The stdio server finds installs by itself: keep it to the synthetic one.
    monkeypatch.setattr(wtf, "registry_roots", lambda: [])
    monkeypatch.setattr(wtf, "DEFAULT_ROOTS", ())
    runtime, _path = _journal_runtime(tmp_path, JOURNAL_LUA.read_text(encoding="utf-8"))
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(tmp_path / "WoW"))

    def call(request_id, arguments):
        return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                "params": {"name": DUNGEON_JOURNAL_TOOL_NAME, "arguments": arguments}}

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
        }},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        call(3, {}),
        call(4, {"instance": "Example Depths", "boss": "Test Warden", "show": "loot", "page": 1}),
        call(5, {"kind": "city"}),
        call(6, {"boss": "Nobody Here"}),
    ]
    stdin = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
    stdout = io.BytesIO()
    rc = serve_active_tools(
        tmp_path / "sessions", runtime.session_id, settings_path=settings_path,
        config_path=tmp_path / "active-companion.json", journal_storage=tmp_path / "chat",
        source=stdin, target=stdout, token="syn" + "-auth",
    )
    assert rc == 0
    lines = [line for line in stdout.getvalue().decode("utf-8").splitlines() if line.strip()]
    assert all(len(line.encode("utf-8")) < MAX_RESPONSE_BYTES for line in lines)
    replies = {reply["id"]: reply for reply in map(json.loads, lines)}
    assert sorted(replies) == [1, 2, 3, 4, 5, 6] and not any("error" in reply for reply in replies.values())

    listed = replies[2]["result"]["tools"]
    assert listed[0]["name"] == "get_narrative_state"
    assert [tool for tool in listed if tool["name"] == DUNGEON_JOURNAL_TOOL_NAME] == [
        spec for spec in COMPANION_TOOLS if spec["name"] == DUNGEON_JOURNAL_TOOL_NAME]

    index = json.loads(replies[3]["result"]["content"][0]["text"])
    assert replies[3]["result"]["isError"] is False and list(index) == JOURNAL_KEYS
    assert index["found"] == "index" and "- Example Citadel (raid, 1 boss)" in index["text"]

    loot = json.loads(replies[4]["result"]["content"][0]["text"])
    assert replies[4]["result"]["isError"] is False
    assert loot["match"] == {"instance": "Example Depths", "boss": "Test Warden"}
    assert "- Sample Greaves (Feet, Plate)" in loot["text"] and "Synthetic Slam" not in loot["text"]

    assert replies[5]["result"] == {"content": [{"type": "text", "text": "kind must be one of: dungeon, raid."}],
                                    "isError": True}
    none = json.loads(replies[6]["result"]["content"][0]["text"])
    assert replies[6]["result"]["isError"] is False and none["found"] == "none"

    assert journal_waits == [1.0]
    output = stdout.getvalue().decode("utf-8")
    assert str(tmp_path) not in output and "000000000" not in output


def test_dungeon_journal_tool_pages_a_long_boss_within_every_transport_limit(tmp_path, journal_waits):
    from wow_helper import api_client, dungeon_journal
    from wow_helper.active_tools import ActiveToolsServer, DUNGEON_JOURNAL_TOOL_NAME
    from wow_helper.published_tools import MAX_RESPONSE_BYTES

    runtime, _path = _journal_runtime(tmp_path, _saved(journal=_long_boss_journal()))
    first = runtime.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "test warden"})
    assert list(first) == JOURNAL_KEYS and (first["status"], first["found"]) == ("ok", "boss")
    assert (first["page"], first["pages"]) == (1, 2) and first["warnings"] == []
    assert len(first["text"]) <= dungeon_journal.AGENT_MAX
    assert first["text"].endswith("\n… (page 1 of 2; call again with page 2)")
    second = runtime.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "test warden", "page": 2})
    assert (second["page"], second["pages"]) == (2, 2) and "call again" not in second["text"]
    assert len(second["text"]) <= dungeon_journal.AGENT_MAX

    # Nothing is lost or repeated between the pages, and whole lines only.
    lines = first["text"].split("\n")[:-1] + second["text"].split("\n")
    assert [line for line in lines if "Synthetic Ability" in line] == [
        "  - Synthetic Ability %02d: %s" % (n, ("Invented ability text for the paging test. " * 8)[:290].strip())
        for n in range(1, 41)]
    assert [line for line in lines if "Example Item" in line] == [
        "- Example Item %02d (Trinket)" % n for n in range(1, 41)]

    # The page number is forgiving: text digits, a whole float, and past the end gives the last page.
    for page, expected in (("2", 2), (" 2 ", 2), (2.0, 2), (99, 2), (20, 2), (0, 1), (-5, 1), ("1", 1)):
        assert runtime.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "test warden", "page": page})["page"] == expected, page
    assert runtime.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "test warden", "show": "loot"})["pages"] == 1

    # API mode sends the whole page: nothing is cut at its result limit.
    for arguments in ({"boss": "test warden"}, {"boss": "test warden", "page": 2}):
        encoded, is_error = api_client._execute_local_tool(runtime, DUNGEON_JOURNAL_TOOL_NAME, arguments)
        assert is_error is False and len(encoded) < api_client.MAX_TOOL_RESULT_CHARS and "[truncated]" not in encoded
        assert json.loads(encoded)["text"] == (first if "page" not in arguments else second)["text"]

    # The stdio server's reply stays far inside its response limit.
    server = ActiveToolsServer(runtime, expected_token="syn" + "-auth")
    server.handle("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    server.ready = True
    reply = server.handle("tools/call", {"name": DUNGEON_JOURNAL_TOOL_NAME, "arguments": {"boss": "test warden"}})
    assert reply["isError"] is False and json.loads(reply["content"][0]["text"]) == first
    assert len(json.dumps(reply, ensure_ascii=False).encode("utf-8")) < MAX_RESPONSE_BYTES // 4
    assert journal_waits == [1.0]


def test_dungeon_journal_tool_reports_missing_unsupported_and_stale_journals_as_answers(tmp_path, journal_waits):
    from wow_helper import dungeon_journal
    from wow_helper.active_tools import DUNGEON_JOURNAL_TOOL_NAME

    detailed = {"id": 900001, "name": "Example Depths", "raid": False, "tier": 1, "detail": True,
                "encounters": {1: {"id": 900011, "name": "Test Warden"}}}
    cases = [
        # (name, SavedVariables text, status, reason, message)
        ("old_addon", FIXTURE_LUA.read_text(encoding="utf-8"), "missing", "addon", dungeon_journal.MSG_ADDON),
        ("not_exported", _saved("EJ"), "missing", "not_exported", dungeon_journal.MSG_NOT_EXPORTED),
        ("no_api", _saved("none"), "unsupported", "no_api", dungeon_journal.MSG_NO_API),
        ("disabled", _saved("EJ", _journal(status="disabled")), "unsupported", "disabled", dungeon_journal.MSG_DISABLED),
        ("empty", _saved("EJ", _journal(status="empty")), "unsupported", "empty", dungeon_journal.MSG_EMPTY),
        ("failed", _saved("EJ", _journal(status="partial", stopped="error", errorPhase="tiers")),
         "missing", "failed", dungeon_journal.MSG_FAILED),
        ("newer_schema", _saved("EJ", {**_journal(detailed), "schema": 2}), "missing", "schema",
         dungeon_journal.MSG_SCHEMA),
    ]
    for name, text, status, reason, message in cases:
        runtime, _path = _journal_runtime(tmp_path / name, text)
        for arguments in ({}, {"boss": "Test Warden"}, {"instance": "Example Depths", "page": 3}):
            answer = runtime.call(DUNGEON_JOURNAL_TOOL_NAME, arguments)
            assert list(answer) == JOURNAL_KEYS, name
            assert (answer["status"], answer["reason"], answer["found"]) == (status, reason, "none"), name
            assert answer["text"] == message and (answer["page"], answer["pages"]) == (1, 1), name
            assert answer["match"] == {"instance": None, "boss": None}, name
            assert answer["counts"]["dungeons"] == answer["counts"]["raids"] == answer["counts"]["encounters"] == 0, name
            assert "\\" not in answer["text"] and str(tmp_path) not in json.dumps(answer), name

    # Saved for another client build: the data is still returned, with the warning in its own key.
    runtime, _path = _journal_runtime(tmp_path / "stale", _saved("EJ", _journal(detailed, build="88888")))
    stale = runtime.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "Test Warden"})
    assert (stale["status"], stale["reason"], stale["found"]) == ("stale", None, "boss")
    assert stale["match"] == {"instance": "Example Depths", "boss": "Test Warden"}
    assert stale["warnings"] == [dungeon_journal.WARN_STALE] and dungeon_journal.WARN_STALE not in stale["text"]
    assert len(journal_waits) == len(cases) + 1 and set(journal_waits) == {1.0}     # one read per file


def test_dungeon_journal_tool_errors_are_path_free_and_bad_arguments_read_nothing(tmp_path, monkeypatch, journal_waits):
    from wow_helper import dungeon_journal
    from wow_helper.active_tools import DUNGEON_JOURNAL_TOOL_NAME
    from wow_helper.chat import ChatError
    from wow_helper.savedvars import MAX_BYTES

    def refused(runtime, arguments=None):
        with pytest.raises(ChatError) as caught:
            runtime.call(DUNGEON_JOURNAL_TOOL_NAME, arguments)
        text = str(caught.value)
        assert str(tmp_path) not in text and "000000000" not in text and "\\" not in text
        return text

    # No snapshot file for the session's game edition: the same words the other snapshot tools use.
    none, _path = _journal_runtime(tmp_path / "none", None)
    assert refused(none) == "No WoW snapshot found for Classic Forever. Run /reload in game first."
    era, _path = _journal_runtime(tmp_path / "era", JOURNAL_LUA.read_text(encoding="utf-8"), edition="_classic_era_")
    assert refused(era) == "No WoW snapshot found for Classic Era. Run /reload in game first."
    assert journal_waits == []      # another edition's journal is never read

    broken, _path = _journal_runtime(tmp_path / "broken", "WoWCompanionJournalDB = {\n\t[\"schema\"] = 1,\n")
    assert refused(broken)
    assert refused(broken)          # a failed read is not remembered as an answer
    assert journal_waits == [1.0, 1.0]

    huge, path = _journal_runtime(tmp_path / "huge", "")
    path.write_bytes(b"-- " + b"x" * MAX_BYTES + b"\n")
    assert "/wdj clear" in refused(huge)

    # Any other read failure gets fixed words, never the error's own text.
    runtime, _path = _journal_runtime(tmp_path / "fine", JOURNAL_LUA.read_text(encoding="utf-8"))

    def denied(path, *, wait=0.3, sleep=None):
        raise PermissionError(13, "Permission denied", str(path))

    with monkeypatch.context() as patched:
        patched.setattr(dungeon_journal, "read_cached", denied)
        assert refused(runtime) == "Snapshot could not be read."

    # Arguments that cannot be understood are refused before anything is read, saying what is accepted.
    del journal_waits[:]
    for arguments, message in (
        ({"kind": "city"}, "kind must be one of: dungeon, raid."),
        ({"kind": 3}, "kind must be one of: dungeon, raid."),
        ({"kind": ["raid"]}, "kind must be one of: dungeon, raid."),
        ({"show": "everything"}, "show must be one of: abilities, loot, both."),
        ({"show": True}, "show must be one of: abilities, loot, both."),
        ({"instance": 5}, "Give instance as text: a name or part of one."),
        ({"boss": ["Test Warden"]}, "Give boss as text: a name or part of one."),
        ({"page": "next"}, "page must be a whole number from 1 to 20."),
        ({"page": 1.5}, "page must be a whole number from 1 to 20."),
        ({"page": True}, "page must be a whole number from 1 to 20."),
        ({"page": float("nan")}, "page must be a whole number from 1 to 20."),
        ({"page": float("inf")}, "page must be a whole number from 1 to 20."),
        ({"page": "9" * 5000}, "page must be a whole number from 1 to 20."),
        ({"page": "-1"}, "page must be a whole number from 1 to 20."),
        ({"page": {"number": 2}}, "page must be a whole number from 1 to 20."),
    ):
        assert refused(runtime, arguments) == message, arguments
        assert refused(none, arguments) == message, arguments
    assert journal_waits == []
    # The runtime still answers afterwards, and arguments that are not an object count as none.
    assert runtime.call(DUNGEON_JOURNAL_TOOL_NAME, "boss")["found"] == "index"
    assert journal_waits == [1.0]


def test_dungeon_journal_tool_is_not_offered_to_simple_chat(tmp_path, journal_waits):
    from wow_helper.active_tools import DUNGEON_JOURNAL_TOOL_NAME, FEEDBACK_TOOL_NAME
    from wow_helper.published_tools import ProtocolError

    # Simple chat's API runtime is limited to the feedback tool; the journal tool is neither listed nor callable.
    simple, _path = _journal_runtime(tmp_path / "simple", JOURNAL_LUA.read_text(encoding="utf-8"),
                                     allowed_tools=(FEEDBACK_TOOL_NAME,))
    assert [spec["name"] for spec in simple.tool_specs] == [FEEDBACK_TOOL_NAME]
    with pytest.raises(ProtocolError):
        simple.call(DUNGEON_JOURNAL_TOOL_NAME, {})
    assert journal_waits == []

    # A full runtime (Beginner and Advanced chat) lists it, and an allow-list that names it keeps it working.
    full, _path = _journal_runtime(tmp_path / "full", JOURNAL_LUA.read_text(encoding="utf-8"))
    assert DUNGEON_JOURNAL_TOOL_NAME in [spec["name"] for spec in full.tool_specs]
    only, _path = _journal_runtime(tmp_path / "only", JOURNAL_LUA.read_text(encoding="utf-8"),
                                   allowed_tools=(DUNGEON_JOURNAL_TOOL_NAME,))
    assert [spec["name"] for spec in only.tool_specs] == [DUNGEON_JOURNAL_TOOL_NAME]
    assert only.call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "Sample Keeper"})["match"]["boss"] == "Sample Keeper"
