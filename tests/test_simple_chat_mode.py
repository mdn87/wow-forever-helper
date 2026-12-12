"""Synthetic tests for Simple chat mode: Quick/Medium/Thinking, fresh session on relog, minimal UI, and voice."""

from __future__ import annotations

import json
from pathlib import Path
import time

from wow_helper import wtf
from wow_helper.active_engine import ActiveCompanionEngine
from wow_helper.active_state import SIMPLE_MODE_REFUSAL
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.api_client import default_api_config
from wow_helper.handsfree import HandsFree
from wow_helper.voice_bridge import VoiceBridge, write_request

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"
SYNTH_API_KEY = "wfh_live_" + "synthetic0000111122223333"
SYNTH_GW_URL = "https://gateway.example.workers.dev"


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


def _pump(win, *, steps=12, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


class RecordingRunner:
    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {
            "native_id": "00000000-0000-0000-0000-000000000000",
            "text": f"Reply ({kwargs.get('effort')})",
            "structured": None,
        }


def test_simple_mode_fresh_session_on_relaunch_character_relog_and_thinking_tiers(tmp_path):
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    sv_file = sv_dir / "WoWCompanion.lua"
    base_lua = FIXTURE_LUA.read_text(encoding="utf-8")
    sv_file.write_text(base_lua, encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    runner = RecordingRunner()
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
    )
    engine.set_simple_mode(True)
    first_sid = engine.meta["id"]
    assert engine.simple_mode is True
    assert engine.simple_thinking == "medium"

    # Observer and scouts stay strictly blocked in Simple chat mode.
    assert engine.set_armed(True) is False
    assert engine.armed is False
    assert engine.trigger_visual_tick(force=True) is False
    assert engine.poll_nearby(force=True) == 0

    # Quick -> low effort, haiku, web_research=False, max_tokens=800, no MCP tools.
    engine.set_simple_thinking("quick")
    engine.send_user_message("Where is the mage trainer?")
    _drain(engine, expect_kinds={"message", "main_busy"})
    time.sleep(0.1)
    _drain(engine, timeout=0.3)
    quick_call = runner.calls[-1]
    assert quick_call["effort"] == "low"
    assert quick_call["model"] == "haiku"
    assert quick_call["web_research"] is False
    assert quick_call["max_tokens"] == 800
    assert quick_call["mcp_spec"] is None

    # Medium -> medium effort, web_research=True, max_tokens=1400.
    engine.set_simple_thinking("medium")
    engine.send_user_message("Best level 20 wand?")
    _drain(engine, expect_kinds={"message", "main_busy"})
    time.sleep(0.1)
    _drain(engine, timeout=0.3)
    med_call = runner.calls[-1]
    assert med_call["effort"] == "medium"
    assert med_call["web_research"] is True
    assert med_call["max_tokens"] == 1400

    # Thinking -> high effort, web_research=True, max_tokens=2400.
    engine.set_simple_thinking("thinking")
    engine.send_user_message("Compare frost vs fire for AoE leveling.")
    _drain(engine, expect_kinds={"message", "main_busy"})
    time.sleep(0.1)
    _drain(engine, timeout=0.3)
    think_call = runner.calls[-1]
    assert think_call["effort"] == "high"
    assert think_call["web_research"] is True
    assert think_call["max_tokens"] == 2400

    # In API mode, Quick routes to kickoff_model (gpt-6-luna) while Medium/Thinking route to main_model (gpt-4.1-mini).
    api_cfg = default_api_config("gateway")
    api_cfg["base_url"] = SYNTH_GW_URL
    api_cfg["privacy_acknowledged"] = True
    engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_API_KEY)
    engine.set_simple_thinking("quick")
    engine.send_user_message("Quick bag tip?")
    _drain(engine, expect_kinds={"message", "main_busy"})
    time.sleep(0.1)
    _drain(engine, timeout=0.3)
    assert runner.calls[-1]["model_override"] == "gpt-6-luna"
    assert runner.calls[-1]["web_research"] is False

    # Character relog / alt switch in SavedVariables (WARRIOR -> MAGE) automatically starts a brand new session!
    sv_file.write_text(base_lua.replace('"WARRIOR"', '"MAGE"'), encoding="utf-8")
    engine.refresh_snapshot()
    assert engine.meta["id"] != first_sid
    assert engine.meta["transcript"] == []
    relog_sid = engine.meta["id"]
    engine.close()

    # Relaunching the companion in Simple chat mode ALWAYS starts another fresh empty session!
    engine2 = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
    )
    assert engine2.simple_mode is True
    assert engine2.meta["id"] != relog_sid
    assert engine2.meta["transcript"] == []
    engine2.close()


def test_simple_mode_minimal_ui_buttons_menu_and_handsfree_voice(desktop, tmp_path):
    tk, parent = desktop
    bridge_root = tmp_path / "voice-bridge"
    runner = RecordingRunner()
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner,
        roots_fn=lambda _c=None: [],
        handsfree_factory=lambda m: HandsFree(m, bridge_factory=lambda: VoiceBridge(bridge_root)),
        force_simple=True,
        lock_path=tmp_path / "simple-ui.lock",
        run_kickoff=True,
    )
    win = manager.window
    try:
        _pump(win, steps=8)
        manager.handsfree.connect(win)

        # 1. Pure chat UI: Simple bar visible, observer/ribbon/coach/scouts all hidden, zero kickoff sent!
        assert win.engine.simple_mode is True
        assert runner.calls == []
        assert win.simple_bar.winfo_manager()
        assert not win.observer_status_label.winfo_manager()
        assert not win.observe_button.winfo_manager()
        assert not win.ribbon_frame.winfo_manager()
        assert not win._coach_frame.winfo_manager()
        assert not win.cards_frame.winfo_manager()
        assert set(win._thinking_buttons) == {"quick", "medium", "thinking"}

        # Minimal Settings menu omits observer, scouts, presets, masks, calibration, and combat log.
        end = win.options_menu.index("end")
        labels = [
            str(win.options_menu.entrycget(i, "label"))
            for i in range((end or 0) + 1)
            if win.options_menu.type(i) in ("command", "cascade", "checkbutton")
        ]
        assert "AI access & API key…" in labels
        assert "New chat" in labels
        assert "Privacy mask regions…" in labels
        assert "Simple chat mode" in labels
        assert win.snap_button.winfo_manager()
        for omitted in (
            "Start / Pause 30s observer", "Research mode", "Scout nearby now",
            "Session calibration review…",
        ):
            assert omitted not in labels

        # 2. Clicking Quick / Thinking / New chat works cleanly.
        win._thinking_buttons["quick"].invoke()
        assert win.engine.simple_thinking == "quick"
        assert "Quick" in win.status.get()

        old_sid = win.engine.meta["id"]
        win.editor.insert("1.0", "Quick test question")
        win.send_composer()
        _pump(win, steps=12)
        assert "Reply (low)" in win.transcript.get("1.0", "end-1c")

        win.simple_new_chat_button.invoke()
        _pump(win, steps=6)
        assert win.engine.meta["id"] != old_sid
        assert win.transcript.get("1.0", "end-1c").strip() == ""

        # 3. Hands-free voice controls in Simple chat mode.
        def say(text):
            rid = write_request(text, storage=bridge_root)
            manager.handsfree.poll()
            _pump(win, steps=6)
            return json.loads((bridge_root / "results" / f"{rid}.json").read_text(encoding="utf-8"))

        assert say("thinking")["status"] == "done"
        assert win.engine.simple_thinking == "thinking"

        refused = say("start observing")
        assert refused["status"] == "rejected"
        assert refused["detail"] == SIMPLE_MODE_REFUSAL

        assert say("turn off simple mode")["status"] == "done"
        assert win.engine.simple_mode is False
        assert win.observe_button.winfo_manager()
        assert win.ribbon_frame.winfo_manager()

        before_reenter = win.engine.meta["id"]
        assert say("turn on simple mode")["status"] == "done"
        assert win.engine.simple_mode is True
        assert win.engine.meta["id"] != before_reenter
        assert win.simple_bar.winfo_manager()
    finally:
        manager.close()
