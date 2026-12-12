"""Addons window: the list, staged changes, review, the one write and its undo, sets and copies.

Everything here is synthetic: account 000000000, realm ExampleRealm, characters Testchar and
Otherchar, made-up addon folders, and trees built under tmp_path. No real install is read.
"""

import threading
import time
from types import SimpleNamespace

import pytest

from wow_helper import addons, addons_ui, game_process
from wow_helper.addons_ui import AddonReviewDialog, AddonsDialog, SaveSetDialog

FLAVOR = "_forever_"
ACCOUNT, REALM, NAME, OTHER = "000000000", "ExampleRealm", "Testchar", "Otherchar"
PRIVATE = (ACCOUNT, REALM, NAME, OTHER)
LONG_TITLE = "Example Addon With A Very Long Title That Has To Wrap Inside A Narrow Window"


def toc(title="", interface="16001", deps="", optional="", version="1.0", notes="", author="", saved=""):
    lines = []
    for key, value in (("Interface", interface), ("Title", title), ("Version", version), ("Notes", notes),
                       ("Author", author), ("Dependencies", deps), ("OptionalDeps", optional),
                       ("SavedVariables", saved)):
        if value:
            lines.append(f"## {key}: {value}")
    return ("\r\n".join(lines) + "\r\nCore.lua\r\n").encode("utf-8")


ADDONS = {
    "ExampleAddon": toc("|cff33ccffExample|r Addon", deps="ExampleLib", optional="ExampleFresh",
                        notes="A made-up addon used only by the tests.", author="Example Author",
                        saved="ExampleAddonDB", version="1.2.3"),
    "ExampleLib": toc("Example Lib"),
    "ExampleOld": toc("Example Old", interface="11507"),
    "ExampleLoose": None,
    "ExampleFresh": toc("Example Fresh", version="2.5"),
    "ExampleNeedy": toc("Example Needy", deps="ExampleAbsent"),
    "WoWCompanion": toc("WoW Companion"),
}
STATE = (b"ExampleAddon: enabled\r\n"
         b"this line is not an addon entry\r\n"
         b"ExampleLib: disabled\r\n"
         b"ExampleOld: enabled\r\n"
         b"ExampleGone: enabled\r\n"
         b"ExampleNeedy: disabled\r\n"
         b"WoWCompanion: enabled\r\n")
OTHER_STATE = b"ExampleAddon: disabled\r\nExampleLib: enabled\r\nExampleFresh: enabled\r\n"
SUMMARY = "7 addons: 3 enabled, 2 disabled, 2 not set. 3 addons have problems."


def install(tmp_path, addon_map=ADDONS, state=STATE):
    root = tmp_path / "Games" / "Example Game"
    for folder, data in addon_map.items():
        target = root / FLAVOR / "Interface" / "AddOns" / folder
        target.mkdir(parents=True)
        if data is not None:
            (target / f"{folder}.toc").write_bytes(data)
    add_character(root, NAME, state)
    return root


def add_character(root, name, state, *, account=ACCOUNT, realm=REALM):
    person = root / FLAVOR / "WTF" / "Account" / account / realm / name
    person.mkdir(parents=True, exist_ok=True)
    if state is not None:
        (person / "AddOns.txt").write_bytes(state)
    return person / "AddOns.txt"


def list_path(root, name=NAME, *, account=ACCOUNT, realm=REALM):
    return root / FLAVOR / "WTF" / "Account" / account / realm / name / "AddOns.txt"


def world(tmp_path, addon_map=ADDONS, state=STATE):
    root = install(tmp_path, addon_map, state)
    person = addons.characters([root], FLAVOR)[0]
    return addons.scan([root], FLAVOR), person, (addons.read_state(person, wait=0) if state is not None else None)


def is_private_free(text, tmp_path):
    return (str(tmp_path) not in text and tmp_path.name not in text and "Example Game" not in text
            and not any(word in text for word in PRIVATE))


class RecordingRunner:
    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Synthetic answer.", "structured": None}


class Stage:
    """One Active Companion on the isolated desktop, and the addon dialogs opened over it."""

    def __init__(self, tk, parent, tmp_path):
        from wow_helper.active_window import ActiveCompanionManager
        self.tk, self.parent, self.tmp = tk, parent, tmp_path
        self.status = game_process.CLOSED      # str, or an exception instance to raise
        self.status_calls = 0
        self.runner = RecordingRunner()
        self.notices = []
        self.dialogs = []
        self.store_path = tmp_path / "runtime" / "addons" / "addons.json"
        self.backup_root = tmp_path / "runtime" / "addons" / "backups"
        root = tk.Toplevel(parent)
        root.withdraw()
        self.manager = ActiveCompanionManager(
            root, session_root=tmp_path / "sessions", config_path=tmp_path / "active-companion.json",
            settings_path=tmp_path / "companion.json", journal_storage=tmp_path / "chat",
            credential_path=tmp_path / "creds.json", runner=self.runner, roots_fn=lambda _c=None: [],
            lock_path=tmp_path / "ui.lock", run_kickoff=False)
        self.window = self.manager.window
        self.pump()

    def status_fn(self):
        self.status_calls += 1
        if isinstance(self.status, Exception):
            raise self.status
        return self.status

    def pump(self, steps=4):
        for _ in range(steps):
            if not self.window.closed:
                self.window._tick()
            self.manager.root.update()

    def open(self, wow=None, *, settle=True, **options):
        roots = [wow] if wow is not None else []
        options.setdefault("roots_fn", lambda _configured=None: list(roots))
        dialog = AddonsDialog(self.manager, self.window, settings_path=self.tmp / "companion.json",
                              status_fn=self.status_fn, backup_root=self.backup_root,
                              store_path=self.store_path, **options)
        dialog.notice.trace_add("write", lambda *_: self.notices.append(dialog.notice.get()))
        self.dialogs.append(dialog)
        if settle:
            self.settle(dialog)
        return dialog

    def settle(self, dialog, seconds=8.0):
        """Pump Tk until the dialog's background job, row re-wrap and typed filter are done."""
        deadline = time.monotonic() + seconds
        while True:
            self.manager.root.update()
            if dialog.closed or (dialog.future is None and dialog._wrap_after is None
                                 and dialog._filter_after is None):
                break
            assert time.monotonic() < deadline, "the addons dialog stayed busy"
            time.sleep(0.005)
        self.manager.root.update()
        return dialog

    def review(self, dialog):
        dialog.review_button.invoke()
        self.settle(dialog)
        return dialog.review

    def apply(self, dialog):
        review = self.review(dialog)
        assert review is not None, dialog.notice.get()
        review.apply_button.invoke()
        self.settle(dialog)
        return review

    def choose(self, box, label):
        assert label in box.cget("values"), (label, box.cget("values"))
        box.set(label)
        box.event_generate("<<ComboboxSelected>>")
        self.manager.root.update()

    def said(self, dialog):
        """Every text the dialogs have shown: notices, status lines, details and reviews."""
        parts = list(self.notices) + [dialog.notice.get(), dialog.context.get(), dialog.pending_text.get(),
                                      dialog.details.get("1.0", "end-1c")]
        if dialog.review is not None:
            parts += [dialog.review.notice.get(), dialog.review.summary.get("1.0", "end-1c")]
        return "\n".join(parts)

    def backups(self):
        if not self.backup_root.exists():
            return []
        return sorted(path for path in self.backup_root.rglob("*") if path.is_file())

    def close(self):
        for dialog in self.dialogs:
            dialog.close()
        self.manager.close()


@pytest.fixture
def stage(desktop, tmp_path, monkeypatch):
    # The dialog waits for the list to hold still before reading it; the tests need no wait.
    monkeypatch.setattr(addons_ui, "READ_WAIT", 0)
    tk, parent = desktop
    made = Stage(tk, parent, tmp_path)
    try:
        yield made
    finally:
        made.close()


def shown(dialog):
    return [row.addon.folder for row in dialog.shown]


def box_state(row):
    """'enabled', 'disabled' or 'not set', as the check box draws it."""
    if row.check.instate(["alternate"]):
        return "not set"
    return "enabled" if row.check.instate(["selected"]) else "disabled"


def row_indicator_keeps_the_dash(dialog):
    """True when list rows draw with the dialog's own check box element, which puts a not-set
    addon's dash ahead of the view-only look, and that element exists in the theme in use."""
    from tkinter import ttk
    style = ttk.Style(dialog.root)
    return (addons_ui.ROW_CHECK in str(style.layout(addons_ui.ROW_STYLE))
            and addons_ui.ROW_CHECK in style.element_names()
            and addons_ui.THEME_CHECK not in str(style.layout(addons_ui.ROW_STYLE)))


def texts(top, classes=("TButton",)):
    """Labels of the dialog's own controls; the window frame's title-bar buttons are left out."""
    found = []
    for child in top.winfo_children():
        if child.winfo_class() in classes and str(child.cget("style")) not in ("Window.TButton", "Close.TButton"):
            found.append(str(child.cget("text")))
        found += texts(child, classes)
    return found


# ---- helpers without Tk ----

def test_safe_status_passes_only_closed_and_running():
    assert addons_ui.safe_status(lambda: "closed") == "closed"
    assert addons_ui.safe_status(lambda: "running") == "running"
    for odd in ("unknown", "", None, "Closed", 0, True):
        assert addons_ui.safe_status(lambda: odd) == "unknown"

    def broken():
        raise OSError("synthetic failure")

    assert addons_ui.safe_status(broken) == "unknown"


def test_character_labels_show_the_account_only_when_there_are_several(tmp_path):
    root = install(tmp_path)
    add_character(root, OTHER, None)
    people = addons.characters([root], FLAVOR)
    assert addons_ui.character_labels(people) == ["Otherchar - ExampleRealm", "Testchar - ExampleRealm"]
    add_character(root, NAME, STATE, account=ACCOUNT + "B")
    people = addons.characters([root], FLAVOR)
    labels = addons_ui.character_labels(people)
    assert labels == ["Otherchar - ExampleRealm (account 1)", "Testchar - ExampleRealm (account 1)",
                      "Testchar - ExampleRealm (account 2)"]
    assert not any(ACCOUNT in label for label in labels)
    twin = [people[1], people[1]]
    assert addons_ui.character_labels(twin) == ["Testchar - ExampleRealm", "Testchar - ExampleRealm (2)"]
    assert addons_ui.character_labels(()) == []


def test_pick_character_prefers_selected_then_last_then_one_with_a_list(tmp_path):
    root = install(tmp_path)
    add_character(root, "Alphachar", None)
    add_character(root, OTHER, OTHER_STATE)
    alpha, other, test = addons.characters([root], FLAVOR)
    people = (alpha, other, test)
    assert addons_ui.pick_character(people) is other            # the first with an addon list
    assert addons_ui.pick_character(people, last=test.key) is test
    assert addons_ui.pick_character(people, prefer=alpha.key, last=test.key) is alpha
    assert addons_ui.pick_character(people, prefer="0" * 16, last="f" * 16) is other
    assert addons_ui.pick_character((alpha,)) is alpha
    assert addons_ui.pick_character(()) is None


def test_row_badges_name_each_condition_and_never_guess_an_unlisted_state(tmp_path):
    inventory, _person, state = world(tmp_path)
    issues = addons_ui.issues_by_folder(inventory, state)

    def badges(folder, wanted=None, **options):
        found = addons_ui.issues_by_folder(inventory, state, wanted) if wanted else issues
        current = addons.effective_state(state, folder, wanted)
        return addons_ui.row_badges(inventory.get(folder), current, found.get(folder.casefold(), ()), inventory,
                                    pending=bool(wanted) and folder in wanted, **options)

    assert badges("ExampleAddon") == ("Needs Example Lib (disabled)",)
    assert badges("ExampleLib") == ()
    assert badges("ExampleOld") == ("Out of date",)
    assert badges("ExampleLoose") == ("Not set", "No toc file")
    assert badges("ExampleFresh") == ("Not set",)
    assert badges("ExampleNeedy") == ()
    assert badges("WoWCompanion") == ("Companion",)
    # Pending toggles change the badges, and a requirement that is not installed is named.
    assert badges("ExampleNeedy", {"ExampleNeedy": True}) == ("Pending", "Missing ExampleAbsent")
    assert badges("ExampleAddon", {"ExampleLib": True}) == ()
    assert badges("ExampleFresh", {"ExampleFresh": False}) == ("Pending",)
    # Without an addon list there is nothing to call "not set".
    assert badges("ExampleFresh", listed=False) == ()
    for folder in ADDONS:
        assert not {"Enabled", "Disabled"} & set(badges(folder))


def test_matching_addons_filters_by_text_and_view(tmp_path):
    inventory, _person, state = world(tmp_path)

    def found(**options):
        return [addon.folder for addon in addons_ui.matching_addons(inventory, state, **options)]

    everything = ["ExampleAddon", "ExampleFresh", "ExampleLib", "ExampleNeedy", "ExampleOld", "ExampleLoose",
                  "WoWCompanion"]
    assert found() == everything                                   # by title, so "Example Old" < "ExampleLoose"
    assert found(view="Enabled") == ["ExampleAddon", "ExampleOld", "WoWCompanion"]
    assert found(view="Disabled") == ["ExampleLib", "ExampleNeedy"]
    assert found(view="Not set") == ["ExampleFresh", "ExampleLoose"]
    assert found(view="Problems") == ["ExampleAddon", "ExampleOld", "ExampleLoose"]
    assert found(query="  LIB ") == ["ExampleLib"]
    assert found(query="example author") == ["ExampleAddon"]       # the author is searched too
    assert found(query="wowcompanion") == ["WoWCompanion"]         # and the folder name
    assert found(query="old", view="Disabled") == []
    assert found(query="no such addon") == []
    # Pending toggles move an addon between views before anything is written.
    wanted = {"ExampleLib": True, "ExampleFresh": False}
    assert found(wanted=wanted, view="Disabled") == ["ExampleFresh", "ExampleNeedy"]
    assert found(wanted=wanted, view="Problems") == ["ExampleOld", "ExampleLoose"]
    assert addons_ui.state_counts(inventory, state, wanted) == {"enabled": 4, "disabled": 2, "unlisted": 1}
    assert addons_ui.summary_line(inventory, state) == SUMMARY
    assert addons_ui.summary_line(addons.Inventory(FLAVOR), None) == "No addons are installed for this edition."


def test_detail_and_summary_text_use_titles_and_header_fields_only(tmp_path):
    inventory, _person, state = world(tmp_path)
    issues = addons_ui.issues_by_folder(inventory, state)
    text = addons_ui.detail_text(inventory.get("ExampleAddon"), inventory, state, {"ExampleFresh": True},
                                 issues["exampleaddon"])
    assert text.splitlines()[0] == "Example Addon  1.2.3"
    assert "Folder: ExampleAddon" in text
    assert "In this character's list: enabled." in text
    assert "Author: Example Author" in text and "A made-up addon used only by the tests." in text
    assert "Requires: Example Lib (disabled)" in text
    assert "Optional: Example Fresh (enabled)" in text                 # the pending toggle shows
    assert "Saved variables: ExampleAddonDB" in text
    assert "Problem: it needs Example Lib, which is disabled." in text
    needy = addons_ui.detail_text(inventory.get("ExampleNeedy"), inventory, state)
    assert "Requires: ExampleAbsent (not installed)" in needy
    fresh = addons_ui.detail_text(inventory.get("ExampleFresh"), inventory, state, {"ExampleFresh": False})
    assert "In this character's list: not set. Pending: disable." in fresh
    loose = addons_ui.detail_text(inventory.get("ExampleLoose"), inventory, state)
    assert "no toc file" in loose and "Author" not in loose
    old = addons_ui.detail_text(inventory.get("ExampleOld"), inventory, None)
    assert "Out of date" in old and "character's list" not in old
    summary = addons_ui.summary_text(inventory, state)
    assert "7 addons installed for Classic Forever." in summary
    assert "3 enabled, 2 disabled, 2 not set" in summary
    assert "1 addon in the list is not installed here." in summary and "ExampleGone" not in summary
    for body in (text, needy, fresh, loose, old, summary):
        assert is_private_free(body, tmp_path)


def test_review_text_groups_changes_and_marks_unlisted_ones(tmp_path):
    inventory, person, state = world(tmp_path)
    plan = addons.plan(person, state, {"ExampleAddon": False, "ExampleNeedy": True, "ExampleFresh": True,
                                       "ExampleOld": False}, inventory=inventory)
    text = addons_ui.review_text(plan, inventory)
    assert text.splitlines()[:6] == ["Enable (2):", "  Example Fresh (was not set)", "  Example Needy",
                                     "Disable (2):", "  Example Addon", "  Example Old"]
    assert "Notes:" in text and "Example Needy needs ExampleAbsent, which is not installed." in text
    with_dep = addons.plan(person, addons.parse_state(b"ExampleAddon: disabled\r\n"), {"ExampleAddon": True},
                           inventory=inventory)
    text = addons_ui.review_text(with_dep, inventory)
    assert text.splitlines() == ["Enable (1):", "  Example Addon", "Also enabling (1):",
                                 "  Example Lib (needed by Example Addon, was not set)"]
    empty = addons.plan(person, state, {}, inventory=inventory)
    assert addons_ui.review_text(empty, inventory) == "No changes to apply."
    assert addons_ui.applied_text(1) == "Applied 1 change. Start WoW to load it."
    assert addons_ui.applied_text(3) == "Applied 3 changes. Start WoW to load them."


def test_setup_choices_list_sets_first_then_other_characters_with_a_list(tmp_path):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    add_character(root, "Emptychar", None)
    people = addons.characters([root], FLAVOR)
    labels = addons_ui.character_labels(people)
    store = addons.save_set(addons.save_set({}, "Raid", {"ExampleLib": True}), "alts", {"ExampleOld": False})
    current = next(person for person in people if person.name == NAME)
    rows = addons_ui.setup_choices(store, people, labels, current)
    assert [(label, kind) for label, kind, _value in rows] == [
        ("alts", "set"), ("Raid", "set"), ("Copy from Otherchar - ExampleRealm", "copy")]
    assert rows[2][2].name == OTHER
    assert addons_ui.setup_choices({}, people, labels, None)[-1][0] == "Copy from Testchar - ExampleRealm"


# ---- the list ----

def test_rows_show_three_states_badges_and_details(stage, tmp_path):
    dialog = stage.open(install(tmp_path))
    assert dialog.root.title() == "Addons" and not dialog.closed
    assert shown(dialog) == ["ExampleAddon", "ExampleFresh", "ExampleLib", "ExampleNeedy", "ExampleOld",
                             "ExampleLoose", "WoWCompanion"]
    assert [row.check.cget("text") for row in dialog.shown][:3] == ["Example Addon", "Example Fresh", "Example Lib"]
    assert {row.addon.folder: box_state(row) for row in dialog.shown} == {
        "ExampleAddon": "enabled", "ExampleFresh": "not set", "ExampleLib": "disabled", "ExampleNeedy": "disabled",
        "ExampleOld": "enabled", "ExampleLoose": "not set", "WoWCompanion": "enabled"}
    assert dialog.row("examplefresh").badges == ("Not set",)
    assert dialog.row("ExampleAddon").badges == ("Needs Example Lib (disabled)",)
    assert dialog.row("ExampleOld").badges == ("Out of date",)
    assert dialog.row("ExampleLoose").badges == ("Not set", "No toc file")
    assert dialog.row("WoWCompanion").badges == ("Companion",)
    assert dialog.row("ExampleAddon").meta.cget("text") == "1.2.3 · Needs Example Lib (disabled)"
    assert dialog.row("ExampleFresh").meta.cget("text") == "2.5 · Not set"
    assert dialog.row("ExampleLoose").meta.cget("text") == "Not set · No toc file"
    assert all(row.check.instate(["!disabled"]) for row in dialog.shown)
    assert all(str(row.check.cget("style")) == addons_ui.ROW_STYLE for row in dialog.shown)

    assert dialog.notice.get() == SUMMARY
    assert dialog.context.get() == "Classic Forever · WoW is closed · showing 7 of 7"
    assert dialog.pending_text.get() == "No changes pending"
    assert dialog.character_choice.get() == "Testchar - ExampleRealm"
    assert list(dialog.character_choice.cget("values")) == ["Testchar - ExampleRealm"]
    assert not dialog.setup_row.winfo_manager()                       # the setup button is for a missing install
    for name in ("review_button", "discard_button", "undo_button", "load_button", "delete_set_button"):
        assert getattr(dialog, name).instate(["disabled"]), name
    for name in ("refresh_button", "save_set_button", "copy_button", "draft_button"):
        assert getattr(dialog, name).instate(["!disabled"]), name

    # With nothing selected the pane summarizes; selecting a row shows its header fields.
    assert "1 addon in the list is not installed here." in dialog.details.get("1.0", "end-1c")
    dialog.select("ExampleAddon")
    details = dialog.details.get("1.0", "end-1c")
    assert details.startswith("Example Addon  1.2.3") and "Requires: Example Lib (disabled)" in details
    assert "Saved variables: ExampleAddonDB" in details
    assert str(dialog.details.cget("state")) == "disabled"
    dialog.select("no such folder")
    assert dialog.selected == "ExampleAddon"
    assert is_private_free(stage.said(dialog), tmp_path)

    # No button can be mistaken for the chat's Send by a spoken "send".
    labels = texts(dialog.root)
    assert {"Refresh", "Load", "Save as set…", "Delete set", "Review changes…", "Discard changes",
            "Undo last apply", "Copy addon list", "Put list in chat draft", "Close"} <= set(labels)
    assert not [label for label in labels if label.casefold().startswith("send")]
    assert dialog.editors == {"filter": dialog.filter}


def test_filter_and_view_narrow_the_list(stage, tmp_path):
    dialog = stage.open(install(tmp_path))
    dialog.set_filter("  example   l ")
    assert dialog.filter_text() == "example l"
    assert shown(dialog) == ["ExampleLib"]
    assert dialog.context.get().endswith("showing 1 of 7")

    # Typed or dictated text reaches the list through the field's own change event, once it rests.
    dialog.filter.delete("1.0", "end")
    dialog.filter.insert("1.0", "old")
    dialog.filter.event_generate("<<Modified>>")
    assert dialog._filter_after is not None and shown(dialog) == ["ExampleLib"]
    stage.settle(dialog)
    assert shown(dialog) == ["ExampleOld"]
    dialog.filter.delete("1.0", "end")
    dialog.filter.event_generate("<KeyRelease>")
    stage.settle(dialog)
    assert len(dialog.shown) == 7
    # Enter filters at once and never adds a line to the one-line field.
    dialog.filter.insert("1.0", "fresh")
    assert dialog._filter_enter() == "break"
    assert shown(dialog) == ["ExampleFresh"] and dialog._filter_after is None
    assert dialog.filter.get("1.0", "end-1c") == "fresh"
    dialog.set_filter("")

    stage.choose(dialog.view_choice, "Problems")
    assert shown(dialog) == ["ExampleAddon", "ExampleOld", "ExampleLoose"]
    stage.choose(dialog.view_choice, "Not set")
    assert shown(dialog) == ["ExampleFresh", "ExampleLoose"]
    stage.choose(dialog.view_choice, "Enabled")
    assert shown(dialog) == ["ExampleAddon", "ExampleOld", "WoWCompanion"]
    stage.choose(dialog.view_choice, "Disabled")
    assert shown(dialog) == ["ExampleLib", "ExampleNeedy"]
    assert list(dialog.view_choice.cget("values")) == ["All", "Enabled", "Disabled", "Not set", "Problems"]

    # Nothing matches: the list says so instead of going blank.
    dialog.set_filter("companion")
    assert shown(dialog) == [] and dialog.empty.winfo_manager()
    assert dialog.empty.cget("text") == "No addons match the filter and view."
    stage.choose(dialog.view_choice, "All")
    assert shown(dialog) == ["WoWCompanion"] and not dialog.empty.winfo_manager()

    # A row hidden by the filter leaves the details pane.
    dialog.select("WoWCompanion")
    dialog.set_filter("lib")
    assert dialog.selected is None and "7 addons installed" in dialog.details.get("1.0", "end-1c")


def test_query_argument_prefills_the_filter_and_refresh_can_replace_it(stage, tmp_path):
    dialog = stage.open(install(tmp_path), query="  fresh \n ")
    assert dialog.filter_text() == "fresh" and shown(dialog) == ["ExampleFresh"]
    dialog.refresh(query="needy")
    stage.settle(dialog)
    assert dialog.filter.get("1.0", "end-1c") == "needy" and shown(dialog) == ["ExampleNeedy"]
    dialog.refresh(query="")
    stage.settle(dialog)
    assert len(dialog.shown) == 7


def test_list_shows_at_most_the_row_limit_and_says_so(stage, tmp_path, monkeypatch):
    monkeypatch.setattr(addons_ui, "ROWS_MAX", 3)
    dialog = stage.open(install(tmp_path))
    assert shown(dialog) == ["ExampleAddon", "ExampleFresh", "ExampleLib"]
    assert dialog.more.winfo_manager()
    assert dialog.more.cget("text") == "Showing the first 3 of 7 addons. Use the filter to narrow the list."
    assert dialog.context.get().endswith("showing 3 of 7")
    dialog.set_filter("needy")
    assert shown(dialog) == ["ExampleNeedy"] and not dialog.more.winfo_manager()


def test_long_rows_wrap_inside_a_narrow_window(stage, tmp_path):
    addon_map = dict(ADDONS)
    addon_map["ExampleLong"] = toc(LONG_TITLE, deps="ExampleLib, ExampleAbsent, ExampleMissingToo",
                                   version="10.20.30-synthetic")
    root = install(tmp_path, addon_map, STATE + b"ExampleLong: enabled\r\n")
    dialog = stage.open(root)
    top = dialog.root
    top.geometry("%dx%d" % top.minsize())
    stage.settle(dialog)
    row = dialog.row("ExampleLong")
    assert row.badges == ("Needs Example Lib (disabled)", "Missing ExampleAbsent", "Missing ExampleMissingToo")
    room = dialog.canvas.winfo_width()
    for item in dialog.shown:
        assert item.frame.winfo_reqwidth() <= room, (item.addon.folder, item.frame.winfo_reqwidth(), room)
        assert item.check.winfo_width() >= item.check.winfo_reqwidth() - 1
        assert item.meta.winfo_width() >= item.meta.winfo_reqwidth() - 1
    # The long title and its badges take more than one line instead of being cut.
    assert row.frame.winfo_height() > dialog.row("ExampleLib").frame.winfo_height()
    assert row.check.cget("text") == LONG_TITLE
    # Wider again, the same row needs fewer lines.
    tall = row.frame.winfo_height()
    top.geometry("%dx%d" % (top.minsize()[0] * 2, top.minsize()[1]))
    stage.settle(dialog)
    assert row.frame.winfo_height() < tall


def test_keyboard_focus_scrolls_the_row_into_view_and_shows_its_details(stage, tmp_path):
    addon_map = {f"ExampleBulk{number:02d}": toc(f"Example Bulk {number:02d}") for number in range(40)}
    dialog = stage.open(install(tmp_path, addon_map, b"ExampleBulk00: enabled\r\n"))
    top = dialog.root
    top.geometry("%dx%d" % top.minsize())
    stage.settle(dialog)
    assert dialog.canvas.yview()[1] < 1.0                       # the list is longer than its viewport
    last = dialog.shown[-1]
    dialog._row_focused(last.addon.folder)
    stage.pump()
    first, final = dialog.canvas.yview()
    assert final == pytest.approx(1.0, abs=0.01) and first > 0
    assert dialog.selected == last.addon.folder
    assert dialog.details.get("1.0", "end-1c").startswith("Example Bulk 39")
    dialog._row_focused(dialog.shown[0].addon.folder)
    stage.pump()
    assert dialog.canvas.yview()[0] == 0.0
    # A box changed while out of view (as hands-free voice can) is scrolled to, so the change shows.
    hidden = dialog.shown[30]
    hidden.check.invoke()
    stage.pump()
    first, final = dialog.canvas.yview()
    span = dialog.rows_frame.winfo_height()
    row_top, row_bottom = hidden.frame.winfo_y(), hidden.frame.winfo_y() + hidden.frame.winfo_height()
    assert first * span <= row_top and row_bottom <= final * span
    assert dialog.wanted == {hidden.addon.folder: True} and dialog.selected == hidden.addon.folder
    # A box already in view does not move the list.
    before = dialog.canvas.yview()
    dialog.shown[29].check.invoke()
    stage.pump()
    assert dialog.canvas.yview() == before
    # The wheel scrolls the list, and only while there is more to see.
    dialog._row_focused(dialog.shown[0].addon.folder)
    stage.pump()
    dialog._wheel(SimpleNamespace(delta=-120))
    assert dialog.canvas.yview()[0] > 0.0
    dialog.set_filter("bulk 07")
    stage.pump()
    assert dialog.canvas.yview() == (0.0, 1.0)
    dialog._wheel(SimpleNamespace(delta=-120))
    assert dialog.canvas.yview() == (0.0, 1.0)


# ---- staging: nothing is written before Apply ----

def test_toggling_stages_changes_in_memory_and_writes_nothing(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    before, stamp = path.read_bytes(), path.stat().st_mtime_ns
    dialog = stage.open(root)

    dialog.row("ExampleLib").check.invoke()                    # disabled -> enabled
    dialog.row("ExampleOld").check.invoke()                    # enabled -> disabled
    assert dialog.wanted == {"ExampleLib": True, "ExampleOld": False}
    assert dialog.pending_text.get() == "2 changes pending"
    assert box_state(dialog.row("ExampleLib")) == "enabled" and box_state(dialog.row("ExampleOld")) == "disabled"
    assert dialog.row("ExampleLib").badges == ("Pending",)
    assert dialog.row("ExampleAddon").badges == ()             # its requirement is no longer disabled
    assert dialog.review_button.instate(["!disabled"]) and dialog.discard_button.instate(["!disabled"])
    assert dialog.selected == "ExampleOld"                      # the last toggled row shows its details
    assert "Pending: disable." in dialog.details.get("1.0", "end-1c")

    # A not-set row cycles to enabled, then disabled, and is never called either before a click.
    fresh = dialog.row("ExampleFresh")
    assert box_state(fresh) == "not set"
    fresh.check.invoke()
    assert box_state(fresh) == "enabled" and dialog.wanted["ExampleFresh"] is True
    fresh.check.invoke()
    assert box_state(fresh) == "disabled" and dialog.wanted["ExampleFresh"] is False
    assert fresh.badges == ("Pending",)
    assert box_state(dialog.row("ExampleLoose")) == "not set"

    # Toggling back to what the list already says drops the pending change.
    dialog.row("ExampleOld").check.invoke()
    assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": False}
    assert dialog.pending_text.get() == "2 changes pending"

    # Opening the review, changing its option and cancelling still write nothing.
    review = stage.review(dialog)
    assert isinstance(review, AddonReviewDialog) and not review.closed
    review.include_check.invoke()
    review.close()
    stage.pump()
    assert dialog.review is None and dialog.wanted == {"ExampleLib": True, "ExampleFresh": False}

    dialog.discard_button.invoke()
    assert dialog.wanted == {} and dialog.pending_text.get() == "No changes pending"
    assert dialog.notice.get() == "Discarded 2 pending changes. Nothing was written."
    assert box_state(fresh) == "not set" and box_state(dialog.row("ExampleLib")) == "disabled"
    assert dialog.review_button.instate(["disabled"])

    assert path.read_bytes() == before and path.stat().st_mtime_ns == stamp
    assert stage.backups() == [] and not stage.store_path.exists()
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["AddOns.txt"]
    assert is_private_free(stage.said(dialog), tmp_path)


def test_stage_refuses_unknown_addons_and_view_only_lists(stage, tmp_path):
    dialog = stage.open(install(tmp_path))
    assert dialog.stage("ExampleGone", True) is False          # listed but not installed
    assert dialog.stage("examplelib", True) is True            # case is ignored; the real folder name is kept
    assert dialog.wanted == {"ExampleLib": True}
    assert dialog.stage("ExampleLib", False) is True           # back to what the list says
    assert dialog.wanted == {}


@pytest.mark.parametrize("status,notice", [
    ("running", "WoW is running: view only. The game rewrites this list when it exits, so close WoW to change "
                "addons."),
    ("unknown", "Could not confirm WoW is closed: view only."),
    ("something else", "Could not confirm WoW is closed: view only."),
    (RuntimeError("synthetic failure"), "Could not confirm WoW is closed: view only."),
])
def test_running_or_unknown_game_makes_the_list_view_only(stage, tmp_path, status, notice):
    root = install(tmp_path)
    before = list_path(root).read_bytes()
    stage.status = status
    dialog = stage.open(root)
    assert dialog.notice.get() == f"{notice} {SUMMARY}"
    assert ("WoW is running" if status == "running" else "WoW status unknown") in dialog.context.get()
    assert len(dialog.shown) == 7 and all(row.check.instate(["disabled"]) for row in dialog.shown)
    # A view-only row still shows which of the three states it is in.
    assert {row.addon.folder: box_state(row) for row in dialog.shown} == {
        "ExampleAddon": "enabled", "ExampleFresh": "not set", "ExampleLib": "disabled", "ExampleNeedy": "disabled",
        "ExampleOld": "enabled", "ExampleLoose": "not set", "WoWCompanion": "enabled"}
    assert row_indicator_keeps_the_dash(dialog)
    assert dialog.review_button.instate(["disabled"])
    for name in ("undo_button", "load_button", "discard_button"):
        assert getattr(dialog, name).instate(["disabled"]), name
    # A click on a view-only box changes nothing, and neither does staging from code.
    lib = dialog.row("ExampleLib")
    lib.check.invoke()
    assert dialog.stage("ExampleLib", True) is False
    assert dialog.wanted == {} and box_state(lib) == "disabled"
    dialog.review_changes()
    stage.settle(dialog)
    assert dialog.review is None
    # Reading still works: details, filter, copy.
    dialog.select("ExampleLib")
    assert dialog.details.get("1.0", "end-1c").startswith("Example Lib")
    assert dialog.copy_button.instate(["!disabled"]) and dialog.save_set_button.instate(["!disabled"])
    assert list_path(root).read_bytes() == before and stage.backups() == []

    # Once the game is closed, Refresh makes the list editable again.
    stage.status = "closed"
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert dialog.notice.get() == SUMMARY
    assert all(row.check.instate(["!disabled"]) for row in dialog.shown)
    lib.check.invoke()
    assert dialog.review_button.instate(["!disabled"])


def test_review_checks_the_game_again_and_refuses_when_it_started(stage, tmp_path):
    root = install(tmp_path)
    before = list_path(root).read_bytes()
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    calls = stage.status_calls
    stage.status = "running"
    assert stage.review(dialog) is None
    assert stage.status_calls == calls + 1                      # the game was checked again for the review
    assert dialog.notice.get().startswith("WoW is running: view only.")
    assert dialog.review_button.instate(["disabled"]) and dialog.row("ExampleLib").check.instate(["disabled"])
    # The staged change waits; it is still shown and can be discarded.
    assert dialog.wanted == {"ExampleLib": True} and dialog.pending_text.get() == "1 change pending"
    assert dialog.discard_button.instate(["!disabled"])
    assert list_path(root).read_bytes() == before and stage.backups() == []


def test_review_notices_a_list_that_changed_on_disk(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    dialog.row("ExampleOld").check.invoke()
    changed = STATE.replace(b"ExampleLib: disabled", b"ExampleLib: enabled")
    path.write_bytes(changed)
    assert stage.review(dialog) is None
    assert dialog.notice.get() == "The addon list changed on disk. Check the list, then review again."
    # The toggle the new list already satisfies is dropped; the other one stays staged.
    assert dialog.wanted == {"ExampleOld": False}
    assert box_state(dialog.row("ExampleLib")) == "enabled" and dialog.row("ExampleLib").badges == ()
    assert path.read_bytes() == changed and stage.backups() == []
    # Reviewing again now works against the list as it is.
    review = stage.review(dialog)
    assert review is not None and review.summary.get("1.0", "end-1c") == "Disable (1):\n  Example Old"


# ---- review, apply and undo ----

def test_review_lists_changes_and_replans_for_required_addons(stage, tmp_path):
    root = install(tmp_path, state=b"ExampleAddon: disabled\r\nExampleLib: disabled\r\nExampleOld: enabled\r\n")
    path = list_path(root)
    before = path.read_bytes()
    dialog = stage.open(root)
    dialog.row("ExampleAddon").check.invoke()
    dialog.row("ExampleOld").check.invoke()
    assert not any(label == "Apply changes" for label in texts(dialog.root))   # only the review can apply
    review = stage.review(dialog)
    assert review.root.title() == "Review addon changes"
    assert review.include.get() is True
    assert review.summary.get("1.0", "end-1c") == (
        "Enable (1):\n  Example Addon\nAlso enabling (1):\n  Example Lib (needed by Example Addon)\n"
        "Disable (1):\n  Example Old")
    assert review.notice.get() == ("3 changes for the selected character. "
                                   "Nothing is written until you press Apply changes.")
    assert review.apply_button.instate(["!disabled"]) and str(review.apply_button.cget("style")) == "Primary.TButton"
    assert set(texts(review.root)) >= {"Apply changes", "Cancel"} and "Close" not in texts(review.root)
    assert texts(review.root, ("TCheckbutton",)) == ["Enable required addons too"]
    # While the review is open the list behind it cannot be changed.
    assert all(row.check.instate(["disabled"]) for row in dialog.shown)
    assert dialog.review_button.instate(["disabled"]) and dialog.refresh_button.instate(["disabled"])

    review.include_check.invoke()
    assert review.include.get() is False and len(review.plan.changes) == 2
    text = review.summary.get("1.0", "end-1c")
    assert "Also enabling" not in text and "Example Addon needs Example Lib, which is disabled." in text
    assert review.notice.get().startswith("2 changes for the selected character.")
    review.include_check.invoke()
    assert len(review.plan.changes) == 3
    assert path.read_bytes() == before and stage.backups() == []

    review.apply_button.invoke()
    stage.settle(dialog)
    assert review.closed and dialog.review is None
    assert path.read_bytes() == b"ExampleAddon: enabled\r\nExampleLib: enabled\r\nExampleOld: disabled\r\n"
    assert dialog.notice.get() == "Applied 3 changes. Start WoW to load them."
    assert dialog.wanted == {} and dialog.pending_text.get() == "No changes pending"
    assert all(row.check.instate(["!disabled"]) for row in dialog.shown)
    assert is_private_free(stage.said(dialog), tmp_path)


def test_apply_then_undo_restores_the_exact_bytes(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    original = path.read_bytes()
    dialog = stage.open(root)
    key = dialog.character.key
    dialog.row("ExampleLib").check.invoke()
    dialog.row("ExampleOld").check.invoke()
    dialog.row("ExampleFresh").check.invoke()                   # not set -> enabled
    calls = stage.status_calls
    review = stage.apply(dialog)
    assert review.closed and stage.status_calls == calls + 2    # once for the review, once inside the write

    written = path.read_bytes()
    assert written == (original.replace(b"ExampleLib: disabled", b"ExampleLib: enabled")
                       .replace(b"ExampleOld: enabled", b"ExampleOld: disabled") + b"ExampleFresh: enabled\r\n")
    # Unknown lines, addons that are not installed and untouched not-set addons keep their bytes.
    assert b"this line is not an addon entry\r\nExampleLib" in written and b"ExampleGone: enabled\r\n" in written
    assert b"ExampleLoose" not in written
    assert dialog.notice.get() == "Applied 3 changes. Start WoW to load them."
    assert box_state(dialog.row("ExampleFresh")) == "enabled" and dialog.row("ExampleFresh").badges == ()
    assert dialog.wanted == {} and dialog.undo_button.instate(["!disabled"])
    saved = stage.backups()
    assert len(saved) == 1 and saved[0].read_bytes() == original and saved[0].parent.name == key
    receipt = addons.receipt_for(addons.load_store(stage.store_path), key)
    assert receipt is not None and receipt.changed == 3 and receipt.backup_name == saved[0].name
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["AddOns.txt"]   # no temporary file left

    # The undo record survives closing the window.
    dialog.close()
    dialog = stage.open(root)
    assert dialog.undo_button.instate(["!disabled"])
    dialog.undo_button.invoke()
    stage.settle(dialog)
    assert path.read_bytes() == original
    assert dialog.notice.get() == "Restored the addon list from before the last apply. Start WoW to load it."
    assert dialog.undo_button.instate(["disabled"])
    assert addons.receipt_for(addons.load_store(stage.store_path), key) is None
    assert box_state(dialog.row("ExampleFresh")) == "not set" and box_state(dialog.row("ExampleLib")) == "disabled"
    assert is_private_free(stage.said(dialog), tmp_path)
    assert is_private_free(stage.store_path.read_text(encoding="utf-8"), tmp_path)


def test_undo_is_off_once_the_list_changed_and_refuses_a_late_change(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    stage.apply(dialog)
    assert dialog.undo_button.instate(["!disabled"])
    # The game (or anything else) rewrites the list after the window read it.
    later = path.read_bytes() + b"ExampleFresh: disabled\r\n"
    path.write_bytes(later)
    dialog.undo_button.invoke()
    stage.settle(dialog)
    assert path.read_bytes() == later
    assert dialog.notice.get().startswith("The addon list changed after the last apply, so it was not restored.")
    assert dialog.undo_button.instate(["disabled"])              # the fresh read no longer matches the record
    assert box_state(dialog.row("ExampleFresh")) == "disabled"
    assert len(stage.backups()) == 1


@pytest.mark.parametrize("failure,message", [
    ("running", addons.GameRunning.message),
    ("unknown", addons.GameUnknown.message),
    ("raises", addons.GameUnknown.message),
    ("changed", addons.StaleState.message),
    ("gone", addons.NoStateFile.message),
])
def test_apply_failures_show_fixed_text_change_nothing_and_do_not_retry(stage, tmp_path, failure, message):
    root = install(tmp_path)
    path = list_path(root)
    original = path.read_bytes()
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    review = stage.review(dialog)
    expected = original
    if failure == "changed":
        expected = original + b"ExampleFresh: enabled\r\n"
        path.write_bytes(expected)
    elif failure == "gone":
        path.unlink()
        expected = None
    else:
        stage.status = OSError("synthetic failure") if failure == "raises" else failure
    calls = stage.status_calls
    review.apply_button.invoke()
    stage.settle(dialog)

    assert review.closed and dialog.review is None
    assert dialog.notice.get().startswith(message), dialog.notice.get()
    if expected is None:
        assert not path.exists()                                # the list is never created
    else:
        assert path.read_bytes() == expected
    assert stage.backups() == [] and not stage.store_path.exists()
    assert sorted(entry.name for entry in path.parent.iterdir()) == (["AddOns.txt"] if expected is not None else [])
    # One write attempt, then one fresh look at the game and the list. No second attempt.
    assert stage.status_calls == calls + 2
    assert dialog.undo_button.instate(["disabled"])
    assert is_private_free(stage.said(dialog), tmp_path)
    if failure in ("running", "unknown", "raises"):
        assert "view only" in dialog.notice.get() and dialog.review_button.instate(["disabled"])
        assert dialog.wanted == {"ExampleLib": True}            # still staged for when the game is closed
    elif failure == "changed":
        assert box_state(dialog.row("ExampleFresh")) == "enabled" and dialog.wanted == {"ExampleLib": True}
    else:
        assert all(row.check.instate(["disabled"]) for row in dialog.shown)


def test_apply_needs_the_review_and_runs_once_per_press(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    review = stage.review(dialog)
    plan = review.plan
    review.apply_button.invoke()
    # A second press while the write runs does nothing, and the box cannot change the plan under it.
    assert review.apply_button.instate(["disabled"]) and review.include_check.instate(["disabled"])
    review.apply()
    review.replan()
    assert review.plan is plan
    stage.settle(dialog)
    assert len(stage.backups()) == 1
    assert path.read_bytes() == STATE.replace(b"ExampleLib: disabled", b"ExampleLib: enabled")
    # With nothing staged there is nothing to review.
    dialog.review_changes()
    stage.settle(dialog)
    assert dialog.review is None and len(stage.backups()) == 1


def test_review_with_only_a_blizzard_or_no_op_plan_cannot_apply(stage, tmp_path):
    root = install(tmp_path)
    dialog = stage.open(root)
    person, state = dialog.character, dialog.state
    review = AddonReviewDialog(dialog, person, state, {"ExampleAddon": True}, dialog.inventory)
    try:
        stage.pump()
        assert review.plan.changes == () and review.apply_button.instate(["disabled"])
        assert review.notice.get() == "There are no changes to apply."
        assert review.summary.get("1.0", "end-1c") == "No changes to apply."
        review.apply()
        stage.pump()
        assert dialog.future is None and stage.backups() == []
        # A request the planner refuses shows its fixed text.
        review.wanted = {"Bad:Name": True}
        review.replan()
        assert review.plan is None and review.notice.get() == "That addon change is not valid."
        assert review.apply_button.instate(["disabled"])
    finally:
        review.close()
    assert list_path(root).read_bytes() == STATE


# ---- notices for a missing list, install or character ----

def test_character_without_an_addon_list_is_view_only(stage, tmp_path):
    root = install(tmp_path, state=None)
    dialog = stage.open(root)
    assert dialog.notice.get() == "This character has no addon list yet. Log in once and change any addon in game."
    assert dialog.character_choice.get() == "Testchar - ExampleRealm"
    assert len(dialog.shown) == 7 and all(row.check.instate(["disabled"]) for row in dialog.shown)
    # Nothing is known about any addon, so no row claims a state and none is badged "Not set".
    assert {box_state(row) for row in dialog.shown} == {"not set"}
    assert dialog.row("ExampleFresh").badges == () and dialog.row("ExampleOld").badges == ("Out of date",)
    for name in ("review_button", "undo_button", "load_button", "save_set_button"):
        assert getattr(dialog, name).instate(["disabled"]), name
    assert dialog.copy_button.instate(["!disabled"])
    assert dialog.stage("ExampleLib", True) is False
    assert not list_path(root).exists() and stage.backups() == []
    # After the game writes a list, Refresh picks it up.
    list_path(root).write_bytes(STATE)
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert dialog.notice.get() == SUMMARY and dialog.row("ExampleLib").check.instate(["!disabled"])
    assert is_private_free(stage.said(dialog), tmp_path)


def test_no_install_shows_a_notice_and_a_button_to_setup(stage, tmp_path):
    opened = []
    stage.manager.show_setup_health = opened.append
    dialog = stage.open(None)
    assert dialog.notice.get() == ("No WoW addon folder was found for Classic Forever. Open WoW setup & addon "
                                   "health to choose your game folder, then press Refresh.")
    assert dialog.setup_row.winfo_manager() and dialog.setup_button.winfo_ismapped()
    assert dialog.setup_button.cget("text") == "WoW setup & addon health…"
    assert dialog.shown == [] and dialog.empty.cget("text") == "No addons are installed for this edition."
    assert str(dialog.character_choice.cget("state")) == "disabled"
    for name in ("review_button", "undo_button", "load_button", "save_set_button", "copy_button", "draft_button"):
        assert getattr(dialog, name).instate(["disabled"]), name
    dialog.setup_button.invoke()
    assert opened == [stage.window]

    # The folder appears (chosen in setup): Refresh finds it and the setup button goes away.
    root = install(tmp_path)
    dialog.roots_fn = lambda _configured=None: [root]
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert dialog.notice.get() == SUMMARY and not dialog.setup_row.winfo_manager()
    assert len(dialog.shown) == 7
    assert is_private_free(stage.said(dialog), tmp_path)


def test_install_lookup_defaults_to_the_windows_own(stage, tmp_path):
    # The stage's companion was built with a lookup that finds no install; the dialog uses it,
    # so opening it from the menu in a test never looks for a real game folder.
    assert stage.window.engine.roots_fn() == []
    dialog = AddonsDialog(stage.manager, stage.window, status_fn=stage.status_fn,
                          backup_root=stage.backup_root, store_path=stage.store_path)
    stage.dialogs.append(dialog)
    stage.settle(dialog)
    assert dialog.roots_fn is stage.window.engine.roots_fn
    assert dialog.settings_path == stage.manager.settings_path
    assert dialog.notice.get().startswith("No WoW addon folder was found for Classic Forever.")
    assert dialog.shown == []


def test_configured_folder_is_passed_to_the_roots_function(stage, tmp_path):
    from wow_helper import wtf
    root = install(tmp_path)
    wtf.save_settings(tmp_path / "companion.json", wow_root=str(root))
    seen = []

    def roots(configured=None):
        seen.append(configured)
        return [configured] if configured else []

    dialog = stage.open(roots_fn=roots)
    assert seen == [str(root)] and len(dialog.shown) == 7


def test_install_without_characters_or_addons(stage, tmp_path):
    root = tmp_path / "Games" / "Example Game"
    (root / FLAVOR / "Interface" / "AddOns").mkdir(parents=True)
    dialog = stage.open(root)
    assert dialog.notice.get() == "No characters were found for this edition. Log in once, then press Refresh."
    assert dialog.shown == [] and dialog.empty.cget("text") == "No addons are installed for this edition."
    assert not dialog.setup_row.winfo_manager()
    assert str(dialog.character_choice.cget("state")) == "disabled" and dialog.character is None
    assert dialog.wanted == {} and dialog.review_button.instate(["disabled"])


def test_a_failed_read_shows_fixed_text_without_the_error_details(stage, tmp_path):
    def broken(_configured=None):
        raise OSError(f"cannot open {tmp_path} for {ACCOUNT}")

    dialog = stage.open(roots_fn=broken)
    assert dialog.notice.get() == "Addons could not be read."
    assert dialog.future is None and dialog.refresh_button.instate(["!disabled"])
    assert is_private_free(stage.said(dialog), tmp_path)
    # A list that is not a plain file gives the core's fixed text.
    root = install(tmp_path, state=None)
    list_path(root).mkdir()
    dialog.roots_fn = lambda _configured=None: [root]
    dialog.refresh()
    stage.settle(dialog)
    assert dialog.notice.get() == "The addon list could not be read."
    assert all(row.check.instate(["disabled"]) for row in dialog.shown)


def test_refresh_keeps_staged_changes_and_drops_ones_the_list_now_satisfies(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    dialog.row("ExampleLib").check.invoke()
    dialog.row("ExampleOld").check.invoke()
    dialog.refresh_button.invoke()
    assert dialog.notice.get() == "Reading addons…" and dialog.refresh_button.instate(["disabled"])
    dialog.refresh()                                            # asked again while reading: read once more after
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleLib": True, "ExampleOld": False}
    assert box_state(dialog.row("ExampleLib")) == "enabled"

    path.write_bytes(STATE.replace(b"ExampleOld: enabled", b"ExampleOld: disabled"))
    (root / FLAVOR / "Interface" / "AddOns" / "ExampleNew").mkdir()
    (root / FLAVOR / "Interface" / "AddOns" / "ExampleNew" / "ExampleNew.toc").write_bytes(toc("Example New"))
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleLib": True}
    assert "ExampleNew" in shown(dialog) and len(dialog.shown) == 8
    assert box_state(dialog.row("ExampleNew")) == "not set" and box_state(dialog.row("ExampleLib")) == "enabled"


# ---- characters ----

def test_switching_character_keeps_each_ones_staged_changes_and_remembers_the_choice(stage, tmp_path):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    add_character(root, NAME, b"ExampleLib: enabled\r\n", account=ACCOUNT + "B")
    second_path = list_path(root, account=ACCOUNT + "B")
    files = {name: path.read_bytes() for name, path in (
        ("test", list_path(root)), ("other", list_path(root, OTHER)), ("second", second_path))}
    dialog = stage.open(root)
    labels = ["Otherchar - ExampleRealm (account 1)", "Testchar - ExampleRealm (account 1)",
              "Testchar - ExampleRealm (account 2)"]
    assert list(dialog.character_choice.cget("values")) == labels
    assert dialog.character_choice.get() == labels[0]           # the first character with an addon list
    assert box_state(dialog.row("ExampleAddon")) == "disabled"
    dialog.row("ExampleAddon").check.invoke()
    assert dialog.wanted == {"ExampleAddon": True}

    stage.choose(dialog.character_choice, labels[1])
    stage.settle(dialog)
    assert dialog.character.name == NAME and dialog.character.account_index == 1
    assert dialog.notice.get() == SUMMARY
    assert dialog.wanted == {} and box_state(dialog.row("ExampleAddon")) == "enabled"
    dialog.row("ExampleOld").check.invoke()
    assert addons.load_store(stage.store_path)["last_character"] == dialog.character.key

    stage.choose(dialog.character_choice, labels[2])
    stage.settle(dialog)
    assert dialog.character.account_index == 2 and box_state(dialog.row("ExampleAddon")) == "not set"
    assert dialog.wanted == {}

    stage.choose(dialog.character_choice, labels[0])
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleAddon": True} and dialog.pending_text.get() == "1 change pending"
    stage.choose(dialog.character_choice, labels[1])
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleOld": False}

    # Applying writes the selected character's list and no other.
    stage.apply(dialog)
    assert list_path(root).read_bytes() == files["test"].replace(b"ExampleOld: enabled", b"ExampleOld: disabled")
    assert list_path(root, OTHER).read_bytes() == files["other"]
    assert second_path.read_bytes() == files["second"]
    assert [path.parent.name for path in stage.backups()] == [dialog.character.key]

    # The next window opens on the character used last.
    dialog.close()
    dialog = stage.open(root)
    assert dialog.character_choice.get() == labels[1]
    assert is_private_free("\n".join(stage.notices), tmp_path)
    assert is_private_free(stage.store_path.read_text(encoding="utf-8"), tmp_path)


# ---- sets and copies ----

def test_save_load_and_delete_a_set(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    assert list(dialog.setup_choice.cget("values")) == [] and str(dialog.setup_choice.cget("state")) == "disabled"
    dialog.row("ExampleLib").check.invoke()                     # the pending change is part of the set

    dialog.save_set_button.invoke()
    stage.pump()
    prompt = dialog.set_prompt
    assert isinstance(prompt, SaveSetDialog) and prompt.root.title() == "Save addon set"
    assert prompt.editors == {"name": prompt.name}
    assert set(texts(prompt.root)) >= {"Save set", "Cancel"}
    prompt.save_button.invoke()
    assert prompt.notice.get() == "Give the set a name." and not prompt.closed
    prompt.name.insert("1.0", "  Raid \n  night  ")
    assert prompt._enter() == "break"                           # Enter saves
    stage.pump()
    assert prompt.closed and dialog.set_prompt is None
    assert dialog.notice.get() == "Saved the set “Raid night” with 5 addons."
    store = addons.load_store(stage.store_path)
    assert store["sets"] == {"Raid night": {"ExampleAddon": True, "ExampleLib": True, "ExampleNeedy": False,
                                            "ExampleOld": True, "WoWCompanion": True}}
    assert dialog.setup_choice.get() == "Raid night" and list(dialog.setup_choice.cget("values")) == ["Raid night"]
    assert dialog.delete_set_button.instate(["!disabled"]) and dialog.load_button.instate(["!disabled"])
    assert dialog.wanted == {"ExampleLib": True}                # saving a set stages and writes nothing

    # Saving under the same name (case ignored) asks once more before replacing.
    dialog.discard_button.invoke()
    dialog.row("ExampleOld").check.invoke()
    dialog.save_set_button.invoke()
    stage.pump()
    prompt = dialog.set_prompt
    prompt.name.insert("1.0", "raid NIGHT")
    prompt.save_button.invoke()
    assert prompt.notice.get() == "A set named “Raid night” already exists. Press Save set again to replace it."
    assert addons.set_names(addons.load_store(stage.store_path)) == ["Raid night"]
    prompt.close()
    stage.pump()
    assert dialog.set_prompt is None and addons.load_store(stage.store_path)["sets"]["Raid night"]["ExampleOld"]
    dialog.save_set_button.invoke()
    stage.pump()
    prompt = dialog.set_prompt
    prompt.name.insert("1.0", "raid NIGHT")
    prompt.save_button.invoke()
    prompt.save_button.invoke()
    stage.pump()
    assert prompt.closed
    assert addons.load_store(stage.store_path)["sets"] == {"raid NIGHT": {
        "ExampleAddon": True, "ExampleLib": False, "ExampleNeedy": False, "ExampleOld": False, "WoWCompanion": True}}
    assert dialog.setup_choice.get() == "raid NIGHT"

    # Load stages what makes the character match the set, replacing earlier staged changes.
    dialog.discard_button.invoke()
    dialog.row("ExampleFresh").check.invoke()
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleOld": False}
    assert dialog.notice.get() == "Loaded raid NIGHT: 1 change pending. Review to apply."
    assert box_state(dialog.row("ExampleOld")) == "disabled" and dialog.review_button.instate(["!disabled"])
    assert path.read_bytes() == STATE and stage.backups() == []

    # Delete asks first; Cancel keeps the set.
    dialog.delete_set_button.invoke()
    stage.pump()
    confirm = dialog.confirm
    assert confirm is not None and confirm.root.title() == "Delete addon set"
    assert confirm.notice.get() == "Delete the saved set “raid NIGHT”? Addons and characters are not changed."
    assert set(texts(confirm.root)) == {"Delete set", "Cancel"}
    confirm.close()
    stage.pump()
    assert addons.set_names(addons.load_store(stage.store_path)) == ["raid NIGHT"]
    dialog.delete_set_button.invoke()
    stage.pump()
    dialog.confirm.confirm_button.invoke()
    stage.pump()
    assert dialog.confirm is None
    assert addons.load_store(stage.store_path)["sets"] == {}
    assert dialog.notice.get() == "Deleted the set “raid NIGHT”."
    assert list(dialog.setup_choice.cget("values")) == [] and dialog.setup_choice.get() == ""
    assert dialog.delete_set_button.instate(["disabled"]) and dialog.load_button.instate(["disabled"])
    assert dialog.wanted == {"ExampleOld": False}               # deleting a set leaves staged changes alone
    assert path.read_bytes() == STATE and stage.backups() == []
    assert is_private_free(stage.said(dialog), tmp_path)


def test_loading_a_set_reports_matches_and_addons_that_are_not_installed(stage, tmp_path):
    root = install(tmp_path)
    store = addons.save_set({}, "Same", {"ExampleAddon": True, "ExampleLib": False})
    store = addons.save_set(store, "Bigger", {"ExampleLib": True, "ExampleFresh": True, "ExampleMissing": True,
                                              "ExampleAlsoMissing": False})
    addons.save_store(stage.store_path, store)
    dialog = stage.open(root)
    assert list(dialog.setup_choice.cget("values")) == ["Bigger", "Same"]
    assert dialog.load_button.instate(["disabled"])             # nothing chosen yet
    stage.choose(dialog.setup_choice, "Same")
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert dialog.wanted == {} and dialog.notice.get() == "Loaded Same: this character already matches it."
    stage.choose(dialog.setup_choice, "Bigger")
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": True}
    assert dialog.notice.get() == ("Loaded Bigger: 2 changes pending. Review to apply. "
                                   "2 addons in the set are not installed.")
    assert list_path(root).read_bytes() == STATE


def test_set_errors_are_shown_in_the_prompt(stage, tmp_path):
    root = install(tmp_path)
    full = {}
    for number in range(addons.SETS_MAX):
        full = addons.save_set(full, f"Set {number:02d}", {"ExampleLib": True})
    addons.save_store(stage.store_path, full)
    dialog = stage.open(root)
    dialog.save_set_button.invoke()
    stage.pump()
    prompt = dialog.set_prompt
    prompt.name.insert("1.0", "One more")
    prompt.save_button.invoke()
    assert prompt.notice.get() == "Too many sets. Delete one first." and not prompt.closed
    assert len(addons.set_names(addons.load_store(stage.store_path))) == addons.SETS_MAX
    # A long name is cut to the limit rather than refused.
    assert dialog.save_set("x" * 80) == "Too many sets. Delete one first."
    # Opening the prompt again replaces the old one instead of stacking a second.
    dialog.save_set_button.invoke()
    stage.pump()
    assert prompt.closed and dialog.set_prompt is not prompt and not dialog.set_prompt.closed
    # Closing the Addons window closes its prompt.
    second = dialog.set_prompt
    dialog.close()
    assert second.closed and dialog.set_prompt is None


def test_save_set_reports_a_store_that_cannot_be_written(stage, tmp_path):
    root = install(tmp_path)
    dialog = stage.open(root)
    stage.store_path.parent.mkdir(parents=True, exist_ok=True)
    stage.store_path.mkdir()                                    # a folder where the file should be
    assert dialog.save_set("Raid") == "Addon settings could not be saved."
    assert list(dialog.setup_choice.cget("values")) == []
    assert is_private_free(stage.said(dialog), tmp_path)


def test_copy_from_another_character_stages_changes_for_the_selected_one_only(stage, tmp_path):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    add_character(root, "Emptychar", None)                      # no addon list: not offered as a source
    test_path, other_path = list_path(root), list_path(root, OTHER)
    dialog = stage.open(root)
    stage.choose(dialog.character_choice, "Testchar - ExampleRealm")
    stage.settle(dialog)
    assert list(dialog.setup_choice.cget("values")) == ["Copy from Otherchar - ExampleRealm"]
    stage.choose(dialog.setup_choice, "Copy from Otherchar - ExampleRealm")
    assert dialog.delete_set_button.instate(["disabled"])       # a character is not a saved set
    stage.notices.clear()
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert dialog.wanted == {"ExampleAddon": False, "ExampleLib": True, "ExampleFresh": True}
    assert dialog.notice.get() == "Copied the other character's setup: 3 changes pending. Review to apply."
    assert box_state(dialog.row("ExampleFresh")) == "enabled" and box_state(dialog.row("ExampleOld")) == "enabled"
    assert test_path.read_bytes() == STATE and other_path.read_bytes() == OTHER_STATE
    assert stage.backups() == []
    assert is_private_free(stage.said(dialog), tmp_path)

    review = stage.review(dialog)
    assert review.summary.get("1.0", "end-1c").splitlines()[:5] == [
        "Enable (2):", "  Example Fresh (was not set)", "  Example Lib", "Disable (1):", "  Example Addon"]
    review.apply_button.invoke()
    stage.settle(dialog)
    assert test_path.read_bytes() == (STATE.replace(b"ExampleAddon: enabled", b"ExampleAddon: disabled")
                                      .replace(b"ExampleLib: disabled", b"ExampleLib: enabled")
                                      + b"ExampleFresh: enabled\r\n")
    assert other_path.read_bytes() == OTHER_STATE
    assert len(stage.backups()) == 1 and stage.backups()[0].parent.name == dialog.character.key
    assert is_private_free(stage.said(dialog), tmp_path)

    # The source is read when Load is pressed; a list that has gone gives fixed text and stages nothing.
    other_path.unlink()
    dialog.row("ExampleOld").check.invoke()
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert dialog.notice.get() == "The other character's addon list could not be read, so nothing was copied."
    assert dialog.wanted == {"ExampleOld": False}
    assert is_private_free(stage.said(dialog), tmp_path)


# ---- report ----

def test_put_list_in_chat_draft_sends_nothing(stage, tmp_path):
    root = install(tmp_path)
    dialog = stage.open(root)
    win = stage.window
    transcript = list(win.engine.meta.get("transcript") or [])
    shown_text = win.transcript.get("1.0", "end-1c")
    win.editor.insert("1.0", "Which of these should I turn off?")
    dialog.draft_button.invoke()
    stage.pump(8)
    draft = win.editor.get("1.0", "end-1c")
    report = addons.report_text(dialog.inventory, dialog.state)
    assert draft == "Which of these should I turn off?\n" + report
    assert "Addons (Classic Forever): 7 installed" in draft and "Example Fresh  2.5  not set" in draft
    assert "Example Old  1.0  enabled  [out of date]" in draft
    assert dialog.notice.get() == "Put the addon list in your draft. Nothing was sent; edit it and send when ready."
    assert list(win.engine.meta.get("transcript") or []) == transcript
    assert win.transcript.get("1.0", "end-1c") == shown_text
    assert stage.runner.calls == []
    assert is_private_free(draft, tmp_path)

    # An empty draft is filled; a draft with no room left is not touched.
    win.editor.delete("1.0", "end")
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == report
    win.editor.delete("1.0", "end")
    win.editor.insert("1.0", "x" * (addons_ui.DRAFT_MAX - 100))
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == "x" * (addons_ui.DRAFT_MAX - 100)
    assert dialog.notice.get() == "The draft is too long to add the addon list. Nothing was changed."
    # A long list is shortened to fit and says how much was left out.
    win.editor.delete("1.0", "end")
    win.editor.insert("1.0", "x" * (addons_ui.DRAFT_MAX - 260))
    dialog.draft_button.invoke()
    draft = win.editor.get("1.0", "end-1c")
    assert len(draft) <= addons_ui.DRAFT_MAX and "more." in draft.splitlines()[-1]
    stage.pump(8)
    assert stage.runner.calls == [] and list(win.engine.meta.get("transcript") or []) == transcript


def test_copy_addon_list_puts_the_report_on_the_clipboard(stage, tmp_path):
    dialog = stage.open(install(tmp_path))
    dialog.row("ExampleLib").check.invoke()                     # staged changes are not in the report
    dialog.copy_button.invoke()
    copied = dialog.root.clipboard_get()
    assert copied == addons.report_text(dialog.inventory, dialog.state)
    assert "Example Lib  1.0  disabled" in copied
    assert dialog.notice.get() == "Copied the addon list to the clipboard."
    assert is_private_free(copied, tmp_path)


# ---- closing ----

def test_close_stops_polling_closes_children_and_clears_the_manager_reference(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    stage.manager._addons_dialog = dialog
    dialog.row("ExampleLib").check.invoke()
    review = stage.review(dialog)
    dialog.filter.insert("1.0", "lib")
    dialog.filter.event_generate("<<Modified>>")
    assert dialog._filter_after is not None                    # a typed filter is still waiting
    dialog.close()
    assert dialog.closed and review.closed and dialog.review is None
    assert stage.manager._addons_dialog is None
    assert dialog.after is None and dialog._wrap_after is None and dialog._filter_after is None
    dialog.close()                                              # closing twice is harmless
    dialog.refresh()
    stage.pump()
    assert path.read_bytes() == STATE and stage.backups() == []

    # Closing while a read is still running leaves the worker to finish on its own.
    gate, started = threading.Event(), threading.Event()

    def slow(_configured=None):
        started.set()
        gate.wait(5)
        return [root]

    try:
        dialog = stage.open(roots_fn=slow, settle=False)
        assert started.wait(5) and dialog.future is not None
        assert dialog.notice.get() == "Reading addons…"
        dialog.close()
        assert dialog.closed and dialog.after is None
    finally:
        gate.set()
    stage.pump()
    # Another dialog's reference is left alone.
    other = stage.open(root)
    stage.manager._addons_dialog = other
    stage.open(root).close()
    assert stage.manager._addons_dialog is other


def test_edition_follows_the_engine_and_default_status_uses_the_process_check(stage, tmp_path, monkeypatch):
    root = install(tmp_path)
    seen = []
    monkeypatch.setattr(game_process, "game_status", lambda flavor: seen.append(flavor) or "running")
    dialog = AddonsDialog(stage.manager, stage.window, settings_path=tmp_path / "companion.json",
                          roots_fn=lambda _configured=None: [root], backup_root=stage.backup_root,
                          store_path=stage.store_path)
    stage.dialogs.append(dialog)
    stage.settle(dialog)
    assert seen == [FLAVOR] and dialog.flavor == stage.window.engine.narrative.data["edition"] == FLAVOR
    assert dialog.notice.get().startswith("WoW is running: view only.")
    assert "WoW is running" in dialog.context.get()


# ---- hands-free voice reaches the dialog through its widgets ----

def test_voice_sets_the_filter_reads_the_notice_and_toggles_a_row(stage, tmp_path):
    from wow_helper.voice_commands import Interpreter
    root = install(tmp_path)
    dialog = stage.open(root)
    interpreter = Interpreter(stage.manager, stage.window)
    if interpreter.dialog() is None or str(interpreter.dialog()) != str(dialog.root):
        pytest.skip("this desktop does not report window stacking, so voice cannot find the dialog")
    spoken = interpreter.read()
    assert spoken.kind == "done" and spoken.detail == SUMMARY   # an empty filter is not read out
    assert interpreter.set_field("filter", "example lib").kind == "done"
    stage.settle(dialog)
    assert shown(dialog) == ["ExampleLib"]
    assert "Filter: example lib" in interpreter.read().detail
    assert interpreter.check_on("example lib").kind == "done"
    assert dialog.wanted == {"ExampleLib": True}
    assert "already on" in interpreter.check_on("example lib").detail
    assert interpreter.check_off("example lib").kind == "done"
    assert dialog.wanted == {}
    # A not-set row is found by its title too; its first press stages enabled, a second disabled.
    dialog.set_filter("fresh")
    stage.pump()
    assert interpreter.check_on("example fresh").kind == "done"
    assert dialog.wanted == {"ExampleFresh": True}
    dialog.row("ExampleFresh").check.invoke()
    assert dialog.wanted == {"ExampleFresh": False}
    dialog.discard_changes()
    assert interpreter.choose("problems").kind == "done"
    stage.pump()
    assert dialog.view_choice.get() == "Problems" and shown(dialog) == []
    # Apply is not reachable before the review is open, and a bare "send" finds no button here.
    assert interpreter.press("apply changes") is None
    assert interpreter.send().kind == "refused"
    assert list_path(root).read_bytes() == STATE


# ---- sizes: 125% and larger displays, larger text ----

CASES = ("list", "view only", "no install", "review", "save set", "delete set")


def open_case(stage, tmp_path, case):
    """Open one dialog in its most crowded state and return (the Addons dialog, the window to measure)."""
    addon_map = dict(ADDONS)
    addon_map["ExampleLong"] = toc(LONG_TITLE, deps="ExampleLib, ExampleAbsent", version="10.20.30-synthetic")
    root = install(tmp_path, addon_map, STATE + b"ExampleLong: enabled\r\n")
    add_character(root, OTHER, OTHER_STATE)
    store = addons.save_set({}, "A set name that is forty characters long", {"ExampleLib": True})
    addons.save_store(stage.store_path, store)
    if case == "view only":
        stage.status = "running"
    dialog = stage.open(None if case == "no install" else root)
    if case in ("list", "view only", "no install"):
        if case == "list":
            stage.choose(dialog.character_choice, "Testchar - ExampleRealm")
            stage.settle(dialog)
            for folder in ("ExampleLib", "ExampleOld", "ExampleFresh"):
                dialog.row(folder).check.invoke()
            stage.choose(dialog.setup_choice, "A set name that is forty characters long")
        return dialog, dialog.root
    stage.choose(dialog.character_choice, "Testchar - ExampleRealm")
    stage.settle(dialog)
    if case == "review":
        for folder in ("ExampleLong", "ExampleOld", "ExampleFresh", "ExampleNeedy"):
            dialog.row(folder).check.invoke()
        dialog.row("ExampleLong").check.invoke()
        dialog.row("ExampleLong").check.invoke()
        review = stage.review(dialog)
        assert review is not None, dialog.notice.get()
        return dialog, review.root
    if case == "save set":
        dialog.save_set_button.invoke()
        stage.pump()
        prompt = dialog.set_prompt
        prompt.name.insert("1.0", "A set name that is forty characters long")
        prompt.save_button.invoke()                             # the longest notice: asks before replacing
        assert "already exists" in prompt.notice.get()
        return dialog, prompt.root
    stage.choose(dialog.setup_choice, "A set name that is forty characters long")
    dialog.delete_set_button.invoke()
    stage.pump()
    return dialog, dialog.confirm.root


def measure(stage, dialog, top):
    from test_minimum_size_fit import cut_on_every_tab
    width, height = top.minsize()
    if width >= top.winfo_screenwidth() - 40 or height >= top.winfo_screenheight() - 80:
        pytest.skip(f"this screen cannot hold the {width}x{height} minimum size at this scaling")
    top.geometry("%dx%d" % (width, height))
    stage.settle(dialog)
    cut = cut_on_every_tab(top)
    assert not cut, f"{top.minsize()} wants {top.winfo_reqwidth()}x{top.winfo_reqheight()}: " + "; ".join(cut)
    if top is dialog.root and dialog.shown:
        # The list keeps room for a few rows and every row fits the list's width.
        room = dialog.canvas.winfo_width()
        assert all(row.frame.winfo_reqwidth() <= room for row in dialog.shown)
        assert dialog.canvas.winfo_height() >= 3 * dialog.row("ExampleLib").frame.winfo_height()


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("modern", 1.67)])
@pytest.mark.parametrize("case", CASES)
def test_controls_stay_whole_at_minimum_size(stage, tmp_path, case, theme, scaling):
    from wow_helper.theme import apply_text_size, apply_theme
    parent = stage.parent
    original = parent.tk.call("tk", "scaling")
    try:
        stage.manager.interface = {**stage.manager.interface, "theme": theme}
        stage.manager.preview_interface(None)
        parent.tk.call("tk", "scaling", scaling)
        dialog, top = open_case(stage, tmp_path, case)
        measure(stage, dialog, top)
    finally:
        parent.tk.call("tk", "scaling", original)
        apply_theme(parent, "classic")
        apply_text_size(parent, 100)


@pytest.mark.parametrize("live", [False, True], ids=["opened at 150%", "grown to 150% while open"])
@pytest.mark.parametrize("case", CASES)
def test_controls_stay_whole_at_minimum_size_with_larger_text(stage, tmp_path, case, live):
    from wow_helper.theme import apply_text_size
    try:
        if not live:
            stage.manager.preview_interface({**stage.manager.interface, "text_size": 150})
        dialog, top = open_case(stage, tmp_path, case)
        if live:
            top.update()
            stage.manager.preview_interface({**stage.manager.interface, "text_size": 150})
        measure(stage, dialog, top)
    finally:
        apply_text_size(stage.parent, 100)


def test_theme_switch_keeps_rows_wrapping_and_states(stage, tmp_path):
    from tkinter import ttk
    from wow_helper.theme import apply_theme, palette
    dialog = stage.open(install(tmp_path))
    try:
        dialog.row("ExampleLib").check.invoke()
        stage.manager.interface = {**stage.manager.interface, "theme": "modern"}
        stage.manager.preview_interface(None)
        stage.settle(dialog)
        style = ttk.Style(dialog.root)
        assert int(str(style.lookup(addons_ui.ROW_STYLE, "wraplength"))) == dialog._wraps[0] > 0
        assert style.theme_use() == "companion_modern" and row_indicator_keeps_the_dash(dialog)
        assert str(dialog.canvas.cget("bg")) == palette(dialog.root).PANEL
        assert str(dialog.filter.cget("bg")) == palette(dialog.root).EDITOR
        assert box_state(dialog.row("ExampleFresh")) == "not set" and box_state(dialog.row("ExampleLib")) == "enabled"
        assert dialog.wanted == {"ExampleLib": True}
    finally:
        apply_theme(stage.parent, "classic")


@pytest.mark.parametrize("theme", ["classic", "modern"])
@pytest.mark.parametrize("case", CASES)
def test_controls_stay_whole_on_a_125_percent_display(desktop, tmp_path, monkeypatch, case, theme):
    # Tk's scaling as a 125% display sets it before the first window, so every font and pixel
    # size is made at that scale, as in the launched app. The cases above change it afterwards.
    from wow_helper.theme import apply_text_size, apply_theme
    monkeypatch.setattr(addons_ui, "READ_WAIT", 0)
    tk, parent = desktop
    original = parent.tk.call("tk", "scaling")
    parent.tk.call("tk", "scaling", 1.6662566625666255)
    made = None
    try:
        made = Stage(tk, parent, tmp_path)
        made.manager.interface = {**made.manager.interface, "theme": theme}
        made.manager.preview_interface(None)
        dialog, top = open_case(made, tmp_path, case)
        measure(made, dialog, top)
    finally:
        if made is not None:
            made.close()
        parent.tk.call("tk", "scaling", original)
        apply_theme(parent, "classic")
        apply_text_size(parent, 100)


# ---- wiring: the Settings menu, /addons and hands-free voice all reach one dialog ----

def menu_labels(menu):
    end = menu.index("end")
    if end is None:
        return []
    return [str(menu.entrycget(index, "label")) for index in range(end + 1)
            if menu.type(index) in ("command", "cascade", "checkbutton")]


@pytest.fixture
def wired(stage, tmp_path, monkeypatch):
    """The stage with a synthetic install behind the app's own lookups, which manager.show_addons uses."""
    root = install(tmp_path)
    monkeypatch.setattr(addons, "default_store_path", lambda: stage.store_path)
    monkeypatch.setattr(addons, "default_backup_root", lambda: stage.backup_root)
    stage.images = []                                                  # no game process: closed
    monkeypatch.setattr(game_process, "process_images", lambda: list(stage.images))
    stage.window.engine.roots_fn = lambda _configured=None: [root]
    stage.root = root
    return stage


def test_settings_menu_lists_addons_in_beginner_and_simple_mode(stage):
    window = stage.window
    assert window.engine.simple_mode is False and window.engine.advanced_mode is False
    labels = menu_labels(window._settings_groups["Game & setup"])
    # The two entries other tests pin by position stay where they were; Addons follows them.
    assert labels[:3] == ["WoW setup & addon health…", "AI access & API key…", "Addons…"]
    window.engine.set_simple_mode(True)
    stage.pump()
    assert window.engine.simple_mode is True
    assert "Addons…" in menu_labels(window.options_menu)
    window.engine.set_simple_mode(False)
    window.engine.set_advanced_mode(True)
    stage.pump()
    assert "Addons…" in menu_labels(window.options_menu)
    # Not Advanced-only: voice never answers "open addons" with the Advanced-mode refusal.
    assert not [row for row in window.advanced_only_voice_targets() if "addon" in row[0].casefold()]


def test_menu_entry_opens_one_dialog_and_opening_again_reuses_it(wired):
    manager, window = wired.manager, wired.window
    assert manager._addons_dialog is None
    menu = window._settings_groups["Game & setup"]
    menu.invoke(menu_labels_index(menu, "Addons…"))
    dialog = manager._addons_dialog
    assert isinstance(dialog, AddonsDialog) and not dialog.closed
    wired.settle(dialog)
    # The app's own lookups were used: its install folder, the process check and the default store.
    assert dialog.notice.get() == SUMMARY and dialog.status == game_process.CLOSED
    assert dialog.store_path == wired.store_path and dialog.backup_root == wired.backup_root
    assert dialog.settings_path == manager.settings_path

    dialog.row("ExampleLib").check.invoke()
    assert dialog.wanted == {"ExampleLib": True}
    # Opening again with a filter keeps the same window and the staged change.
    assert manager.show_addons(window, query="  example lib ") is dialog
    wired.settle(dialog)
    assert dialog.filter_text() == "example lib" and shown(dialog) == ["ExampleLib"]
    assert dialog.wanted == {"ExampleLib": True}
    # Opening again without one keeps the filter the player typed.
    assert manager.show_addons(window) is dialog
    wired.settle(dialog)
    assert dialog.filter_text() == "example lib" and dialog.wanted == {"ExampleLib": True}
    assert list_path(wired.root).read_bytes() == STATE and wired.backups() == []

    dialog.close()
    assert manager._addons_dialog is None
    again = manager.show_addons(window, query="fresh")
    assert again is not dialog and again is manager._addons_dialog
    wired.settle(again)
    assert again.filter_text() == "fresh" and shown(again) == ["ExampleFresh"]
    assert again.wanted == {}                   # staged changes live in the window that was closed

    # Quitting the companion closes the dialog with it.
    manager.close()
    assert again.closed and manager._addons_dialog is None
    assert wired.runner.calls == []


def menu_labels_index(menu, label):
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and str(menu.entrycget(index, "label")) == label:
            return index
    raise AssertionError(f"{label} is not in the menu")


def test_slash_addons_opens_the_dialog_with_its_filter_and_no_ai_turn(wired):
    manager, window = wired.manager, wired.window
    before = len(window.engine.meta["transcript"])
    assert window.send_text("/addons Example Lib") is True
    wired.pump()
    dialog = manager._addons_dialog
    assert isinstance(dialog, AddonsDialog)
    wired.settle(dialog)
    assert dialog.filter_text() == "Example Lib" and shown(dialog) == ["ExampleLib"]
    entries = window.engine.meta["transcript"][before:]
    assert [(entry["role"], entry["text"]) for entry in entries] == [
        ("user", "/addons Example Lib"), ("system", 'Opened the addon manager filtered for "Example Lib".')]

    # A plain /addons brings the same window back and leaves its filter alone.
    assert window.send_text("/addons") is True
    wired.pump()
    assert manager._addons_dialog is dialog
    wired.settle(dialog)
    assert dialog.filter_text() == "Example Lib"
    # Local commands answer while a reply is pending, too, and never start an AI turn.
    window.engine._main_inflight = True
    try:
        assert window.send_text("/addons old") is True
    finally:
        window.engine._main_inflight = False
    wired.pump()
    wired.settle(dialog)
    assert shown(dialog) == ["ExampleOld"]
    assert wired.runner.calls == []
    assert list_path(wired.root).read_bytes() == STATE


def test_voice_opens_addons_stages_a_not_set_row_as_disabled_and_applies_only_after_review(wired):
    from wow_helper.voice_commands import Interpreter
    manager, window, root = wired.manager, wired.window, wired.root
    interpreter = Interpreter(manager, window)
    opened = interpreter.handle("open addons")
    assert opened.kind == "done" and manager._addons_dialog is None     # reported first, opened when idle
    wired.pump()
    dialog = manager._addons_dialog
    assert isinstance(dialog, AddonsDialog)
    wired.settle(dialog)
    if interpreter.dialog() is None or str(interpreter.dialog()) != str(dialog.root):
        pytest.skip("this desktop does not report window stacking, so voice cannot find the dialog")

    assert interpreter.handle("set filter to example").kind == "done"
    wired.settle(dialog)
    assert dialog.filter_text() == "example"
    wired.pump()

    assert interpreter.handle("enable example lib").detail == "Example lib on."
    assert dialog.wanted == {"ExampleLib": True}
    # A not-set row is neither on nor off: "disable" stages it disabled in one request.
    fresh = dialog.row("ExampleFresh")
    assert box_state(fresh) == "not set"
    assert interpreter.handle("disable example fresh").detail == "Example fresh off."
    assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": False}
    assert box_state(fresh) == "disabled"
    assert interpreter.handle("disable example fresh").detail == "Example fresh is already off."
    assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": False}
    # Back to not set, then "enable" stages it enabled with a single press.
    dialog.discard_changes()
    assert box_state(fresh) == "not set" and dialog.wanted == {}
    assert interpreter.handle("enable example fresh").detail == "Example fresh on."
    assert dialog.wanted == {"ExampleFresh": True}
    assert interpreter.handle("disable example fresh").detail == "Example fresh off."
    assert interpreter.handle("enable example lib").kind == "done"
    assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": False}

    # Before the review is open there is no Apply button to press, and nothing is written.
    assert interpreter.press("apply changes") is None
    assert interpreter.handle("press apply changes").kind != "done"
    wired.pump()
    wired.settle(dialog)
    assert dialog.review is None and list_path(root).read_bytes() == STATE and wired.backups() == []

    assert interpreter.handle("press review changes").kind == "done"
    wired.pump()
    wired.settle(dialog)
    review = dialog.review
    assert isinstance(review, AddonReviewDialog) and str(interpreter.dialog()) == str(review.root)
    assert list_path(root).read_bytes() == STATE            # the review itself writes nothing
    assert interpreter.handle("press apply changes").detail == "Pressed apply changes."
    wired.pump()
    wired.settle(dialog)
    written = list_path(root).read_bytes()
    assert b"ExampleLib: enabled\r\n" in written and b"ExampleFresh: disabled\r\n" in written
    assert b"this line is not an addon entry\r\n" in written and b"ExampleGone: enabled\r\n" in written
    assert len(wired.backups()) == 1 and wired.backups()[0].read_bytes() == STATE
    assert dialog.wanted == {} and dialog.review is None
    assert wired.runner.calls == []
    assert is_private_free(wired.said(dialog), wired.tmp)


def test_a_view_only_not_set_row_refuses_a_spoken_disable(wired):
    from wow_helper.voice_commands import Interpreter
    interpreter = Interpreter(wired.manager, wired.window)
    dialog = wired.manager.show_addons(wired.window)
    wired.settle(dialog)
    if interpreter.dialog() is None or str(interpreter.dialog()) != str(dialog.root):
        pytest.skip("this desktop does not report window stacking, so voice cannot find the dialog")
    wired.images.append(("Wow.exe", f"X:/Example Game/{FLAVOR}/Wow.exe"))    # the game starts
    dialog.refresh()
    wired.settle(dialog)
    assert dialog.status == game_process.RUNNING
    refused = interpreter.handle("disable example fresh")
    assert refused.kind == "refused" and refused.detail == "Example fresh is unavailable right now."
    assert dialog.wanted == {} and box_state(dialog.row("ExampleFresh")) == "not set"
    assert list_path(wired.root).read_bytes() == STATE


def test_voice_help_names_the_new_settings_entries():
    from wow_helper.voice_commands import ACTIVE_ADVANCED_HELP, ACTIVE_BEGINNER_HELP
    for spoken in (ACTIVE_BEGINNER_HELP, ACTIVE_ADVANCED_HELP):
        assert "Addons" in spoken and "Saved notes" in spoken and "Quick actions" in spoken


# ---- review follow-ups: closing with staged changes, the copy-from read rule, unconfirmed writes ----

def _button(top, label):
    for child in top.winfo_children():
        if child.winfo_class() == "TButton" and str(child.cget("text")) == label:
            return child
        found = _button(child, label)
        if found is not None:
            return found
    return None


def test_closing_with_staged_changes_asks_first_and_keep_editing_keeps_them(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    stage.manager._addons_dialog = dialog
    dialog.row("ExampleLib").check.invoke()
    dialog.row("ExampleFresh").check.invoke()
    close = _button(dialog.actions, "Close")
    triggers = {
        "Close": close.invoke,
        "Escape": lambda: dialog.root.event_generate("<Escape>"),
        "window close box": lambda: dialog.root.tk.eval(dialog.root.protocol("WM_DELETE_WINDOW")),
        "title bar": dialog.chrome.close_button.invoke,
    }
    for name, trigger in triggers.items():
        trigger()
        stage.pump()
        confirm = dialog.confirm
        assert not dialog.closed and confirm is not None and not confirm.closed, name
        assert confirm.root.title() == "Discard changes"
        assert confirm.notice.get() == "Discard 2 staged changes? Nothing has been written."
        assert set(texts(confirm.root)) == {"Discard", "Keep editing"}
        close.invoke()                                          # asking again does not stack a second one
        stage.pump()
        assert dialog.confirm is confirm and not confirm.closed
        _button(confirm.root, "Keep editing").invoke()
        stage.pump()
        assert confirm.closed and not dialog.closed, name
        assert dialog.wanted == {"ExampleLib": True, "ExampleFresh": True}
    close.invoke()
    stage.pump()
    dialog.confirm.confirm_button.invoke()
    stage.pump()
    assert dialog.closed and dialog.confirm is None and stage.manager._addons_dialog is None
    assert path.read_bytes() == STATE and stage.backups() == [] and not stage.store_path.exists()

    # Without staged changes the same buttons close at once.
    plain = stage.open(root)
    _button(plain.actions, "Close").invoke()
    stage.pump()
    assert plain.closed and plain.confirm is None


def test_staged_changes_for_another_character_are_counted_when_closing(stage, tmp_path):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    dialog = stage.open(root)
    stage.choose(dialog.character_choice, "Testchar - ExampleRealm")
    stage.settle(dialog)
    dialog.row("ExampleLib").check.invoke()
    stage.choose(dialog.character_choice, "Otherchar - ExampleRealm")
    stage.settle(dialog)
    assert dialog.wanted == {}
    dialog.root.event_generate("<Escape>")
    stage.pump()
    assert not dialog.closed and dialog.confirm.notice.get() == "Discard 1 staged change? Nothing has been written."


def test_quitting_the_companion_drops_staged_changes_without_asking_or_writing(stage, tmp_path):
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    stage.manager._addons_dialog = dialog
    dialog.row("ExampleLib").check.invoke()
    stage.review(dialog)
    stage.manager.close()
    assert dialog.closed and dialog.confirm is None and dialog.review is None
    assert path.read_bytes() == STATE and stage.backups() == [] and not stage.store_path.exists()


def test_other_characters_lists_are_read_only_when_copy_from_is_loaded(stage, tmp_path, monkeypatch):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    add_character(root, "Thirdchar", OTHER_STATE)
    reads, real = [], addons.read_state

    def spy(character, **options):
        reads.append(character.name)
        return real(character, **options)

    monkeypatch.setattr(addons, "read_state", spy)
    dialog = stage.open(root)
    assert set(reads) == {dialog.character.name}                # opening reads only the selected character
    stage.choose(dialog.character_choice, "Testchar - ExampleRealm")
    stage.settle(dialog)
    assert set(reads) <= {dialog.character.name, OTHER, "Thirdchar"} and reads[-1] == NAME
    reads.clear()
    assert set(dialog.setup_choice.cget("values")) == {"Copy from Otherchar - ExampleRealm",
                                                       "Copy from Thirdchar - ExampleRealm"}
    stage.choose(dialog.setup_choice, "Copy from Otherchar - ExampleRealm")
    stage.settle(dialog)
    dialog.row("ExampleFresh").check.invoke()
    stage.settle(dialog)
    assert reads == []                                          # listing and choosing a source reads nothing
    dialog.load_button.invoke()
    stage.settle(dialog)
    assert reads == [OTHER] and dialog.wanted == {"ExampleAddon": False, "ExampleLib": True, "ExampleFresh": True}


def test_switching_character_reads_only_that_character(stage, tmp_path, monkeypatch):
    root = install(tmp_path)
    add_character(root, OTHER, OTHER_STATE)
    add_character(root, "Thirdchar", OTHER_STATE)
    dialog = stage.open(root)
    reads, real = [], addons.read_state

    def spy(character, **options):
        reads.append(character.name)
        return real(character, **options)

    monkeypatch.setattr(addons, "read_state", spy)
    target = "Otherchar - ExampleRealm" if dialog.character.name != OTHER else "Testchar - ExampleRealm"
    stage.choose(dialog.character_choice, target)
    stage.settle(dialog)
    assert reads == [dialog.character.name] and dialog.character.name == target.split(" - ")[0]


def test_an_apply_that_cannot_be_confirmed_still_offers_undo(stage, tmp_path, monkeypatch):
    import hashlib
    root = install(tmp_path)
    path = list_path(root)
    dialog = stage.open(root)
    key = dialog.character.key
    dialog.row("ExampleLib").check.invoke()
    real, calls = addons._current, []

    def read_back_fails(target):
        calls.append(target)
        if len(calls) == 2:
            raise addons.ReadFailed()
        return real(target)

    monkeypatch.setattr(addons, "_current", read_back_fails)
    stage.apply(dialog)
    written = path.read_bytes()
    assert written == STATE.replace(b"ExampleLib: disabled", b"ExampleLib: enabled")
    assert dialog.notice.get().startswith("The addon list was written but could not be confirmed.")
    assert dialog.wanted == {} and dialog.undo_button.instate(["!disabled"])
    receipt = addons.receipt_for(addons.load_store(stage.store_path), key)
    assert receipt is not None and receipt.written_sha256 == hashlib.sha256(written).hexdigest()
    dialog.undo_button.invoke()
    stage.settle(dialog)
    assert path.read_bytes() == STATE
    assert dialog.notice.get().startswith("Restored the addon list from before the last apply.")
    assert is_private_free(stage.said(dialog), tmp_path)


def test_character_and_setup_choices_answer_voice_by_position(stage, tmp_path):
    dialog = stage.open(install(tmp_path))
    assert dialog.character_choice.voice_private == "character" and dialog.setup_choice.voice_private == "setup entry"
    assert getattr(dialog.view_choice, "voice_private", False) is False
