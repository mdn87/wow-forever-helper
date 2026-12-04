"""Synthetic unit, tool, engine, and isolated-desktop UI tests for the on-disk agent memory library
and managed companion instructions updater (INSTRUCTIONS.md + coordinated AGENTS.md/CLAUDE.md pointers).
"""

import json
from pathlib import Path
import time

import pytest

from test_active_companion_engine import FakeRunner
from wow_helper import wtf
from wow_helper.active_engine import ActiveCompanionEngine, ProviderCLIRunner
from wow_helper.active_state import ActiveSessionStore, default_active_config, save_active_config
from wow_helper.active_tools import ActiveToolRuntime, ActiveToolsServer, COMPANION_TOOLS
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.agent_memory import (
    AGENTS_POINTER_FILENAME,
    CLAUDE_POINTER_FILENAME,
    INSTRUCTIONS_FILENAME,
    MAX_INSTRUCTIONS_CHARS,
    POINTER_END,
    POINTER_START,
    AgentMemoryWorkspace,
    validate_workspace_dir,
)
from wow_helper.api_client import _needs_world_web_lookup
from wow_helper.chat import ChatError
from wow_helper.runtime_paths import REPO_ROOT

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def _pump(win, *, steps=12, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def test_workspace_pointer_coordination_preserves_custom_folder_text_and_rejects_unsafe_paths(tmp_path):
    custom_dir = tmp_path / "SyncedVault" / "WoWCompanion"
    custom_dir.mkdir(parents=True)
    # Pre-existing user content in AGENTS.md and CLAUDE.md must survive pointer coordination!
    (custom_dir / AGENTS_POINTER_FILENAME).write_text("# My Vault Notes\nKeep this untouched.\n", encoding="utf-8")
    (custom_dir / CLAUDE_POINTER_FILENAME).write_text("# Personal Claude Prefs\nExisting rule.\n", encoding="utf-8")

    ws = AgentMemoryWorkspace(custom_dir)
    status = ws.ensure_workspace()
    assert status["instructions_exists"] is True
    assert status["agents_md_ok"] is True
    assert status["claude_md_ok"] is True
    assert status["index_exists"] is True

    agents_text = (custom_dir / AGENTS_POINTER_FILENAME).read_text(encoding="utf-8")
    claude_text = (custom_dir / CLAUDE_POINTER_FILENAME).read_text(encoding="utf-8")
    assert "# My Vault Notes" in agents_text and "Keep this untouched." in agents_text
    assert POINTER_START in agents_text and POINTER_END in agents_text and INSTRUCTIONS_FILENAME in agents_text
    assert "# Personal Claude Prefs" in claude_text and "Existing rule." in claude_text
    assert f"@{INSTRUCTIONS_FILENAME}" in claude_text and "@memory/INDEX.md" in claude_text

    # Re-running sync_pointers is idempotent (does not duplicate the managed block).
    ws.sync_pointers()
    assert (custom_dir / AGENTS_POINTER_FILENAME).read_text(encoding="utf-8").count(POINTER_START) == 1
    assert (custom_dir / CLAUDE_POINTER_FILENAME).read_text(encoding="utf-8").count(POINTER_START) == 1

    # Rejects repo root, repo source subdirs, and WoW game directories.
    if (REPO_ROOT / ".git").exists():
        with pytest.raises(ChatError):
            validate_workspace_dir(REPO_ROOT)
        with pytest.raises(ChatError):
            validate_workspace_dir(REPO_ROOT / "wow_helper")
    wow_dir = tmp_path / "World of Warcraft" / "_forever_" / "WTF"
    wow_dir.mkdir(parents=True)
    with pytest.raises(ChatError):
        validate_workspace_dir(wow_dir)


def test_instructions_updater_modes_history_undo_restore_and_limits(tmp_path):
    now = [1_700_000_000.0]
    ws = AgentMemoryWorkspace(tmp_path / "ws", clock=lambda: now[0])
    ws.ensure_workspace()
    initial = ws.read_instructions()

    now[0] += 10
    r1 = ws.update_instructions(
        mode="append_rule",
        content="Always prefer TomTom /way coordinates when giving locations.",
        section="Custom Rules",
        summary="Prefer TomTom /way coordinates",
        source="chat",
    )
    assert r1["status"] == "updated"
    assert "Always prefer TomTom /way coordinates" in ws.read_instructions()
    assert "+- Always prefer TomTom /way coordinates" in r1["diff_preview"]
    assert len(ws.list_instruction_revisions()) == 1

    now[0] += 10
    r2 = ws.update_instructions(
        mode="replace_section",
        section="Reply Style",
        content="- Ultra-short 1-sentence answers during combat.",
        summary="Shorten Reply Style",
        source="chat",
    )
    assert r2["status"] == "updated"
    assert "Ultra-short 1-sentence answers" in ws.read_instructions()
    assert "Always prefer TomTom /way coordinates" in ws.read_instructions()
    revs = ws.list_instruction_revisions()
    assert len(revs) == 2

    # Undo walks back to r1 state, then second Undo walks back to initial!
    u1 = ws.undo_instructions()
    assert u1["status"] == "restored"
    assert "Ultra-short 1-sentence answers" not in ws.read_instructions()
    assert "Always prefer TomTom /way coordinates" in ws.read_instructions()

    u2 = ws.undo_instructions()
    assert u2["status"] == "restored"
    assert ws.read_instructions() == initial

    # Size limit & empty guard.
    with pytest.raises(ChatError):
        ws.update_instructions(mode="replace_full", content="   ", summary="empty")
    with pytest.raises(ChatError):
        ws.update_instructions(mode="replace_full", content="x" * (MAX_INSTRUCTIONS_CHARS + 1), summary="too big")


def test_memory_library_crud_search_obsidian_notes_scout_facts_and_copy(tmp_path):
    ws = AgentMemoryWorkspace(tmp_path / "ws")
    ws.ensure_workspace()

    saved = ws.save_memory(
        category="player",
        title="Solo Quest Preferences",
        content="Prefer solo outdoor quests in Testvale; skip 5-player dungeons unless asked.",
        tags=["solo", "leveling"],
        source="chat",
    )
    assert saved["id"] == "player/solo-quest-preferences"
    assert "Solo Quest Preferences" in ws.memory_index_path.read_text(encoding="utf-8")

    # Append updates existing note and merges tags cleanly.
    updated = ws.save_memory(
        category="player",
        title="Solo Quest Preferences",
        slug="solo-quest-preferences",
        content="Keep spare linen cloth for upcoming class turn-in.",
        tags=["cloth"],
        source="chat",
        append=True,
    )
    assert "skip 5-player dungeons" in updated["content"]
    assert "spare linen cloth" in updated["content"]
    assert set(updated["tags"]) == {"solo", "leveling", "cloth"}

    # External plain Markdown note dropped directly into memory/world/ (Obsidian style) is discovered cleanly.
    manual_path = ws.memory_dir / "world" / "testvale-trainer.md"
    manual_path.write_text("# Testvale Weapon Trainer\nLocated at Synthetic Outpost (42.5, 61.0).\n", encoding="utf-8")
    ws.rebuild_index()
    hits = ws.search_memories("weapon trainer")
    assert hits and hits[0]["id"] == "world/testvale-trainer"
    assert hits[0]["title"] == "Testvale Weapon Trainer"

    # Scout world fact saves high-confidence sourced finds and ignores low-confidence or unsourced items.
    assert ws.save_scout_world_fact({"confidence": "medium", "subject": "Skip Me", "why_for_you": "x", "sources": ["https://www.wowhead.com/classic/npc=1"]}) is None
    assert ws.save_scout_world_fact({"confidence": "high", "subject": "No Source", "why_for_you": "x", "sources": []}) is None
    scout_note = ws.save_scout_world_fact({
        "confidence": "high",
        "category": "rares",
        "zone": "Testvale",
        "subject": "Synthetic Frostfang",
        "why_for_you": "Drops a green intellect belt for level 24 casters.",
        "location_hint": "North ridge",
        "coord_x": 48.2,
        "coord_y": 31.5,
        "target_level": 24,
        "sources": ["https://www.wowhead.com/classic/npc=91234"],
    })
    assert scout_note is not None and scout_note["category"] == "world"
    assert "48.2, 31.5" in scout_note["content"]

    # Path traversal blocked.
    with pytest.raises(ChatError):
        ws.read_memory("player/../../INSTRUCTIONS")

    # Copy workspace to a custom synced folder preserves instructions and notes.
    dest_dir = tmp_path / "CustomSynced"
    copied = ws.copy_to(dest_dir)
    assert copied["copied_instructions"] is True
    assert copied["copied_notes"] >= 3
    dest_ws = AgentMemoryWorkspace(dest_dir)
    assert dest_ws.pointer_status()["claude_md_ok"] is True
    assert len(dest_ws.list_memories()) == len(ws.list_memories())

    # Delete removes file and updates index.
    deleted = ws.delete_memory("player/solo-quest-preferences")
    assert deleted["status"] == "deleted"
    assert "player/solo-quest-preferences" not in ws.memory_index_path.read_text(encoding="utf-8")


def test_tools_mcp_and_local_only_web_lookup_bypass(tmp_path):
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(default_active_config(), cfg_path)
    store = ActiveSessionStore(tmp_path / "sessions")
    sid = store.create(edition="_forever_", name="Synthetic Memory Session")["id"]

    seen_events = []
    rt = ActiveToolRuntime(
        store, sid,
        settings_path=tmp_path / "companion.json",
        config_path=cfg_path,
        journal_storage=tmp_path / "chat",
        roots_fn=lambda _c=None: [],
        on_workspace_changed=lambda kind, detail: seen_events.append((kind, detail)),
    )

    # All 7 tools exposed via MCP server, and combat-log guard still holds!
    srv = ActiveToolsServer(rt, expected_token="test-token")
    srv.handle("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    srv.ready = True
    tool_names = {t["name"] for t in srv.handle("tools/list", {})["tools"]}
    for expected in (
        "get_companion_instructions",
        "update_companion_instructions",
        "memory_list",
        "memory_search",
        "memory_read",
        "memory_save",
        "memory_delete",
    ):
        assert expected in tool_names
    assert not any("combat" in name or "fight" in name for name in tool_names)

    # Exercise tools end-to-end.
    upd = rt.call("update_companion_instructions", {
        "mode": "append_rule",
        "content": "Remind me to repair before dungeon runs.",
        "summary": "Add repair reminder",
    })
    assert upd["status"] == "updated"
    got = rt.call("get_companion_instructions", {})
    assert "Remind me to repair" in got["instructions"]
    assert got["revision_count"] == 1

    saved = rt.call("memory_save", {
        "category": "quests",
        "title": "Testvale Escort Tip",
        "content": "Clear the north ambush mobs before starting the escort.",
        "tags": ["testvale", "escort"],
    })
    assert saved["status"] == "saved"
    assert rt.call("memory_search", {"query": "ambush"})["count"] == 1
    assert "Clear the north ambush" in rt.call("memory_read", {"id": saved["id"]})["content"]
    assert rt.call("memory_list", {"category": "quests"})["count"] == 1
    assert rt.call("memory_delete", {"id": saved["id"]})["status"] == "deleted"
    assert any(k == "instructions_updated" for k, _ in seen_events)
    assert any(k == "memory_updated" for k, _ in seen_events)

    # Chat requests to update instructions or memory skip forced Round-0 web_lookup!
    assert _needs_world_web_lookup("update your instructions to always use /way") is False
    assert _needs_world_web_lookup("remember that I prefer solo melee quests") is False
    assert _needs_world_web_lookup("what's in your memory library?") is False
    assert _needs_world_web_lookup("where is the weapon trainer in stormwind?") is True


def test_engine_prompt_injection_scout_memory_and_local_slash_commands(tmp_path):
    cfg_path = tmp_path / "active-companion.json"
    runner = FakeRunner(
        discoveries=[[{
            "category": "rares",
            "zone": "Testvale",
            "subject": "Synthetic Frostfang",
            "title": "Synthetic Frostfang",
            "why_for_you": "Drops an intellect belt upgrade at level 24.",
            "location_hint": "North ruins",
            "coord_x": 45.0,
            "coord_y": 55.0,
            "target_level": 24,
            "confidence": "high",
            "sources": ["https://www.wowhead.com/classic/npc=91234"],
        }]],
    )
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=cfg_path,
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    try:
        ws = engine.memory_workspace()
        ws.update_instructions(mode="append_rule", content="Always favor solo routes.", summary="Solo routes", source="settings")
        ws.save_memory(category="player", title="Testchar Goal", content="Reach level 30 in Testvale.", tags=["goal"])

        # Local zero-token /instructions and /memory commands emit open_agent_memory events.
        assert engine.send_user_message("/instructions") is True
        assert engine.send_user_message("/memory testchar") is True
        events = []
        while not engine.events.empty():
            events.append(engine.events.get_nowait())
        open_evts = [e for e in events if e.get("kind") == "open_agent_memory"]
        assert len(open_evts) == 2
        assert open_evts[0]["tab"] == "instructions"
        assert open_evts[1]["tab"] == "memory" and open_evts[1]["query"] == "testchar"
        assert len(runner.calls) == 0

        # Main turn injects INSTRUCTIONS.md + memory index!
        assert engine.send_user_message("What should I do next in Testvale?") is True
        deadline = time.time() + 5.0
        while time.time() < deadline and not runner.calls:
            time.sleep(0.02)
        assert runner.calls
        prompt1 = runner.calls[-1]["prompt"]
        assert "Always favor solo routes." in prompt1
        assert "player/testchar-goal" in prompt1

        # Wait for main turn to settle, then edit INSTRUCTIONS.md on disk and verify next resumed turn re-injects it!
        deadline = time.time() + 5.0
        while time.time() < deadline and engine._main_inflight:
            time.sleep(0.02)
        ws.update_instructions(mode="append_rule", content="NEW_LIVE_RULE_42", summary="Add live rule", source="settings")
        assert engine.send_user_message("Follow up question?") is True
        deadline = time.time() + 5.0
        while time.time() < deadline and len(runner.calls) < 2:
            time.sleep(0.02)
        assert "NEW_LIVE_RULE_42" in runner.calls[-1]["prompt"]

        # Scout receives instructions/memory AND auto-saves high-confidence sourced discovery into memory/world/!
        engine.narrative.data["character"]["zone"] = "Testvale"
        engine.narrative.data["character"]["level"] = 24
        engine.set_armed(True)
        dispatched = engine.poll_nearby(reason="manual", force=True)
        assert dispatched >= 1
        deadline = time.time() + 5.0
        while time.time() < deadline and engine.active_subagents > 0:
            time.sleep(0.02)
        world_notes = engine.memory_workspace().list_memories(category="world")
        assert any("Synthetic Frostfang" in n["title"] for n in world_notes)
    finally:
        engine.close()


def test_agent_memory_settings_dialog_ui_and_custom_folder_switch(desktop, tmp_path):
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
        lock_path=tmp_path / "agent-memory-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=4)
        # Reachable via /instructions chat command!
        assert win.send_text("/instructions") is True
        _pump(win, steps=6)
        dlg = manager._agent_memory_dialog
        assert dlg is not None and not dlg.closed and dlg.root.winfo_exists()
        assert "AGENTS.md ✓" in dlg.pointer_status_var.get()
        assert "CLAUDE.md ✓" in dlg.pointer_status_var.get()

        # Edit INSTRUCTIONS.md in the Settings box -> Save -> Undo!
        orig = dlg.instructions_editor.get("1.0", "end-1c")
        dlg.instructions_editor.insert("end", "\n- Custom UI rule from Settings box.\n")
        dlg.save_instructions()
        win.root.update()
        assert "Custom UI rule from Settings box." in win.engine.memory_workspace().read_instructions()
        assert len(dlg._revisions) == 1

        dlg.undo_instructions()
        win.root.update()
        assert "Custom UI rule from Settings box." not in win.engine.memory_workspace().read_instructions()
        assert dlg.instructions_editor.get("1.0", "end-1c").strip() == orig.strip()

        # Create, search, and delete a memory note in the Memory Library tab.
        dlg.select_tab("memory")
        dlg.new_memory_note()
        dlg.note_title_var.set("Testvale Bank Alt")
        dlg.note_category_var.set("player")
        dlg.note_tags_var.set("bank, mail")
        dlg.note_body.insert("1.0", "Mail spare cloth and recipes to synthetic bank alt.")
        dlg.save_memory_note()
        win.root.update()
        assert any(n["id"] == "player/testvale-bank-alt" for n in win.engine.memory_workspace().list_memories())

        # Switch to a custom synced folder -> copies existing instructions & notes and coordinates pointers!
        custom_folder = tmp_path / "Documents" / "WoWCompanion"
        dlg.apply_workspace_folder(str(custom_folder), copy_existing=True)
        win.root.update()
        assert Path(win.engine.config["agent_workspace_dir"]) == custom_folder.resolve()
        assert (custom_folder / INSTRUCTIONS_FILENAME).is_file()
        assert (custom_folder / AGENTS_POINTER_FILENAME).is_file()
        assert (custom_folder / CLAUDE_POINTER_FILENAME).is_file()
        assert (custom_folder / "memory" / "player" / "testvale-bank-alt.md").is_file()

        # Live chat-tool update refreshes dialog automatically when clean, and protects unsaved edits when dirty!
        win.engine.memory_workspace().update_instructions(
            mode="append_rule", content="CHAT_AGENT_RULE_99", summary="From chat", source="chat",
        )
        win.engine._on_workspace_tool_changed("instructions_updated", {"status": "updated", "summary": "From chat"})
        _pump(win, steps=4)
        assert "CHAT_AGENT_RULE_99" in dlg.instructions_editor.get("1.0", "end-1c")

        # Now make unsaved edit in Settings box -> external update must NOT clobber user's typing!
        dlg.instructions_editor.insert("end", "\n- UNSAVED_LOCAL_TYPING\n")
        win.engine.memory_workspace().update_instructions(
            mode="append_rule", content="EXTERNAL_DISK_EDIT", summary="External edit", source="chat",
        )
        win.engine._on_workspace_tool_changed("instructions_updated", {"status": "updated", "summary": "External edit"})
        _pump(win, steps=4)
        assert "UNSAVED_LOCAL_TYPING" in dlg.instructions_editor.get("1.0", "end-1c")
        assert "click Reload" in dlg.notice_var.get()

        # Delete memory note cleanly.
        dlg._load_memory_into_editor("player/testvale-bank-alt")
        dlg.delete_memory_note()
        win.root.update()
        assert not (custom_folder / "memory" / "player" / "testvale-bank-alt.md").exists()

        dlg.close()
        assert manager._agent_memory_dialog is None
    finally:
        manager.close()
