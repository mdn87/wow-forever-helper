"""Synthetic tests for Antigravity (Agy) sessions tracking/picking and the developer-only Legacy workspace gate."""

from __future__ import annotations

import json
import os
import time
import uuid

from wow_helper.active_state import ADVANCED_MODE_REFUSAL
from wow_helper.active_window import ActiveCompanionManager, LEGACY_GATE_PHRASE
from wow_helper.agy_chat import agy_connection_text, agy_live_conversations, agy_messages, agy_sessions
from wow_helper.chat import ChatService, Session, acknowledge_claude, poll_claude
from wow_helper.handsfree import HandsFree
from wow_helper.model_settings import Preferences
from wow_helper.voice_bridge import VoiceBridge, write_request


def uid(n: int) -> str:
    return str(uuid.UUID(int=n))


class EmptyCodex:
    def sessions(self):
        return []

    def close(self):
        pass


def _write_agy_transcript(agy_home, session_id, rows, *, mtime=None):
    log = agy_home / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    if mtime is not None:
        os.utime(log, (mtime, mtime))
    return log


def test_agy_disk_discovery_transcript_and_inbox_roundtrip(tmp_path):
    agy_home = tmp_path / "agy"
    now = 1_800_000_000.0
    active_id = uid(101)
    old_id = uid(102)
    req_id = uid(103)

    _write_agy_transcript(
        agy_home,
        active_id,
        [
            {"type": "USER_INPUT", "step_index": 0, "created_at": "2026-12-01T10:00:00Z", "content": "Help plan my mage quests in Testvale"},
            {"type": "EPHEMERAL_MESSAGE", "step_index": 1, "created_at": "2026-12-01T10:00:01Z", "content": "internal notice"},
            {"type": "PLANNER_RESPONSE", "step_index": 2, "created_at": "2026-12-01T10:00:02Z", "tool_calls": [{"name": "read"}]},
            {"type": "GENERIC", "step_index": 3, "created_at": "2026-12-01T10:00:03Z", "content": "tool output"},
            {"type": "PLANNER_RESPONSE", "step_index": 4, "created_at": "2026-12-01T10:00:04Z", "content": "Turn in Synthetic Delivery first."},
        ],
        mtime=now - 120.0,
    )
    _write_agy_transcript(
        agy_home,
        old_id,
        [{"type": "USER_INPUT", "step_index": 0, "created_at": "2026-11-28T10:00:00Z", "content": "Older dungeon notes"}],
        mtime=now - (48 * 3600.0),
    )

    found = agy_sessions(agy_home, now=now)
    assert len(found) == 2
    assert found[0].provider == "agy"
    assert found[0].id == active_id
    assert found[0].status == "idle"
    assert "mage quests" in found[0].title
    assert found[1].id == old_id
    assert found[1].status == "saved; explicit sends queued"

    # Transcript parser includes ONLY user/assistant content turns, skipping ephemeral/generic/tool-only turns.
    msgs = agy_messages(found[0].transcript)
    assert [(m.role, m.text) for m in msgs] == [
        ("user", "Help plan my mage quests in Testvale"),
        ("assistant", "Turn in Synthetic Delivery first."),
    ]

    # End-to-end ChatService discovery + inbox send + chat-poll + chat-ack for Agy.
    service = ChatService(tmp_path / "chat", codex=EmptyCodex(), claude_home=tmp_path / "no-claude", agy_home=agy_home)
    discovered, _ = service.discover()
    agy_item = next(s for s in discovered if s.provider == "agy" and s.id == active_id)
    assert "chat-poll --provider agy" in agy_connection_text(agy_item)

    status = service.send(agy_item, "What rare drops near the north camp?", req_id)
    assert status == "waiting for Agy to poll"
    assert service.response_status(agy_item, req_id) == "queued"

    polled = poll_claude(active_id, state=service.state, wait=0, provider="agy")
    assert polled["status"] == "received"
    assert service.response_status(agy_item, req_id) == "claimed"

    acked = acknowledge_claude(active_id, req_id, state=service.state, provider="agy")
    assert acked["status"] == "acknowledged"
    assert service.response_status(agy_item, req_id) == "acknowledged"

    # Model preferences recognize Agy cleanly.
    prefs = Preferences(service.state)
    assert prefs.get(agy_item)["timeout"] == 180


def test_agy_live_conversation_service_loopback_and_filtering(tmp_path):
    active_id = uid(201)
    archived_id = uid(202)
    synth_csrf = "csrf_" + "synthetic00001111"

    def fake_post(url, headers, body, timeout):
        assert url == "http://127.0.0.1:42100/product.v1.ConversationService/ListConversations"
        assert headers["Connect-Protocol-Version"] == "1"
        assert headers["x-antigravity-csrf-token"] == synth_csrf
        return 200, json.dumps({
            "conversations": [
                {
                    "id": active_id,
                    "metadata": {"projectId": "wow-forever-helper"},
                    "annotations": {"title": "Live Agy Companion Chat", "archived": False},
                    "state": {"runState": "RUN_STATE_RUNNING", "updateTime": "2026-12-01T23:55:00Z"},
                },
                {
                    "id": archived_id,
                    "metadata": {"projectId": "wow-forever-helper"},
                    "annotations": {"title": "Archived Chat", "archived": True},
                    "state": {"runState": "RUN_STATE_IDLE"},
                },
            ]
        }).encode("utf-8")

    # Non-loopback host must be refused cleanly without calling transport.
    assert agy_live_conversations(ls_address="remote.example.com:42100", csrf_token=synth_csrf, transport=fake_post) == []

    rows = agy_sessions(
        tmp_path / "agy",
        ls_address="127.0.0.1:42100",
        csrf_token=synth_csrf,
        transport=fake_post,
    )
    assert len(rows) == 1
    assert rows[0].provider == "agy"
    assert rows[0].id == active_id
    assert rows[0].title == "Live Agy Companion Chat"
    assert rows[0].status == "busy"
    assert rows[0].project == "wow-forever-helper"


from test_workspace import CreatingService, manager_factory, settle  # noqa: F401


def test_agy_appears_in_conversation_picker_and_active_sessions_tracker(manager_factory, tmp_path):
    agy_active = Session("agy", uid(301), "Live Agy Session", "Antigravity", "idle")
    agy_saved = Session("agy", uid(302), "Older Agy Notes", "Antigravity", "saved; explicit sends queued")

    class AgyService(CreatingService):
        def __init__(self):
            super().__init__()
            self.sessions = list(self.sessions) + [agy_active, agy_saved]

    mgr = manager_factory(path=tmp_path / "agy-picker" / "windows.json", service=AgyService, ui_mode="dev")
    view = mgr.windows[0].view
    try:
        settle(view)
        view.choose_chat()
        picker = view._picker
        assert picker is not None
        assert set(picker.providers) == {"codex", "claude", "agy"}

        all_rows = [picker.rows.get(i) for i in range(picker.rows.size())]
        assert any("Agy · Live Agy Session · External · idle" in r for r in all_rows)
        assert any("Agy · Older Agy Notes · External · saved; explicit sends queued" in r for r in all_rows)

        # Active only keeps the active Agy session and hides the older saved Agy session.
        picker.active_only.set(True)
        picker._filter_changed()
        active_rows = [picker.rows.get(i) for i in range(picker.rows.size())]
        assert any("Agy · Live Agy Session" in r for r in active_rows)
        assert not any("Older Agy Notes" in r for r in active_rows)

        # Selecting the active Agy session attaches cleanly and enables connection instructions.
        agy_idx = next(i for i, k in enumerate(picker.keys) if k == agy_active.key)
        picker.rows.selection_clear(0, "end")
        picker.rows.selection_set(agy_idx)
        picker._selection_changed()
        picker.choose()
        settle(view)
        assert view.selected == agy_active
        assert str(view.menus.conversation.entrycget(view.setup_menu_index, "state")) == "normal"

        # ActiveSessions tracker inside Model Settings dialog also lists active Agy sessions.
        view.show_model_settings()
        settle(view)
        dlg = view._model_dialog
        assert dlg is not None
        dlg.tabs.select(dlg.advanced)
        dlg.session_panel.tab_changed()
        settle(view)
        assert agy_active.key in dlg.session_panel.keys
        dlg.close()
    finally:
        mgr.close()


def _pump(win, *, steps=10, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def test_legacy_workspace_developer_hard_gate_voice_refusal_and_agy_byos(desktop, tmp_path):
    tk, parent = desktop
    bridge_root = tmp_path / "voice-bridge"
    launched = []

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "api-credentials.json",
        roots_fn=lambda _c=None: [],
        handsfree_factory=lambda m: HandsFree(m, bridge_factory=lambda: VoiceBridge(bridge_root)),
        legacy_launcher=lambda hotkey: launched.append(hotkey),
        lock_path=tmp_path / "legacy-gate.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        manager.handsfree.connect(win)

        # 1. In Beginner mode, Legacy workspace is hidden from menu and hard-refused by voice.
        end = win.options_menu.index("end")
        beginner_labels = [
            str(win.options_menu.entrycget(i, "label"))
            for i in range((end or 0) + 1)
            if win.options_menu.type(i) in ("command", "cascade", "checkbutton")
        ]
        assert "Legacy workspace (Developer only)…" not in beginner_labels

        rid = write_request("open legacy workspace", storage=bridge_root)
        manager.handsfree.poll()
        _pump(win, steps=6)
        res = json.loads((bridge_root / "results" / f"{rid}.json").read_text(encoding="utf-8"))
        assert res["status"] == "rejected"
        assert res["detail"] == ADVANCED_MODE_REFUSAL
        assert launched == []

        # 2. AI Access dialog also offers Agy under BYOS cleanly.
        win.show_api_access()
        adlg = win._api_access_dialog
        adlg.mode_var.set("byos")
        adlg._on_mode_changed()
        adlg.byos_provider_var.set("agy")
        adlg.save_settings()
        assert win.engine.config["provider"] == "agy"
        assert "Agy" in win.engine.api_status_summary()
        adlg.close()

        # 3. Enable Advanced mode -> Legacy workspace entry appears and opens the distinct hard gate.
        win.engine.set_advanced_mode(True)
        _pump(win, steps=6)
        end = win.options_menu.index("end")
        adv_labels = [
            str(win.options_menu.entrycget(i, "label"))
            for i in range((end or 0) + 1)
            if win.options_menu.type(i) in ("command", "cascade", "checkbutton")
        ]
        assert "Legacy workspace (Developer only)…" in adv_labels

        win.show_legacy_gate()
        gate = win._legacy_gate_dialog
        assert gate is not None
        assert "DEVELOPER ONLY" in gate.warning_title.cget("text")
        assert "NOT FOR TESTERS" in gate.warning_title.cget("text")

        # Hard gate refuses launch until BOTH checkbox AND exact phrase `DEV ONLY` are entered!
        assert str(gate.launch_button.cget("state")) == "disabled"
        gate.confirm()
        assert launched == [] and not manager.closed

        gate.ack_var.set(True)
        gate._sync_unlock()
        assert str(gate.launch_button.cget("state")) == "disabled"

        gate.phrase_var.set("wrong")
        gate.root.update()
        assert str(gate.launch_button.cget("state")) == "disabled"

        gate.ack_var.set(False)
        gate.phrase_var.set(LEGACY_GATE_PHRASE)
        gate._sync_unlock()
        assert str(gate.launch_button.cget("state")) == "disabled"

        # Cancel leaves everything open without launching.
        gate.close()
        assert win._legacy_gate_dialog is None
        assert launched == [] and not manager.closed

        # Re-open, satisfy BOTH requirements, confirm -> launches legacy workspace and closes Active Companion!
        win.show_legacy_gate()
        gate = win._legacy_gate_dialog
        gate.ack_var.set(True)
        gate.phrase_var.set("dev only")
        gate._sync_unlock()
        assert str(gate.launch_button.cget("state")) == "normal"

        gate.confirm()
        assert launched == ["H"]
        assert manager.closed is True
    finally:
        if not manager.closed:
            manager.close()
