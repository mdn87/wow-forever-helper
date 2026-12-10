"""Synthetic tests for the quick actions palette: row building, filtering and the dialog."""

import sys
import time
from types import SimpleNamespace

import pytest

from wow_helper import palette
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.palette import (
    NO_MATCH, NO_ROWS, NOTICE, PALETTE_LABEL, PALETTE_MAX, PaletteDialog,
    add_aliases, command_rows, extra_rows, filter_rows, menu_rows, row_text, window_rows,
)

ADVANCED_ONLY = (
    "Research mode", "Map pins", "Privacy mask regions…", "Switch / resume session…", "New Play session",
    "Session calibration review…", "Scout nearby now", "Allow post-fight combat log tool",
)


def _row(label, **extra):
    return {"label": label, "search": palette.folded(label), "invoke": lambda: label, **extra}


# -- Pure ----------------------------------------------------------------------------------------

def test_filter_rows_needs_every_word_and_ignores_case_and_width():
    rows = [_row("Send feedback…"), _row("Interface & text size…"), _row("Game edition › Classic Era")]
    assert [r["label"] for r in filter_rows(rows, "FEED send")] == ["Send feedback…"]
    assert [r["label"] for r in filter_rows(rows, "ｔｅｘｔ")] == ["Interface & text size…"]  # NFKC folds full-width
    assert [r["label"] for r in filter_rows(rows, "era game")] == ["Game edition › Classic Era"]
    assert filter_rows(rows, "feed missing") == []
    assert filter_rows(rows, "   ") == rows
    assert filter_rows([], "anything") == []


def test_filter_rows_caps_the_result():
    rows = [_row(f"Synthetic action {n}") for n in range(PALETTE_MAX + 40)]
    assert len(filter_rows(rows, "")) == PALETTE_MAX
    assert len(filter_rows(rows, "synthetic")) == PALETTE_MAX
    assert filter_rows(rows, "synthetic")[0] is rows[0]
    assert len(filter_rows(rows, "action 23")) == 13  # 23, 123, 223 and 230-239: words are substrings


def test_row_text_shows_detail_and_toggle_state():
    assert row_text(_row("Advanced mode", state="off")) == "Advanced mode  (off)"
    assert row_text(_row("Copy: /example", detail="Example title")) == "Copy: /example · Example title"
    assert row_text(_row("Send feedback…", state="")) == "Send feedback…"


def test_command_rows_read_help_lines_and_send_only_the_command_word():
    sent = []
    rows = command_rows([
        "- `/quests` — show your quest plan",
        "- `/char` (or `/character`) — show gold and bags",
        "- `/notes [search]` — open your saved notes",
        "- `/quests` — a repeated line",
        "Local commands and/or other words with no command",
        "- `/STATUS`",
        42,
    ], sent.append)
    assert [r["label"] for r in rows] == [
        "/quests — show your quest plan", "/char — show gold and bags",
        "/notes — open your saved notes", "/status",
    ]
    for row in rows:
        row["invoke"]()
    assert sent == ["/quests", "/char", "/notes", "/status"]
    assert all(row["kind"] == "command" for row in rows)
    # The whole line is searchable, the second spelling included.
    assert [r["label"] for r in filter_rows(rows, "character")] == ["/char — show gold and bags"]


def _fake_window():
    sent, copied = [], []
    return SimpleNamespace(send_text=sent.append, _copy_text=copied.append), sent, copied


def test_extra_rows_send_local_commands_and_only_copy_library_commands(monkeypatch):
    fake = SimpleNamespace(help_lines=lambda: ["- `/example` — a synthetic local command"])
    monkeypatch.setitem(sys.modules, "wow_helper.local_commands", fake)
    window, sent, copied = _fake_window()
    rows = extra_rows(window)

    local = [r for r in rows if r["kind"] == "command"]
    assert [r["label"] for r in local] == ["/example — a synthetic local command"]
    local[0]["invoke"]()
    assert sent == ["/example"] and copied == []

    from wow_helper.command_library import COMMANDS
    copies = [r for r in rows if r["kind"] == "copy"]
    assert len(copies) == len(COMMANDS)
    assert all(r["label"].startswith("Copy: ") for r in copies)
    copies[0]["invoke"]()
    assert copied == [COMMANDS[0].command]
    assert sent == ["/example"]  # a library command is never sent
    # A library row is found by its title or description, not only by the command text.
    assert copies[0] in filter_rows(rows, COMMANDS[0].title)
    # No row is labelled with a verb the voice browser owns.
    assert not [r["label"] for r in rows if r["label"].casefold().startswith(("search", "find"))]


def test_extra_rows_degrade_without_the_local_commands_module(monkeypatch):
    window, sent, _copied = _fake_window()
    monkeypatch.setitem(sys.modules, "wow_helper.local_commands", None)  # the import raises ImportError
    rows = extra_rows(window)
    assert rows and all(r["kind"] == "copy" for r in rows)

    monkeypatch.setitem(sys.modules, "wow_helper.local_commands", SimpleNamespace())  # no help_lines
    assert all(r["kind"] == "copy" for r in extra_rows(window))
    assert sent == []


def test_add_aliases_extend_search_for_matching_menu_rows_only():
    rows = [_row("Send feedback…", kind="menu"), _row("Map pins › TomTom", kind="menu"),
            _row("Copy: /example", kind="copy")]
    add_aliases(rows, [
        {"kind": "command", "label": "Send feedback…", "voice_aliases": ("report a bug",)},
        {"kind": "cascade", "label": "Map pins", "voice_aliases": ("waypoints",)},
        {"kind": "command", "label": "Copy: /example", "voice_aliases": ("never used",)},
        {"kind": "separator"},
    ])
    assert [r["label"] for r in filter_rows(rows, "bug")] == ["Send feedback…"]
    assert [r["label"] for r in filter_rows(rows, "waypoints")] == ["Map pins › TomTom"]
    assert filter_rows(rows, "never") == []


# -- Tk: menu walking ----------------------------------------------------------------------------

def test_menu_rows_walk_the_live_menu(desktop):
    tk, parent = desktop
    top = tk.Toplevel(parent)
    top.withdraw()
    try:
        ran = []
        flag = tk.BooleanVar(master=top, value=False)
        choice = tk.StringVar(master=top, value="b")
        menu = tk.Menu(top, tearoff=False)
        sub = tk.Menu(menu, tearoff=False)
        sub.add_radiobutton(label="Option A", variable=choice, value="a", command=lambda: ran.append("a"))
        sub.add_radiobutton(label="Option B", variable=choice, value="b", command=lambda: ran.append("b"))
        menu.add_command(label="First action…", command=lambda: ran.append("first"))
        menu.add_command(label=PALETTE_LABEL, command=lambda: ran.append("palette"))
        menu.add_separator()
        menu.add_checkbutton(label="Toggle thing", variable=flag, command=lambda: ran.append("toggle"))
        menu.add_command(label="Greyed out", state="disabled", command=lambda: ran.append("disabled"))
        menu.add_cascade(label="Choices", menu=sub)

        rows = menu_rows(menu)
        assert [r["label"] for r in rows] == [
            "First action…", "Toggle thing", "Choices › Option A", "Choices › Option B",
        ]
        assert [r.get("state") for r in rows] == [None, "off", "off", "on"]
        assert all(r["search"] == palette.folded(r["label"]) for r in rows)

        assert rows[1]["invoke"]() is True
        assert flag.get() is True and ran == ["toggle"]
        assert menu_rows(menu)[1]["state"] == "on"
        rows[2]["invoke"]()
        assert choice.get() == "a" and ran == ["toggle", "a"]

        # The menu is rebuilt between listing and running: the row follows its label.
        menu.insert_command(0, label="Newcomer", command=lambda: ran.append("newcomer"))
        rows[0]["invoke"]()
        assert ran[-1] == "first"
        # Disabled or removed since listing: nothing runs.
        menu.entryconfigure(menu.index("First action…"), state="disabled")
        assert rows[0]["invoke"]() is False
        menu.delete(menu.index("Toggle thing"))
        assert rows[1]["invoke"]() is False
        assert ran[-1] == "first"

        assert menu_rows(tk.Menu(top, tearoff=False)) == []
        menu.destroy()
        assert rows[2]["invoke"]() is False and menu_rows(menu) == []
    finally:
        top.destroy()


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
        lock_path=tmp_path / "palette.lock",
        run_kickoff=False,
    )


def _pump(win, *, steps=8, delay=0.015):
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
    return [str(menu.entrycget(i, "label")) for i in range(end + 1)
            if menu.type(i) in ("command", "cascade", "checkbutton")]


def _shown(dialog):
    return [dialog.tree.item(iid, "values")[0] for iid in dialog.tree.get_children()]


def _press(dialog, key):
    dialog.entry.focus_force()
    dialog.root.update()
    dialog.entry.event_generate(key)
    dialog.root.update()


def test_palette_lists_the_live_menu_and_runs_a_filtered_entry(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        before = _menu_labels(win.options_menu)
        assert before[0] == "WoW setup & addon health…"
        win.editor.insert("1.0", "Unsent synthetic draft")

        dialog = PaletteDialog(manager, win)
        manager._palette_dialog = dialog  # what manager.show_palette keeps
        dialog.root.update()
        assert dialog.notice.get() == NOTICE
        labels = [row["label"] for row in dialog.rows]
        # Beginner mode: the menu's own filtering is inherited, and the palette never lists itself.
        assert win.engine.advanced_mode is False and win.engine.simple_mode is False
        for hidden in ADVANCED_ONLY:
            assert not [label for label in labels if label.split(" › ")[0] == hidden], hidden
        assert "Send feedback…" in labels and "WoW setup & addon health…" in labels
        assert not [label for label in labels if label.casefold().startswith("quick actions")]
        assert any(label.startswith("Game edition › ") for label in labels)
        assert any(label.startswith("Copy: /console ") for label in labels)
        assert len(_shown(dialog)) == len(dialog.rows) <= PALETTE_MAX
        assert dialog.current() is dialog.shown[0]
        assert str(dialog.run_button.cget("state")) == "normal"

        # A catalog alias finds its entry.
        dialog.query.set("report bug")
        dialog.root.update()
        assert _shown(dialog)[0] == "Send feedback…"

        # Typing a filter and pressing Enter closes the palette, then runs the entry.
        dialog.query.set("feed")
        dialog.root.update()
        assert _shown(dialog)[0] == "Send feedback…"
        _press(dialog, "<Return>")
        assert dialog.closed and manager._palette_dialog is None
        _pump(win)
        feedback = manager._feedback_dialog
        assert feedback is not None and not feedback.closed
        feedback.close()

        # Nothing was sent, the draft is intact and the menu is unchanged.
        assert runner.calls == []
        assert win.editor.get("1.0", "end-1c") == "Unsent synthetic draft"
        assert _menu_labels(win.options_menu) == before
    finally:
        manager.close()


def test_palette_keys_toggle_rows_and_close_paths(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        dialog = PaletteDialog(manager, win)
        dialog.root.update()

        # Up and Down move the highlight and stay inside the list.
        assert dialog.current_index() == 0
        _press(dialog, "<Up>")
        assert dialog.current_index() == 0
        _press(dialog, "<Down>")
        _press(dialog, "<Down>")
        assert dialog.current_index() == 2
        _press(dialog, "<Next>")
        assert dialog.current_index() == 2 + palette.PAGE
        _press(dialog, "<Up>")
        assert dialog.current_index() == 1 + palette.PAGE
        dialog.move(10_000)
        assert dialog.current_index() == len(dialog.shown) - 1
        dialog.move(-10_000)
        assert dialog.current_index() == 0

        # No match: nothing to run, and Enter leaves the palette open.
        dialog.query.set("zzz no such synthetic action")
        dialog.root.update()
        assert _shown(dialog) == [] and dialog.notice.get() == NO_MATCH
        assert dialog.current() is None and str(dialog.run_button.cget("state")) == "disabled"
        _press(dialog, "<Return>")
        assert not dialog.closed

        # A check entry shows its state and toggles its variable when run.
        dialog.query.set("show tooltips")
        dialog.root.update()
        assert _shown(dialog) == ["Show tooltips & tips  (on)"]
        assert win.show_tooltips_var.get() is True
        dialog.run_button.invoke()
        assert dialog.closed
        _pump(win)
        assert win.show_tooltips_var.get() is False and win.engine.show_tooltips is False

        # Reopened, the row reflects the new state; Ctrl+K in the field closes without editing it.
        dialog = PaletteDialog(manager, win)
        manager._palette_dialog = dialog
        dialog.query.set("show tooltips")
        dialog.root.update()
        assert _shown(dialog) == ["Show tooltips & tips  (off)"]
        dialog.entry.icursor(0)
        _press(dialog, "<Control-k>")
        assert dialog.closed and manager._palette_dialog is None
        _pump(win)
        assert win.show_tooltips_var.get() is False  # closing ran nothing

        # Escape puts it away, as does Ctrl+K from any other control; a second close is harmless.
        dialog = PaletteDialog(manager, win)
        dialog.root.event_generate("<Escape>")
        assert dialog.closed
        dialog.close()
        dialog.refresh()
        dialog = PaletteDialog(manager, win)
        dialog.run_button.focus_force()
        dialog.root.update()
        dialog.run_button.event_generate("<Control-k>")
        assert dialog.closed

        # Double-click runs the row under the pointer; empty space runs nothing.
        dialog = PaletteDialog(manager, win)
        dialog.query.set("show tooltips")
        dialog.root.update()
        assert dialog._double_click(SimpleNamespace(y=dialog.tree.winfo_height() - 2)) == "break"
        assert not dialog.closed
        x, y, _w, height = dialog.tree.bbox("0")
        dialog._double_click(SimpleNamespace(y=y + height // 2))
        assert dialog.closed
        _pump(win)
        assert win.show_tooltips_var.get() is True
    finally:
        manager.close()


def test_palette_command_rows_send_or_copy_and_refresh_follows_the_mode(desktop, tmp_path, monkeypatch):
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)
        monkeypatch.setitem(sys.modules, "wow_helper.local_commands",
                            SimpleNamespace(help_lines=lambda: ["- `/example` — a synthetic local command"]))
        sent = []
        monkeypatch.setattr(win, "send_text", lambda text, **_kwargs: sent.append(text) or True)

        dialog = PaletteDialog(manager, win)
        dialog.query.set("/example")
        dialog.root.update()
        assert _shown(dialog) == ["/example — a synthetic local command"]
        dialog.run_selected()
        assert sent == []  # the action waits until the palette has closed
        _pump(win)
        assert sent == ["/example"]

        # A library command is copied for the player to paste; it is never sent anywhere.
        dialog = PaletteDialog(manager, win)
        dialog.query.set("copy: /console")
        dialog.root.update()
        first = dialog.current()
        assert first["kind"] == "copy"
        dialog.run_selected()
        _pump(win)
        assert win.root.clipboard_get().startswith("/console ")
        assert sent == ["/example"] and runner.calls == []
        assert win.status.get() == "Copied to clipboard."

        # Advanced mode adds its entries after a refresh; Simple chat mode trims the list.
        dialog = PaletteDialog(manager, win)
        beginner = {row["label"] for row in dialog.rows}
        win.set_advanced_mode(True)
        _pump(win)
        dialog.refresh()
        advanced = {row["label"] for row in dialog.rows}
        assert "New Play session" in advanced and "New Play session" not in beginner
        assert any(label.startswith("Map pins › ") for label in advanced)
        dialog.refresh("privacy")
        assert dialog.query.get() == "privacy" and _shown(dialog) == ["Privacy mask regions…"]
        win.set_simple_mode(True)
        _pump(win)
        dialog.refresh()
        simple = {row["label"] for row in dialog.rows if row["kind"] == "menu"}
        assert "New chat" in simple and "WoW setup & addon health…" not in simple
        dialog.close()

        # A list with nothing in it says so, and a long one is capped with a count.
        empty = PaletteDialog(manager, win, rows_fn=lambda: [])
        assert empty.notice.get() == NO_ROWS and _shown(empty) == []
        empty.close()
        many = [_row(f"Synthetic action {n}", kind="menu") for n in range(PALETTE_MAX + 25)]
        crowded = PaletteDialog(manager, win, rows_fn=lambda: many)
        assert len(_shown(crowded)) == PALETTE_MAX
        assert f"first {PALETTE_MAX} of {PALETTE_MAX + 25}" in crowded.notice.get()
        crowded.close()
    finally:
        manager.close()


def test_window_rows_put_menu_entries_first(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    try:
        _pump(manager.window)
        kinds = [row["kind"] for row in window_rows(manager.window)]
        assert kinds[0] == "menu" and kinds == sorted(kinds, key=("menu", "command", "copy").index)
    finally:
        manager.close()


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("modern", 1.67)])
def test_palette_controls_stay_whole_at_minimum_size(desktop, tmp_path, theme, scaling):
    from test_minimum_size_fit import cut_on_every_tab, skip_unless_screen_holds
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    original = parent.tk.call("tk", "scaling")
    try:
        manager.interface = {**manager.interface, "theme": theme}
        manager.preview_interface(None)
        parent.tk.call("tk", "scaling", scaling)
        dialog = PaletteDialog(manager, win)
        top = dialog.root
        top.update()
        skip_unless_screen_holds(top)
        top.geometry("%dx%d" % top.minsize())
        cut = cut_on_every_tab(top)
        assert not cut, f"{top.minsize()} wants {top.winfo_reqwidth()}x{top.winfo_reqheight()}: " + "; ".join(cut)
        # The list keeps at least three whole rows under the field at the minimum size.
        _x, _y, _w, row_height = dialog.tree.bbox("0")
        assert dialog.tree.winfo_height() >= 3 * row_height
        # With no match the longer notice wraps instead of pushing a control out.
        dialog.query.set("zzz no such synthetic action")
        cut = cut_on_every_tab(top)
        assert not cut, "; ".join(cut)
    finally:
        parent.tk.call("tk", "scaling", original)
        manager.close()


# -- Tk: wiring into the Active window (menu entry, Ctrl+K, voice, local command rows) -----------

def _key(win, widget, sequence="<Control-k>"):
    widget.focus_force()
    win.root.update()
    widget.event_generate(sequence)
    win.root.update()


def _label_index(menu, label):
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and str(menu.entrycget(index, "label")) == label:
            return index
    raise AssertionError(f"{label} is not in the menu")


def _wait(win, done, *, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not done():
        assert time.monotonic() < deadline, "the window never reached the expected state"
        _pump(win, steps=1)


def test_ctrl_k_opens_the_palette_from_any_control_and_never_edits_the_draft(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    draft = "Unsent synthetic draft\nsecond line"
    try:
        _pump(win)
        win.editor.insert("1.0", draft)
        win.editor.mark_set("insert", "1.6")  # Tk's own Ctrl+K would delete the rest of this line
        transcript_before = win.transcript.get("1.0", "end-1c")
        assert manager._palette_dialog is None

        _key(win, win.editor)
        dialog = manager._palette_dialog
        assert isinstance(dialog, PaletteDialog) and not dialog.closed
        assert win.editor.get("1.0", "end-1c") == draft and win.editor.index("insert") == "1.6"
        assert dialog.notice.get() == NOTICE and dialog.query.get() == ""
        # The same key inside the palette puts it away again.
        _press(dialog, "<Control-k>")
        assert dialog.closed and manager._palette_dialog is None

        # From the transcript, the find field and a plain button (the window-wide binding).
        win.show_find()
        win.find_query.set("synthetic words")
        win.find_entry.icursor(3)
        for widget in (win.transcript, win.find_entry, win.send_button):
            _key(win, widget)
            opened = manager._palette_dialog
            assert isinstance(opened, PaletteDialog) and not opened.closed, str(widget)
            opened.close()
            assert manager._palette_dialog is None
        assert win.find_query.get() == "synthetic words"
        win.hide_find()

        # With Caps Lock on Tk reports the capital letter; the shortcut still works.
        _key(win, win.editor, "<Control-K>")
        capital = manager._palette_dialog
        assert isinstance(capital, PaletteDialog) and not capital.closed

        # Pressed again from the main window while it is open: the same palette, cleared and focused.
        capital.query.set("feed")
        capital.root.update()
        _key(win, win.editor)
        assert manager._palette_dialog is capital and not capital.closed
        assert capital.query.get() == "" and len(_shown(capital)) == len(capital.rows)
        capital.root.update()
        assert str(capital.root.focus_get()) == str(capital.entry)
        capital.close()

        assert win.editor.get("1.0", "end-1c") == draft
        assert win.transcript.get("1.0", "end-1c") == transcript_before
        assert runner.calls == []
    finally:
        manager.close()


def test_quick_actions_menu_entry_and_voice_open_one_palette_in_every_mode(desktop, tmp_path):
    from wow_helper.voice_commands import Interpreter
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        labels = _menu_labels(win.options_menu)
        assert labels[0] == "WoW setup & addon health…" and labels[1] == "AI access & API key…"
        assert labels.count(PALETTE_LABEL) == 1
        assert labels.index(PALETTE_LABEL) == labels.index("Instructions & Memory…") + 1

        win.options_menu.invoke(_label_index(win.options_menu, PALETTE_LABEL))
        dialog = manager._palette_dialog
        assert isinstance(dialog, PaletteDialog) and not dialog.closed
        assert manager.show_palette(win) is dialog
        # The palette lists the two other new entries and never itself.
        listed = [row["label"] for row in dialog.rows]
        assert "Addons…" in listed and "Saved notes…" in listed
        assert not [label for label in listed if label.casefold().startswith("quick actions")]
        dialog.root.event_generate("<Escape>")
        assert dialog.closed and manager._palette_dialog is None

        # Spoken: the label is the phrase; the action runs once Tk is idle.
        said = Interpreter(manager, win).handle("open quick actions")
        assert said.kind == "done" and manager._palette_dialog is None
        _pump(win)
        spoken = manager._palette_dialog
        assert isinstance(spoken, PaletteDialog) and not spoken.closed and spoken is not dialog
        spoken.close()

        # Simple chat mode keeps the entry and the shortcut.
        win.set_simple_mode(True)
        _pump(win)
        assert win.engine.simple_mode is True
        simple = _menu_labels(win.options_menu)
        assert PALETTE_LABEL in simple and "Addons…" in simple and "Saved notes…" in simple
        _key(win, win.editor)
        in_simple = manager._palette_dialog
        assert isinstance(in_simple, PaletteDialog) and not in_simple.closed
        assert "Start / Pause 30s observer" not in [row["label"] for row in in_simple.rows]

        # Quitting the companion closes an open palette with it.
        manager.close()
        assert in_simple.closed and manager._palette_dialog is None
    finally:
        manager.close()


def test_palette_local_command_rows_answer_without_an_ai_turn(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    manager = _manager(tk, parent, tmp_path, runner)
    win = manager.window
    try:
        _pump(win)

        def run(query):
            dialog = manager.show_palette(win)
            dialog.query.set(query)
            dialog.root.update()
            assert _shown(dialog)[0].startswith(query + " — "), _shown(dialog)
            _press(dialog, "<Return>")
            assert dialog.closed
            _pump(win)
            return win.transcript.get("1.0", "end-1c")

        # /quests with no install behind the window: the fixed local text, and no AI call.
        text = run("/quests")
        assert "No WoW snapshot found for Classic Forever. Run /reload in game first." in text
        assert runner.calls == []
        assert str(tmp_path) not in text

        # /copy before any reply says so and leaves the clipboard alone.
        win.root.clipboard_clear()
        win.root.clipboard_append("synthetic clipboard before")
        assert "There is no reply to copy yet." in run("/copy")
        assert win.root.clipboard_get() == "synthetic clipboard before"

        # One real question, then /copy puts that reply on the clipboard without another turn.
        assert win.send_text("What should I do next?") is True
        _wait(win, lambda: bool(win._reply_messages) and not win._main_busy)
        assert len(runner.calls) == 1 and win._reply_messages[-1] == "Synthetic reply."
        assert "Copying the last reply to the clipboard." in run("/copy")
        assert win.root.clipboard_get() == "Synthetic reply."
        assert len(runner.calls) == 1

        # /status reports from local state only.
        status = run("/status")
        assert "Companion status:" in status and "- Mode: Beginner" in status and "- Observer: paused" in status
        assert len(runner.calls) == 1
    finally:
        manager.close()
