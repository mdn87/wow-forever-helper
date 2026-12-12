"""Synthetic tests for the saved notes viewer. Every journal here is hand-written test data."""

import json
import re
import threading
import time
import uuid

import pytest

from wow_helper.active_window import ActiveCompanionManager
from wow_helper.chat import ChatError
from wow_helper.journal import JournalService
from wow_helper.notes_ui import (
    ALL_SESSIONS, DRAFT_MAX, EMPTY, EMPTY_SESSION, LOAD_FAILED, LOADING, NO_MATCH, NOTES_MAX, THIS_SESSION,
    TITLE_MAX, NotesDialog, matching_notes, note_rows, note_title, read_notes, when_text,
)


def _jid(number):
    return str(uuid.UUID(int=number))  # computed, so no identifier is written in this file


def _write_journal(service, journal_id, name, notes):
    """Write a synthetic journal file; notes are (saved-at, text) pairs in file order."""
    path = service.path(journal_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = [{"id": str(uuid.uuid5(uuid.UUID(journal_id), str(index))), "at": at, "text": text}
               for index, (at, text) in enumerate(notes)]
    path.write_text(json.dumps({"version": 1, "name": name, "entries": entries}), encoding="utf-8")


def _two_journals(tmp_path):
    service = JournalService(tmp_path / "chat")
    _write_journal(service, _jid(1), "Testchar evening", [
        ("2026-11-01T10:00:00+00:00", "## Fishing plan\nBuy a synthetic lure first."),
        ("2026-11-03T09:30:00+00:00", "Sell the grey items before the dungeon."),
    ])
    _write_journal(service, _jid(2), "ExampleRealm weekend", [
        ("2026-11-02T18:15:00+00:00", "**Rested XP** runs out at level 20.\n\nKeep questing in Testvale."),
    ])
    return service


# -- Pure ----------------------------------------------------------------------------------------

def test_note_rows_newest_first_across_journals(tmp_path):
    service = _two_journals(tmp_path)
    rows = note_rows(service, None)
    assert isinstance(rows, list)
    assert [row["title"] for row in rows] == [
        "Sell the grey items before the dungeon.", "Rested XP runs out at level 20.", "Fishing plan",
    ]
    assert [row["journal"] for row in rows] == [_jid(1), _jid(2), _jid(1)]
    assert [row["name"] for row in rows] == ["Testchar evening", "ExampleRealm weekend", "Testchar evening"]
    assert rows[2]["text"] == "## Fishing plan\nBuy a synthetic lure first."
    assert rows[1]["at"] == "2026-11-02T18:15:00+00:00"
    assert set(rows[0]) == {"journal", "name", "id", "at", "title", "text"}
    assert rows.skipped == 0 and rows.total == 3

    # Notes saved in the same second keep file order, the later one first.
    _write_journal(service, _jid(3), "Same second", [
        ("2026-12-01T00:00:00+00:00", "saved first"), ("2026-12-01T00:00:00+00:00", "saved second"),
    ])
    assert [row["text"] for row in note_rows(service, [_jid(3)])] == ["saved second", "saved first"]


def test_note_rows_filter_scope_and_missing_journals(tmp_path):
    service = _two_journals(tmp_path)
    assert [row["title"] for row in note_rows(service, None, "GREY ITEMS")] == [
        "Sell the grey items before the dungeon."]
    # The query is one substring: spaces and line breaks collapse, word order matters.
    assert len(note_rows(service, None, "level 20.  keep   questing")) == 1
    assert note_rows(service, None, "questing keep") == []
    # Full-width text folds to the same letters, and the session name is searched too.
    assert len(note_rows(service, None, "ｒｅｓｔｅｄ")) == 1
    assert [row["journal"] for row in note_rows(service, None, "examplerealm")] == [_jid(2)]
    assert note_rows(service, None, "no such synthetic words") == []

    only = note_rows(service, [_jid(2)])
    assert [row["journal"] for row in only] == [_jid(2)] and only.total == 1
    assert len(note_rows(service, [_jid(1), _jid(1), _jid(2)])) == 3  # a repeated id is read once

    # A session that never saved a note has no file: no rows, and not an error.
    missing = note_rows(service, [_jid(9)])
    assert missing == [] and missing.skipped == 0
    # An identifier that is not one is skipped and counted.
    odd = note_rows(service, ["not-an-identifier", _jid(2)])
    assert len(odd) == 1 and odd.skipped == 1
    # No journal folder at all.
    empty = note_rows(JournalService(tmp_path / "nothing-here"), None)
    assert empty == [] and empty.skipped == 0


def test_note_rows_cap_keeps_the_newest(tmp_path):
    service = JournalService(tmp_path / "chat")
    notes = [(f"2026-10-01T00:{index // 60:02d}:{index % 60:02d}+00:00", f"Synthetic note {index}")
             for index in range(NOTES_MAX + 10)]
    _write_journal(service, _jid(1), "Long session", notes)
    rows = note_rows(service, None)
    assert len(rows) == NOTES_MAX and rows.total == NOTES_MAX + 10
    assert rows[0]["text"] == f"Synthetic note {NOTES_MAX + 9}"
    assert rows[-1]["text"] == "Synthetic note 10"
    narrowed = note_rows(service, None, "note 30")
    assert narrowed.total == len(narrowed) == 11  # 30 and 300-309


def test_unreadable_journals_are_skipped_and_counted(tmp_path):
    service = _two_journals(tmp_path)
    folder = tmp_path / "chat" / "journals"
    (folder / (_jid(5) + ".json")).write_text("{ this is not json", encoding="utf-8")
    (folder / (_jid(6) + ".json")).write_text(json.dumps({"version": 1, "name": "Bad", "entries": "nope"}),
                                              encoding="utf-8")
    (folder / "not-a-journal.json").write_text("{}", encoding="utf-8")

    rows = note_rows(service, None)
    assert len(rows) == 3 and rows.skipped == 3
    direct = note_rows(service, [_jid(5), _jid(1)])
    assert len(direct) == 2 and direct.skipped == 1

    found, skipped = read_notes(service, [_jid(6)])
    assert found == [] and skipped == 1
    # Nothing was rewritten or removed.
    assert (folder / (_jid(5) + ".json")).read_text(encoding="utf-8") == "{ this is not json"
    for row in rows:
        assert str(tmp_path) not in json.dumps(row)


def test_matching_notes_and_note_title_and_when_text():
    rows = [{"text": "Alpha\nBeta", "name": "One"}, {"text": "Gamma", "name": "Two"}]
    assert matching_notes(rows, "") == rows and matching_notes(rows, "  ") == rows
    assert matching_notes(rows, "alpha beta") == [rows[0]]
    assert matching_notes(rows, "TWO") == [rows[1]]

    assert note_title("\n\n  ## Heading here  \nbody") == "Heading here"
    assert note_title("- `/console example 1` sets a thing") == "/console example 1 sets a thing"
    assert note_title("> **Quoted** advice") == "Quoted advice"
    assert note_title("") == "" and note_title("   \n ") == ""
    long_title = note_title("word " * 60)
    assert len(long_title) == TITLE_MAX and long_title.endswith("…")

    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", when_text("2026-11-02T18:15:00+00:00"))
    assert re.fullmatch(r"2026-11-0[123] \d{2}:\d{2}", when_text("2026-11-02T18:15:00"))  # no zone: read as UTC
    assert when_text("some day last week, I think") == "some day last we"  # not a date: the stored text, cut
    assert when_text("") == ""


def test_notes_with_an_odd_saved_time_sort_last(tmp_path):
    service = JournalService(tmp_path / "chat")
    _write_journal(service, _jid(1), "Old format", [
        ("yesterday", "undated note"), ("2026-11-01T10:00:00+00:00", "dated note"),
    ])
    assert [row["text"] for row in note_rows(service, None)] == ["dated note", "undated note"]


# -- Tk: the dialog on the Active window ---------------------------------------------------------

class RecordingRunner:
    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Synthetic reply.", "structured": None}


def _manager(tk, parent, tmp_path, runner=None):
    root = tk.Toplevel(parent)
    root.withdraw()
    return ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        runner=runner or RecordingRunner(),
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "notes.lock",
        run_kickoff=False,
    )


def _pump(win, *, steps=8, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def _settle(dialog, timeout=4.0):
    deadline = time.monotonic() + timeout
    while dialog.future is not None or dialog._again:
        assert time.monotonic() < deadline, "saved notes never finished loading"
        dialog.root.update()
        time.sleep(0.01)
    dialog.root.update()


def _titles(dialog):
    return [dialog.tree.item(iid, "values")[1] for iid in dialog.tree.get_children()]


def _save_reply(win, text):
    win._reply_messages.append(text)
    win.save_last_reply_note()
    assert win.status.get().startswith("Saved reply")


def _state(button):
    return str(button.cget("state"))


def test_notes_dialog_lists_filters_copies_and_drafts(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        first = "First synthetic note about fishing.\nBring a lure."
        second = "## Second note\nRepair before the dungeon."
        _save_reply(win, first)
        _save_reply(win, second)
        service = JournalService(tmp_path / "chat")
        _write_journal(service, _jid(7), "Earlier session", [
            ("2026-01-05T08:00:00+00:00", "Older note from another session."),
        ])
        (tmp_path / "chat" / "journals" / (_jid(8) + ".json")).write_text("broken", encoding="utf-8")
        transcript_before = win.transcript.get("1.0", "end-1c")

        dialog = NotesDialog(manager, win)
        manager._notes_dialog = dialog  # what manager.show_notes keeps
        assert dialog.notice.get() == LOADING
        _settle(dialog)

        # All sessions: both saved replies and the other session's note, newest first.
        assert _titles(dialog) == ["Second note", "First synthetic note about fishing.",
                                   "Older note from another session."]
        assert dialog.notice.get() == ("3 saved notes. Select one to read it. "
                                       "1 journal could not be read and was skipped.")
        assert str(tmp_path) not in dialog.notice.get()
        shown = dialog.note_text.get("1.0", "end-1c")
        assert shown.endswith(second) and shown.startswith("Saved ") and win.engine.meta["name"] in shown
        assert str(dialog.note_text.cget("state")) == "disabled"
        assert _state(dialog.copy_button) == _state(dialog.draft_button) == "normal"
        assert dialog.scope.get() == ALL_SESSIONS

        # Filter: by code, and by a field edit the way typing or voice changes it.
        dialog.set_query("fishing")
        dialog.root.update()
        assert _titles(dialog) == ["First synthetic note about fishing."]
        assert dialog.notice.get().startswith("1 saved note. ")
        assert dialog.current()["text"] == first
        dialog.filter.delete("1.0", "end")
        dialog.filter.insert("1.0", "EARLIER   session")
        dialog.filter.event_generate("<<Modified>>")
        dialog.root.update()
        assert _titles(dialog) == ["Older note from another session."]
        dialog.set_query("no such synthetic words")
        assert _titles(dialog) == [] and dialog.notice.get().startswith(NO_MATCH)
        assert dialog.note_text.get("1.0", "end-1c") == ""
        assert _state(dialog.copy_button) == _state(dialog.draft_button) == "disabled"
        dialog.copy_note()
        dialog.put_in_draft()  # nothing selected: nothing happens
        assert win.editor.get("1.0", "end-1c") == ""
        # Enter in the one-line field applies the filter and adds no line break.
        dialog.set_query("")
        dialog.filter.insert("1.0", "repair")
        assert dialog._filter_enter() == "break"
        assert dialog.filter.get("1.0", "end-1c") == "repair" and _titles(dialog) == ["Second note"]
        dialog.set_query("")
        assert len(_titles(dialog)) == 3

        # This session: only the current session's journal is read.
        dialog.scope.set(THIS_SESSION)
        dialog.scope_choice.event_generate("<<ComboboxSelected>>")
        _settle(dialog)
        assert _titles(dialog) == ["Second note", "First synthetic note about fishing."]
        assert dialog.notice.get() == "2 saved notes. Select one to read it."

        # Copy note puts the note's own text on the clipboard, without the header line.
        dialog.tree.selection_set("1")
        dialog.root.update()
        assert dialog.note_text.get("1.0", "end-1c").endswith(first)
        dialog.copy_button.invoke()
        assert dialog.root.clipboard_get() == first
        assert dialog.notice.get() == "Copied the note to the clipboard."

        # Put in draft fills an empty draft, then appends after a line break. Nothing is sent.
        changes = []
        win.view.on_change = lambda: changes.append(win.editor.get("1.0", "end-1c"))
        win.editor.insert("1.0", "  \n")
        dialog.draft_button.invoke()
        assert win.editor.get("1.0", "end-1c") == first
        assert "Nothing was sent" in dialog.notice.get()
        dialog.tree.selection_set("0")
        dialog.root.update()
        dialog.draft_button.invoke()
        assert win.editor.get("1.0", "end-1c") == first + "\n" + second
        # A draft that would grow past what one message keeps is left as it is.
        win.editor.insert("end", "x" * DRAFT_MAX)
        long_draft = win.editor.get("1.0", "end-1c")
        dialog.draft_button.invoke()
        assert win.editor.get("1.0", "end-1c") == long_draft
        assert dialog.notice.get() == "The draft is too long to add this note. Nothing was changed."
        # Each change, and only a change, is reported the way a typed draft edit is.
        assert changes == [first, first + "\n" + second]
        _pump(win)
        assert runner.calls == []
        assert win.transcript.get("1.0", "end-1c") == transcript_before

        # No button could be taken for Send, and the dialog offers no way to change a note.
        labels = [w.cget("text") for w in (dialog.copy_button, dialog.draft_button, dialog.refresh_button)]
        assert labels == ["Copy note", "Put in draft", "Refresh"]
        assert not [label for label in labels if label.casefold().startswith("send")]

        # Closing clears the manager's reference; closing twice is harmless.
        dialog.close()
        assert dialog.closed and manager._notes_dialog is None
        dialog.close()
        dialog.refresh()
    finally:
        manager.close()


def test_notes_dialog_voice_reads_the_note_and_sets_the_filter(desktop, tmp_path):
    from wow_helper.voice_commands import Interpreter
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        _save_reply(win, "Synthetic advice: train fishing in Testvale.")
        _save_reply(win, "Synthetic advice: bank the cloth.")
        dialog = NotesDialog(manager, win)
        _settle(dialog)
        interpreter = Interpreter(manager, win)
        if interpreter.dialog() is None or str(interpreter.dialog()) != str(dialog.root):
            pytest.skip("this desktop does not report window stacking, so voice cannot find the dialog")

        spoken = interpreter.read()
        assert spoken.kind == "done"
        assert "2 saved notes" in spoken.detail and "bank the cloth" in spoken.detail
        assert "Filter:" not in spoken.detail  # an empty filter is not read out

        assert interpreter.set_field("filter", "fishing").kind == "done"
        dialog.root.update()
        assert [row["text"] for row in dialog.shown] == ["Synthetic advice: train fishing in Testvale."]
        assert "train fishing in Testvale" in interpreter.read().detail
        # The note pane is read-only for voice as well.
        refused = interpreter.set_field("note", "changed")
        assert refused.kind == "refused" and "changed" not in dialog.note_text.get("1.0", "end-1c")

        assert interpreter.choose("this session").kind == "done"
        _settle(dialog)
        assert dialog.scope.get() == THIS_SESSION and len(dialog.shown) == 1
    finally:
        manager.close()


def test_notes_dialog_empty_states_initial_query_and_refresh(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        dialog = NotesDialog(manager, win, query="  rested \n  xp ")
        assert dialog.filter.get("1.0", "end-1c") == "rested xp"
        _settle(dialog)
        assert dialog.notice.get() == EMPTY == "No saved notes yet. Use Save note under a reply."
        assert _titles(dialog) == [] and _state(dialog.copy_button) == "disabled"
        dialog.scope.set(THIS_SESSION)
        dialog.refresh()
        _settle(dialog)
        assert dialog.notice.get() == EMPTY_SESSION

        # A note saved while the dialog is open appears after a refresh; the filter still applies.
        _save_reply(win, "Synthetic advice: bank the cloth.")
        dialog.refresh()
        _settle(dialog)
        assert _titles(dialog) == [] and dialog.notice.get() == NO_MATCH
        dialog.refresh(query="cloth")
        _settle(dialog)
        assert _titles(dialog) == ["Synthetic advice: bank the cloth."]
        assert dialog.filter.get("1.0", "end-1c") == "cloth"
        dialog.refresh_button.invoke()
        _settle(dialog)
        assert len(dialog.shown) == 1 and _state(dialog.refresh_button) == "normal"
        dialog.close()
    finally:
        manager.close()


class FailingService:
    def __init__(self, error):
        self.error = error

    def list_journals(self):
        raise self.error


class GatedService:
    """Holds each listing until the test lets it through, to overlap two refreshes."""

    def __init__(self, real):
        self.real = real
        self.gate = threading.Event()
        self.calls = 0

    def list_journals(self):
        self.calls += 1
        assert self.gate.wait(5), "the test never released the listing"
        return self.real.list_journals()

    def load(self, journal_id):
        return self.real.load(journal_id)


def test_notes_dialog_load_failures_overlapping_refresh_and_close_while_loading(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        # An unexpected error gets a fixed, path-free message; the journal's own message is shown as is.
        dialog = NotesDialog(manager, win, service=FailingService(OSError(str(tmp_path / "secret-folder"))))
        _settle(dialog)
        assert dialog.notice.get() == LOAD_FAILED and str(tmp_path) not in dialog.notice.get()
        assert _state(dialog.refresh_button) == "normal"
        dialog.close()
        dialog = NotesDialog(manager, win, service=FailingService(ChatError("The journal could not be read.")))
        _settle(dialog)
        assert dialog.notice.get() == "The journal could not be read."
        dialog.close()

        # A refresh asked for during a load is read once more afterwards, not dropped and not stacked.
        real = JournalService(tmp_path / "chat")
        _write_journal(real, _jid(1), "Earlier session", [("2026-02-01T00:00:00+00:00", "one synthetic note")])
        gated = GatedService(real)
        dialog = NotesDialog(manager, win, service=gated)
        dialog.root.update()
        assert dialog.future is not None and _state(dialog.refresh_button) == "disabled"
        _write_journal(real, _jid(2), "Later session", [("2026-02-02T00:00:00+00:00", "another synthetic note")])
        dialog.refresh()
        dialog.refresh()
        assert dialog._again is True
        gated.gate.set()
        _settle(dialog)
        assert gated.calls == 2
        assert _titles(dialog) == ["another synthetic note", "one synthetic note"]
        dialog.close()

        # Closing while a load is still running stops the polling and leaves the worker to finish.
        slow = GatedService(real)
        dialog = NotesDialog(manager, win, service=slow)
        dialog.root.update()
        assert dialog.future is not None
        dialog.close()
        assert dialog.closed and dialog.after is None
        slow.gate.set()
        _pump(win)
    finally:
        manager.close()


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("modern", 1.67)])
def test_notes_controls_stay_whole_at_minimum_size(desktop, tmp_path, theme, scaling):
    from test_minimum_size_fit import cut_on_every_tab, skip_unless_screen_holds, visible_lines
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    original = parent.tk.call("tk", "scaling")
    try:
        _pump(win)
        manager.interface = {**manager.interface, "theme": theme}
        manager.preview_interface(None)
        _save_reply(win, "Synthetic advice with a long first line that has to be cut short in the list "
                         "rather than widening the window past its minimum size.\n\nSecond paragraph.\nThird line.")
        _save_reply(win, "A second synthetic note.")
        (tmp_path / "chat" / "journals" / (_jid(8) + ".json")).write_text("broken", encoding="utf-8")
        parent.tk.call("tk", "scaling", scaling)
        dialog = NotesDialog(manager, win)
        _settle(dialog)
        top = dialog.root
        top.update()
        skip_unless_screen_holds(top)
        top.geometry("%dx%d" % top.minsize())
        # The longest notice (count, hint and a skipped journal) wraps at the minimum width.
        assert "could not be read" in dialog.notice.get()
        cut = cut_on_every_tab(top)
        assert not cut, f"{top.minsize()} wants {top.winfo_reqwidth()}x{top.winfo_reqheight()}: " + "; ".join(cut)
        assert visible_lines(dialog.note_text) >= 3, f"{visible_lines(dialog.note_text)} lines of the note show"
        dialog.set_query("no such synthetic words")
        cut = cut_on_every_tab(top)
        assert not cut, "; ".join(cut)
    finally:
        parent.tk.call("tk", "scaling", original)
        manager.close()


# -- Tk: wiring into the Active window (menu entry, /notes, voice, the Save note status) ---------

def _menu_labels(menu):
    end = menu.index("end")
    if end is None:
        return []
    return [str(menu.entrycget(i, "label")) for i in range(end + 1)
            if menu.type(i) in ("command", "cascade", "checkbutton")]


def _label_index(menu, label):
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and str(menu.entrycget(index, "label")) == label:
            return index
    raise AssertionError(f"{label} is not in the menu")


def test_saved_notes_entry_is_in_the_beginner_and_simple_menus(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        labels = _menu_labels(win._settings_groups["Game & setup"])
        assert labels[0] == "WoW setup & addon health…" and labels[1] == "AI access & API key…"
        assert labels.index("Saved notes…") == labels.index("Command library…") + 1
        win.set_simple_mode(True)
        _pump(win)
        assert win.engine.simple_mode is True and "Saved notes…" in _menu_labels(win.options_menu)
        assert not [row for row in win.advanced_only_voice_targets() if "note" in row[0].casefold()]
    finally:
        manager.close()


def test_save_note_points_to_the_viewer_and_the_menu_slash_command_and_voice_open_it(desktop, tmp_path):
    from wow_helper.voice_commands import Interpreter
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        first = "First synthetic note about fishing.\nBring a lure."
        second = "## Second note\nRepair before the dungeon."
        _save_reply(win, first)
        assert win.status.get() == "Saved reply. Read it in ⚙ → Game & setup → Saved notes…"
        _save_reply(win, second)
        assert manager._notes_dialog is None

        # The Settings entry opens the viewer on the notes just saved.
        menu = win._settings_groups["Game & setup"]
        menu.invoke(_label_index(menu, "Saved notes…"))
        dialog = manager._notes_dialog
        assert isinstance(dialog, NotesDialog) and not dialog.closed
        _settle(dialog)
        assert _titles(dialog) == ["Second note", "First synthetic note about fishing."]
        assert dialog.notice.get() == "2 saved notes. Select one to read it."

        # Opening again reuses the window; a query replaces the filter, none keeps it.
        assert manager.show_notes(win, query="  fishing ") is dialog
        _settle(dialog)
        assert dialog.query_text() == "fishing" and _titles(dialog) == ["First synthetic note about fishing."]
        assert manager.show_notes(win) is dialog
        _settle(dialog)
        assert dialog.query_text() == "fishing" and len(_titles(dialog)) == 1

        # /notes in chat: the same window, filtered, a local reply and no AI turn.
        before = len(win.engine.meta["transcript"])
        assert win.send_text("/notes Repair") is True
        _pump(win)
        assert manager._notes_dialog is dialog
        _settle(dialog)
        assert dialog.query_text() == "Repair" and _titles(dialog) == ["Second note"]
        added = [(entry["role"], entry["text"]) for entry in win.engine.meta["transcript"][before:]]
        assert added == [("user", "/notes Repair"), ("system", 'Opened saved notes filtered for "Repair".')]
        assert runner.calls == []

        # A note saved while the viewer is open shows after the next open.
        third = "Third synthetic note."
        _save_reply(win, third)
        assert manager.show_notes(win, query="third") is dialog
        _settle(dialog)
        assert _titles(dialog) == ["Third synthetic note."]

        # Closed, the manager forgets it; /notes then opens a new one with the filter in place.
        dialog.close()
        assert manager._notes_dialog is None
        assert win.send_text("/notes fishing") is True
        _pump(win)
        reopened = manager._notes_dialog
        assert isinstance(reopened, NotesDialog) and reopened is not dialog
        _settle(reopened)
        assert reopened.query_text() == "fishing" and _titles(reopened) == ["First synthetic note about fishing."]
        reopened.close()

        # Spoken: the menu label is the phrase.
        said = Interpreter(manager, win).handle("open saved notes")
        assert said.kind == "done" and manager._notes_dialog is None
        _pump(win)
        spoken = manager._notes_dialog
        assert isinstance(spoken, NotesDialog) and not spoken.closed
        _settle(spoken)
        assert len(_titles(spoken)) == 3

        # Quitting the companion closes the viewer with it; nothing was ever sent.
        manager.close()
        assert spoken.closed and manager._notes_dialog is None
        assert runner.calls == []
    finally:
        manager.close()
