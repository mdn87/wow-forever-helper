"""Synthetic tests for the tester feedback workflow: gateway delivery, behavioral tracking, chat routing, tools, CLI, and UI."""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

from wow_helper.__main__ import feedback_cli, main as cli_main
from wow_helper.active_engine import ActiveCompanionEngine
from wow_helper.active_state import (
    ActiveSessionStore,
    DiscoveryStore,
    default_active_config,
    sanitize_discovery,
    save_active_config,
)
from wow_helper.active_tools import ActiveToolRuntime, ActiveToolsServer, FEEDBACK_TOOL_NAME
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.api_client import _needs_world_web_lookup, default_api_config
from wow_helper.api_keys import CredentialStore
from wow_helper.feedback import (
    FEATURE_AREA_LABELS,
    FeedbackStore,
    collect_behavioral_context,
    format_markdown_report,
    infer_category,
    infer_feature_area,
    retry_feedback_delivery,
    sanitize_feedback_text,
    submit_feedback,
    summarize_behavioral_context,
)

SYNTH_GW_URL = "https://gateway.example.workers.dev"
SYNTH_API_KEY = "wfh_live_" + "synthetic0000111122223333"
SYNTH_INVITE = "wfh1:" + "syntheticInvitePayload00001111"
SYNTH_OPENAI_KEY = "sk-" + "synthetic0000111122223333"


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


def _menu_labels(menu):
    end = menu.index("end")
    if end is None:
        return []
    return [
        str(menu.entrycget(i, "label"))
        for i in range(end + 1)
        if menu.type(i) in ("command", "cascade", "checkbutton")
    ]


class RecordingRunner:
    supports_extended_turn = True

    def __init__(self, *, reply="Normal WoW answer."):
        self.calls = []
        self.reply = reply

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {
            "native_id": "00000000-0000-0000-0000-000000000000",
            "text": self.reply,
            "structured": None,
        }


def test_sanitization_and_feature_area_inference():
    win_path = "C:" + "\\Users\\" + "ExampleUser\\AppData\\Local\\notes.txt"
    unix_path = "/home" + "/exampleuser/.config/app.json"
    wtf_acct = "WTF" + "\\Account\\" + "000000000"
    raw = (
        f"Scouts bug near {win_path} and {unix_path} {wtf_acct} "
        f"key={SYNTH_API_KEY} invite={SYNTH_INVITE} openai={SYNTH_OPENAI_KEY} "
        f"mail=tester@example.com tag=Example#0000 id=00000000-0000-0000-0000-000000000000"
    )
    cleaned = sanitize_feedback_text(raw)
    for forbidden in (
        "ExampleUser", "exampleuser", SYNTH_API_KEY, SYNTH_INVITE, SYNTH_OPENAI_KEY,
        "tester@example.com", "Example#0000", "00000000-0000-0000-0000-000000000000",
    ):
        assert forbidden not in cleaned
    assert "[path]" in cleaned
    assert "[redacted]" in cleaned
    assert "[email]" in cleaned
    assert "[battletag]" in cleaned

    assert infer_feature_area("The scout cards didn't clear after I left Elwynn") == "scouts"
    assert infer_feature_area("30s observer privacy mask didn't cover whispers") == "observer"
    assert infer_feature_area("Font size clipped on 150% DPI scaling") == "ui"
    assert infer_feature_area("Addon snapshot did not update after /reload") == "addon"
    assert infer_feature_area("Wrong trainer coordinates in the last answer") == "chat"
    assert infer_feature_area("Paste wfh1 invite token failed in AI access") == "setup"
    assert infer_feature_area("Memory library note disappeared") == "memory"
    assert infer_feature_area("Command library missing sharpening fix") == "commands"
    assert infer_feature_area("Love the app so far!") == "general"

    assert infer_category("That last answer gave the wrong NPC coordinates") == "wrong_info"
    assert infer_category("Scouts won't clear when changing zones") == "bug"
    assert infer_category("Font is too small and clipped") == "ux"
    assert infer_category("Feature request: would be nice to filter scouts") == "idea"
    assert infer_category("Everything worked smoothly") == "other"


def test_scouts_and_chat_behavioral_tracking_capture_relevant_state(tmp_path):
    sroot = tmp_path / "sessions"
    cfg_path = tmp_path / "active-companion.json"
    cfg = default_active_config()
    cfg["access_mode"] = "sponsored"
    cfg["api"] = default_api_config("gateway")
    cfg["api"]["base_url"] = SYNTH_GW_URL
    save_active_config(cfg, cfg_path)

    store = ActiveSessionStore(sroot)
    meta = store.create(edition="_forever_", name="Synthetic Scout Session")
    sid = meta["id"]
    now = 1_700_000_500.0
    meta["created_at"] = now - 400.0
    meta["narrative"]["character"].update({
        "level": 14,
        "player_class": "Paladin",
        "zone": "Westfall",
        "subzone": "Sentinel Hill",
        "coords": {"x": 56.0, "y": 47.0, "updated_at": now - 10.0},
        "source": "snapshot",
    })
    meta["narrative"]["snapshot"].update({
        "available": True,
        "snapshot_at": now - 30.0,
        "quest_count": 6,
    })
    meta["transcript"] = [
        {"at": now - 60.0, "role": "user", "text": "Where is the Westfall flight master?"},
        {
            "at": now - 55.0,
            "role": "assistant",
            "text": "Thor is at Sentinel Hill (56.6, 52.6).\n\n---\n\nExtra route details below.",
        },
        {"at": now - 2.0, "role": "user", "text": "/feedback wrong coords in last reply"},
    ]
    store.save(meta)

    disc = DiscoveryStore(store.session_dir(sid), sroot)
    d1 = disc.add(sanitize_discovery({
        "category": "rares",
        "zone": "Westfall",
        "subject": "Foe Reaper 4000",
        "title": "Foe Reaper 4000",
        "why_for_you": "Drops a nice 2H mace.",
        "coord_x": 52.0,
        "coord_y": 35.0,
        "target_level": 20,
        "confidence": "high",
    }))
    d2 = disc.add(sanitize_discovery({
        "category": "quest_synergy",
        "zone": "Elwynn Forest",
        "subject": "Hogger",
        "title": "Wanted: Hogger",
        "why_for_you": "Nearby elite bounty.",
        "target_level": 11,
        "confidence": "high",
    }))
    assert d1 is not None and d2 is not None
    disc.reconcile_location(player_zone="Westfall", player_coords={"x": 56.0, "y": 47.0}, player_level=14, now=now - 20.0)

    store.append_trace(sid, "subagent_dispatched", category="rares", reason="zone_changed")
    store.append_trace(sid, "discovery_filtered_level", category="rares", target_level=26, player_level=14)
    store.append_trace(sid, "discoveries_auto_expired", count=1, reasons={"zone_changed": 1})
    store.append_trace(sid, "api_turn_done", tier="main", model="gpt-5.4-mini", input_tokens=420, output_tokens=80, web_searches=1, est_usd=0.011)

    # 1. Scouts behavioral tracking
    scout_ctx = collect_behavioral_context(
        feature_area="scouts",
        category="bug",
        config=cfg,
        session_meta=meta,
        narrative=meta["narrative"],
        discoveries=disc,
        session_root=sroot,
        config_path=cfg_path,
        observer_armed=True,
        now=now,
    )
    assert scout_ctx["feature_area"] == "scouts"
    assert scout_ctx["environment"]["ui_mode"] == "beginner"
    assert scout_ctx["environment"]["observer_armed"] is True
    sc = scout_ctx["scouts"]
    assert sc["counts"]["active"] == 1
    assert sc["counts"]["expired"] == 1
    assert sc["active_cards"][0]["title"] == "Foe Reaper 4000"
    assert sc["active_cards"][0]["difficulty"] == "red"
    assert sc["active_cards"][0]["distance"] is not None
    assert sc["recent_expired"][0]["expired_reason"] == "zone_changed"
    event_kinds = [e["kind"] for e in sc["recent_events"]]
    assert "discoveries_auto_expired" in event_kinds
    assert "discovery_filtered_level" in event_kinds
    expired_ev = next(e for e in sc["recent_events"] if e["kind"] == "discoveries_auto_expired")
    assert expired_ev["reasons"] == {"zone_changed": 1}
    assert "scouts (1 active, 1 expired" in summarize_behavioral_context(scout_ctx)

    # 2. Chat / wrong_info behavioral tracking auto-attaches scrubbed Q&A turns (excluding the feedback command itself)
    chat_ctx = collect_behavioral_context(
        feature_area="chat",
        category="wrong_info",
        config=cfg,
        session_meta=meta,
        narrative=meta["narrative"],
        discoveries=disc,
        session_root=sroot,
        config_path=cfg_path,
        exclude_last_user_text="/feedback wrong coords in last reply",
        now=now,
        identity_terms=("Testchar", "ExampleRealm"),
    )
    assert "recent_turns" in chat_ctx
    assert len(chat_ctx["recent_turns"]) == 2
    assert chat_ctx["recent_turns"][0]["role"] == "user"
    assert "Westfall flight master" in chat_ctx["recent_turns"][0]["excerpt"]
    assert chat_ctx["recent_turns"][1]["role"] == "assistant"
    assert chat_ctx["recent_turns"][1]["has_more_fold"] is True
    assert any(e["kind"] == "api_turn_done" for e in chat_ctx["chat"]["recent_events"])


def test_gateway_delivery_fallback_zero_retries_and_manual_retry(tmp_path):
    cfg_path = tmp_path / "active-companion.json"
    cred_store = CredentialStore(tmp_path / "creds.json", use_dpapi=False)
    cred_store.save(SYNTH_API_KEY)
    fb_root = tmp_path / "feedback"

    cfg = default_active_config()
    cfg["access_mode"] = "sponsored"
    cfg["api"] = default_api_config("gateway")
    cfg["api"]["base_url"] = SYNTH_GW_URL
    save_active_config(cfg, cfg_path)

    sent_requests = []

    def ok_transport(method, url, headers, body, timeout):
        sent_requests.append((method, url, dict(headers), json.loads(body.decode("utf-8"))))
        resp = json.dumps({"ok": True, "id": "fb_remote_001", "status": "new", "label": "tester-01"}).encode("utf-8")
        return 201, {"content-type": "application/json"}, resp

    saved = submit_feedback(
        "Scouts kept showing an old zone card",
        source="chat_command",
        config=cfg,
        config_path=cfg_path,
        feedback_root=fb_root,
        credential_store=cred_store,
        transport=ok_transport,
    )
    assert saved["delivery_status"] == "sent"
    assert saved["remote_id"] == "fb_remote_001"
    assert saved["feature_area"] == "scouts"
    assert len(sent_requests) == 1
    assert sent_requests[0][0] == "POST"
    assert sent_requests[0][1] == f"{SYNTH_GW_URL}/v1/feedback"
    assert sent_requests[0][2]["Authorization"] == f"Bearer {SYNTH_API_KEY}"
    assert sent_requests[0][3]["feature_area"] == "scouts"
    assert "scouts" in sent_requests[0][3]["behavioral"]

    # Gateway 429 failure: saves locally, NEVER retries automatically, and explicit retry succeeds later.
    attempts = []

    def fail_then_ok(method, url, headers, body, timeout):
        attempts.append(url)
        if len(attempts) == 1:
            err = json.dumps({"error": {"type": "feedback_rate_limited", "message": "Slow down"}}).encode("utf-8")
            return 429, {"content-type": "application/json"}, err
        resp = json.dumps({"ok": True, "id": "fb_remote_002", "status": "new"}).encode("utf-8")
        return 201, {"content-type": "application/json"}, resp

    failed = submit_feedback(
        "Font looks tiny on my monitor",
        config=cfg,
        config_path=cfg_path,
        feedback_root=fb_root,
        credential_store=cred_store,
        transport=fail_then_ok,
    )
    assert failed["delivery_status"] == "failed"
    assert len(attempts) == 1  # Zero automatic retries!
    assert FeedbackStore(fb_root).get(failed["local_id"])["delivery_status"] == "failed"

    retried = retry_feedback_delivery(
        failed["local_id"],
        config=cfg,
        config_path=cfg_path,
        feedback_root=fb_root,
        credential_store=cred_store,
        transport=fail_then_ok,
    )
    assert retried["delivery_status"] == "sent"
    assert retried["remote_id"] == "fb_remote_002"
    assert len(attempts) == 2

    # BYOK / BYOS never calls remote transport; saves locally and formats clean Markdown.
    byok_cfg = default_active_config()
    byok_cfg["access_mode"] = "byok"
    byok_cfg["api"] = default_api_config("openai")
    network_called = []
    local_only = submit_feedback(
        "Would be nice to pin scout groups",
        config=byok_cfg,
        config_path=cfg_path,
        feedback_root=fb_root,
        credential_store=cred_store,
        transport=lambda *a: network_called.append(a),
    )
    assert network_called == []
    assert local_only["delivery_status"] == "local_only"
    md = format_markdown_report(local_only)
    assert "WoW Companion Tester Feedback" in md
    assert "Would be nice to pin scout groups" in md


def test_engine_chat_commands_plain_language_guard_and_agent_tool(tmp_path):
    runner = RecordingRunner(reply="Logged your feedback!")
    sent_wire = []

    def gw_transport(method, url, headers, body, timeout):
        sent_wire.append((url, json.loads(body.decode("utf-8"))))
        return 201, {"content-type": "application/json"}, json.dumps({"ok": True, "id": "fb_eng_1", "status": "new"}).encode("utf-8")

    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        feedback_root=tmp_path / "feedback",
        api_transport=gw_transport,
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    try:
        api_cfg = default_api_config("gateway")
        api_cfg["base_url"] = SYNTH_GW_URL
        api_cfg["privacy_acknowledged"] = True
        engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_API_KEY)
        _drain(engine, timeout=0.2)

        # 1. /help lists /feedback and /bug
        engine.send_user_message("/help")
        evts = _drain(engine, timeout=0.5)
        sys_msgs = [e["text"] for e in evts if e["kind"] == "message" and e["role"] == "system"]
        assert any("/feedback" in m and "/bug" in m for m in sys_msgs)

        # 2. Empty /feedback opens dialog without spending AI tokens
        engine.send_user_message("/feedback")
        evts = _drain(engine, expect_kinds={"open_feedback"})
        assert any(e["kind"] == "open_feedback" for e in evts)
        assert runner.calls == []

        # 3. Inline /feedback submits directly at zero AI cost and attaches scouts behavioral tracking
        engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Elwynn Forest", "title": "Fedfennel",
            "why_for_you": "Rare gnoll spawn.", "target_level": 12, "confidence": "high",
        }))
        engine.send_user_message("send feedback that scouts showed an Elwynn rare twice")
        evts = _drain(engine, expect_kinds={"feedback_submitted"})
        # Wait briefly for system confirmation message
        evts.extend(_drain(engine, timeout=1.0, expect_kinds={"message"}))
        assert runner.calls == []
        assert len(sent_wire) == 1
        assert sent_wire[0][1]["feature_area"] == "scouts"
        assert sent_wire[0][1]["behavioral"]["scouts"]["counts"]["active"] == 1
        assert any(e["kind"] == "message" and e["role"] == "system" and "fb_eng_1" in e["text"] for e in evts)

        # 4. Normal WoW question containing "give feedback on my build" is NOT hijacked by Tier-0 feedback
        engine.send_user_message("Give feedback on my warrior arms build")
        _drain(engine, expect_kinds={"main_busy"})
        time.sleep(0.1)
        _drain(engine, timeout=0.5)
        assert len(runner.calls) == 1

        # 5. Plain-language feedback turns skip forced Round-0 Wowhead web_lookup
        assert _needs_world_web_lookup("PLAYER MESSAGE:\nHey tell the developer that scouts didn't clear") is False
        assert _needs_world_web_lookup("PLAYER MESSAGE:\nPlease report a bug about the More button") is False
        assert _needs_world_web_lookup("PLAYER MESSAGE:\nWhere is the Stormwind mage trainer?") is True

        # 6. Agent tool (`submit_tester_feedback`) works both in-process and over MCP stdio
        rt = engine._tool_runtime()
        res = rt.call(FEEDBACK_TOOL_NAME, {
            "message": "More button clipped on ultrawide",
            "category": "ux",
            "feature_area": "ui",
        })
        assert res["status"] == "sent"
        assert res["feature_area"] == "ui"
        assert res["id"] == "fb_eng_1"

        srv = ActiveToolsServer(rt, expected_token="test-token")
        srv.handle("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        srv.ready = True
        listed = {t["name"] for t in srv.handle("tools/list", {})["tools"]}
        assert FEEDBACK_TOOL_NAME in listed

        # 7. Simple Chat API mode exposes ONLY submit_tester_feedback (keeps token overhead tiny)
        engine.set_simple_mode(True)
        _drain(engine, timeout=0.2)
        engine.send_user_message("Hey let the dev know Quick mode feels snappy")
        _drain(engine, expect_kinds={"main_busy"})
        time.sleep(0.1)
        _drain(engine, timeout=0.5)
        simple_rt = runner.calls[-1]["tool_runtime"]
        assert simple_rt is not None
        assert [s["name"] for s in simple_rt.tool_specs] == [FEEDBACK_TOOL_NAME]
        assert runner.calls[-1]["mcp_spec"] is None
    finally:
        engine.close()


def test_feedback_cli_submit_list_and_export(tmp_path, capsys):
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(default_active_config(), cfg_path)
    sroot = tmp_path / "sessions"
    froot = tmp_path / "feedback"
    cred_path = tmp_path / "creds.json"

    class Args:
        pass

    a_sub = Args()
    a_sub.feedback_action = "submit"
    a_sub.message = "Classic theme readability is great"
    a_sub.category = "ux"
    a_sub.area = "ui"
    a_sub.no_behavioral = False
    a_sub.include_turns = False
    assert feedback_cli(a_sub, config_path=cfg_path, session_root=sroot, feedback_root=froot, credential_path=cred_path) == 0
    sub_out = json.loads(capsys.readouterr().out)
    assert sub_out["status"] == "local_only"
    assert sub_out["feature_area"] == "ui"

    a_list = Args()
    a_list.feedback_action = "list"
    a_list.limit = 10
    assert feedback_cli(a_list, config_path=cfg_path, session_root=sroot, feedback_root=froot, credential_path=cred_path) == 0
    list_out = json.loads(capsys.readouterr().out)
    assert list_out["count"] == 1
    assert list_out["items"][0]["local_id"] == sub_out["local_id"]

    a_exp = Args()
    a_exp.feedback_action = "export"
    a_exp.feedback_id = None
    assert feedback_cli(a_exp, config_path=cfg_path, session_root=sroot, feedback_root=froot, credential_path=cred_path) == 0
    md = capsys.readouterr().out
    assert "Classic theme readability is great" in md
    assert str(tmp_path) not in md


def test_feedback_menu_entry_and_dialog_ui_on_isolated_desktop(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    sent_payloads = []

    def gw_transport(method, url, headers, body, timeout):
        sent_payloads.append(json.loads(body.decode("utf-8")))
        return 201, {"content-type": "application/json"}, json.dumps({"ok": True, "id": "fb_ui_42", "status": "new"}).encode("utf-8")

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        api_transport=gw_transport,
        runner=runner,
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "fb-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        api_cfg = default_api_config("gateway")
        api_cfg["base_url"] = SYNTH_GW_URL
        api_cfg["privacy_acknowledged"] = True
        win.engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_API_KEY)
        _pump(win, steps=6)

        # Settings menu shows "Send feedback…" in Beginner, Advanced, AND Simple Chat modes
        assert "Send feedback…" in _menu_labels(win._settings_groups["Modes & help"])
        win.set_simple_mode(True)
        _pump(win, steps=4)
        assert "Send feedback…" in _menu_labels(win.options_menu)
        win.set_simple_mode(False)
        _pump(win, steps=4)

        win.engine.discoveries.add(sanitize_discovery({
            "category": "rares", "zone": "Elwynn Forest", "title": "Morgaine the Sly",
            "why_for_you": "Drops rogue dagger.", "target_level": 10, "confidence": "high",
        }))

        # Opening via chat `/feedback` launches TesterFeedbackDialog
        win.send_text("/feedback")
        _pump(win, steps=8)
        dlg = manager._feedback_dialog
        assert dlg is not None and not dlg.closed

        # Selecting Scouts area updates live sanitized preview with active scout info
        dlg.area_var.set(FEATURE_AREA_LABELS["scouts"])
        dlg._on_picker_changed()
        dlg.root.update()
        preview_txt = dlg.preview_text.get("1.0", "end-1c")
        assert "Morgaine the Sly" in preview_txt
        assert "scouts" in dlg.preview_header_var.get().casefold()

        # Copy Clean Report writes sanitized markdown to clipboard
        dlg.message_text.insert("1.0", "Morgaine card stayed after I left Elwynn")
        dlg.copy_current_report()
        clip = dlg.root.clipboard_get()
        assert "Morgaine card stayed after I left Elwynn" in clip
        assert str(tmp_path) not in clip

        # Submit sends via Tester Gateway and populates Recent Submissions
        dlg.submit_now()
        for _ in range(30):
            dlg.root.update()
            win._tick()
            if sent_payloads and not dlg._busy:
                break
            time.sleep(0.03)
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["feature_area"] == "scouts"
        assert "fb_ui_42" in dlg.notice_var.get()
        assert len(dlg._history_items) == 1
        assert dlg._history_items[0]["delivery_status"] == "sent"
        assert dlg.message_text.get("1.0", "end-1c").strip() == ""
    finally:
        manager.close()


def test_overlapping_submissions_through_separate_stores_keep_both_reports(tmp_path, monkeypatch):
    """Two stores on the same archive share one lock, so neither report is lost."""
    import threading
    import time
    import wow_helper.feedback as feedback_mod

    first, second = FeedbackStore(tmp_path), FeedbackStore(tmp_path)
    assert first._lock is second._lock
    assert FeedbackStore(tmp_path / "other")._lock is not first._lock

    real_load = feedback_mod.FeedbackStore._load
    inside = threading.Barrier(2, timeout=0.5)

    def slow_load(self):
        items = real_load(self)
        try:
            inside.wait()  # with separate locks both loads would meet here before either saves
        except threading.BrokenBarrierError:
            pass
        time.sleep(0.05)
        return items

    monkeypatch.setattr(feedback_mod.FeedbackStore, "_load", slow_load)
    threads = [
        threading.Thread(target=first.add, args=({"local_id": "a", "created_at": 1.0},)),
        threading.Thread(target=second.add, args=({"local_id": "b", "created_at": 2.0},)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    monkeypatch.setattr(feedback_mod.FeedbackStore, "_load", real_load)
    assert sorted(item["local_id"] for item in FeedbackStore(tmp_path).list()) == ["a", "b"]


def _synthetic_install(root):
    """A synthetic WoW tree: account 000000000, realm ExampleRealm, character Testchar."""
    account = root / "_forever_" / "WTF" / "Account" / "000000000"
    (account / "ExampleRealm" / "Testchar").mkdir(parents=True)
    (account / "SavedVariables").mkdir()
    return root


def test_local_identity_terms_lists_folder_names_only(tmp_path):
    from wow_helper.feedback import local_identity_terms

    terms = local_identity_terms([_synthetic_install(tmp_path / "WoW")])
    assert set(terms) == {"000000000", "ExampleRealm", "Testchar"}
    assert local_identity_terms([tmp_path / "empty"]) is None
    named = local_identity_terms([], narrative={"character": {"name": "Testchar"}})
    assert named == ("Testchar",)


def test_chat_excerpts_and_message_lose_the_players_names(tmp_path):
    from wow_helper.feedback import FeedbackStore, collect_behavioral_context, submit_feedback

    roots = [_synthetic_install(tmp_path / "WoW")]
    meta = {"transcript": [
        {"role": "user", "text": "Where should Testchar on ExampleRealm go next?", "at": 1.0},
        {"role": "assistant", "text": "Testchar can head to Example Depths.", "at": 2.0},
    ]}
    cfg = {"edition": "_forever_"}
    ctx = collect_behavioral_context(feature_area="chat", category="wrong_info", config=cfg,
                                     session_meta=meta, narrative={}, session_root=tmp_path / "s",
                                     now=10.0, install_roots=roots)
    text = str(ctx)
    assert "Testchar" not in text and "ExampleRealm" not in text
    assert "[redacted]" in ctx["recent_turns"][0]["excerpt"]

    record = submit_feedback("Testchar on ExampleRealm got a wrong answer", feature_area="chat",
                             category="wrong_info", config=cfg, session_meta=meta, narrative={},
                             session_root=tmp_path / "s", feedback_root=tmp_path / "fb",
                             config_path=tmp_path / "cfg.json", install_roots=roots, now=10.0)
    stored = str(FeedbackStore(tmp_path / "fb").list())
    assert "Testchar" not in str(record) and "Testchar" not in stored
    assert "ExampleRealm" not in str(record) and "ExampleRealm" not in stored


def test_chat_excerpts_are_left_out_when_no_install_is_found(tmp_path):
    from wow_helper.feedback import collect_behavioral_context

    meta = {"transcript": [
        {"role": "user", "text": "Where should Testchar go?", "at": 1.0},
        {"role": "assistant", "text": "Testchar can head north.", "at": 2.0},
    ]}
    ctx = collect_behavioral_context(feature_area="chat", category="wrong_info", config={"edition": "_forever_"},
                                     session_meta=meta, narrative={}, session_root=tmp_path / "s",
                                     now=10.0, install_roots=[tmp_path / "missing"])
    assert ctx["recent_turns"]
    assert all("excerpt" not in turn and turn["excerpt_omitted"] for turn in ctx["recent_turns"])
    assert "Testchar" not in str(ctx)


def test_format_markdown_report_removes_the_players_names():
    record = {"local_id": "draft", "category": "bug", "feature_area": "chat",
              "message": "Testchar on ExampleRealm saw a wrong reply",
              "behavioral": {"note": "Testchar asked about ExampleRealm"}}
    report = format_markdown_report(record, identity_terms=("Testchar", "ExampleRealm"))
    assert "Testchar" not in report and "ExampleRealm" not in report
    assert "[redacted] on [redacted] saw a wrong reply" in report


def test_dialog_copies_a_clean_draft_and_keeps_text_typed_while_sending(desktop, tmp_path, monkeypatch):
    import threading
    import wow_helper.feedback as feedback_mod

    monkeypatch.setattr(feedback_mod, "local_identity_terms",
                        lambda install_roots=None, *, narrative=None: ("Testchar", "ExampleRealm"))
    tk, parent = desktop
    release = threading.Event()
    sent_payloads = []

    def gated_transport(method, url, headers, body, timeout):
        release.wait(5)
        sent_payloads.append(json.loads(body.decode("utf-8")))
        return 201, {"content-type": "application/json"}, json.dumps({"ok": True, "id": "fb_ui_43", "status": "new"}).encode("utf-8")

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        api_transport=gated_transport,
        runner=RecordingRunner(),
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "fb-ui2.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        api_cfg = default_api_config("gateway")
        api_cfg["base_url"] = SYNTH_GW_URL
        api_cfg["privacy_acknowledged"] = True
        win.engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_API_KEY)
        _pump(win, steps=6)
        win.send_text("/feedback")
        _pump(win, steps=8)
        dlg = manager._feedback_dialog

        # Copy Clean Report drops the player's names from the draft message.
        dlg.message_text.insert("1.0", "Testchar on ExampleRealm lost the quest card")
        dlg.copy_current_report()
        clip = dlg.root.clipboard_get()
        assert "Testchar" not in clip and "ExampleRealm" not in clip
        assert "lost the quest card" in clip

        # Text typed while the send is pending survives the send's completion.
        dlg.submit_now()
        dlg.root.update()
        dlg.message_text.delete("1.0", "end")
        dlg.message_text.insert("1.0", "A second report I am still writing")
        release.set()
        for _ in range(60):
            dlg.root.update()
            win._tick()
            if sent_payloads and not dlg._busy:
                break
            time.sleep(0.03)
        assert len(sent_payloads) == 1
        assert "Testchar" not in json.dumps(sent_payloads[0])
        assert dlg.message_text.get("1.0", "end-1c").strip() == "A second report I am still writing"
    finally:
        release.set()
        manager.close()


@pytest.mark.parametrize("raw, expected", [
    ("D:" + "\\Games\\WoW\\Errors\\failure.txt crashed", "[path] crashed"),
    ("\\\\" + "EXAMPLE-PC\\Share Name\\addon.txt", "[path]"),
    ("\\\\" + "?\\C:\\Games\\x.log", "[path]"),
    ("C:" + "/Program Files (x86)/World of Warcraft/_forever_ broke", "[path] broke"),
    ("C:" + "\\Users\\Example User\\Desktop\\x.txt is mine", "[path] is mine"),
    ("(see C:" + "\\temp\\x.log)", "(see [path])"),
    ("/d" + "/Games/WoW/x.txt", "[path]"),
    ("file C:" + "\\x.txt and later I typed /way 1 2", "file [path] and later I typed /way 1 2"),
    ("ratio 3:4 at 10:30", "ratio 3:4 at 10:30"),
    ("/w Friend hi and /way 45.2 60.1", "/w Friend hi and /way 45.2 60.1"),
    ("see https://example.com/a/b", "see https://example.com/a/b"),
])
def test_any_local_path_form_is_scrubbed(raw, expected):
    assert sanitize_feedback_text(raw) == expected


def test_review_high11_and_low16_feedback_fail_closed_two_char_and_sponsored_gate(tmp_path, monkeypatch):
    """High #11 & Low #16 regressions:
    - local_identity_terms fails closed (returns None) on directory enumeration OSError.
    - 2-character synthetic character names are redacted as whole words without corrupting longer words.
    - can_upload_to_gateway requires access_mode == 'sponsored' (never uploads in BYOS/BYOK with stale preset/key).
    - submit_feedback forwards omitted_voice_cards into behavioral context."""
    from wow_helper import feedback as fb_mod
    from wow_helper.feedback import can_upload_to_gateway, local_identity_terms

    # 1. Fail-closed on OSError during WTF/Account enumeration
    wow_root = tmp_path / "WoW"
    acct_dir = wow_root / "_forever_" / "WTF" / "Account"
    char_dir = acct_dir / "000000000" / "ExampleRealm" / "Bo"
    char_dir.mkdir(parents=True)

    # Normal discovery finds 2-char name "Bo" and redacts it with word boundaries.
    terms = local_identity_terms([wow_root])
    assert terms is not None
    assert "Bo" in terms
    cleaned = sanitize_feedback_text("Bo pulled the Boss while reading a Book on ExampleRealm", extra_redact_terms=terms)
    assert "Bo pulled" not in cleaned
    assert "Boss" in cleaned and "Book" in cleaned
    assert "ExampleRealm" not in cleaned

    # OSError while listing WTF/Account fails closed -> returns None (omits excerpts).
    real_iterdir = Path.iterdir

    def flaky_iterdir(self):
        if self == acct_dir:
            raise PermissionError("synthetic permission denied")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", flaky_iterdir)
    assert local_identity_terms([wow_root]) is None
    monkeypatch.setattr(Path, "iterdir", real_iterdir)

    # 2. Gateway upload requires access_mode == "sponsored" even if stale preset=="gateway" + key exist.
    creds = CredentialStore(tmp_path / "creds.json")
    creds.save(SYNTH_API_KEY)
    stale_byos = {
        "access_mode": "byos",
        "api": {**default_api_config("gateway"), "base_url": SYNTH_GW_URL},
    }
    ok_byos, _ = can_upload_to_gateway(stale_byos, credential_store=creds)
    assert ok_byos is False
    stale_byok = {
        "access_mode": "byok",
        "api": {**default_api_config("gateway"), "base_url": SYNTH_GW_URL},
    }
    ok_byok, _ = can_upload_to_gateway(stale_byok, credential_store=creds)
    assert ok_byok is False
    ok_spon, _ = can_upload_to_gateway(
        {"access_mode": "sponsored", "api": {**default_api_config("gateway"), "base_url": SYNTH_GW_URL}},
        credential_store=creds,
    )
    assert ok_spon is True

    # 3. Low #16: submit_feedback forwards omitted_voice_cards into behavioral payload.
    rec = submit_feedback(
        "Voice scout card looked odd",
        feedback_root=tmp_path / "feedback",
        config={"access_mode": "byos", "api": default_api_config("gateway")},
        session_meta={"id": "sess-1", "edition": "_forever_", "transcript": []},
        install_roots=[wow_root],
        omitted_voice_cards=3,
    )
    assert rec["behavioral"]["voice_omitted"] == "3 voice-derived items omitted"
