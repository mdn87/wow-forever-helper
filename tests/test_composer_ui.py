"""Synthetic isolated-desktop tests for the chat composer wiring in the Active window.

Covers the nothing-lost composer (refused send, failed-turn Retry, saved draft, Up-arrow recall),
the waiting and arrival feedback (elapsed time, passive unread caption) and the starter chips
of an empty chat. Every path, name and reply here is made up.
"""

import json
from pathlib import Path
import threading
import time

import pytest

from wow_helper import active_window, composer_state, starters
from wow_helper.active_window import (
    COPY_FAILED, LINK_FAILED, REJECTED_DROPPED, REJECTED_KEPT, RETRY_WAIT, SIMPLE_DRAFT_KEY,
    ActiveCompanionManager,
)
from wow_helper.chat import ChatError

FIXTURE_LUA = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"
BUSY = "Companion is replying…"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class ScriptedRunner:
    """Replies at once unless `gate` is set; each queued failure makes one turn raise ChatError."""

    supports_extended_turn = True

    def __init__(self):
        self.calls = []
        self.gate = None
        self.failures = []

    def run_turn(self, **kwargs):
        self.calls.append(kwargs.get("prompt", ""))
        if self.gate is not None:
            assert self.gate.wait(5), "the test never released the turn"
        if self.failures:
            raise ChatError(self.failures.pop(0))
        return {"native_id": "00000000-0000-0000-0000-000000000000",
                "text": f"Synthetic reply {len(self.calls)}.", "structured": None}


def _wow_root(tmp_path):
    root = tmp_path / "WoW"
    saved = root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    saved.mkdir(parents=True, exist_ok=True)
    (saved / "WoWCompanion.lua").write_text(FIXTURE_LUA.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def _manager(tk, parent, tmp_path, runner=None, *, simple=False, clock=None, roots=(), run_kickoff=False):
    root = tk.Toplevel(parent)
    root.withdraw()
    extra = {"clock": clock} if clock is not None else {}
    return ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner or ScriptedRunner(),
        roots_fn=lambda _c=None: list(roots),
        lock_path=tmp_path / "composer.lock",
        force_simple=simple,
        run_kickoff=run_kickoff,
        **extra,
    )


def _pump(win, *, steps=8, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def _wait(win, done, *, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not done():
        assert time.monotonic() < deadline, "the window never reached the expected state"
        _pump(win, steps=1)


def _idle(win):
    _wait(win, lambda: not win.engine._main_inflight)
    _pump(win, steps=4)


def _key(win, *sequences):
    win.editor.focus_force()
    win.root.update()
    for sequence in sequences:
        win.editor.event_generate(sequence)
        win.root.update()


def _enter(win):
    _key(win, "<Return>", "<KeyRelease-Return>")


def _box(win):
    return win.editor.get("1.0", "end-1c")


def _type(win, text):
    win.editor.delete("1.0", "end")
    win.editor.insert("1.0", text)
    win.editor.mark_set("insert", "end-1c")
    win._resize_editor()


def _shown(win):
    return win.transcript.get("1.0", "end-1c")


def _stored(tmp_path):
    path = tmp_path / "sessions" / "composer.json"
    return json.loads(path.read_text(encoding="utf-8"))["drafts"] if path.is_file() else {}


def _chips(win):
    bar = win.starter_bar
    return [] if bar is None else [child for child in bar.winfo_children() if child.winfo_class() == "TButton"]


def _chip_labels(win):
    return [str(chip.cget("text")) for chip in _chips(win)]


# -- Nothing-lost composer -------------------------------------------------------------------------

def test_enter_while_busy_keeps_the_draft_and_leaves_one_question_card(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    runner.gate = threading.Event()
    manager = _manager(tk, parent, tmp_path, runner, clock=Clock())
    win = manager.window
    try:
        _pump(win)
        _type(win, "First synthetic question?")
        _enter(win)
        _wait(win, lambda: win._main_busy)
        assert _box(win) == "" and len(win._turn_cards) == 1 and len(runner.calls) == 1

        # Enter while the reply is pending: refused, the text stays, and no second card is left behind.
        _type(win, "Second synthetic question?")
        _enter(win)
        _pump(win)
        assert _box(win) == "Second synthetic question?"
        assert len(win._turn_cards) == 1 and "Second synthetic question?" not in _shown(win)
        assert [e["text"] for e in win.engine.meta["transcript"]] == ["First synthetic question?"]
        assert win.status.get() == REJECTED_KEPT
        assert "Wait for the current reply" in win.notice.get()
        assert len(runner.calls) == 1

        # A chip or spoken turn refused the same way goes back into an empty box, never over typed text.
        assert win.send_text("Spoken while typing?") is False
        _pump(win)
        assert _box(win) == "Second synthetic question?" and win.status.get() == REJECTED_DROPPED
        win.editor.delete("1.0", "end")
        assert win.send_text("Spoken into an empty box?") is False
        _pump(win)
        assert _box(win) == "Spoken into an empty box?" and win.status.get() == REJECTED_KEPT
        assert len(win._turn_cards) == 1 and len(win.engine.meta["transcript"]) == 1

        # The reply in flight still lands under its own question.
        runner.gate.set()
        _idle(win)
        assert win._turn_cards[0]["has_body"] is True and "Synthetic reply 1." in _shown(win)
        assert [e["role"] for e in win.engine.meta["transcript"]] == ["user", "assistant"]

        # The kept text now sends with one more Enter.
        _type(win, "Second synthetic question?")
        _enter(win)
        _idle(win)
        assert _box(win) == "" and len(win._turn_cards) == 2 and len(runner.calls) == 2
        assert "Synthetic reply 2." in _shown(win)
    finally:
        runner.gate.set()
        manager.close()


def test_a_refused_send_the_player_did_not_word_is_not_put_in_the_box(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    runner.gate = threading.Event()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        assert win.send_text("First synthetic question?") is True
        _wait(win, lambda: win._main_busy)
        # A card button asks through the engine with a generated prompt; refused, it is simply not sent.
        assert win.engine.send_user_message("Generated synthetic card prompt.") is False
        _pump(win)
        assert _box(win) == "" and win.status.get() == REJECTED_DROPPED
        assert len(win._turn_cards) == 1 and len(win.engine.meta["transcript"]) == 1
        assert "Generated synthetic card prompt." not in _shown(win)
    finally:
        runner.gate.set()
        manager.close()


def test_a_reply_landing_right_after_a_refused_send_is_shown_once(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    runner.gate = threading.Event()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        assert win.send_text("First synthetic question?") is True
        _wait(win, lambda: win._main_busy)
        _type(win, "Second synthetic question?")
        assert win.send_composer() is False
        # The reply is stored before the window's next tick handles the refusal.
        runner.gate.set()
        deadline = time.monotonic() + 5
        while len(win.engine.meta["transcript"]) < 2:
            assert time.monotonic() < deadline, "the reply never landed"
            time.sleep(0.01)
        _idle(win)
        assert _shown(win).count("Synthetic reply 1.") == 1
        assert len(win._reply_messages) == 1
        assert [e["role"] for e in win.engine.meta["transcript"]] == ["user", "assistant"]
        assert _box(win) == "Second synthetic question?"
    finally:
        runner.gate.set()
        manager.close()


def test_a_local_command_still_answers_while_a_reply_is_pending(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    runner.gate = threading.Event()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        assert win.send_text("First synthetic question?") is True
        _wait(win, lambda: win._main_busy)
        _type(win, "/status")
        _enter(win)
        _pump(win)
        assert _box(win) == "" and "Companion status:" in _shown(win)
        assert len(runner.calls) == 1
    finally:
        runner.gate.set()
        manager.close()


def test_retry_appears_only_after_a_failed_turn_and_sends_once_per_click(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    question = "Where is the synthetic quest?"
    try:
        _pump(win)
        assert not win.retry_bar.winfo_manager()
        assert win.retry_failed_turn() is False and win.edit_failed_turn() is False  # nothing to resend
        assert win.send_text("A question that gets its reply?") is True
        _idle(win)
        assert not win.retry_bar.winfo_manager() and len(runner.calls) == 1

        runner.failures.append("Synthetic provider error.")
        _type(win, question)
        _enter(win)
        _wait(win, lambda: win.retry_bar.winfo_manager())
        _idle(win)
        assert "Reply failed: Synthetic provider error." in _shown(win)
        assert win.engine.meta["transcript"][-1]["text"] == "Reply failed: Synthetic provider error."
        assert _box(win) == "" and win.notice.get() == ""
        assert [str(b.cget("text")) for b in (win.retry_button, win.edit_question_button)] == ["Retry", "Edit question"]
        # Nothing is sent again on its own.
        _pump(win, steps=30)
        assert len(runner.calls) == 2

        # Edit question never overwrites typed text.
        _type(win, "Something else I am typing")
        win.edit_question_button.invoke()
        assert _box(win) == "Something else I am typing" and win.retry_bar.winfo_manager()
        assert "already has text" in win.status.get()
        win.editor.delete("1.0", "end")

        # One click, one send; the retried question is a new card.
        cards = len(win._turn_cards)
        win.retry_button.invoke()
        assert not win.retry_bar.winfo_manager()
        _idle(win)
        assert len(runner.calls) == 3 and len(win._turn_cards) == cards + 1
        assert win._turn_cards[-1]["question"] == question and "Synthetic reply 3." in _shown(win)
        assert not win.retry_bar.winfo_manager()
        assert win.retry_failed_turn() is False and len(runner.calls) == 3  # the bar is spent

        # After another failure, Edit question hands the text back without sending it.
        runner.failures.append("Synthetic provider error.")
        assert win.send_text(question) is True
        _wait(win, lambda: win.retry_bar.winfo_manager())
        _idle(win)
        win.edit_question_button.invoke()
        assert _box(win) == question and not win.retry_bar.winfo_manager() and len(runner.calls) == 4
        win.editor.delete("1.0", "end")

        # While another reply is pending Retry waits; that reply arriving puts the bar away.
        runner.failures.append("Synthetic provider error.")
        assert win.send_text(question) is True
        _wait(win, lambda: win.retry_bar.winfo_manager())
        _idle(win)
        runner.gate = threading.Event()
        assert win.send_text("A different question meanwhile?") is True
        _wait(win, lambda: win._main_busy)
        win.retry_button.invoke()
        assert win.status.get() == RETRY_WAIT and win.retry_bar.winfo_manager() and len(runner.calls) == 6
        runner.gate.set()
        _idle(win)
        assert not win.retry_bar.winfo_manager() and len(runner.calls) == 6

        # A session change also puts it away.
        runner.gate = None
        runner.failures.append("Synthetic provider error.")
        assert win.send_text(question) is True
        _wait(win, lambda: win.retry_bar.winfo_manager())
        _idle(win)
        win.engine.start_new_session(name="Synthetic other session", kickoff=False)
        _pump(win)
        assert not win.retry_bar.winfo_manager() and win.retry_failed_turn() is False
    finally:
        if runner.gate is not None:
            runner.gate.set()
        manager.close()


def test_retry_refused_at_the_last_moment_keeps_the_question_on_offer(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        runner.failures.append("Synthetic provider error.")
        assert win.send_text("Where is the synthetic quest?") is True
        _wait(win, lambda: win.retry_bar.winfo_manager())
        _idle(win)
        # The engine is busy but the window has not heard yet: the click is refused by the engine.
        win.engine._main_inflight = True
        try:
            assert win.retry_failed_turn() is False
        finally:
            win.engine._main_inflight = False
        _pump(win)
        assert win.retry_bar.winfo_manager() and win._retry_text == "Where is the synthetic quest?"
        assert _box(win) == "" and win.status.get() == RETRY_WAIT
        assert len(runner.calls) == 1 and len(win.engine.meta["transcript"]) == 2
    finally:
        manager.close()


def test_draft_survives_close_and_a_new_manager(desktop, tmp_path):
    tk, parent = desktop
    draft = "Unsent synthetic draft\nwith a second line"
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    session_id = win.engine.meta["id"]
    try:
        _pump(win)
        assert _box(win) == "" and _stored(tmp_path) == {}
        # Typing saves after a short pause, so a crash loses at most the last moment of typing.
        win.editor.insert("1.0", draft)
        _key(win, "<KeyRelease-a>")
        _wait(win, lambda: _stored(tmp_path) == {session_id: draft})
    finally:
        manager.close()
    assert _stored(tmp_path) == {session_id: draft}

    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        assert win.engine.meta["id"] == session_id and _box(win) == draft
        assert win.editor.index("insert") == win.editor.index("end-1c")
        # More typing right before closing is saved by the close itself.
        win.editor.insert("end", " and more")
    finally:
        manager.close()
    assert _stored(tmp_path) == {session_id: draft + " and more"}

    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        assert _box(win) == draft + " and more"
        # Sending clears the stored draft at once.
        _enter(win)
        assert _box(win) == "" and _stored(tmp_path) == {}
        _idle(win)
    finally:
        manager.close()

    manager = _manager(tk, parent, tmp_path)
    try:
        assert _box(manager.window) == ""
    finally:
        manager.close()


def test_typing_pauses_save_only_the_draft_file(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    session_id = win.engine.meta["id"]
    try:
        _pump(win)
        assert manager.save_layout() is True  # the save the window scheduled while opening
        config_saves, prefs_writes = [], []
        monkeypatch.setattr(win.engine, "_save_config", lambda: config_saves.append(1))
        real_write_json = active_window.write_json

        def spy_write_json(path, data, *args, **kwargs):
            if Path(path).name == "ui-prefs.json":
                prefs_writes.append(1)
            return real_write_json(path, data, *args, **kwargs)

        monkeypatch.setattr(active_window, "write_json", spy_write_json)
        for text in ("Synthetic draft one", "Synthetic draft two", "Synthetic draft three"):
            _type(win, text)
            _wait(win, lambda text=text: _stored(tmp_path) == {session_id: text})
        _pump(win, steps=30)
        assert config_saves == [] and prefs_writes == []
        assert manager._save_after is None
    finally:
        manager.close()


def test_a_long_draft_survives_a_restart_whole(desktop, tmp_path):
    tk, parent = desktop
    draft = ("Synthetic long draft line.\n" * 350).strip()
    assert 9000 < len(draft) <= composer_state.DRAFT_LIMIT
    manager = _manager(tk, parent, tmp_path)
    try:
        _pump(manager.window)
        _type(manager.window, draft)
        assert manager.save_layout() is True
    finally:
        manager.close()
    manager = _manager(tk, parent, tmp_path)
    try:
        _pump(manager.window)
        assert _box(manager.window) == draft
    finally:
        manager.close()


def test_draft_follows_the_box_across_sessions_and_an_empty_box_gets_the_sessions_own(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    first = win.engine.meta["id"]
    try:
        _pump(win)
        _type(win, "Typed in the first session")
        assert manager.save_layout() is True and _stored(tmp_path) == {first: "Typed in the first session"}

        # Typed text is never dropped by a session change: it stays and now belongs to the new session.
        second = win.engine.start_new_session(name="Synthetic second session", kickoff=False)["id"]
        _pump(win)
        assert _box(win) == "Typed in the first session"
        assert manager.save_layout() is True and _stored(tmp_path) == {second: "Typed in the first session"}

        # An empty box picks up the draft stored for the session being opened.
        win.editor.delete("1.0", "end")
        win._resize_editor()
        assert manager.save_layout() is True and _stored(tmp_path) == {}
        assert composer_state.save_draft(tmp_path / "sessions" / "composer.json", first, "Waiting in the first session")
        win.engine.switch_session(first, announce=False)
        _pump(win)
        assert _box(win) == "Waiting in the first session"
    finally:
        manager.close()
    assert _stored(tmp_path) == {first: "Waiting in the first session"}


def test_simple_chat_keeps_its_draft_across_launches_under_one_key(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path, simple=True)
    first = manager.window.engine.meta["id"]
    try:
        _pump(manager.window)
        _type(manager.window, "Simple chat draft")
    finally:
        manager.close()
    assert _stored(tmp_path) == {SIMPLE_DRAFT_KEY: "Simple chat draft"}

    manager = _manager(tk, parent, tmp_path, simple=True)
    try:
        assert manager.window.engine.meta["id"] != first  # Simple chat starts a new session each launch
        assert _box(manager.window) == "Simple chat draft"
    finally:
        manager.close()


def test_a_draft_that_cannot_be_saved_stays_in_the_box_and_is_reported(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        _type(win, "Draft on a full disk")
        monkeypatch.setattr(composer_state, "save_draft", lambda *_args: False)
        assert manager.save_layout() is False
        assert _box(win) == "Draft on a full disk"
        assert win.notice.get() == "Could not save your unsent message. It is still in the box."
        monkeypatch.undo()
        assert manager.save_layout() is True
        assert list(_stored(tmp_path).values()) == ["Draft on a full disk"]
    finally:
        manager.close()

    # An unreadable draft file is treated as no draft.
    (tmp_path / "sessions" / "composer.json").write_text("{not json", encoding="utf-8")
    manager = _manager(tk, parent, tmp_path)
    try:
        assert _box(manager.window) == ""
    finally:
        manager.close()


def test_up_recalls_only_from_an_empty_box_and_leaves_a_multi_line_draft_alone(desktop, tmp_path):
    tk, parent = desktop
    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    long_entry = " ".join(f"synthetic{n:03d}" for n in range(60))
    try:
        for text in (long_entry, "First question?", "Second question\nwith two lines", "Third question?"):
            win.engine._append_transcript("user", text)
            win.engine._append_transcript("assistant", "Synthetic reply.")
        win._render_session_history()
        _pump(win)
        assert _box(win) == ""

        # Empty box: Up walks back through earlier questions, newest first.
        _key(win, "<Up>")
        assert _box(win) == "Third question?" and win.editor.index("insert") == win.editor.index("end-1c")
        _key(win, "<Up>")
        assert _box(win) == "Second question\nwith two lines" and win.editor.index("insert").startswith("2.")
        # Inside a recalled two-line entry Up first moves the caret to line 1, like any text box.
        _key(win, "<Up>")
        assert _box(win) == "Second question\nwith two lines" and win.editor.index("insert").startswith("1.")
        _key(win, "<Up>")
        assert _box(win) == "First question?"
        # Down needs the last line, then steps forward again.
        _key(win, "<Down>")
        assert _box(win) == "Second question\nwith two lines"
        _key(win, "<Down>")
        assert _box(win) == "Third question?"
        _key(win, "<Down>")
        assert _box(win) == "" and not win._history.browsing
        _key(win, "<Down>")
        assert _box(win) == ""

        # A long entry that wraps: Up moves through its drawn lines before going further back.
        _key(win, "<Up>", "<Up>", "<Up>", "<Up>", "<Up>")
        assert _box(win) == long_entry
        presses = 0
        while presses < 30:
            _key(win, "<Up>")
            presses += 1
            if win.editor.compare("insert display linestart", "==", "1.0"):
                break
        assert presses > 1 and _box(win) == long_entry  # it took several presses to climb the wrapped lines
        _key(win, "<Up>")
        assert _box(win) == long_entry and win._history.browsing  # the oldest entry: nothing further back

        # Escape puts the box back as it was before recall started.
        _key(win, "<Escape>")
        assert _box(win) == "" and not win._history.browsing

        # Up with Shift held is selection, never recall.
        _key(win, "<Shift-Up>")
        assert _box(win) == "" and not win._history.browsing

        # A typed multi-line draft is never replaced: Up and Down only move the caret.
        draft = "line one of a draft\nline two\nline three"
        _type(win, draft)
        assert win.editor.index("insert").startswith("3.")
        _key(win, "<Up>")
        assert _box(win) == draft and win.editor.index("insert").startswith("2.")
        _key(win, "<Up>")
        assert _box(win) == draft and win.editor.index("insert").startswith("1.")
        _key(win, "<Up>")
        assert _box(win) == draft and win.editor.index("insert").startswith("1.") and not win._history.browsing
        _key(win, "<Down>")
        assert _box(win) == draft and win.editor.index("insert").startswith("2.")
        _key(win, "<Escape>")
        assert _box(win) == draft
        # The same holds for a one-line draft.
        _type(win, "one line draft")
        _key(win, "<Up>", "<Down>")
        assert _box(win) == "one line draft"

        # Editing a recalled entry makes it a draft: Up no longer replaces it.
        win.editor.delete("1.0", "end")
        _key(win, "<Up>")
        assert _box(win) == "Third question?"
        win.editor.insert("end", " Edited.")
        _key(win, "<Up>")
        assert _box(win) == "Third question? Edited." and not win._history.browsing
        _key(win, "<Down>", "<Escape>")
        assert _box(win) == "Third question? Edited."

        # A recalled entry sends like typed text and the next recall starts from the newest again.
        _enter(win)
        _idle(win)
        assert _box(win) == "" and win.engine.meta["transcript"][-2]["text"] == "Third question? Edited."
        _key(win, "<Up>")
        assert _box(win) == "Third question? Edited."
        _key(win, "<Up>")
        assert _box(win) == "Third question?"
    finally:
        manager.close()


def test_up_in_a_chat_with_no_earlier_question_does_nothing(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        _key(win, "<Up>", "<Down>", "<Escape>")
        assert _box(win) == "" and not win._history.browsing
        assert win.editor.cget("undo") in (1, True, "1")
    finally:
        manager.close()


# -- Waiting and arrival feedback --------------------------------------------------------------------

def test_busy_status_shows_the_time_waited_and_gives_other_messages_a_moment(desktop, tmp_path):
    tk, parent = desktop
    clock = Clock()
    runner = ScriptedRunner()
    runner.gate = threading.Event()
    manager = _manager(tk, parent, tmp_path, runner, clock=clock)
    win = manager.window
    try:
        _pump(win)
        ready = win.status.get()
        assert ready.startswith("Ready")
        assert win.send_text("A question with a slow reply?") is True
        _wait(win, lambda: win._main_busy)
        assert win.status.get() == f"{BUSY} 0:00"
        clock.now += 5
        _pump(win, steps=2)
        assert win.status.get() == f"{BUSY} 0:05"
        clock.now += 57
        _pump(win, steps=2)
        assert win.status.get() == f"{BUSY} 1:02 · can take up to 6 min"

        # Another message takes the line for a moment, then the waiting time comes back.
        win._copy_text("synthetic text")
        _pump(win, steps=2)
        assert win.status.get() == "Copied to clipboard."
        clock.now += 2
        _pump(win, steps=2)
        assert win.status.get() == "Copied to clipboard."
        clock.now += 2
        _pump(win, steps=2)
        assert win.status.get() == f"{BUSY} 1:06 · can take up to 6 min"

        runner.gate.set()
        _idle(win)
        assert win.status.get() == ready
        clock.now += 30
        _pump(win, steps=2)
        assert win.status.get() == ready
    finally:
        runner.gate.set()
        manager.close()


def test_a_reply_while_hidden_marks_the_caption_and_never_shows_or_focuses_the_window(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        base = win.caption
        assert win.root.title() == base == win.chrome.caption.get()
        win.root.withdraw()
        win.root.update()
        focus_before = str(parent.tk.call("focus"))
        calls = []
        for name in ("deiconify", "wm_deiconify", "lift", "tkraise", "focus", "focus_set", "focus_force",
                     "bell", "iconify", "attributes", "wm_attributes", "state", "wm_state"):
            real = getattr(win.root, name)
            setattr(win.root, name, lambda *args, _name=name, _real=real, **kw: (calls.append((_name, args)), _real(*args, **kw))[1])

        def reply(role, text):
            win._handle_engine_event({"kind": "message", "role": role, "text": text})
            win.root.update()

        reply("assistant", "Synthetic reply while hidden.")
        assert win.root.title() == f"● 1 new · {base}" == win.chrome.caption.get()
        reply("user", "A question does not count.")
        reply("system", "Neither does a local answer.")
        reply("kickoff", "Nor the opening line.")
        assert win.unread.count == 1
        reply("companion_note", "Synthetic note while hidden.")
        reply("assistant", "Another synthetic reply while hidden.")
        assert win.root.title() == f"● 3 new · {base}" == win.chrome.caption.get()

        # Only the caption text changed: the window is still hidden and nothing asked for attention.
        # Reading the window state or an attribute is fine; the opacity helper may read or set -alpha.
        changing = [
            (name, args) for name, args in calls
            if not (name in ("state", "wm_state") and not args)
            and not (name in ("attributes", "wm_attributes") and (len(args) < 2 or "-topmost" not in args))
        ]
        assert changing == [], changing
        for name in ("deiconify", "wm_deiconify", "lift", "tkraise", "focus", "focus_set", "focus_force",
                     "bell", "iconify", "attributes", "wm_attributes", "state", "wm_state"):
            delattr(win.root, name)
        assert win.root.state() == "withdrawn"
        assert str(parent.tk.call("focus")) == focus_before

        # A refused send leaves the drawn chat and the count alone.
        win._handle_engine_event({"kind": "message_rejected", "text": ""})
        assert win.unread.count == 3 and win.root.title() == f"● 3 new · {base}"

        # The player asking for the window clears it and says what arrived.
        manager.reveal(win)
        win.root.update()
        assert win.root.state() == "normal"
        assert win.root.title() == base == win.chrome.caption.get() and win.unread.count == 0
        assert win.notice.get() == "3 new replies while hidden."
        reply("assistant", "A reply after the reveal.")
        assert win.notice.get() == ""
    finally:
        manager.close()


def test_the_unread_cue_code_holds_no_call_that_shows_raises_or_focuses_a_window():
    import inspect
    from wow_helper import reply_status
    window = active_window.ActiveCompanionWindow
    sources = [inspect.getsource(reply_status)] + [
        inspect.getsource(getattr(window, name))
        for name in ("_apply_caption", "_reply_in_view", "replies_seen", "_on_focus_in", "_refresh_busy_status")
    ]
    for source in sources:
        for call in ("deiconify", ".lift(", "tkraise", "focus_set", "focus_force", ".focus(", ".bell(",
                     "topmost", "Flash", "iconify", "grab_set"):
            assert call not in source, call


def test_unread_cue_follows_focus_and_scroll_position_of_a_visible_window(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        base = win.caption

        def reply(text="Synthetic reply."):
            win._handle_engine_event({"kind": "message", "role": "assistant", "text": text})
            win.root.update()

        # Focused and at the bottom: the reply is in view, so there is no cue.
        monkeypatch.setattr(win.root, "focus_displayof", lambda: win.editor)
        win._transcript_stick_bottom = True
        reply()
        assert win.unread.count == 0 and win.root.title() == base

        # Visible but another program has the keyboard.
        monkeypatch.setattr(win.root, "focus_displayof", lambda: None)
        reply()
        assert win.root.title() == f"● 1 new · {base}"
        # Revealing a window that was already showing clears the cue without the hidden notice.
        manager.reveal(win)
        win.root.update()
        assert win.unread.count == 0 and win.root.title() == base and win.notice.get() == ""
        reply()
        assert win.unread.count == 1
        # Focus coming back clears it.
        win._on_focus_in()
        assert win.unread.count == 0 and win.root.title() == base

        # Focused but scrolled up reading older text.
        monkeypatch.setattr(win.root, "focus_displayof", lambda: win.editor)
        win.bounds = {"x": 60, "y": 60, "width": 440, "height": 560}
        win._place()
        for number in range(12):
            reply(f"Synthetic paragraph {number} with enough words to wrap in a narrow window.\n\n- one\n- two\n- three")
        assert win.unread.count == 0 and win.transcript.yview()[0] > 0.0
        win._on_transcript_scrollbar("moveto", "0.0")
        win.root.update()
        assert win._transcript_stick_bottom is False
        reply()
        assert win.root.title() == f"● 1 new · {base}" and win.transcript.yview()[0] == 0.0
        # Scrolling back down to it clears the cue.
        win._on_transcript_scrollbar("moveto", "1.0")
        win.root.update()
        assert win.unread.count == 0 and win.root.title() == base

        # Focus inside a Tk popup that tkinter cannot name still counts as looking at the window.
        def unknown_popup():
            raise KeyError("popdown")
        monkeypatch.setattr(win.root, "focus_displayof", unknown_popup)
        win._transcript_stick_bottom = True
        reply()
        assert win.unread.count == 0

        # A mode change redraws the caption and keeps a pending cue; a session change resets it.
        monkeypatch.setattr(win.root, "focus_displayof", lambda: None)
        reply()
        win._sync_mode_ui(rebuild_menu=False)
        assert win.root.title() == f"● 1 new · {win.caption}" == win.chrome.caption.get()
        win._render_session_history()
        assert win.unread.count == 0 and win.root.title() == win.caption
    finally:
        manager.close()


def test_focus_arriving_in_the_window_clears_the_cue(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        win.unread.mark()
        win._apply_caption()
        assert win.root.title().startswith("● 1 new")
        win.editor.event_generate("<FocusIn>")
        win.root.update()
        assert win.unread.count == 0 and win.root.title() == win.caption
    finally:
        manager.close()


def test_copy_and_link_failures_are_reported_in_the_status_line(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)

        def broken(*_args, **_kwargs):
            raise tk.TclError("synthetic clipboard failure")
        monkeypatch.setattr(win.root, "clipboard_clear", broken)
        win._copy_text("synthetic text")
        assert win.status.get() == COPY_FAILED == "Could not copy. Select the text and press Ctrl+C."
        monkeypatch.undo()
        win._copy_text("synthetic text")
        assert win.status.get() == "Copied to clipboard."

        opened = []

        def raising(url):
            opened.append(url)
            raise OSError("synthetic browser failure")
        monkeypatch.setattr(active_window.webbrowser, "open", raising)
        win._open_link("https://example.com/synthetic")
        assert win.status.get() == LINK_FAILED == "Could not open the link." and len(opened) == 1

        for result, failed in ((False, True), (True, False), (None, False)):
            win.status.set("before")
            monkeypatch.setattr(active_window.webbrowser, "open", lambda url, _r=result: (opened.append(url), _r)[1])
            win._open_link("https://example.com/synthetic")
            assert (win.status.get() == LINK_FAILED) is failed, result
        # Not a web link: nothing is opened and nothing is claimed.
        before = len(opened)
        win.status.set("before")
        win._open_link("file:///synthetic")
        assert len(opened) == before and win.status.get() == "before"
    finally:
        manager.close()


# -- Starter prompts -----------------------------------------------------------------------------

@pytest.mark.parametrize("simple", [False, True], ids=["beginner", "simple"])
def test_an_empty_chat_offers_starters_and_a_press_sends_exactly_once(desktop, tmp_path, simple):
    tk, parent = desktop
    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner, simple=simple, roots=[_wow_root(tmp_path)])
    win = manager.window
    try:
        _pump(win)
        assert win.engine.simple_mode is simple and not win.engine.meta.get("transcript")
        data = win.engine.narrative.data
        assert data["snapshot"]["available"] is True
        wanted = starters.suggest(data, has_snapshot=True, ai_ready=True, include_next=simple)
        assert _chip_labels(win) == [s.label for s in wanted] and 1 <= len(wanted) <= 3
        assert _chip_labels(win)[0] == "Help with my quest" and "Synthetic" in wanted[0].prompt
        assert win.starter_bar.winfo_ismapped() and all(chip.winfo_ismapped() for chip in _chips(win))
        assert not any(label.casefold().startswith("send") for label in _chip_labels(win))
        # Nothing was sent by showing them.
        assert runner.calls == [] and not win.engine.meta.get("transcript")

        sent = []
        real_send = win.engine.send_user_message

        def counting(text, **kwargs):
            sent.append(text)
            return real_send(text, **kwargs)
        win.engine.send_user_message = counting
        _chips(win)[0].invoke()
        assert sent == [wanted[0].prompt] and win.starter_bar is None
        _idle(win)
        assert sent == [wanted[0].prompt] and len(runner.calls) == 1
        assert win.starter_bar is None and wanted[0].prompt in _shown(win)

        # A chat with history shows none, also after a redraw.
        win._render_session_history()
        win._handle_engine_event({"kind": "narrative_updated"})
        assert win.starter_bar is None

        # A new empty chat offers them again.
        win.engine.start_new_session(name="Synthetic empty session", kickoff=False)
        _pump(win)
        assert _chip_labels(win) == [s.label for s in wanted]
        # Typing a question instead removes them the same way.
        _type(win, "My own question?")
        _enter(win)
        assert win.starter_bar is None
        _idle(win)
    finally:
        manager.close()

    if not simple:
        # Reopening the same session, which now has history, shows none.
        manager = _manager(tk, parent, tmp_path, runner, roots=[_wow_root(tmp_path)])
        try:
            assert manager.window.engine.meta.get("transcript") and manager.window.starter_bar is None
        finally:
            manager.close()


def test_starters_fall_back_to_the_setup_steps_and_follow_new_snapshot_data(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    runner = ScriptedRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    opened = []
    monkeypatch.setattr(manager, "show_setup_health", lambda window: opened.append(("setup", window)))
    monkeypatch.setattr(win, "show_api_access", lambda: opened.append(("ai", win)))
    try:
        _pump(win)
        # No snapshot: the addon step first, and nothing that claims to know the character.
        assert _chip_labels(win) == ["Connect the addon", "What can you do?"]
        _chips(win)[0].invoke()
        assert opened == [("setup", win)] and runner.calls == []
        assert _chip_labels(win) == ["Connect the addon", "What can you do?"]

        # No AI access: only the setup steps, and pressing one sends nothing.
        monkeypatch.setattr(win.engine, "needs_ai_setup", lambda: True)
        win._handle_engine_event({"kind": "access_changed"})
        assert _chip_labels(win) == ["Connect AI", "Connect the addon"]
        _chips(win)[0].invoke()
        assert opened[-1] == ("ai", win) and runner.calls == [] and not win.engine.meta.get("transcript")
        monkeypatch.setattr(win.engine, "needs_ai_setup", lambda: False)
        win._handle_engine_event({"kind": "access_changed"})
        assert _chip_labels(win) == ["Connect the addon", "What can you do?"]

        # Snapshot data arriving rebuilds the chips from it.
        data = win.engine.narrative.data
        data["snapshot"].update({"available": True, "top_quest": "Synthetic Delivery", "bags_free": 0, "bags_total": 16})
        data["character"].update({"level": 12, "zone": "Testvale", "source": "snapshot"})
        win._handle_engine_event({"kind": "narrative_updated"})
        assert _chip_labels(win) == ["Help with my quest", "Bags are full", "Check my gear"]
        # A zone that only a screenshot suggested is not used.
        data["character"]["source"] = "vision"
        data["snapshot"]["bags_free"] = 9
        win._handle_engine_event({"kind": "narrative_updated"})
        assert _chip_labels(win) == ["Help with my quest", "Check my gear"]

        # While the opening message is on its way there are none.
        win._handle_engine_event({"kind": "main_busy", "busy": True})
        assert win.starter_bar is None
        win._handle_engine_event({"kind": "main_busy", "busy": False})
        assert _chip_labels(win) == ["Help with my quest", "Check my gear"]

        # Any line in the chat (the opening message, say) ends the empty state.
        win.engine._append_transcript("kickoff", "Synthetic opening line.")
        win._handle_engine_event({"kind": "message", "role": "kickoff", "text": "Synthetic opening line."})
        assert win.starter_bar is None and runner.calls == []
    finally:
        manager.close()


def test_a_session_that_opens_with_a_kickoff_shows_no_starters(desktop, tmp_path):
    tk, parent = desktop

    class KickoffRunner(ScriptedRunner):
        def run_turn(self, **kwargs):
            self.calls.append(kwargs.get("prompt", ""))
            return {"native_id": None, "text": "Synthetic opening line.", "structured": None}

    manager = _manager(tk, parent, tmp_path, KickoffRunner(), run_kickoff=True)
    win = manager.window
    try:
        assert win.starter_bar is None
        _wait(win, lambda: "Synthetic opening line." in _shown(win))
        _pump(win)
        assert win.starter_bar is None
    finally:
        manager.close()


def _long_starters(*_args, **_kwargs):
    return [starters.Starter(f"Synthetic starter label 000{n}", f"Synthetic prompt {n}?") for n in (1, 2, 3)]


def _measure_starters(win):
    from test_minimum_size_fit import cut_controls, skip_unless_screen_holds
    top = win.root
    top.update()
    skip_unless_screen_holds(top)
    top.geometry("%dx%d" % top.minsize())
    for _ in range(4):
        top.update()
    chips = _chips(win)
    assert [len(str(chip.cget("text"))) for chip in chips] == [starters.LABEL_LIMIT] * 3
    bar = win.starter_bar
    cut = cut_controls(win.chat_host)
    assert not cut, f"{top.minsize()}: " + "; ".join(cut)
    for chip in chips:
        assert chip.winfo_ismapped()
        assert chip.winfo_width() >= chip.winfo_reqwidth() and chip.winfo_height() >= chip.winfo_reqheight()
        assert chip.winfo_x() + chip.winfo_width() <= bar.winfo_width()
        assert chip.winfo_y() + chip.winfo_height() <= bar.winfo_height()
    # Three long labels cannot share one line at the minimum width, so they wrapped.
    assert len({chip.winfo_y() for chip in chips}) > 1
    # The composer keeps its place under them.
    assert win.send_button.winfo_ismapped() and win.editor.winfo_ismapped()
    assert win.send_button.winfo_height() >= win.send_button.winfo_reqheight() - 1
    assert win.transcript.winfo_height() > 20


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("modern", 1.67)])
def test_starter_chips_wrap_and_stay_whole_at_minimum_size(desktop, tmp_path, monkeypatch, theme, scaling):
    from wow_helper.theme import apply_text_size, apply_theme
    tk, parent = desktop
    monkeypatch.setattr(starters, "suggest", _long_starters)
    original = parent.tk.call("tk", "scaling")
    manager = None
    try:
        parent.tk.call("tk", "scaling", scaling)
        manager = _manager(tk, parent, tmp_path, simple=(theme == "modern"))
        manager.interface = {**manager.interface, "theme": theme}
        manager.preview_interface(None)
        _pump(manager.window)
        _measure_starters(manager.window)
    finally:
        if manager is not None:
            manager.close()
        parent.tk.call("tk", "scaling", original)
        apply_theme(parent, "classic")
        apply_text_size(parent, 100)


@pytest.mark.parametrize("live", [False, True], ids=["opened at 150%", "grown to 150% while open"])
def test_starter_chips_wrap_and_stay_whole_with_larger_text(desktop, tmp_path, monkeypatch, live):
    from wow_helper.theme import apply_text_size
    tk, parent = desktop
    monkeypatch.setattr(starters, "suggest", _long_starters)
    manager = None
    try:
        if not live:
            apply_text_size(parent, 150)
        manager = _manager(tk, parent, tmp_path)
        _pump(manager.window)
        if live:
            manager.preview_interface({**manager.interface, "text_size": 150})
            _pump(manager.window)
        _measure_starters(manager.window)
    finally:
        if manager is not None:
            manager.close()
        apply_text_size(parent, 100)
