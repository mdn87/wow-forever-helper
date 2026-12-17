"""Synthetic quest logs, CLI processes and HTTP responses only."""

import json
from pathlib import Path

import pytest
from PIL import Image

from wow_helper import active_engine, api_client, capabilities, quests
from wow_helper.play_guide import PlayGuide, SearchContext, dungeon_question, play_guidance


def guide(*entries, collapsed=False):
    parsed = {quests.VARIABLE: {
        "schema": quests.SCHEMA, "savedAt": 900, "mapID": 321,
        "player": {"zone": "Example Vale", "class": "Mage", "level": 20, "name": "Testchar"},
        "quests": dict(enumerate(entries, 1)), "collapsedHeaders": {1: "Elsewhere"} if collapsed else {},
    }}
    return PlayGuide.from_read("_forever_", parsed, quests.load(parsed), 999)


def test_pick_a_short_solo_task_then_an_alternative():
    snap = guide(
        {"title": "Distant reward", "complete": True, "header": "Far Valley"},
        {"title": "Group task", "group": 3}, {"title": "Too hard", "level": 23},
        {"title": "Restart", "failed": True},
        {"title": "Local task", "level": 20, "header": "Example Vale", "id": 444,
         "objectives": {1: {"text": "Gather bells", "have": 3, "need": 4}}},
        {"title": "Local reward", "complete": True, "header": "Example Vale"},
    )
    first, second, third = snap.choices()
    assert first.title == "Turn in Local reward"
    assert "Gather bells (3/4)" in second.detail and "quest 444" in second.question
    assert third.title == "Turn in Distant reward"
    assert snap.current("_forever_", 1000)
    assert not snap.current("_classic_era_", 1000)
    assert not snap.current("_forever_", 899)
    assert not snap.current("_forever_", 900 + quests.STALE_AFTER + 1)
    assert not guide({"title": "Group only", "group": 5}).choices()


def test_search_disambiguation_cannot_include_free_text_from_addon():
    task = {"title": "Never send this title", "id": 123}
    question = "Where can I finish this quest near me?"
    snap = guide(task)
    context = SearchContext.for_question(question, "_forever_", snap, 1000)
    assert context.query(question) == f"WoW Classic Forever map ID 321 quest ID 123 level 20 mage — {question}"
    assert context.query("  ") == ""
    for other in (guide(task, task), guide(task, collapsed=True)):
        assert SearchContext.for_question(question, "_forever_", other, 1000).quest_id is None
    assert SearchContext.for_question("Never send this title?", "_forever_", snap, 1000).quest_id == 123
    assert SearchContext.for_question("Where is a vendor?", "_forever_", snap, 1000) == SearchContext("_forever_")
    assert SearchContext.for_question(question, "_forever_", snap, 1900) == SearchContext("_forever_")
    assert SearchContext("Untrusted", -1, True, 600, "Testchar").query("Where?") == "WoW — Where?"


def test_prep_requests_only_a_short_role_specific_brief():
    for role, cue in (("Tank", "positioning"), ("Healer", "dispels"), ("Damage", "interrupts")):
        text = dungeon_question("Example Depths", role, "_forever_")
        assert all(t in text for t in (role, "Example Depths", "Classic Forever"))
        assert len(text) < 100
        assert all(t in play_guidance(text) for t in (cue, "90 words", "Dungeon Journal", "sources", "uncertainty"))
    assert "stopping point" in play_guidance("What do I do now?")
    assert play_guidance("Where is the vendor?") == ""
    for name, role in (("", "Tank"), ("x" * 91, "Tank"), ("Depths", "Your role")):
        with pytest.raises(ValueError):
            dungeon_question(name, role, "_forever_")


def test_map_search_uses_only_known_zone_labels_and_named_drop_questions():
    from dataclasses import replace

    local = replace(guide(), map_id=1429)
    question = "Where is the trainer near me?"
    context = SearchContext.for_question(question, "_forever_", local, 1000)
    assert context.query(question) == "WoW Classic Forever Elwynn Forest — " + question
    assert "Elwynn Forest" not in replace(context, edition="_retail_").query(question)
    assert "Forest" not in SearchContext.for_question("Where is a trainer?", "_forever_", local, 1000).query(question)
    assert not api_client._force_web_lookup_first("", None, question="Where does this drop?", has_image=True)
    assert api_client._force_web_lookup_first("", None, question="Where does Example Silk drop?", has_image=True)
    assert active_engine._cli_model("codex", "sonnet") == ""
    assert active_engine._cli_model("codex", "gpt-5.4") == "gpt-5.4"


@pytest.mark.parametrize("provider,missing", [
    ("claude", "--disable-slash-commands"), ("claude", "--setting-sources"),
    ("codex", "--ignore-user-config"), ("codex", "shell_tool"),
])
def test_older_cli_missing_any_lookup_guard_cannot_search(provider, missing):
    import subprocess

    outputs = {
        ("--help",): ("--no-session-persistence --setting-sources --disable-slash-commands --strict-mcp-config "
                      "--mcp-config --permission-mode --permission-prompts --tools --allowedTools "
                      "--search --disable --sandbox --ask-for-approval"),
        ("exec", "--help"): "--ignore-user-config --ephemeral --skip-git-repo-check",
        ("features", "list"): "shell_tool stable true\napps stable true\nmemories stable false",
    }
    version = "old"

    def fake(cmd, **kwargs):
        action = tuple(cmd[1:])
        result = version if action == ("--version",) else outputs[action]
        if version == "old":
            result = result.replace(missing, "")
        return subprocess.CompletedProcess(cmd, 0, stdout=result, stderr="")

    capabilities.clear_probe_cache()
    assert not capabilities.probe_text_lookup(provider, ["synthetic"], runner=fake)
    version = "new"
    assert capabilities.probe_text_lookup(provider, ["synthetic"], runner=fake)
    capabilities.clear_probe_cache()


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_two_distinct_cli_requests_with_snap(tmp_path, monkeypatch, provider):
    runner = active_engine.ActiveTurnRunner(tmp_path)
    monkeypatch.setattr(active_engine, "probe_text_lookup", lambda *a: True)
    monkeypatch.setattr(active_engine, "claude_command", lambda: ["claude"])
    monkeypatch.setattr(active_engine, "codex_executable", lambda: "codex")
    lookups, mains = [], []

    def fake_pipe(args, *, cwd, stdin_bytes, timeout, **kw):
        assert not list(Path(cwd).iterdir()) and timeout <= 60
        lookups.append((args, stdin_bytes.decode()))
        return 0, b'{"type":"result","result":"Check https://example.org/answer"}', b""

    def main(**kw):
        mains.append(kw)
        return {"text": "done"}

    monkeypatch.setattr(active_engine, "_run_bounded_pipe_process", fake_pipe)
    monkeypatch.setattr(runner.cli_runner, "run_turn", main)
    kwargs = dict(provider=provider, prompt="SYNTHETIC_PRIVATE_CONTEXT", native_id="prior",
                  mcp_spec={"command": "private_tool"}, image_path="private.jpg",
                  question="Where is the trainer?", search_context=SearchContext("_forever_"))
    assert runner.run_turn(**kwargs)["text"] == "done"
    args, text = lookups[0]
    assert "Classic Forever" in text and kwargs["question"] in text
    assert "private" not in (text + str(args)).casefold()
    assert not set(args).intersection({"--resume", "resume", "--image", "prior", "Read", "--conversation"})
    assert ("--no-session-persistence" if provider == "claude" else "--ephemeral") in args
    assert args[args.index("--model") + 1] == ("haiku" if provider == "claude" else "gpt-5.4-mini")
    if provider == "claude":
        assert args[args.index("--tools") + 1] == "WebSearch" and "--strict-mcp-config" in args
    else:
        assert {"--search", "--ignore-user-config", "shell_tool", "mcp_servers={}"}.issubset(args)
    assert "https://example.org/answer" in mains[0]["prompt"] and mains[0]["image_path"] == "private.jpg"
    for overrides in ({"question": ""}, {"question": "What is this icon?"}, {"question": "thanks"},
                      {"web_research": False}, {"voice_sensitive": True}, {"tier": "vision"}):
        runner.run_turn(**{**kwargs, **overrides})
    assert len(lookups) == 1
    checks = iter([True, True, False])
    with pytest.raises(api_client.APITurnCancelledError):
        runner.run_turn(**kwargs, pre_send_check=lambda: next(checks))
    assert len(lookups) == 2 and len(mains) == 7
    monkeypatch.setattr(active_engine, "_run_bounded_pipe_process", lambda *a, **k: (1, b"", b"private error"))
    runner.run_turn(**kwargs)
    assert "unverified" in mains[-1]["prompt"] and "private error" not in mains[-1]["prompt"]
    def result(text):
        return 0, json.dumps({"type": "result", "result": text}).encode(), b""

    monkeypatch.setattr(active_engine, "_run_bounded_pipe_process", lambda *a, **k: result("An uncited hint"))
    assert "unverified" in runner.run_turn(**kwargs)["lookup_notice"]
    assert "An uncited hint" in mains[-1]["prompt"]
    monkeypatch.setattr(active_engine, "_run_bounded_pipe_process",
                        lambda *a, **k: result("x" * 3200 + "\nhttps://example.org/source"))
    runner.run_turn(**kwargs)
    assert "https://example.org/source" in mains[-1]["prompt"]
    monkeypatch.setattr(active_engine, "probe_text_lookup", lambda *a: False)
    monkeypatch.setattr(active_engine, "_run_bounded_pipe_process", lambda *a, **k: pytest.fail("unsafe lookup"))
    assert "Update" in runner.run_turn(**kwargs)["lookup_notice"]


@pytest.mark.parametrize("voice", [False, True])
def test_openrouter_plugin_only_sees_isolated_scout_text(tmp_path, voice):
    img = tmp_path / "synthetic.jpg"
    Image.new("RGB", (80, 80), "blue").save(img)
    history = tmp_path / "history.json"
    history.write_text('{"messages":[{"role":"user","text":"OLD_PRIVATE_MESSAGE"}]}', encoding="utf-8")
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append(json.loads(payload))
        if len(calls) == 1:
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "example", "type": "function",
                 "function": {"name": "web_lookup", "arguments": '{"query":"PIXEL_MARKER"}'}}]}
        else:
            msg = {"role": "assistant", "content": "See https://example.org/answer"}
        return 200, {}, json.dumps({"choices": [{"message": msg}]}).encode()

    question = "Where is the trainer near me?"
    synthetic_credential = "synthetic-placeholder-000000000"
    api_client.DirectAPIRunner(transport=transport).run_api_turn(
        api_config={"preset": "openrouter"}, api_key=synthetic_credential, image_path=img,
        question=question, prompt="PRIVATE_PROMPT", history_path=history, web_research=True,
        voice_sensitive=voice, search_context=SearchContext("_forever_", 321),
    )
    first, scout, final = calls
    assert "plugins" not in first and "plugins" not in final
    assert "image_url" in str(first) and first["tool_choice"]["function"]["name"] == "web_lookup"
    assert scout["plugins"][0]["id"] == "web" and len(scout["messages"]) == 2
    assert not any(t in str(scout) for t in ("image_url", "PRIVATE", "PIXEL_MARKER", "base64"))
    assert question in str(scout) and ("map ID 321" in str(scout)) == (not voice)
    saved = json.loads(history.read_text(encoding="utf-8"))["messages"]
    assert saved[-2]["text"].endswith(question) and "map ID" not in saved[-2]["text"]


def test_mask_defaults_and_invalid_masks_never_produce_an_empty_configuration(tmp_path, monkeypatch):
    from wow_helper.active_state import DEFAULT_CHAT_MASK, default_active_config, normalize_active_config

    assert default_active_config()["privacy_masks"] == [list(DEFAULT_CHAT_MASK)]
    for masks in ([], [["bad"]], [[0, 0, 0, 0]]):
        assert normalize_active_config({"version": 1, "privacy_masks": masks})["privacy_masks"] == [
            list(DEFAULT_CHAT_MASK)]
    broken = tmp_path / "bad-image.jpg"
    broken.write_bytes(b"Synthetic undecodable preview")
    monkeypatch.setattr(active_engine, "capture_game", lambda *a, **kw: broken.name)
    monkeypatch.setattr(active_engine, "saved_image", lambda *a: broken)
    with pytest.raises(OSError):
        active_engine._default_capture_image(tmp_path, "_forever_", masks=[list(DEFAULT_CHAT_MASK)])
    assert not broken.exists()


def test_play_panel_retains_draft_and_staged_frame_across_both_actions(desktop, tmp_path):
    from test_composer_ui import Clock, _manager, _pump, _wait
    from test_snap_and_sensitive_turns import RecordingRunner

    tk, parent = desktop
    clock, runner = Clock(1000), RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner, clock=clock)
    win = manager.window

    def wait_for_reply(count):
        # The fake runner records a call before the engine saves the reply. Tk may
        # still be showing the previous idle state until it drains the busy events.
        _wait(win, lambda: len(runner.calls) == count and not win.engine._main_inflight and not win._main_busy)

    try:
        _pump(win)
        win.engine.capture_fn = lambda flavor: Image.new("RGB", (160, 90), "white")
        win.engine.set_snap_on_send(True)
        win.engine.stage_snap_async()
        _wait(win, lambda: win.engine.snap_stage.current() is not None)
        staged = win.engine.snap_stage.current().path
        with Image.open(staged) as img:
            assert max(img.convert("RGB").getpixel((5, 80))) < 55
        win._set_editor_text("Unsent example")
        win.engine.play_guide = guide(
            {"title": "Example bells", "header": "Example Vale", "id": 123},
            {"title": "Another task", "header": "Example Vale", "id": 124},
        )
        assert "map ID 321" in win.engine.lookup_preview("Which trainers are near me?")
        assert "No separate" in win.engine.lookup_preview("What is this icon?")
        win.next_button.invoke()
        _pump(win)
        assert "Example bells" in win.play.title.cget("text")
        win.play.another.invoke()
        assert "Another task" in win.play.title.cget("text")
        assert runner.calls == [] and not win.engine.armed
        win.play.ask.invoke()
        wait_for_reply(1)
        assert "Another task" in runner.calls[0]["prompt"]
        win.prep_button.invoke()
        win.play.ask.invoke()
        assert len(runner.calls) == 1 and "pick your role" in win.play.detail.cget("text")
        win.play.name.set("Example Depths")
        win.play.role.set("Healer")
        win.play.roles.event_generate("<<ComboboxSelected>>")
        assert "mana" in win.play.detail.cget("text")
        win.play.ask.invoke()
        wait_for_reply(2)
        assert "Example Depths" in runner.calls[1]["prompt"] and "dispels" in runner.calls[1]["prompt"]
        assert all(call["image_path"] is None for call in runner.calls)
        assert staged.is_file() and win.editor.get("1.0", "end-1c") == "Unsent example"
        assert not win.play.mode
        win.next_button.invoke()
        clock.now = 2000
        win.play.refresh()
        assert "Refresh" in win.play.title.cget("text")
        win.play.ask.invoke()
        assert len(runner.calls) == 2
        win.play.location.insert(0, "Level 12, Example Vale")
        win.play.restyle()
        win.play.ask.invoke()
        wait_for_reply(3)
        assert "Example Vale" in runner.calls[-1]["prompt"] and "15 minutes" in runner.calls[-1]["prompt"]
        assert runner.calls[-1]["image_path"] is None and staged.is_file()
        win.set_advanced_mode(True)
        _pump(win)
        assert win.play.mode is None and win.play.name.get() == ""
        assert win.gear_button.winfo_manager() and not win.prep_button.winfo_manager()
    finally:
        manager.close()


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_snap_on_send_to_isolated_cli_and_back(tmp_path, monkeypatch, provider):
    """Exercise the actual composer, capture, search and dispatch without a provider account."""
    from test_snap_and_sensitive_turns import _make_engine, _wait_idle, ORIGIN_COMPOSER

    runner = active_engine.ActiveTurnRunner(tmp_path / "work")
    queries, turns = [], []

    def search(which, model, query, timeout, check):
        assert check()
        queries.append((which, query))
        return "Synthetic evidence https://example.org/quest"

    def answer(**kw):
        assert kw["sensitive"] and Path(kw["image_path"]).is_file()
        turns.append(kw)
        return {"text": "Synthetic reply", "native_id": None, "structured": None}

    monkeypatch.setattr(runner.cli_runner, "lookup_text", search)
    monkeypatch.setattr(runner.cli_runner, "run_turn", answer)
    engine = _make_engine(tmp_path, runner=runner, clock=lambda: 1000)
    try:
        engine.config["provider"] = provider
        engine.set_snap_on_send(True)
        engine.play_guide = guide({"title": "Hidden synthetic title", "id": 123})
        question = "Where can I turn in this quest near me?"
        assert engine.submit_turn(question, origin=ORIGIN_COMPOSER)
        _wait_idle(engine)
        assert len(queries) == len(turns) == 1
        assert queries == [(provider, "WoW Classic Forever map ID 321 quest ID 123 level 20 mage — " + question)]
        assert "https://example.org/quest" in turns[0]["prompt"]
        assert not Path(turns[0]["image_path"]).exists()
        assert engine.submit_turn("What is this icon?", origin=ORIGIN_COMPOSER)
        _wait_idle(engine)
        assert len(queries) == 1 and len(turns) == 2
        assert turns[1]["web_research"] is False
        assert not Path(turns[1]["image_path"]).exists()
    finally:
        engine.close()


def test_play_panel_ranked_picks_preserve_identity_on_refresh_and_fit_both_themes(desktop, tmp_path):
    from test_composer_ui import Clock, _manager, _pump
    from test_snap_and_sensitive_turns import RecordingRunner
    from wow_helper.active_state import ACTIVE_MINIMUM

    tk, parent = desktop
    clock, runner = Clock(1060), RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner, clock=clock)
    win = manager.window
    base = (
        {"title": "Lanterns on the Ridge", "complete": True, "header": "Example Vale", "id": 1001, "level": 19},
        {
            "title": "Bells of Westwatch", "header": "Example Vale", "id": 1002, "level": 20, "distance": 120,
            "objectives": {1: {"text": "Gather copper bells", "have": 3, "need": 4}},
        },
        {
            "title": "Road Patrol", "header": "Example Vale", "id": 1003, "level": 20, "distance": 260,
            "objectives": {1: {"text": "Inspect mileposts", "have": 1, "need": 5}},
        },
        {"title": "Parcel for Far Ridge", "complete": True, "header": "Far Ridge", "id": 1004, "level": 18},
        {"title": "Timber Stockpile", "header": "Far Ridge", "id": 1005, "level": 19},
    )
    inserted = (
        {"title": "Emergency Signal Fire", "complete": True, "header": "Example Vale", "id": 1000, "level": 20},
        *base,
    )
    try:
        _pump(win)
        win.engine.play_guide = guide(*base)
        choices = win.engine.play_guide.choices()
        assert choices[0].key == "id:1001" and choices[0].action == "turn_in" and choices[0].local is True
        assert choices[1].key == "id:1002" and choices[1].progress == "75%" and choices[1].distance == 120
        assert choices[3].local is False and choices[3].zone == "Far Ridge"

        win.next_button.invoke()
        _pump(win)
        assert len(win.play._pick_rows) == 4
        assert "1 of 5 solo picks" in win.play.meta_label.cget("text")

        # Select pick #2 ("Bells of Westwatch") directly via ranked picker row, then refresh with an insertion above it.
        win.play._select_index(1, focus_row=True)
        assert "Bells of Westwatch" in win.play.title.cget("text")
        assert win.play._index == 1

        win.engine.play_guide = guide(*inserted)
        win.play.refresh()
        _pump(win)
        assert win.play._index == 2
        assert "Bells of Westwatch" in win.play.title.cget("text")
        assert "3 of 6 solo picks" in win.play.meta_label.cget("text")

        # Stepping past row 4 slides the 4-row window smoothly.
        win.play._step(3, focus_row=True)
        assert win.play._index == 5
        assert "Timber Stockpile" in win.play.title.cget("text")
        assert "3–6 of 6" in win.play.picks_more.cget("text")

        # Live theme switch (Classic -> Modern -> Classic) and minimum-size layout stay intact with no clipped buttons.
        win.root.geometry(f"{ACTIVE_MINIMUM[0]}x{ACTIVE_MINIMUM[1]}+10+10")
        for theme_name in ("modern", "classic"):
            manager.preview_interface({"theme": theme_name})
            win.play.restyle()
            win.root.update_idletasks()
            win.root.update()
            panel_right = win.play.frame.winfo_rootx() + win.play.frame.winfo_width()
            for btn in (win.play.ask, win.play.another):
                assert btn.winfo_width() >= btn.winfo_reqwidth() - 2
                assert btn.winfo_rootx() + btn.winfo_width() <= panel_right + 2

        # When the selected quest is turned in (disappears from the snapshot), selection falls back cleanly to rank 0.
        win.engine.play_guide = guide(base[0], base[2])
        win.play.refresh()
        assert win.play._index == 0
        assert "Lanterns on the Ridge" in win.play.title.cget("text")
        assert len(win.play._pick_rows) == 2

        # Escape closes the panel cleanly without sending any request.
        win.play._on_escape()
        assert win.play.mode is None and runner.calls == []
    finally:
        manager.close()
