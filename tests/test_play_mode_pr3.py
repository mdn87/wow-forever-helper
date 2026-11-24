"""Synthetic isolated-desktop tests for Play mode Slice 3 (Ask, auto-pick provider icon, Next up Ask, UsageDialog)."""

import json
from pathlib import Path

import pytest

from test_workspace import CreatingService, SESSIONS, manager_factory, settle  # noqa: F401
from wow_helper.chat import ChatError, Message
from wow_helper.play_window import _display_user_message
from wow_helper.provider_usage import AccountUsage, BillingConsent, UsageDecision


def test_play_ask_auto_picks_provider_creates_session_and_hides_dev_plumbing(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "ask" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["claude"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    # Auto-picked Claude (only installed CLI) and displays compact icon without Dev pickers/plumbing.
    assert view.active_provider == "claude"
    assert view.provider_icon.provider == "claude"
    assert view.provider_icon.can_switch is False
    assert not view.selector.winfo_manager()
    assert not view.subtitle_label.winfo_manager()
    assert not view.draft_anchor.winfo_manager()
    assert view.provider_icon.canvas.winfo_manager()

    # Typing and pressing Send auto-creates one managed Claude conversation and sends once.
    view.editor.insert("1.0", "Where is the nearest flight master?")
    view.send()
    settle(view)
    assert len(view.service.created) == 1
    created_sess, _opts = view.service.created[0]
    assert created_sess.provider == "claude"
    assert len(view.service.sent) == 1
    assert view.service.sent[0] == (created_sess.key, "Where is the nearest flight master?")
    assert view.editor.get("1.0", "end-1c") == ""

    # Follow-up reuses the exact same rolling conversation (no second session created).
    view.editor.insert("1.0", "And what level do I learn riding?")
    view.send()
    settle(view)
    assert len(view.service.created) == 1
    assert len(view.service.sent) == 2
    assert view.service.sent[1][0] == created_sess.key

    # Restart restores session & transcript without replaying any messages.
    assert manager.save_layout()
    manager.close()
    restored = manager_factory(
        path=tmp_path / "ask" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["claude"],
    )
    rview = restored.windows[0].view
    settle(rview)
    assert rview.service.sent == []
    assert rview.service.created == []
    restored.close()


def test_play_provider_icon_cycles_when_both_installed_and_handles_none_installed(manager_factory, tmp_path):
    # Both Codex and Claude installed -> auto-picks Codex, clicking icon switches to Claude.
    manager = manager_factory(
        path=tmp_path / "both" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex", "claude"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)
    assert view.active_provider == "codex"
    assert view.provider_icon.can_switch is True
    assert "Codex" in view.provider_icon.tooltip_text()
    view.cycle_provider()
    assert view.active_provider == "claude"
    assert pwin.preferred_provider == "claude"
    assert "Claude" in view.provider_icon.tooltip_text()
    manager.close()

    # Neither CLI installed -> Send keeps draft intact and refuses cleanly without opening Dev picker.
    manager2 = manager_factory(
        path=tmp_path / "none" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: [],
    )
    view2 = manager2.windows[0].view
    settle(view2)
    assert view2.active_provider is None
    assert view2.provider_icon.provider is None
    view2.editor.insert("1.0", "Keep my unsent question")
    view2.send()
    settle(view2)
    assert view2.service.sent == []
    assert view2.service.created == []
    assert view2._picker is None
    assert view2.editor.get("1.0", "end-1c") == "Keep my unsent question"
    assert "no ai provider" in view2.status.get().lower()
    manager2.close()


def test_next_up_ask_how_why_and_gear_ask_preserve_composer_draft_and_attach_context(manager_factory, tmp_path):
    manager = manager_factory(
        path=tmp_path / "nextup" / "windows.json",
        service=CreatingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)

    # Put an unsent draft in the composer before clicking Next up Ask how / Ask why / Gear Ask.
    view.editor.insert("1.0", "My unrelated unsent draft")
    pwin.ask_next_how()
    settle(view)
    assert len(view.service.sent) == 1
    assert "Synthetic Delivery" in view.service.sent[0][1]
    assert view.editor.get("1.0", "end-1c") == "My unrelated unsent draft"
    # Prepared bundle holds structured quest_context.
    bundles = sorted((tmp_path / "activities" / "prepared").glob("*.json"))
    assert len(bundles) == 1
    packet = json.loads(bundles[0].read_text(encoding="utf-8"))
    assert packet["reports"]["quest_context"]["data"]["quest"]["title"] == "Synthetic Delivery"
    assert packet["edition"] == "Classic Forever"

    # Display helper strips internal bundle path boilerplate for readable Play transcript.
    clean = _display_user_message(view.service.sent[0][1])
    assert "Read the local preparation bundle" not in clean
    assert "Synthetic Delivery" in clean

    # Ask why & Ask about my gear also preserve the unsent composer draft.
    pwin.ask_next_why()
    settle(view)
    pwin.ask_about_gear()
    settle(view)
    assert len(view.service.sent) == 3
    assert view.editor.get("1.0", "end-1c") == "My unrelated unsent draft"

    # Start fresh conversation clears session binding without touching draft or sending anything.
    pwin.start_fresh_conversation()
    assert view.selected is None and view.desired_key is None
    assert len(view.service.sent) == 3
    manager.close()


def test_play_mode_preserves_usage_dialog_consent_gate(manager_factory, tmp_path):
    import time

    class PausingService(CreatingService):
        def __init__(self):
            super().__init__()
            self.paused_once = False

        def send_reviewed(self, session, body, request_id, choice, **kwargs):
            if not self.paused_once and not kwargs.get("billing_consent"):
                self.paused_once = True
                usage = AccountUsage(
                    account="acct", checked=time.time(), ordinary=False, extras=True, hard_stop=False,
                )
                consent = BillingConsent.for_request("acct", request_id, choice, None, body)
                raise UsageDecision(usage, consent)
            return self.send(session, body, request_id)

    manager = manager_factory(
        path=tmp_path / "usage" / "windows.json",
        service=PausingService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    view = manager.windows[0].view
    settle(view)
    view.editor.insert("1.0", "Check rate limit gate")
    view.send()
    settle(view)
    assert view._usage_dialog is not None
    assert view.service.sent == []
    # Keep draft closes cleanly without sending and preserves composer text.
    view._usage_dialog.close()
    assert view._usage_dialog is None
    assert view.service.sent == []
    assert view.editor.get("1.0", "end-1c") == "Check rate limit gate"
    manager.close()
