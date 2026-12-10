"""Synthetic tests for ActiveCompanionEngine: Kickoff, meta-routing, 30s visual observer, diff gate, masks, and scout pool."""

from pathlib import Path
import threading
import time

from PIL import Image

from wow_helper import wtf
from wow_helper.active_engine import (
    ActiveCompanionEngine,
    apply_privacy_masks,
    frame_diff_score,
    frame_thumbnail_bytes,
)
from wow_helper.active_state import session_review
from wow_helper.chat import ChatError

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def _drain(engine, *, timeout=3.0, expect_kinds=None):
    seen = []
    deadline = time.monotonic() + timeout
    need = set(expect_kinds or ())
    while time.monotonic() < deadline:
        try:
            evt = engine.events.get(timeout=0.05)
            seen.append(evt)
            need.discard(evt["kind"])
            if expect_kinds and not need:
                break
        except Exception:
            if not expect_kinds and seen:
                break
    return seen


class FakeRunner:
    def __init__(self, *, vision_deltas=None, discoveries=None):
        self.calls = []
        self.vision_deltas = list(vision_deltas or [])
        self.discoveries = list(discoveries or [])

    def run_turn(self, *, provider="claude", model="sonnet", effort="medium", prompt="",
                 web_research=True, schema=None, native_id=None, mcp_spec=None, timeout=180):
        self.calls.append({
            "provider": provider, "model": model, "effort": effort,
            "web_research": web_research, "has_schema": schema is not None,
            "has_mcp": mcp_spec is not None, "prompt": prompt, "native_id": native_id,
        })
        if "Kickoff router" in prompt:
            return {"native_id": None, "text": "Kickoff ready for your named WoW session.", "structured": None}
        if "Visual Narrative Observer" in prompt:
            delta = self.vision_deltas.pop(0) if self.vision_deltas else {
                "screen_type": "gameplay", "zone_hint": "Testvale",
                "character_hints": {"level": 24, "player_class": "Mage", "role": "dps"},
                "activity_summary": "Questing near north camp.", "visible_quests_or_targets": ["Synthetic Delivery"],
                "confidence": "high", "needs_clarification": None,
            }
            return {"native_id": None, "text": "", "structured": delta}
        if "research scout" in prompt:
            items = self.discoveries.pop(0) if self.discoveries else []
            return {"native_id": None, "text": "", "structured": {"discoveries": items}}
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": f"Sonnet reply to: {prompt[-40:]}", "structured": None}


def test_kickoff_claude_sonnet_meta_commands_and_main_turn(tmp_path):
    runner = FakeRunner()
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    # Starts paused by safety invariant on launch.
    assert engine.armed is False
    assert engine.config["provider"] == "claude"
    assert engine.config["model"] == "sonnet"

    # Kickoff uses lightweight low-effort Sonnet without web search and emits main_busy toggle.
    engine.run_kickoff()
    evts = _drain(engine, expect_kinds={"message"})
    assert any(e.get("kind") == "main_busy" and e.get("busy") is True for e in evts)
    assert any(e.get("role") == "kickoff" and "Kickoff ready" in e.get("text", "") for e in evts)
    assert runner.calls[0]["provider"] == "claude"
    assert runner.calls[0]["model"] == "sonnet"
    assert runner.calls[0]["effort"] == "low"
    assert runner.calls[0]["web_research"] is False

    # Beginner Mode blocks Advanced-only typed meta-commands until Advanced mode is enabled!
    from wow_helper.active_state import ADVANCED_MODE_REFUSAL
    engine.send_user_message("preset go crazy")
    evts = _drain(engine, timeout=0.25)
    assert any(e.get("role") == "system" and ADVANCED_MODE_REFUSAL in e.get("text", "") for e in evts)
    assert engine.config["preset"] == "balanced"
    assert len(runner.calls) == 1

    engine.send_user_message("turn on advanced mode")
    _drain(engine, timeout=0.25)
    assert engine.advanced_mode is True

    # Fast meta-commands handle presets & observing locally without burning a Tier 1 turn.
    engine.send_user_message("preset go crazy")
    evts = _drain(engine, expect_kinds={"preset_changed", "message"})
    assert engine.config["preset"] == "go_crazy"
    assert len(runner.calls) == 1

    # Normal player question routes to Tier 1 Claude Sonnet with MCP tools & web research.
    engine.send_user_message("What dungeon should I run next?")
    evts = _drain(engine, expect_kinds={"main_busy", "message"})
    time.sleep(0.1)
    evts += _drain(engine, timeout=0.5)
    assert any(e["kind"] == "message" and e["role"] == "assistant" for e in evts)
    main_call = runner.calls[-1]
    assert main_call["provider"] == "claude"
    assert main_call["model"] == "sonnet"
    assert main_call["has_mcp"] is True
    assert main_call["web_research"] is True
    assert engine.meta["agent_session_id"] == "00000000-0000-0000-0000-000000000000"
    engine.close()


def _wait_idle(engine, *, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and (engine._vision_inflight or engine._main_inflight or engine.active_subagents > 0):
        time.sleep(0.02)
    return _drain(engine, timeout=0.15)


def test_visual_observer_privacy_mask_diff_gate_clarification_and_full_retention(tmp_path):
    frame1 = Image.new("RGB", (160, 90), (20, 40, 80))
    frame2 = Image.new("RGB", (160, 90), (20, 40, 80))  # identical -> diff gate skips!
    frame3 = Image.new("RGB", (160, 90), (200, 180, 60))  # very different -> triggers vision!
    frame4 = Image.new("RGB", (160, 90), (10, 210, 120))  # triggers 2nd low-confidence -> clarifying question!
    frames = [frame1, frame2, frame3, frame4]

    # Check privacy mask blacks out pixels locally.
    masked = apply_privacy_masks(frame3, [[0.0, 0.5, 0.5, 1.0]])
    assert masked.getpixel((5, 80)) == (16, 16, 16)
    assert masked.getpixel((120, 10)) == (200, 180, 60)
    assert frame_diff_score(frame_thumbnail_bytes(frame1), frame_thumbnail_bytes(frame2)) == 0.0
    assert frame_diff_score(frame_thumbnail_bytes(frame1), frame_thumbnail_bytes(frame3)) > 0.3

    runner = FakeRunner(vision_deltas=[
        {
            "screen_type": "gameplay", "zone_hint": "Testvale",
            "character_hints": {"level": 24, "player_class": "Mage", "role": "dps"},
            "activity_summary": "Questing in Testvale.", "visible_quests_or_targets": [],
            "confidence": "high", "needs_clarification": None,
        },
        {
            "screen_type": "unknown", "zone_hint": None,
            "character_hints": {"level": None, "player_class": None, "role": None},
            "activity_summary": "Standing in town.", "visible_quests_or_targets": [],
            "confidence": "low", "needs_clarification": "Sorting bags or heading to a dungeon?",
        },
        {
            "screen_type": "unknown", "zone_hint": None,
            "character_hints": {"level": None, "player_class": None, "role": None},
            "activity_summary": "Still idle in town.", "visible_quests_or_targets": [],
            "confidence": "low", "needs_clarification": "Sorting bags or heading to a dungeon?",
        },
    ])
    clock_now = [1000.0]
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        capture_fn=lambda _flavor: frames.pop(0),
        roots_fn=lambda _c=None: [],
        clock=lambda: clock_now[0],
    )
    engine.set_privacy_masks([[0.0, 0.7, 0.35, 1.0]])
    engine.set_preset("balanced")
    engine.set_armed(True)
    _drain(engine, timeout=0.05)

    # Tick 1: analyzes frame1 and saves full-session frame to disk.
    assert engine.trigger_visual_tick() is True
    _wait_idle(engine)
    assert engine.narrative.data["character"]["zone"] == "Testvale"

    # Tick 2: identical frame2 is skipped by local diff gate (0 extra vision calls!).
    calls_before = len(runner.calls)
    clock_now[0] += 30
    assert engine.trigger_visual_tick() is True
    _wait_idle(engine)
    assert len(runner.calls) == calls_before

    # Tick 3 & Tick 4: two consecutive low-confidence frames trigger clarifying question!
    clock_now[0] += 30
    assert engine.trigger_visual_tick() is True
    _wait_idle(engine)

    clock_now[0] += 30
    assert engine.trigger_visual_tick() is True
    evts = _wait_idle(engine)
    assert any(e["kind"] == "clarifying_question" and "dungeon" in e["text"].lower() for e in evts)

    # Full-session retention kept all 3 analyzed masked frames on disk as JPEGs.
    saved_frames = list((engine.store.session_dir(engine.meta["id"]) / "frames").glob("*.jpg"))
    assert len(saved_frames) == 3
    with Image.open(saved_frames[0]) as img_check:
        assert img_check.format == "JPEG"
    ok_budget, used_bytes = engine.store.frame_budget_ok(engine.meta["id"])
    assert ok_budget is True and used_bytes > 0

    review = session_review(tmp_path / "sessions", engine.meta["id"])
    assert review["frames_skipped_unchanged"] == 1
    assert review["vision_calls"] == 3
    assert review["clarifying_questions"] == 1
    engine.close()


def test_nearby_scout_subagent_pool_dedupe_and_hourly_fuse(tmp_path):
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    runner = FakeRunner(discoveries=[
        [{
            "category": "rares", "zone": "Testvale", "title": "Synthetic Spineclaw",
            "why_for_you": "Drops an intellect wand upgrade for your level.",
            "location_hint": "East stream", "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=91001"],
        }],
        [{
            "category": "class_loot", "zone": "Testvale", "title": "Synthetic Robe Quest",
            "why_for_you": "Quick class quest reward in Testvale.",
            "location_hint": "Town hall", "confidence": "medium",
            "sources": ["https://www.wowhead.com/classic/quest=91002"],
        }],
    ])
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
    )
    # Enable Advanced Mode + Go Crazy with tiny hourly fuse of 2 so we verify fuse blocks cleanly!
    engine.set_advanced_mode(True)
    engine.set_preset("go_crazy")
    engine.config["overrides"] = {"hourly_subagent_cap": 2, "max_concurrent_subagents": 3}
    engine._save_config()
    engine.refresh_snapshot(trigger_scout=False)
    engine.set_armed(True)

    dispatched = engine.poll_nearby(reason="zone_changed")
    assert dispatched == 2  # Capped cleanly at hourly_subagent_cap=2 (not all 5 categories!)
    evts = _drain(engine, expect_kinds={"discoveries_added"})
    time.sleep(0.15)
    evts += _drain(engine, timeout=0.5)
    assert len(engine.discoveries.active()) == 2

    # Engaging Tell me more logs telemetry and sends contextual follow-up into Tier 1.
    first_id = engine.discoveries.active()[0]["id"]
    engine.engage_discovery(first_id, "tell_me_more")
    time.sleep(0.15)
    review = session_review(tmp_path / "sessions", engine.meta["id"])
    assert review["subagents_dispatched"] == 2
    assert review["subagents_fuse_blocked"] >= 1
    assert review["discoveries_surfaced"] == 2
    assert review["engagements"].get("tell_me_more") == 1
    engine.close()

    # Re-opening the same session persists researched_scopes so restart doesn't re-fire duplicate scouts!
    runner2 = FakeRunner(discoveries=[
        [
            {
                "category": "prep_keep", "zone": "Testvale", "subject": "Keep 10 Linen",
                "title": "Keep 10 Linen for level 12 class quest", "why_for_you": "Don't vendor.",
                "coord_x": None, "coord_y": None, "confidence": "high",
            },
            {
                "category": "prep_keep", "zone": "Testvale", "subject": "Low Confidence Filler",
                "title": "Maybe something vague", "why_for_you": "Filtered out.",
                "coord_x": None, "coord_y": None, "confidence": "low",
            },
        ],
    ])
    engine2 = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner2,
        roots_fn=lambda _c=None: [wow_root],
    )
    engine2.config["overrides"] = {"hourly_subagent_cap": 10, "max_concurrent_subagents": 3}
    engine2._save_config()
    engine2.set_armed(True)
    # Only the remaining 4 un-researched categories dispatch (not the 2 already researched before restart!).
    dispatched2 = engine2.poll_nearby(reason="timer", force=False)
    assert dispatched2 == 4
    _wait_idle(engine2)
    # Low-confidence filler was dropped; high-confidence prep_keep find was surfaced!
    titles2 = [d["title"] for d in engine2.discoveries.active()]
    assert "Keep 10 Linen for level 12 class quest" in titles2
    assert "Maybe something vague" not in titles2
    # Scout prompts include ALREADY KNOWN topics from the session so scouts don't repeat them.
    assert any("ALREADY KNOWN IN THIS SESSION" in c["prompt"] for c in runner2.calls if "research scout" in c["prompt"])
    # In-chat meta-command switches waypoint integration override cleanly.
    engine2.send_user_message("use tomtom")
    _drain(engine2, expect_kinds={"waypoint_mode_changed"})
    assert engine2.config["waypoint_mode"] == "tomtom"
    engine2.close()


def test_go_crazy_local_grid_micro_scout_triggers_per_cell_and_respects_preset(tmp_path):
    frames = [
        Image.new("RGB", (160, 90), (20, 40, 80)),
        Image.new("RGB", (160, 90), (80, 120, 40)),
        Image.new("RGB", (160, 90), (180, 60, 140)),
        Image.new("RGB", (160, 90), (40, 190, 190)),
    ]
    runner = FakeRunner(
        vision_deltas=[
            # Balanced mode: coords arrive, local micro-scout must NOT fire!
            {
                "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": "East Woods",
                "player_coord_x": 63.2, "player_coord_y": 72.1,
                "character_hints": {"level": 12, "player_class": "Paladin", "role": None},
                "activity_summary": "Walking east.", "visible_quests_or_targets": [],
                "confidence": "high", "needs_clarification": None,
            },
            # Go Crazy mode, cell (3,3): fires 1 local_nearby micro-scout!
            {
                "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": "East Woods",
                "player_coord_x": 64.0, "player_coord_y": 73.0,
                "character_hints": {"level": 12, "player_class": "Paladin", "role": None},
                "activity_summary": "Still in east woods.", "visible_quests_or_targets": [],
                "confidence": "high", "needs_clarification": None,
            },
            # Still inside cell (3,3) -> 0 extra local micro-scouts!
            {
                "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": "East Woods",
                "player_coord_x": 68.5, "player_coord_y": 75.0,
                "character_hints": {"level": 12, "player_class": "Paladin", "role": None},
                "activity_summary": "Checking ridge.", "visible_quests_or_targets": [],
                "confidence": "high", "needs_clarification": None,
            },
            # Moves into cell (1,1) -> fires 1 fresh local_nearby micro-scout!
            {
                "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": "West Hollow",
                "player_coord_x": 25.0, "player_coord_y": 30.0,
                "character_hints": {"level": 12, "player_class": "Paladin", "role": None},
                "activity_summary": "Exploring west hollow.", "visible_quests_or_targets": [],
                "confidence": "high", "needs_clarification": None,
            },
        ],
        discoveries=[
            [{
                "category": "local_nearby", "zone": "Testvale", "subject": "Hidden Camp Chest",
                "title": "Hidden Camp Chest near ridge", "why_for_you": "Can drop green gear.",
                "location_hint": "Behind camp tent", "coord_x": 65.5, "coord_y": 74.0,
                "confidence": "high", "sources": ["https://www.wowhead.com/classic/object=99001"],
            }],
            [{
                "category": "local_nearby", "zone": "Testvale", "subject": "West Cave Rare",
                "title": "West Cave Rare patrol", "why_for_you": "Drops shield.",
                "location_hint": "Cave mouth", "coord_x": 26.0, "coord_y": 31.0,
                "confidence": "medium", "sources": ["https://www.wowhead.com/classic/npc=99002"],
            }],
        ],
    )
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        capture_fn=lambda _flavor: frames.pop(0),
        roots_fn=lambda _c=None: [],
    )
    # Pre-mark zone-wide categories as already researched so ONLY local_nearby micro-scouts are observed here.
    engine.set_advanced_mode(True)
    for cat in ("rares", "class_loot", "prep_keep", "quest_synergy", "dungeon_prep", "professions"):
        engine._researched_scopes.add(("_forever_", "testvale", "6", cat))
    engine.set_preset("balanced")
    engine.set_armed(True)

    # Tick 1 (Balanced): coords update, but local_nearby does NOT fire.
    engine.trigger_visual_tick(force=True)
    _wait_idle(engine)
    assert engine.narrative.data["character"]["coords"]["x"] == 63.2
    local_calls = [c for c in runner.calls if "local_nearby" in c["prompt"]]
    assert len(local_calls) == 0

    # Switch to Go Crazy -> Tick 2 (cell 3,3) fires 1 local_nearby scout!
    engine.set_preset("go_crazy")
    engine.trigger_visual_tick(force=True)
    _wait_idle(engine)
    local_calls = [c for c in runner.calls if "local_nearby" in c["prompt"]]
    assert len(local_calls) == 1
    assert any(d["subject"] == "Hidden Camp Chest" for d in engine.discoveries.active())

    # Tick 3 (same cell 3,3) -> 0 extra local_nearby scouts!
    engine.trigger_visual_tick(force=True)
    _wait_idle(engine)
    assert len([c for c in runner.calls if "local_nearby" in c["prompt"]]) == 1

    # Tick 4 (new cell 1,1) -> 1 more local_nearby scout, with ALREADY KNOWN topics passed!
    engine.trigger_visual_tick(force=True)
    _wait_idle(engine)
    local_calls = [c for c in runner.calls if "local_nearby" in c["prompt"]]
    assert len(local_calls) == 2
    assert "Hidden Camp Chest" in local_calls[1]["prompt"]
    assert any(d["subject"] == "West Cave Rare" for d in engine.discoveries.active())
    engine.close()


def test_beginner_soft_cap_pauses_auto_scouts_and_mode_persists_across_resets(tmp_path):
    from wow_helper.active_state import BEGINNER_SCOUT_SOFT_CAP, sanitize_discovery

    runner = FakeRunner(discoveries=[[
        {
            "category": "rares", "zone": "Testvale", "subject": "Resumed Rare",
            "title": "Resumed Rare after starring", "why_for_you": "Drops bag.",
            "confidence": "high", "sources": ["https://www.wowhead.com/classic/npc=95501"],
        }
    ]])
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    assert engine.advanced_mode is False
    engine.narrative.data["character"]["zone"] = "Testvale"
    engine.narrative.data["character"]["level"] = 12
    engine.set_armed(True)

    # Seed 10 unpinned active discoveries -> Beginner soft cap pauses background poll_nearby!
    ids = []
    for idx in range(BEGINNER_SCOUT_SOFT_CAP):
        saved = engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Testvale", "subject": f"Cap Entity {idx:02d}",
            "title": f"Cap Find {idx:02d}", "why_for_you": "Test find.",
            "sources": [f"https://www.wowhead.com/classic/npc={95000 + idx}"],
        }))
        ids.append(saved["id"])
    assert engine.beginner_scout_cap_reached() is True
    assert engine.poll_nearby(reason="timer") == 0
    assert len(runner.calls) == 0

    # Starring 1 card reduces unpinned count to 9 -> auto-scouting resumes without deleting cards!
    engine.engage_discovery(ids[0], "toggle_pin")
    assert engine.beginner_scout_cap_reached() is False
    assert engine.poll_nearby(reason="zone_changed") >= 1
    _wait_idle(engine)
    assert len(engine.discoveries.active()) >= BEGINNER_SCOUT_SOFT_CAP

    # Mode, tooltips, and coach milestones persist across new sessions and character changes!
    engine.set_show_tooltips(False)
    engine.mark_coach_milestone("connect_wow")
    first_sid = engine.meta["id"]
    engine.start_new_session(name="Alt Character", kickoff=False)
    assert engine.advanced_mode is False
    assert engine.show_tooltips is False
    assert "connect_wow" in engine.config["coach_completed"]
    engine.switch_session(first_sid, announce=False)
    assert engine.advanced_mode is False
    assert engine.show_tooltips is False

    # Saved Quiet preset in Advanced -> switch to Beginner & arm -> return to Advanced disarms cleanly (no 0s observing!).
    engine.set_advanced_mode(True)
    engine.set_preset("quiet")
    assert engine.armed is False
    engine.set_advanced_mode(False)
    engine.set_armed(True)
    assert engine.armed is True
    engine.set_advanced_mode(True)
    assert engine.armed is False
    assert engine.config["preset"] == "quiet"
    engine.close()


def test_anti_spam_kickoff_cooldown_new_session_and_relog_gates(tmp_path):
    now = [1_700_000_000.0]

    def fake_clock():
        return now[0]

    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    sv_file = sv_dir / "WoWCompanion.lua"
    base_lua = FIXTURE_LUA.read_text(encoding="utf-8")
    sv_file.write_text(base_lua, encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    runner = FakeRunner()
    cfg_path = tmp_path / "active-companion.json"
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=cfg_path,
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
        clock=fake_clock,
    )
    try:
        # 1. First AI kickoff succeeds and persists last_kickoff_at.
        assert engine.run_kickoff() is True
        _drain(engine, expect_kinds={"message", "main_busy"})
        _wait_idle(engine)
        assert len(runner.calls) == 1
        assert engine.config["last_kickoff_at"] == now[0]

        # 2. Spamming "New Play session" while session is still empty (only kickoff, no user turns)
        #    reuses the current clean session with 0 new sessions and 0 extra AI calls!
        sid0 = engine.meta["id"]
        before_sessions = len(engine.store.list_sessions())
        for _ in range(4):
            engine.start_new_session(kickoff=True, user_initiated=True)
        assert engine.meta["id"] == sid0
        assert len(engine.store.list_sessions()) == before_sessions
        assert len(runner.calls) == 1
        evts = _drain(engine, timeout=0.3)
        assert any("fresh session" in e.get("text", "").lower() for e in evts if e.get("kind") == "notice")

        # 3. After a real user turn, clicking "New session" creates 1 new session, uses zero-token local
        #    kickoff (inside 180s cooldown!), and immediately spamming it again within 10s is blocked!
        engine.send_user_message("Where should I go next?")
        _drain(engine, expect_kinds={"message", "main_busy"})
        _wait_idle(engine)
        calls_after_chat = len(runner.calls)

        now[0] += 5.0
        engine.start_new_session(kickoff=True, user_initiated=True)
        sid1 = engine.meta["id"]
        assert sid1 != sid0
        # Kickoff inside 180s cooldown ran locally (0 new AI calls!)
        assert len(runner.calls) == calls_after_chat
        assert any(m.get("role") == "kickoff" for m in engine.meta["transcript"])

        # Add a fake turn and spam "New session" 2 seconds later -> blocked by 10s button cooldown!
        engine._append_transcript("user", "Quick ping")
        now[0] += 2.0
        engine.start_new_session(name="Spam Session", kickoff=True, user_initiated=True)
        assert engine.meta["id"] == sid1
        assert len(runner.calls) == calls_after_chat
        evts = _drain(engine, timeout=0.3)
        assert any("wait a few seconds" in e.get("text", "").lower() for e in evts if e.get("kind") == "notice")

        # 4. Rapid WoW login/logout/relog alt-hopping while Observing is armed defers automatic scouts
        #    during the 45s settle window so hopping bank alts burns 0 web-search lookups!
        engine.set_armed(True)
        engine.refresh_snapshot(trigger_scout=True)
        calls_before_relog = len(runner.calls)

        now[0] += 10.0
        sv_file.write_text(base_lua.replace('"WARRIOR"', '"MAGE"').replace("Westfall", "Elwynn Forest"), encoding="utf-8")
        engine.refresh_snapshot(trigger_scout=True)
        assert engine.poll_nearby(reason="timer") == 0
        assert engine.poll_local_nearby(reason="coords") == 0
        assert len(runner.calls) == calls_before_relog

        now[0] += 10.0
        sv_file.write_text(base_lua.replace('"WARRIOR"', '"ROGUE"').replace("Westfall", "Duskwood"), encoding="utf-8")
        engine.refresh_snapshot(trigger_scout=True)
        assert len(runner.calls) == calls_before_relog
        evts = _drain(engine, timeout=0.3)
        assert any("rapid character switching" in e.get("text", "").lower() for e in evts if e.get("kind") == "notice")

        # Once settled past 45s on the character, automatic scouting works normally again!
        now[0] += 50.0
        assert engine.poll_nearby(reason="timer") >= 1
        _wait_idle(engine)
        assert len(runner.calls) > calls_before_relog

        # 5. Simple chat mode: spamming "New chat" or hopping alts while chat is empty creates 0 junk sessions!
        engine.set_simple_mode(True)
        simple_sid = engine.meta["id"]
        simple_count = len(engine.store.list_sessions())
        for _ in range(3):
            engine.start_fresh_simple_session()
        assert engine.meta["id"] == simple_sid
        assert len(engine.store.list_sessions()) == simple_count

        now[0] += 5.0
        sv_file.write_text(base_lua.replace('"WARRIOR"', '"PRIEST"'), encoding="utf-8")
        engine.refresh_snapshot(trigger_scout=True)
        assert engine.meta["id"] == simple_sid
        assert len(engine.store.list_sessions()) == simple_count
    finally:
        engine.close()

    # 6. Cross-restart kickoff gate: relaunching within 180s STILL uses local kickoff (0 AI cost),
    #    then past 180s allows a real AI kickoff again!
    runner2 = FakeRunner()
    engine2 = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=cfg_path,
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner2,
        roots_fn=lambda _c=None: [wow_root],
        clock=fake_clock,
    )
    try:
        engine2.set_simple_mode(False)
        engine2.start_new_session(name="Restart Within Cooldown", kickoff=True)
        _wait_idle(engine2)
        assert len(runner2.calls) == 0

        now[0] += 200.0
        engine2.start_new_session(name="After Cooldown", kickoff=True)
        _drain(engine2, expect_kinds={"message", "main_busy"})
        _wait_idle(engine2)
        assert len(runner2.calls) == 1
    finally:
        engine2.close()


def test_scout_prompt_level_band_and_overlevel_filter(tmp_path):
    import json
    from wow_helper.active_engine import build_scout_prompt

    prompt = build_scout_prompt(
        "rares",
        {"edition": "Classic Forever", "character": {"level": 13, "player_class": "Paladin", "zone": "Testvale"}},
    )
    assert "Player is level 13" in prompt
    assert "levels 10 and 16" in prompt
    assert "level 18+" in prompt
    assert "target_level" in prompt

    runner = FakeRunner(discoveries=[[
        {
            "category": "rares", "zone": "Testvale", "subject": "Synthetic Attainable Rare",
            "title": "Synthetic Attainable Rare", "why_for_you": "Good level 14 rare drop.",
            "location_hint": "South road", "coord_x": 40.0, "coord_y": 50.0,
            "target_level": 14, "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=81001"],
        },
        {
            "category": "rares", "zone": "Testvale", "subject": "Synthetic Skull Rare",
            "title": "Synthetic Skull Rare (Level 26 Rare)", "why_for_you": "Way too high.",
            "location_hint": "North keep", "coord_x": 70.0, "coord_y": 20.0,
            "target_level": 26, "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=81002"],
        },
        {
            "category": "professions", "zone": "Testvale", "subject": "Synthetic Trainer",
            "title": "Synthetic Trainer", "why_for_you": "Handy trainer in town.",
            "location_hint": "Town square", "coord_x": 50.0, "coord_y": 50.0,
            "target_level": None, "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=81003"],
        },
    ]])
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    try:
        engine.narrative.data["character"]["level"] = 13
        engine.narrative.data["character"]["zone"] = "Testvale"
        engine.set_armed(True)
        assert engine.poll_nearby(reason="manual", force=True) >= 1
        _wait_idle(engine)
        titles = [d["title"] for d in engine.discoveries.active()]
        assert "Synthetic Attainable Rare" in titles
        assert "Synthetic Trainer" in titles
        assert not any("Skull" in t for t in titles)
        trace_path = engine.store.session_dir(engine.meta["id"]) / "trace.jsonl"
        events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert any(e.get("kind") == "discovery_filtered_level" and e.get("target_level") == 26 for e in events)
    finally:
        engine.close()


def test_local_help_and_command_library_meta_commands(tmp_path):
    runner = FakeRunner()
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    try:
        assert engine.send_user_message("/help") is True
        assert engine.send_user_message("/wowcompanion help") is True
        assert engine.send_user_message("/commands") is True
        assert engine.send_user_message("/commands flicker") is True
        assert engine.send_user_message("/wowcompanion commands grass") is True
        # Every one of those is handled locally at Tier 0 with ZERO AI calls!
        assert len(runner.calls) == 0

        evts = _drain(engine, timeout=0.2)
        sys_texts = [e["text"] for e in evts if e.get("kind") == "message" and e.get("role") == "system"]
        assert any("Command library" in t and "/wpin" in t for t in sys_texts)
        open_evts = [e for e in evts if e.get("kind") == "open_command_library"]
        assert [e.get("query") for e in open_evts] == ["", "flicker", "grass"]
    finally:
        engine.close()


def test_engine_auto_expires_scouts_on_zone_change_and_rejects_late_stale_scouts(tmp_path):
    from PIL import Image
    from wow_helper.active_state import BEGINNER_SCOUT_SOFT_CAP, sanitize_discovery

    frames = [Image.new("RGB", (160, 90), (90, 40, 140))]
    runner = FakeRunner(
        vision_deltas=[{
            "screen_type": "gameplay", "zone_hint": "Dusk Hollow", "subzone_hint": "Town Square",
            "player_coord_x": 50.0, "player_coord_y": 50.0,
            "character_hints": {"level": 18, "player_class": "Paladin", "role": None},
            "activity_summary": "Arrived in Dusk Hollow.", "visible_quests_or_targets": [],
            "confidence": "high", "needs_clarification": None,
        }],
        discoveries=[
            [
                # Late/wrong-zone discovery must be filtered out; matching Dusk Hollow discovery surfaces!
                {
                    "category": "rares", "zone": "Testvale", "subject": "Old Zone Straggler",
                    "title": "Old Zone Straggler", "why_for_you": "Stale old zone find.",
                    "coord_x": 40.0, "coord_y": 40.0, "target_level": 18, "confidence": "high",
                    "sources": ["https://www.wowhead.com/classic/npc=88001"],
                },
                {
                    "category": "rares", "zone": "Dusk Hollow", "subject": "Dusk Stalker",
                    "title": "Dusk Stalker", "why_for_you": "Fresh local rare in Dusk Hollow.",
                    "coord_x": 54.0, "coord_y": 48.0, "target_level": 18, "confidence": "high",
                    "sources": ["https://www.wowhead.com/classic/npc=88002"],
                },
            ],
        ],
    )
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        capture_fn=lambda _flavor: frames.pop(0),
        roots_fn=lambda _c=None: [],
    )
    try:
        engine.narrative.data["character"]["zone"] = "Testvale"
        engine.narrative.data["character"]["level"] = 18
        # Fill Beginner soft cap in Testvale (+ 1 starred/pinned card).
        for idx in range(BEGINNER_SCOUT_SOFT_CAP):
            engine.discoveries.add(sanitize_discovery({
                "category": "rares", "zone": "Testvale", "subject": f"Old Rare {idx}",
                "title": f"Old Rare {idx}", "why_for_you": "Old zone.",
                "coord_x": 30.0 + idx, "coord_y": 30.0, "target_level": 18,
            }))
        starred = engine.discoveries.add(sanitize_discovery({
            "category": "class_loot", "zone": "Testvale", "subject": "Starred Keeper",
            "title": "Starred Keeper", "why_for_you": "Pinned by player.",
            "coord_x": 20.0, "coord_y": 20.0, "target_level": 18,
        }))
        engine.discoveries.toggle_pin(starred["id"])
        assert engine.beginner_scout_cap_reached() is True

        # Vision tick moves player to Dusk Hollow -> unpinned Testvale scouts fall off automatically,
        # freeing Beginner soft cap so Dusk Hollow scouts run immediately, while Starred Keeper stays!
        engine.set_armed(True)
        engine.trigger_visual_tick(force=True)
        _wait_idle(engine)

        active_subjects = {d["subject"] for d in engine.discoveries.active()}
        assert "Starred Keeper" in active_subjects
        assert "Dusk Stalker" in active_subjects
        assert "Old Zone Straggler" not in active_subjects
        assert not any(s.startswith("Old Rare") for s in active_subjects)
    finally:
        engine.close()


def _engine_with_snapshot(tmp_path, runner, *, snapshot=True):
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    if snapshot:
        (sv_dir / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    return ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
    )


def _system_texts(evts):
    return [e["text"] for e in evts if e.get("kind") == "message" and e.get("role") == "system"]


def test_local_slash_commands_answer_from_the_snapshot_with_zero_ai_calls(tmp_path, monkeypatch):
    from wow_helper import local_commands

    monkeypatch.setattr(local_commands, "READ_WAIT", 0)
    runner = FakeRunner()
    engine = _engine_with_snapshot(tmp_path, runner)
    try:
        assert engine.send_user_message("/quests") is True
        transcript = engine.meta["transcript"]
        assert [(e["role"], e["text"]) for e in transcript[-2:-1]] == [("user", "/quests")]
        assert transcript[-1]["role"] == "system"
        assert transcript[-1]["text"].startswith("Quest log from ")
        assert "Synthetic Delivery" in transcript[-1]["text"]

        # Meta commands run before the in-flight check, so they also answer while a reply is pending.
        engine._main_inflight = True
        try:
            assert engine.send_user_message("  /QUESTS ") is True
            assert engine.send_user_message("/char") is True
            assert engine.send_user_message("/character") is True
            assert engine.send_user_message("/status") is True
        finally:
            engine._main_inflight = False

        evts = _drain(engine, timeout=0.2)
        texts = _system_texts(evts)
        assert len(texts) == 5
        assert texts[0] == texts[1] and texts[2] == texts[3]
        assert "Testvale" in texts[0] and texts[2] != texts[0]
        assert texts[4].splitlines()[0] == "Companion status:"
        assert "- Game edition: Classic Forever" in texts[4]
        assert "- Mode: Beginner" in texts[4] and "- Observer: paused" in texts[4]
        assert not [e for e in evts if e.get("kind") == "notice"]
        assert not [e for e in evts if e.get("kind") == "main_busy"]
        assert len(runner.calls) == 0
        for text in texts:
            assert str(tmp_path) not in text and "000000000" not in text
    finally:
        engine.close()


def test_local_slash_commands_without_a_snapshot_give_the_fixed_text(tmp_path, monkeypatch):
    from wow_helper import local_commands

    monkeypatch.setattr(local_commands, "READ_WAIT", 0)
    runner = FakeRunner()
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        assert engine.send_user_message("/quests") is True
        assert engine.send_user_message("/char") is True
        texts = _system_texts(_drain(engine, timeout=0.2))
        assert texts == ["No WoW snapshot found for Classic Forever. Run /reload in game first."] * 2
        assert len(runner.calls) == 0
    finally:
        engine.close()


def test_local_openers_and_copy_emit_window_requests_only(tmp_path):
    runner = FakeRunner()
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        assert engine.send_user_message("/addons") is True
        assert engine.send_user_message("/addons Example Lib") is True
        assert engine.send_user_message("/notes") is True
        assert engine.send_user_message("/Notes fishing plan") is True
        # No reply yet: /copy says so and asks the window for nothing.
        assert engine.send_user_message("/copy") is True
        evts = _drain(engine, timeout=0.2)
        assert [e.get("query") for e in evts if e.get("kind") == "open_addons"] == ["", "Example Lib"]
        assert [e.get("query") for e in evts if e.get("kind") == "open_notes"] == ["", "fishing plan"]
        assert not [e for e in evts if e.get("kind") == "copy_last_reply"]
        texts = _system_texts(evts)
        assert texts == [
            "Opened the addon manager.",
            'Opened the addon manager filtered for "Example Lib".',
            "Opened saved notes.",
            'Opened saved notes filtered for "fishing plan".',
            "There is no reply to copy yet.",
        ]

        # With a reply in the session, /copy asks the window to copy it; the request comes before its reply.
        engine._append_transcript("assistant", "Synthetic earlier reply.")
        assert engine.send_user_message("/copy") is True
        evts = _drain(engine, timeout=0.2)
        kinds = [e.get("kind") for e in evts if e.get("kind") == "copy_last_reply" or e.get("role") == "system"]
        assert kinds == ["copy_last_reply", "message"]
        assert _system_texts(evts) == ["Copying the last reply to the clipboard."]

        # The engine's own commands keep their names and their replies.
        assert engine.send_user_message("/commands flicker") is True
        assert engine.send_user_message("/memory") is True
        evts = _drain(engine, timeout=0.2)
        assert [e.get("query") for e in evts if e.get("kind") == "open_command_library"] == ["flicker"]
        assert [e.get("tab") for e in evts if e.get("kind") == "open_agent_memory"] == ["memory"]
        assert len(runner.calls) == 0
    finally:
        engine.close()


def test_help_lists_every_local_command_and_a_near_miss_gets_a_local_hint(tmp_path):
    from wow_helper import local_commands

    runner = FakeRunner()
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        assert engine.send_user_message("/help") is True
        help_text = _system_texts(_drain(engine, timeout=0.2))[0]
        lines = help_text.splitlines()
        for line in local_commands.help_lines():
            assert lines.count(line) == 1
        for name in local_commands.NAMES:
            assert f"`/{name}" in help_text
        # The local commands sit inside the command list, before `/help` itself.
        assert lines.index(local_commands.help_lines()[-1]) < lines.index("- `/help` — show this list")
        assert "/commands [search]" in help_text and "/wpin" in help_text

        # A one-word typo is answered locally instead of costing an AI turn.
        for typed, meant in (("/quest", "quests"), ("/Statsu", "status"), ("/addon", "addons"), ("/hlep", "help")):
            assert engine.send_user_message(typed) is True
            texts = _system_texts(_drain(engine, timeout=0.2))
            assert texts == [f"Not a companion command. Did you mean `/{meant}`? Type /help for the list."], typed
        engine._main_inflight = True
        try:
            assert engine.send_user_message("/note") is True
        finally:
            engine._main_inflight = False
        assert "Did you mean `/notes`?" in _system_texts(_drain(engine, timeout=0.2))[0]
        assert len(runner.calls) == 0

        # Anything else that starts with a slash is still a question for the AI.
        mark = len(engine.meta["transcript"])
        assert engine.send_user_message("/console cameraDistanceMaxZoomFactor what does this do?") is True
        _wait_idle(engine)
        assert len(runner.calls) == 1
        assert engine.send_user_message("/reload") is True
        _wait_idle(engine)
        assert len(runner.calls) == 2
        assert [e["role"] for e in engine.meta["transcript"][mark:]] == ["user", "assistant", "user", "assistant"]
    finally:
        engine.close()


# -- Nothing-lost composer: a refused send leaves no orphan, a failed turn waits for an explicit resend --

class GatedRunner(FakeRunner):
    """Main turns wait until the test sets `release`; each queued failure makes one turn raise ChatError."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.failures = []

    def run_turn(self, **kwargs):
        self.calls.append({"prompt": kwargs.get("prompt", "")})
        self.entered.set()
        assert self.release.wait(5), "the test never released the turn"
        if self.failures:
            raise ChatError(self.failures.pop(0))
        return {"native_id": None, "text": "Synthetic reply.", "structured": None}


def _lines(transcript):
    return [(entry["role"], entry["text"]) for entry in transcript]


def test_a_send_while_a_reply_is_in_flight_is_refused_and_leaves_no_orphan_question(tmp_path):
    runner = GatedRunner()
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        assert engine.send_user_message("First synthetic question?") is True
        assert runner.entered.wait(3)
        _drain(engine, timeout=0.2)
        before = [("user", "First synthetic question?")]
        assert _lines(engine.meta["transcript"]) == before

        # A second question, and the same words again, are both refused and taken back.
        assert engine.send_user_message("Second synthetic question?") is False
        assert engine.send_user_message("  First synthetic question?  ") is False
        assert _lines(engine.meta["transcript"]) == before
        assert _lines(engine.store.load(engine.meta["id"])["transcript"]) == before
        evts = _drain(engine, timeout=0.2)
        assert [e["text"] for e in evts if e["kind"] == "message_rejected"] == [
            "Second synthetic question?", "First synthetic question?",
        ]
        notices = [e["text"] for e in evts if e["kind"] == "notice"]
        assert notices == ["Wait for the current reply to finish before sending another."] * 2
        assert not [e for e in evts if e["kind"] == "main_busy"]
        assert len(runner.calls) == 1

        # A local command still answers while the reply is pending, and is not taken back.
        assert engine.send_user_message("/status") is True
        evts = _drain(engine, timeout=0.2)
        assert not [e for e in evts if e["kind"] in ("message_rejected", "notice")]
        assert _system_texts(evts)[0].startswith("Companion status:")

        runner.release.set()
        _wait_idle(engine)
        assert [role for role, _text in _lines(engine.meta["transcript"])] == ["user", "user", "system", "assistant"]
        assert engine.meta["transcript"][-1]["text"] == "Synthetic reply."
        assert len(runner.calls) == 1
    finally:
        runner.release.set()
        engine.close()


def test_a_refused_send_at_the_transcript_cap_changes_nothing_and_shows_no_user_line(tmp_path):
    runner = GatedRunner()
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        # Fill the stored transcript to its 120-entry cap with synthetic history.
        engine.meta["transcript"] = [
            {"at": float(n), "role": "user" if n % 2 == 0 else "assistant", "text": f"Synthetic line {n}."}
            for n in range(119)
        ]
        engine._persist_session()
        assert engine.send_user_message("First synthetic question?") is True
        assert runner.entered.wait(3)
        _drain(engine, timeout=0.2)
        before = _lines(engine.meta["transcript"])
        assert len(before) == 120

        assert engine.send_user_message("Second synthetic question?") is False
        assert _lines(engine.meta["transcript"]) == before
        assert _lines(engine.store.load(engine.meta["id"])["transcript"]) == before
        evts = _drain(engine, timeout=0.2)
        # Nothing was shown for the refused line: only the notice and the rejection.
        assert not [e for e in evts if e["kind"] == "message"]
        assert [e["kind"] for e in evts] == ["notice", "message_rejected"]
    finally:
        runner.release.set()
        engine.close()


def test_withdrawing_a_refused_line_finds_it_behind_a_reply_that_landed_at_the_same_moment(tmp_path):
    engine = _engine_with_snapshot(tmp_path, FakeRunner(), snapshot=False)
    try:
        engine._append_transcript("user", "Kept question?")
        engine._append_transcript("user", "Refused question?")
        engine._append_transcript("assistant", "Reply to the kept question.")
        assert engine._withdraw_user_line("Refused question?") is True
        kept = [("user", "Kept question?"), ("assistant", "Reply to the kept question.")]
        assert _lines(engine.meta["transcript"]) == kept
        assert _lines(engine.store.load(engine.meta["id"])["transcript"]) == kept

        # Nothing matching: nothing is removed.
        assert engine._withdraw_user_line("Never recorded?") is False
        assert engine._withdraw_user_line("Reply to the kept question.") is False  # not a user line
        # An older question that already has its answer is out of reach.
        for number in range(3):
            engine._append_transcript("system", f"Synthetic note {number}.")
        assert engine._withdraw_user_line("Kept question?") is False
        assert len(engine.meta["transcript"]) == 5

        # A very long message is matched by the part the transcript keeps.
        long_text = "long synthetic words " * 700
        engine._append_transcript("user", long_text.strip())
        assert engine._withdraw_user_line(long_text.strip()) is True
        assert len(engine.meta["transcript"]) == 5
    finally:
        engine.close()


def test_a_failed_turn_is_kept_under_its_question_and_waits_for_an_explicit_resend(tmp_path):
    runner = GatedRunner()
    runner.release.set()
    runner.failures.append("The companion turn timed out. No automatic retry was made.")
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    question = "Where is the synthetic quest?"
    failed = "Reply failed: The companion turn timed out. No automatic retry was made."
    try:
        assert engine.send_user_message(question) is True
        evts = _drain(engine, expect_kinds={"turn_failed"})
        evts += _wait_idle(engine)
        assert _lines(engine.meta["transcript"]) == [("user", question), ("system", failed)]
        assert _lines(engine.store.load(engine.meta["id"])["transcript"]) == [("user", question), ("system", failed)]
        kinds = [(e["kind"], e.get("role"), e.get("text")) for e in evts if e["kind"] in ("message", "turn_failed")]
        assert kinds == [("message", "user", question), ("message", "system", failed), ("turn_failed", None, question)]
        assert not [e for e in evts if e["kind"] == "notice"]
        assert [e["busy"] for e in evts if e["kind"] == "main_busy"] == [True, False]

        # Nothing is sent again until the player asks: the runner saw exactly one turn.
        time.sleep(0.3)
        assert len(runner.calls) == 1 and engine._main_inflight is False
        assert not _drain(engine, timeout=0.1)

        assert engine.send_user_message(question) is True
        evts = _drain(engine, expect_kinds={"main_busy"}) + _wait_idle(engine)
        assert len(runner.calls) == 2
        assert not [e for e in evts if e["kind"] == "turn_failed"]
        assert [role for role, _text in _lines(engine.meta["transcript"])] == ["user", "system", "user", "assistant"]
        assert sum(1 for _role, text in _lines(engine.meta["transcript"]) if text.startswith("Reply failed")) == 1
    finally:
        engine.close()


def test_a_turn_that_fails_after_the_session_changed_is_only_a_notice(tmp_path):
    runner = GatedRunner()
    runner.failures.append("Synthetic provider error.")
    engine = _engine_with_snapshot(tmp_path, runner, snapshot=False)
    try:
        assert engine.send_user_message("Question for the first session?") is True
        assert runner.entered.wait(3)
        first_id = engine.meta["id"]
        engine.start_new_session(name="Synthetic other session", kickoff=False)
        assert engine.meta["id"] != first_id
        runner.release.set()
        evts = _drain(engine, expect_kinds={"notice"}) + _wait_idle(engine)
        assert [e["text"] for e in evts if e["kind"] == "notice"] == ["Synthetic provider error."]
        assert not [e for e in evts if e["kind"] == "turn_failed"]
        assert engine.meta.get("transcript", []) == []
        assert _lines(engine.store.load(first_id)["transcript"]) == [("user", "Question for the first session?")]
        assert len(runner.calls) == 1
    finally:
        runner.release.set()
        engine.close()


# -- Dungeon journal: /dungeon and /boss, and the lookup tool in the modes that offer it ---------

JOURNAL_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_dungeon_journal.lua"


class KwargsRunner:
    """Records every turn's arguments, whichever access mode sends it."""

    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Synthetic reply.", "structured": None}


def _journal_engine(tmp_path, runner):
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(JOURNAL_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    return ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
    )


def _main_turn(engine, runner, text):
    count = len(runner.calls)
    assert engine.send_user_message(text) is True
    _wait_idle(engine)
    _drain(engine, timeout=0.2)
    assert len(runner.calls) == count + 1
    return runner.calls[-1]


def test_dungeon_and_boss_answer_locally_and_help_names_them(tmp_path, monkeypatch):
    from wow_helper import dungeon_journal, local_commands

    monkeypatch.setattr(local_commands, "READ_WAIT", 0)
    dungeon_journal.clear_cache()
    runner = KwargsRunner()
    engine = _journal_engine(tmp_path, runner)
    try:
        engine._main_inflight = True     # local commands answer while a reply is pending
        try:
            for text in ("/dungeon", "  /BOSS ", "/boss Test Warden", "/dungeon Example Citadel", "/dungeons"):
                assert engine.send_user_message(text) is True
        finally:
            engine._main_inflight = False
        evts = _drain(engine, timeout=0.2)
        assert [e.get("query") for e in evts if e.get("kind") == "open_dungeon_journal"] == ["", ""]
        texts = _system_texts(evts)
        assert texts[:2] == ["Opened the Dungeon journal."] * 2
        assert texts[2].startswith("Test Warden (Example Depths, dungeon)\n") and "Synthetic Slam" in texts[2]
        assert texts[3].startswith("Example Citadel (raid, Synthetic Tier One)\n")
        assert texts[4] == "Not a companion command. Did you mean `/dungeon`? Type /help for the list."
        for text in texts:
            assert str(tmp_path) not in text and "000000000" not in text

        assert engine.send_user_message("/help") is True
        help_text = _system_texts(_drain(engine, timeout=0.2))[0]
        assert "- `/dungeon [name]` — open the Dungeon journal" in help_text
        assert "- `/boss [name]` — open the Dungeon journal" in help_text
        assert "`/wpin` for map pins and `/wdj` to save the Dungeon Journal" in help_text
        assert len(runner.calls) == 0
    finally:
        engine.close()
        dungeon_journal.clear_cache()


def test_the_lookup_tool_is_offered_with_its_rule_in_beginner_and_advanced_but_not_simple(tmp_path, monkeypatch):
    from test_feedback import SYNTH_API_KEY, SYNTH_GW_URL
    from wow_helper import dungeon_journal, local_commands
    from wow_helper.active_tools import DUNGEON_JOURNAL_TOOL_NAME, FEEDBACK_TOOL_NAME
    from wow_helper.api_client import default_api_config
    from wow_helper.reply_register import (
        ACTIVE_MAIN_SYSTEM_PROMPT, DUNGEON_JOURNAL_TOOL_RULE, active_simple_system_prompt,
    )

    monkeypatch.setattr(local_commands, "READ_WAIT", 0)
    dungeon_journal.clear_cache()
    runner = KwargsRunner()
    engine = _journal_engine(tmp_path, runner)
    try:
        # Claude CLI (the default): the whole companion server, and the first prompt names the tool and its rule.
        cli = _main_turn(engine, runner, "What does Test Warden drop?")
        assert cli["mcp_spec"] is not None and cli.get("tool_runtime") is None
        assert DUNGEON_JOURNAL_TOOL_RULE in cli["prompt"]
        assert "the game's Dungeon Journal (`lookup_dungeon_journal`)" in cli["prompt"]
        assert "`Dungeon journal…` (or `/dungeon` and `/boss`)" in cli["prompt"]

        # API mode, Beginner: the tool is in the runtime and the system prompt carries the rule.
        api_cfg = default_api_config("gateway")
        api_cfg["base_url"] = SYNTH_GW_URL
        api_cfg["privacy_acknowledged"] = True
        engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_API_KEY)
        _drain(engine, timeout=0.2)
        api = _main_turn(engine, runner, "What abilities does Mock Overseer have?")
        names = [spec["name"] for spec in api["tool_runtime"].tool_specs]
        assert DUNGEON_JOURNAL_TOOL_NAME == "lookup_dungeon_journal" and DUNGEON_JOURNAL_TOOL_NAME in names
        assert api["system_prompt"] == ACTIVE_MAIN_SYSTEM_PROMPT and DUNGEON_JOURNAL_TOOL_RULE in ACTIVE_MAIN_SYSTEM_PROMPT
        # The runtime the turn gets reads the same saved file; /boss already parsed it, so this read is cached.
        assert engine.send_user_message("/boss Mock Overseer") is True
        _drain(engine, timeout=0.2)
        answer = api["tool_runtime"].call(DUNGEON_JOURNAL_TOOL_NAME, {"boss": "Mock Overseer"})
        assert answer["found"] == "boss" and answer["edition"] == "Classic Forever"
        assert answer["text"].startswith("Mock Overseer (Example Citadel, raid)") and str(tmp_path) not in answer["text"]

        # Advanced mode keeps it.
        engine.set_advanced_mode(True)
        _drain(engine, timeout=0.2)
        advanced = _main_turn(engine, runner, "Which boss in Example Depths drops a blade?")
        assert DUNGEON_JOURNAL_TOOL_NAME in [spec["name"] for spec in advanced["tool_runtime"].tool_specs]
        engine.set_advanced_mode(False)

        # Simple chat: only the feedback tool, no rule; it still knows the window and the commands.
        engine.set_simple_mode(True)
        _drain(engine, timeout=0.2)
        simple = _main_turn(engine, runner, "What does Test Warden drop?")
        assert [spec["name"] for spec in simple["tool_runtime"].tool_specs] == [FEEDBACK_TOOL_NAME]
        assert simple["mcp_spec"] is None
        assert DUNGEON_JOURNAL_TOOL_RULE not in simple["system_prompt"]
        assert "type `/dungeon` or `/boss` and a name in this chat" in simple["system_prompt"]
        assert simple["system_prompt"].startswith(active_simple_system_prompt("Classic Forever", "medium")[:60])
        assert engine.send_user_message("/boss Sample Keeper") is True
        texts = _system_texts(_drain(engine, timeout=0.2))
        assert texts and texts[-1].startswith("Sample Keeper (Example Depths, dungeon)")
    finally:
        engine.close()
        dungeon_journal.clear_cache()
