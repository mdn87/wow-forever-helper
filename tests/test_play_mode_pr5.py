"""Synthetic isolated-desktop tests for Play mode Slice 5 (Actions dialogs, First-run onboarding, Auto-refresh)."""

import json
import os
from pathlib import Path
import time

from PIL import Image

from test_workspace import CreatingService, manager_factory, settle  # noqa: F401
from wow_helper import wtf
from wow_helper.activities import ActivityService
from wow_helper.chat import Message
from wow_helper.screen_capture import import_image

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def _make_synthetic_png(path):
    img = Image.new("RGB", (120, 80), (40, 60, 90))
    img.save(path, format="PNG")
    return path


def _button_texts(root):
    texts = []
    stack = [root]
    while stack:
        w = stack.pop()
        try:
            cls = w.winfo_class()
            if cls in ("TButton", "Button"):
                texts.append(w.cget("text"))
        except Exception:
            pass
        stack.extend(w.winfo_children())
    return texts


def test_play_actions_screen_adviser_journal_fight_and_gear_dialogs(manager_factory, tmp_path):
    class PlayTestService(CreatingService):
        agents = None

    manager = manager_factory(
        path=tmp_path / "actions" / "windows.json",
        service=PlayTestService,
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    view = pwin.view
    settle(view)
    assert len(manager.windows) == 1

    # 1. Screen adviser dialog: capture synthetic image, prepare review, Send creates session and sends once.
    sample_png = _make_synthetic_png(tmp_path / "sample.png")

    def fake_capture(storage, _flavor):
        return import_image(storage, sample_png)

    screen = view.show_screen_adviser(capture_fn=fake_capture)
    assert len(manager.windows) == 1  # No extra Dev workspace window opened
    assert str(screen.send_button.cget("state")) == "disabled"
    screen.capture()
    settle(view)
    assert screen.image_name is not None
    assert str(screen.edit_button.cget("state")) == "normal"
    screen.prepare()
    assert screen.packet is not None
    assert str(screen.send_button.cget("state")) == "normal"
    assert view.service.sent == []  # Prepare never sends
    screen.send()
    settle(view)
    assert len(view.service.sent) == 1
    assert str(screen.send_button.cget("state")) == "disabled"  # No duplicate send
    screen.close()

    # 2. Journal & bookmarks sheet: add local note, copy last reply, Goals/Resume hides Dev Tool access & Pin card.
    view._show([Message("a1", "assistant", "Synthetic advice: train First Aid.", 1.0)])
    sheet = view.show_journal_sheet()
    assert len(manager.windows) == 1
    sheet.copy_last_reply()
    assert "Synthetic advice: train First Aid." in sheet.note_box.get("1.0", "end-1c")
    sheet.add_note()
    assert "Synthetic advice: train First Aid." in sheet.entries_text.get("1.0", "end-1c")
    assert len(view.service.sent) == 1  # Adding local note sends nothing

    # Summarize in Ask requires explicit Prepare then Send.
    sheet.prepare_summary()
    assert sheet.packet is not None
    assert len(view.service.sent) == 1
    sheet.send_summary()
    settle(view)
    assert len(view.service.sent) == 2

    # ResumeDialog opened from Play mode hides Dev-only Tool access & Pin card buttons.
    view.resume_session()
    assert view._resume_dialog is not None
    labels = _button_texts(view._resume_dialog.root)
    assert "Tool access…" not in labels
    assert "Pin card…" not in labels
    view._resume_dialog.close()
    sheet.close()

    # 3. Fight question dialog opens cleanly and requires Prepare review -> Send.
    view.show_fight_question()
    fight = view._notebooks["fight"]
    fight.editors["question"].insert("1.0", "Why did the pull go sideways?")
    fight.prepare()
    assert str(fight.send_button.cget("state")) == "normal"
    assert len(view.service.sent) == 2
    fight.send()
    settle(view)
    assert len(view.service.sent) == 3
    fight.close()

    # 4. Gear compare dialog opens as a dialog inside Play mode without creating a second window.
    view.show_live_gear()
    assert view._gear_dialog is not None
    assert len(manager.windows) == 1
    view._gear_dialog.close()
    manager.close()


def test_first_run_onboarding_install_check_and_skip(manager_factory, tmp_path, monkeypatch):
    # Create an empty synthetic WoW Classic Forever folder (no addon, no SavedVariables yet).
    wow_root = tmp_path / "WoW"
    (wow_root / "_classic_era_" / "WTF").mkdir(parents=True)
    (wow_root / "_forever_" / "WTF").mkdir(parents=True)
    settings_path = tmp_path / "first_run_settings.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))
    monkeypatch.setattr(wtf, "roots", lambda configured=None: [wow_root])

    manager = manager_factory(
        path=tmp_path / "firstrun" / "windows.json",
        service=CreatingService,
        activity=lambda: ActivityService(tmp_path / "activities", settings=settings_path),
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    pwin._roots_fn = lambda configured=None: [wow_root]
    view = pwin.view
    settle(view)

    # Onboarding card appears automatically when no snapshot exists; Ask composer stays usable.
    assert pwin.onboarding_card.winfo_manager()
    assert "Not installed" in pwin.onboarding_status_var.get()
    assert "Classic Forever" in pwin.onboarding_status_var.get()
    assert "_forever_" not in pwin.onboarding_status_var.get()

    # Step 2: Explicit Install addon copies addon into synthetic WoW folder.
    pwin.onboarding_install_addon()
    settle(view)
    toc = wow_root / "_forever_" / "Interface" / "AddOns" / wtf.ADDON / f"{wtf.ADDON}.toc"
    assert toc.is_file()
    assert "Installed" in pwin.onboarding_status_var.get()
    assert "/reload" in pwin.onboarding_result_var.get()

    # Step 4 (before /reload): Check snapshot reports missing snapshot cleanly.
    pwin.onboarding_check_snapshot()
    settle(view)
    assert pwin.onboarding_card.winfo_manager()
    assert "no saved snapshot" in pwin.onboarding_result_var.get().lower()

    # Simulate player enabling addon + running /reload -> SavedVariables appears.
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    sv_file = sv_dir / "WoWCompanion.lua"
    sv_file.write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")

    # Step 4 (after /reload): Check snapshot confirms snapshot and collapses onboarding card!
    pwin.onboarding_check_snapshot()
    settle(view)
    assert not pwin.onboarding_card.winfo_manager()
    assert "Synthetic Delivery" in pwin.next_title_var.get()
    assert view.service.sent == []  # Zero agent sends during onboarding
    manager.close()


def test_first_run_skip_persists_and_keeps_ask_usable(manager_factory, tmp_path, monkeypatch):
    wow_root = tmp_path / "EmptyWoW"
    (wow_root / "_forever_" / "WTF").mkdir(parents=True)
    settings_path = tmp_path / "skip_settings.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))
    monkeypatch.setattr(wtf, "roots", lambda configured=None: [wow_root])

    manager = manager_factory(
        path=tmp_path / "skip" / "windows.json",
        service=CreatingService,
        activity=lambda: ActivityService(tmp_path / "activities", settings=settings_path),
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    pwin._roots_fn = lambda configured=None: [wow_root]
    view = pwin.view
    settle(view)
    assert pwin.onboarding_card.winfo_manager()

    pwin.dismiss_onboarding()
    assert not pwin.onboarding_card.winfo_manager()
    assert pwin.onboarding_dismissed is True

    # Ask works even without any WoW snapshot.
    view.editor.insert("1.0", "Which professions are best for leveling?")
    view.send()
    settle(view)
    assert len(view.service.sent) == 1
    assert manager.save_layout()
    saved = json.loads((tmp_path / "skip" / "play.json").read_text(encoding="utf-8"))
    assert saved["onboarding_dismissed"] is True
    manager.close()


def test_auto_refresh_updates_next_up_read_only_when_savedvariables_changes(manager_factory, tmp_path, monkeypatch):
    wow_root = tmp_path / "AutoWoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    sv_file = sv_dir / "WoWCompanion.lua"
    base_lua = FIXTURE_LUA.read_text(encoding="utf-8")
    sv_file.write_text(base_lua, encoding="utf-8")
    settings_path = tmp_path / "auto_settings.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))
    monkeypatch.setattr(wtf, "roots", lambda configured=None: [wow_root])

    manager = manager_factory(
        path=tmp_path / "auto" / "windows.json",
        service=CreatingService,
        activity=lambda: ActivityService(tmp_path / "activities", settings=settings_path),
        ui_mode="play",
        provider_probe=lambda: ["codex"],
    )
    pwin = manager.windows[0]
    pwin._roots_fn = lambda configured=None: [wow_root]
    view = pwin.view
    settle(view)
    assert "Synthetic Delivery" in pwin.next_title_var.get()

    # Update WoWCompanion.lua (simulating /reload after turning in Synthetic Delivery and picking up Synthetic Beacon).
    updated_lua = base_lua.replace("Synthetic Delivery", "Synthetic Beacon")
    sv_file.write_text(updated_lua, encoding="utf-8")
    future = time.time() + 5
    os.utime(sv_file, (future, future))

    # Poll detects the changed file mtime/size and refreshes locally without sending anything to any agent!
    assert pwin.poll_snapshot_change() is True
    settle(view)
    assert "Synthetic Beacon" in pwin.next_title_var.get()
    assert view.service.sent == []
    assert view.service.created == []

    # When auto_refresh is toggled off, polling does nothing until manual Refresh.
    pwin.auto_refresh.set(False)
    sv_file.write_text(base_lua.replace("Synthetic Delivery", "Synthetic Manual Only"), encoding="utf-8")
    os.utime(sv_file, (future + 10, future + 10))
    assert pwin.poll_snapshot_change() is False
    settle(view)
    assert "Synthetic Beacon" in pwin.next_title_var.get()
    pwin.refresh_snapshot()
    settle(view)
    assert "Synthetic Manual Only" in pwin.next_title_var.get()
    assert view.service.sent == []
    manager.close()
