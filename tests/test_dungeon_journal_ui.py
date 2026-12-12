"""Dungeon journal window: lists, filter, tabs, copy and draft, states, loading and sizes.

Synthetic data only: every dungeon, raid, boss, ability and item name here is invented, the install
is built under tmp_path from the hand-written fixture, and no real game folder is read.
"""

import re
import threading
import time
from pathlib import Path
from tkinter import font

import pytest

from test_dungeon_journal import boss, instance, item, journal_table, main_table, section
from wow_helper import dungeon_journal as dj
from wow_helper import dungeon_journal_ui as ui
from wow_helper.dungeon_journal_ui import DungeonJournalDialog
from wow_helper.local_commands import NO_SNAPSHOT
from wow_helper.notes_ui import DRAFT_MAX
from wow_helper.savedvars import SavedVariablesError

FIXTURE = Path(__file__).parent / "fixtures" / "savedvariables_dungeon_journal.lua"
FLAVOR = "_forever_"
ACCOUNT = "000000000"
MTIME = 1_790_000_000.0
BUDGET = "Boss details were saved for 2 of 3 dungeons and raids (size limit)."
SAVED = r"saved (just now|\d+ (minute|hour|day)s? ago)"


@pytest.fixture(autouse=True)
def fresh_cache():
    dj.clear_cache()
    yield
    dj.clear_cache()


def install(tmp_path, data=None, *, flavor=FLAVOR):
    """A synthetic install under tmp_path whose companion SavedVariables file is the fixture."""
    root = tmp_path / "Games" / "Example Game"
    folder = root / flavor / "WTF" / "Account" / ACCOUNT / "SavedVariables"
    folder.mkdir(parents=True)
    (folder / "WoWCompanion.lua").write_bytes(FIXTURE.read_bytes() if data is None else data)
    return root


def is_private_free(text, tmp_path):
    return (str(tmp_path) not in text and tmp_path.name not in text and "Example Game" not in text
            and ACCOUNT not in text and "\\" not in text)


def snap(journal=None, **main):
    parsed = {"WoWCompanionDB": main_table(**main)}
    if journal is not None:
        parsed[dj.VARIABLE] = journal
    return dj.snapshot_of(parsed)


def fixture_snap():
    from wow_helper import savedvars
    return dj.snapshot_of(savedvars.parse(FIXTURE.read_text(encoding="utf-8")))


def named(snapshot, name):
    return next(row for row in snapshot.journal.instances if row.name == name)


LONG_NAME = "Example Stronghold Of The Synthetic Order With A Very Long Name That Fills"


def crowded(**extra):
    """A partial export for another client build: the longest notice, long names and a long boss."""
    abilities = [section(f"Synthetic Ability {number}", "Invented ability text for the tests. " * 7,
                         depth=number % 3) for number in range(1, 41)]
    loot = [item(900600 + number, f"Example Item {number}", "Main hand", "Plate") for number in range(1, 31)]
    return journal_table(
        instance(LONG_NAME,
                 boss("Mock Overseer Of The Invented Hall With A Long Title", sections=abilities, loot=loot,
                      text="An invented boss with a long story. " * 6),
                 boss("Sample Keeper"), text="An invented place with a long description. " * 6, difficulty=1),
        instance("Example Citadel", boss("Mock Overseer"), raid=True, difficulty=14),
        instance("Sample Annex", boss("Mock Sentry"), boss("Test Archivist"), tier=2, detail=False),
        *(instance(f"Example Hall {number}", boss(f"Test Guard {number}")) for number in range(1, 9)),
        status="partial", stopped="budget", build="11111", **extra)


# -- Pure ----------------------------------------------------------------------------------------

def test_listing_without_a_filter_follows_the_kind():
    journal = fixture_snap().journal
    rows, pick = ui.listing(journal)
    assert [(row[0].name, row[1], row[2]) for row in rows] == [
        ("Example Depths", True, ()), ("Example Citadel", True, ()), ("Sample Annex", True, ())]
    assert pick is None
    assert [row[0].name for row in ui.listing(journal, kind="dungeon")[0]] == ["Example Depths", "Sample Annex"]
    assert [row[0].name for row in ui.listing(journal, "", "raid")[0]] == ["Example Citadel"]
    assert [row[0].name for row in ui.listing(journal, kind="everything")[0]] == [
        "Example Depths", "Example Citadel", "Sample Annex"]
    assert ui.listing(None, "warden") == ([], None)
    assert [ui.kind_of(label) for label in ui.KINDS] == [None, "dungeon", "raid"]
    assert ui.kind_of("") is None and ui.kind_of(None) is None
    assert ui.KINDS == ("Dungeons and raids", "Dungeons", "Raids")


def test_listing_filter_matches_dungeon_and_boss_names_and_picks_one_best_match():
    journal = fixture_snap().journal
    depths, citadel, annex = journal.instances

    # One boss is the best match: its dungeon is listed, and the pick names both.
    rows, pick = ui.listing(journal, "  WARDEN ")
    assert rows == [(depths, False, (depths.encounters[0],))]
    assert pick == (depths, depths.encounters[0]) and pick[1].name == "Test Warden"

    # One dungeon or raid is the best match: the pick has no boss.
    rows, pick = ui.listing(journal, "citadel")
    assert rows == [(citadel, True, ())] and pick == (citadel, None)

    # Two bosses match equally: both dungeons are listed in the journal's order and nothing is picked.
    rows, pick = ui.listing(journal, "test")
    assert [(row[0].name, row[1], [e.name for e in row[2]]) for row in rows] == [
        ("Example Depths", False, ["Test Warden"]), ("Sample Annex", False, ["Test Archivist"])]
    assert pick is None

    # A dungeon by its own name and another dungeon's boss.
    rows, pick = ui.listing(journal, "sample")
    assert [(row[0].name, row[1], [e.name for e in row[2]]) for row in rows] == [
        ("Example Depths", False, ["Sample Keeper"]), ("Sample Annex", True, [])]
    assert pick is None

    # The kind narrows the search too; no match is an empty list.
    assert ui.listing(journal, "warden", "raid") == ([], None)
    assert ui.listing(journal, "overseer", "raid")[1] == (citadel, citadel.encounters[0])
    assert ui.listing(journal, "no such synthetic words") == ([], None)
    # A filter that is only markup or spaces is no filter; one that is only punctuation matches nothing.
    assert len(ui.listing(journal, "|cffffd200|r")[0]) == 3 and len(ui.listing(journal, "   ")[0]) == 3
    assert ui.listing(journal, "!!!") == ([], None)
    # A very long filter is cut to the reader's name length before it is used.
    assert ui.listing(journal, "warden" + " " * 200)[1] == (depths, depths.encounters[0])
    assert ui.listing(journal, "x" * 5000) == ([], None)


def test_instance_and_boss_views():
    snapshot = fixture_snap()
    depths, annex = named(snapshot, "Example Depths"), named(snapshot, "Sample Annex")

    abilities, loot = ui.instance_view(depths)
    assert abilities.splitlines() == [
        "Example Depths (dungeon, Synthetic Tier One)",
        "A synthetic dungeon under an invented hill, written for the tests.",
        "Bosses (2):", "1. Test Warden", "2. Sample Keeper", "Read at Normal difficulty."]
    assert loot == ui.LOOT_HINT == "Select a boss to see its loot."

    # Saved without details: the boss list and how to get the rest.
    abilities, loot = ui.instance_view(annex)
    assert abilities.splitlines() == ["Sample Annex (dungeon, Synthetic Tier Two)", "Bosses (2):",
                                      "1. Mock Sentry", "2. Test Archivist", dj.NO_DETAIL]
    assert loot == ui.LOOT_HINT

    abilities, loot = ui.boss_view(depths, depths.encounters[0])
    assert abilities.splitlines() == [
        "Test Warden (Example Depths, dungeon)",
        "The Test Warden guards the first hall of the Example Depths.",
        "Read at Normal difficulty.",
        "",
        "Abilities:",
        "- Overview: Fight the warden away from the hall's edge.",
        "  - Synthetic Slam: Strikes the current target for heavy damage.",
        "    - Mock Aftershock: Shakes the ground under the target for 3 sec. - Move out of the [cracked floor].",
        "  - Example Shield"]
    assert loot.splitlines() == [
        "Test Warden (Example Depths, dungeon)", "Read at Normal difficulty.", "", "Loot:",
        "- Example Blade (Main hand)", "- Sample Greaves (Feet, Plate)", "- item 900103"]
    assert "|" not in abilities + loot

    # Loot read with the class filter on says so, on the loot tab only.
    abilities, loot = ui.boss_view(depths, depths.encounters[0], filtered=True)
    assert loot.endswith("\n\n" + dj.WARN_FILTER) and dj.WARN_FILTER not in abilities

    # A boss of a dungeon saved without details: its name and the same note on both tabs.
    abilities, loot = ui.boss_view(annex, annex.encounters[0])
    assert abilities == loot == "Mock Sentry (Sample Annex, dungeon)\n\n" + dj.NO_DETAIL

    # A boss without a story keeps the difficulty line on the loot tab.
    bare = snap(journal_table(instance("Example Depths", boss("Test Warden"), difficulty=2)))
    place = bare.journal.instances[0]
    abilities, loot = ui.boss_view(place, place.encounters[0])
    assert abilities.splitlines() == ["Test Warden (Example Depths, dungeon)", "Read at Heroic difficulty.", "",
                                      "Abilities:", dj.NO_ABILITIES]
    assert loot.splitlines() == ["Test Warden (Example Depths, dungeon)", "Read at Heroic difficulty.", "",
                                 "Loot:", dj.NO_LOOT]


def test_notice_text_for_every_state():
    info = dj.report(fixture_snap(), MTIME, now=MTIME + 3 * 3600)
    assert ui.notice_text(info, 3) == (
        "2 dungeons and 1 raid from the game's Dungeon Journal, saved 3 hours ago. "
        "Select one, then a boss. " + BUDGET + " For one that is missing, type /wdj and its name in game, "
        "then /reload.")
    assert ui.notice_text(info, 2, kind="dungeon").startswith("2 dungeons from the game's Dungeon Journal, saved ")
    assert ui.notice_text(info, 1, kind="raid").startswith("1 raid from the game's Dungeon Journal, saved ")
    assert ui.notice_text(info, 1, query=" warden ").startswith(
        '1 match for "warden" in 2 dungeons and 1 raid. Select one, then a boss. ')
    assert ui.notice_text(info, 2, query="test", kind="dungeon").startswith(
        '2 matches for "test" in 2 dungeons. Select one, then a boss. ')
    missed = ui.notice_text(info, 0, query="no such words")
    assert missed.startswith('Nothing in the saved Dungeon Journal matches "no such words". Boss details')
    assert ui.BOTH_KINDS_HINT not in missed
    assert ui.notice_text(info, 0, query="warden", kind="raid").startswith(
        'Nothing in the saved Dungeon Journal matches "warden". Choose Dungeons and raids to look in both. ')

    # The saved-at time is used when the file has one; otherwise the file's own age; otherwise none.
    undated = journal_table(instance("Example Depths", boss("Test Warden")))
    del undated["savedAt"]
    info = dj.report(snap(undated), MTIME, now=MTIME + 30)
    assert ui.notice_text(info, 1) == ("1 dungeon from the game's Dungeon Journal, saved just now. "
                                       "Select one, then a boss.")
    info = dj.report(snap(undated), None, now=MTIME)
    assert ui.notice_text(info, 1) == "1 dungeon from the game's Dungeon Journal. Select one, then a boss."
    assert ui.notice_text(info, 0, kind="raid") == "The saved Dungeon Journal lists no raids."

    # Saved for another client build, and partial: both warnings follow the count.
    info = dj.report(snap(crowded()), MTIME, now=MTIME + 60)
    text = ui.notice_text(info, 11)
    assert text.startswith("10 dungeons and 1 raid from the game's Dungeon Journal, saved just now. ")
    assert dj.WARN_STALE in text and "Boss details were saved for 10 of 11 dungeons and raids (size limit)." in text

    # Missing: the reader's message. Unsupported: the message, and that nothing more can be done
    # in game when the client has no journal or has it turned off.
    assert ui.notice_text(dj.report(snap(source=None), MTIME), 0) == dj.MSG_ADDON
    assert ui.notice_text(dj.report(snap(), MTIME), 0) == dj.MSG_NOT_EXPORTED
    assert ui.notice_text(dj.report(snap(journal_table(status="partial")), MTIME), 0) == dj.MSG_FAILED
    assert ui.notice_text(dj.report(snap({**journal_table(), "schema": 2}), MTIME), 0) == dj.MSG_SCHEMA
    assert ui.notice_text(dj.report(snap(source="none"), MTIME), 0) == dj.MSG_NO_API + " " + ui.NOTHING_MORE
    assert ui.notice_text(dj.report(snap(journal_table(status="disabled")), MTIME), 0) == (
        dj.MSG_DISABLED + " Nothing more can be done in game.")
    assert ui.notice_text(dj.report(snap(journal_table(status="empty")), MTIME), 0) == dj.MSG_EMPTY
    for text in (ui.HOW_TO, ui.LOADING, ui.LOAD_FAILED, ui.COPIED, ui.DRAFTED, ui.DRAFTED_CUT, ui.DRAFT_FULL):
        assert "\\" not in text and not re.search(r"\b[A-Za-z]:[\\/]", text)
    assert ui.HOW_TO.splitlines() == [
        "To fill this window:",
        "1. In ⚙ → WoW setup & addon health…, install the WoW Companion addon (0.5.0 or newer).",
        '2. In game, out of combat, type /wdj and wait for the "Dungeon Journal saved" line.',
        "3. Type /reload.",
        "4. Press Refresh here."]


def test_draft_text_cuts_a_long_text_at_a_line_end():
    assert ui.draft_text("short\ntext") == ("short\ntext", False)
    assert ui.draft_text("") == ("", False)
    exact = "x" * ui.DRAFT_CUT
    assert ui.draft_text(exact) == (exact, False)
    lines = "\n".join(f"- Synthetic line {number} " + "y" * 60 for number in range(200))
    cut, was_cut = ui.draft_text(lines)
    assert was_cut and len(cut) <= ui.DRAFT_CUT == 4000 and cut.endswith("\n…")
    kept = cut[:-2].split("\n")
    assert kept == lines.split("\n")[:len(kept)] and len(kept) > 40     # whole lines only
    # One line longer than the limit is still cut to it.
    cut, was_cut = ui.draft_text("z" * 9000)
    assert was_cut and len(cut) == ui.DRAFT_CUT and cut.endswith("…")
    assert ui.draft_text("abcdefghij\nklm", limit=8) == ("abcdef\n…", True)


def test_failure_text_shows_only_known_messages(tmp_path):
    assert ui.failure_text(ui.NoSnapshot("No WoW snapshot found for Classic Forever.")) == (
        "No WoW snapshot found for Classic Forever.")
    assert ui.failure_text(SavedVariablesError("The file is still being written.")) == (
        "The file is still being written.")
    for error in (OSError(str(tmp_path / "secret-folder")), ValueError("odd"), ui.NoSnapshot(""),
                  SavedVariablesError("")):
        assert ui.failure_text(error) == ui.LOAD_FAILED == "The Dungeon Journal could not be read."


def test_default_reader_finds_the_newest_file_for_the_edition(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "READ_WAIT", 0)
    root = install(tmp_path)
    snapshot, mtime = ui.read_journal(FLAVOR, [root])
    assert isinstance(snapshot, dj.Snapshot) and isinstance(mtime, float)
    assert [row.name for row in snapshot.journal.instances] == ["Example Depths", "Example Citadel", "Sample Annex"]
    assert dj.report(snapshot, mtime)["status"] == "ok"

    # Another edition, or no install at all: the fixed text, with the edition's name and no path.
    for flavor, roots, label in (("_retail_", [root], "Retail"), (FLAVOR, [], "Classic Forever")):
        with pytest.raises(ui.NoSnapshot) as caught:
            ui.read_journal(flavor, roots)
        assert str(caught.value) == NO_SNAPSHOT.format(edition=label)
        assert is_private_free(str(caught.value), tmp_path)

    # A file the restricted parser refuses keeps the parser's own message.
    dj.clear_cache()
    broken = install(tmp_path / "other", b"WoWCompanionDB = { this is not a table")
    with pytest.raises(SavedVariablesError) as caught:
        ui.read_journal(FLAVOR, [broken])
    assert str(caught.value) and is_private_free(str(caught.value), tmp_path)


# -- Tk: the dialog on the Active window ---------------------------------------------------------

class RecordingRunner:
    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Synthetic reply.", "structured": None}


class Source:
    """A reader the test controls: what it returns or raises, what it was given, and a gate to hold it."""

    def __init__(self, result):
        self.result = result
        self.calls = []
        self.gate = None

    def __call__(self, flavor, roots):
        self.calls.append((flavor, list(roots), threading.current_thread().name))
        if self.gate is not None:
            assert self.gate.wait(5), "the test never released the read"
        if isinstance(self.result, Exception):
            raise self.result
        return self.result, MTIME


class Stage:
    """One Active Companion on the isolated desktop, and the dungeon journal dialogs opened over it."""

    def __init__(self, tk, parent, tmp_path, roots=()):
        from wow_helper.active_window import ActiveCompanionManager
        self.tk, self.parent, self.tmp = tk, parent, tmp_path
        self.roots = list(roots)
        self.roots_asked = []
        self.runner = RecordingRunner()
        self.dialogs = []
        root = tk.Toplevel(parent)
        root.withdraw()
        self.manager = ActiveCompanionManager(
            root, session_root=tmp_path / "sessions", config_path=tmp_path / "active-companion.json",
            settings_path=tmp_path / "companion.json", journal_storage=tmp_path / "chat",
            credential_path=tmp_path / "creds.json", runner=self.runner, roots_fn=self.roots_fn,
            lock_path=tmp_path / "ui.lock", run_kickoff=False)
        self.window = self.manager.window
        self.pump()

    def roots_fn(self, configured=None):
        self.roots_asked.append(threading.current_thread().name)
        return list(self.roots)

    def pump(self, steps=6, delay=0.01):
        for _ in range(steps):
            if self.window.closed:
                return
            self.window._tick()
            self.window.root.update()
            time.sleep(delay)

    def open(self, result=None, *, settle=True, **options):
        """Open the dialog; `result` (a Snapshot, an error or a Source) replaces the default reader."""
        if result is not None:
            options["reader"] = result if isinstance(result, Source) else Source(result)
        dialog = DungeonJournalDialog(self.manager, self.window, **options)
        self.manager._dungeon_journal_dialog = dialog   # what the manager's opener keeps
        self.dialogs.append(dialog)
        if settle:
            self.settle(dialog)
        return dialog

    def settle(self, dialog, timeout=6.0):
        deadline = time.monotonic() + timeout
        while dialog.future is not None or dialog._again:
            assert time.monotonic() < deadline, "the dungeon journal never finished loading"
            dialog.root.update()
            time.sleep(0.005)
        dialog.root.update()
        return dialog

    def close(self):
        for dialog in self.dialogs:
            dialog.close()
        self.manager.close()


@pytest.fixture
def stage(desktop, tmp_path, monkeypatch):
    # The reader waits for the file to hold still before parsing it; the tests need no wait.
    monkeypatch.setattr(ui, "READ_WAIT", 0)
    tk, parent = desktop
    made = Stage(tk, parent, tmp_path, [install(tmp_path)])
    try:
        yield made
    finally:
        made.close()


def listed(dialog):
    return [tuple(dialog.tree.item(iid, "values")) for iid in dialog.tree.get_children()]


def names(dialog):
    return [row[0] for row in listed(dialog)]


def bosses(dialog):
    return [dialog.boss_tree.item(iid, "values")[0] for iid in dialog.boss_tree.get_children()]


def chosen(dialog):
    place, encounter = dialog.current_instance(), dialog.current_boss()
    return (place.name if place else None, encounter.name if encounter else None)


def pane(dialog, name):
    return getattr(dialog, name + "_text").get("1.0", "end-1c")


def state(button):
    return str(button.cget("state"))


def select(dialog, tree, index):
    tree.selection_set(str(index))
    dialog.root.update()


def choose_kind(dialog, label):
    assert label in dialog.kind_choice.cget("values")
    dialog.kind.set(label)
    dialog.kind_choice.event_generate("<<ComboboxSelected>>")
    dialog.root.update()


def show_tab(dialog, name):
    dialog.tabs.select(getattr(dialog, name + "_tab"))
    dialog.root.update()


def type_filter(dialog, text):
    """Change the filter the way typing or voice does: edit the field, then the modified event."""
    dialog.filter.delete("1.0", "end")
    dialog.filter.insert("1.0", text)
    dialog.filter.event_generate("<<Modified>>")
    dialog.root.update()


def test_dialog_lists_the_saved_journal_and_shows_a_boss_on_both_tabs(stage, tmp_path):
    dialog = stage.open(settle=False)
    assert dialog.notice.get() == ui.LOADING == "Reading the Dungeon Journal…"
    assert state(dialog.refresh_button) == "disabled"
    stage.settle(dialog)

    assert str(dialog.root.title()) == "Dungeon journal"
    assert listed(dialog) == [("Example Depths", "Dungeon"), ("Example Citadel", "Raid"),
                              ("Sample Annex", "Dungeon")]
    notice = dialog.notice.get()
    assert re.fullmatch(r"2 dungeons and 1 raid from the game's Dungeon Journal, " + SAVED
                        + r"\. Select one, then a boss\. " + re.escape(BUDGET) + r" For one that is missing.*", notice)
    assert is_private_free(notice, tmp_path)
    assert state(dialog.refresh_button) == "normal" and dialog.kind.get() == "Dungeons and raids"
    assert str(dialog.kind_choice.cget("state")) == "readonly"
    assert tuple(dialog.kind_choice.cget("values")) == ("Dungeons and raids", "Dungeons", "Raids")
    assert [dialog.tree.heading(column, "text") for column in ("name", "kind")] == ["Dungeon or raid", "Type"]
    assert dialog.boss_tree.heading("boss", "text") == "Boss"
    assert [dialog.tabs.tab(tab, "text") for tab in dialog.tabs.tabs()] == ["Abilities", "Loot"]

    # The first dungeon is selected with no boss: its description and boss list, and a hint for loot.
    assert chosen(dialog) == ("Example Depths", None) and bosses(dialog) == ["Test Warden", "Sample Keeper"]
    assert pane(dialog, "abilities") == ui.instance_view(dialog.current_instance())[0]
    assert "A synthetic dungeon under an invented hill" in pane(dialog, "abilities")
    assert pane(dialog, "loot") == "Select a boss to see its loot."
    assert str(dialog.abilities_text.cget("state")) == str(dialog.loot_text.cget("state")) == "disabled"
    assert dialog.visible_tab() == "abilities"
    assert state(dialog.copy_button) == state(dialog.draft_button) == "normal"
    show_tab(dialog, "loot")
    assert dialog.visible_tab() == "loot"
    assert state(dialog.copy_button) == state(dialog.draft_button) == "disabled"     # only the hint
    show_tab(dialog, "abilities")

    # A boss: abilities indented by depth with the game's markup removed, loot with slot and armour.
    select(dialog, dialog.boss_tree, 0)
    assert chosen(dialog) == ("Example Depths", "Test Warden")
    abilities = pane(dialog, "abilities")
    assert abilities.startswith("Test Warden (Example Depths, dungeon)\n")
    assert "\n- Overview: Fight the warden away from the hall's edge.\n" in abilities
    assert "\n    - Mock Aftershock: Shakes the ground under the target for 3 sec. - Move out of the " in abilities
    assert "|" not in abilities
    show_tab(dialog, "loot")
    assert pane(dialog, "loot").splitlines()[-3:] == ["- Example Blade (Main hand)",
                                                      "- Sample Greaves (Feet, Plate)", "- item 900103"]
    assert state(dialog.copy_button) == state(dialog.draft_button) == "normal"
    select(dialog, dialog.boss_tree, 1)
    assert "- Example Cloak (Back)" in pane(dialog, "loot") and "Example Blade" not in pane(dialog, "loot")
    assert "- Sample Volley: Fires a bolt" in pane(dialog, "abilities")

    # Another row replaces the boss list and selects no boss.
    select(dialog, dialog.tree, 1)
    assert chosen(dialog) == ("Example Citadel", None) and bosses(dialog) == ["Mock Overseer"]
    assert pane(dialog, "loot") == ui.LOOT_HINT and state(dialog.copy_button) == "disabled"
    assert pane(dialog, "abilities").startswith("Example Citadel (raid, Synthetic Tier One)\n")
    assert "Read at Normal difficulty." in pane(dialog, "abilities")

    # Saved without details: the boss names, and how to get the rest, with and without a boss.
    select(dialog, dialog.tree, 2)
    assert bosses(dialog) == ["Mock Sentry", "Test Archivist"]
    assert pane(dialog, "abilities").splitlines()[-3:] == ["1. Mock Sentry", "2. Test Archivist", dj.NO_DETAIL]
    select(dialog, dialog.boss_tree, 1)
    assert pane(dialog, "abilities") == pane(dialog, "loot") == (
        "Test Archivist (Sample Annex, dungeon)\n\n" + dj.NO_DETAIL)

    # Nothing a player could take for Send, and no way to change the journal.
    labels = [str(w.cget("text")) for w in (dialog.copy_button, dialog.draft_button, dialog.refresh_button)]
    assert labels == ["Copy", "Put in chat draft", "Refresh"]
    assert not [label for label in labels if label.casefold().startswith("send")]
    assert stage.runner.calls == []


def test_kind_choice_and_filter_narrow_the_lists_and_select_the_match(stage, tmp_path):
    dialog = stage.open()
    select(dialog, dialog.tree, 1)

    # Raids only; the selected raid stays selected. Dungeons only drops it for the first dungeon.
    choose_kind(dialog, "Raids")
    assert listed(dialog) == [("Example Citadel", "Raid")] and chosen(dialog) == ("Example Citadel", None)
    assert dialog.notice.get().startswith("1 raid from the game's Dungeon Journal, saved ")
    choose_kind(dialog, "Dungeons")
    assert names(dialog) == ["Example Depths", "Sample Annex"] and chosen(dialog) == ("Example Depths", None)
    assert dialog.notice.get().startswith("2 dungeons from the game's Dungeon Journal, saved ")
    # A filter that only another kind could match says where to look.
    dialog.set_query("overseer")
    assert listed(dialog) == [] and bosses(dialog) == []
    assert dialog.notice.get().startswith(
        'Nothing in the saved Dungeon Journal matches "overseer". Choose Dungeons and raids to look in both.')
    choose_kind(dialog, "Dungeons and raids")
    assert chosen(dialog) == ("Example Citadel", "Mock Overseer")

    # One boss is the best match: its dungeon and the boss are selected, and the tabs show it.
    dialog.set_query("  warden ")
    assert dialog.filter.get("1.0", "end-1c") == dialog.query_text() == "warden"
    assert names(dialog) == ["Example Depths"] and chosen(dialog) == ("Example Depths", "Test Warden")
    assert dialog.notice.get().startswith('1 match for "warden" in 2 dungeons and 1 raid. Select one, then a boss. ')
    assert "- Synthetic Slam: " in pane(dialog, "abilities")

    # Typed (or dictated) into the field. Two bosses match equally, so the selection is kept.
    type_filter(dialog, "TEST")
    assert names(dialog) == ["Example Depths", "Sample Annex"]
    assert chosen(dialog) == ("Example Depths", "Test Warden")
    assert dialog.notice.get().startswith('2 matches for "TEST" in 2 dungeons and 1 raid. ')
    # A dungeon listed only for one boss shows that boss when it is selected.
    select(dialog, dialog.tree, 1)
    assert chosen(dialog) == ("Sample Annex", "Test Archivist")
    select(dialog, dialog.tree, 0)
    assert chosen(dialog) == ("Example Depths", "Test Warden")

    # One dungeon or raid is the best match: it is selected with no boss.
    dialog.set_query("citadel")
    assert names(dialog) == ["Example Citadel"] and chosen(dialog) == ("Example Citadel", None)
    # A dungeon that matched by its own name keeps its boss list unselected.
    dialog.set_query("sample")
    assert names(dialog) == ["Example Depths", "Sample Annex"]
    select(dialog, dialog.tree, 1)
    assert chosen(dialog) == ("Sample Annex", None)
    select(dialog, dialog.tree, 0)
    assert chosen(dialog) == ("Example Depths", "Sample Keeper")

    # No match: empty lists and panes, the reader's own words, and nothing to copy or draft.
    dialog.set_query("no such synthetic words")
    assert listed(dialog) == [] and bosses(dialog) == [] and chosen(dialog) == (None, None)
    assert dialog.notice.get().startswith('Nothing in the saved Dungeon Journal matches "no such synthetic words".')
    assert pane(dialog, "abilities") == pane(dialog, "loot") == ""
    assert state(dialog.copy_button) == state(dialog.draft_button) == "disabled"
    dialog.copy_text()
    dialog.put_in_draft()
    assert stage.window.editor.get("1.0", "end-1c") == ""

    # Enter in the one-line field applies the filter and adds no line break; Tab leaves the field.
    dialog.set_query("")
    dialog.filter.insert("1.0", "keeper")
    assert dialog._filter_enter() == "break"
    assert dialog.filter.get("1.0", "end-1c") == "keeper" and chosen(dialog) == ("Example Depths", "Sample Keeper")
    assert dialog._filter_tab() == "break" and dialog.filter.get("1.0", "end-1c") == "keeper"
    dialog.set_query("")
    assert len(listed(dialog)) == 3 and chosen(dialog) == ("Example Depths", "Sample Keeper")
    assert is_private_free(dialog.notice.get(), tmp_path)


def test_query_argument_preselects_and_refresh_can_replace_or_keep_it(stage, tmp_path):
    dialog = stage.open(query="  mock \n overseer ")
    assert dialog.query_text() == "mock overseer"
    assert names(dialog) == ["Example Citadel"] and chosen(dialog) == ("Example Citadel", "Mock Overseer")
    assert "- Synthetic Gaze: " in pane(dialog, "abilities")

    # A refresh without a query keeps the filter and what the player selected since.
    dialog.set_query("test")
    select(dialog, dialog.tree, 1)
    select(dialog, dialog.boss_tree, 0)
    assert chosen(dialog) == ("Sample Annex", "Mock Sentry")
    dialog.refresh()
    stage.settle(dialog)
    assert dialog.query_text() == "test" and chosen(dialog) == ("Sample Annex", "Mock Sentry")
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert chosen(dialog) == ("Sample Annex", "Mock Sentry") and state(dialog.refresh_button) == "normal"

    # A refresh with a query replaces the filter and goes to its best match again, even the same one.
    dialog.refresh(query="keeper")
    stage.settle(dialog)
    assert dialog.query_text() == "keeper" and chosen(dialog) == ("Example Depths", "Sample Keeper")
    dialog.set_query("sample")
    select(dialog, dialog.tree, 1)
    assert chosen(dialog) == ("Sample Annex", None)
    dialog.refresh(query="keeper")
    stage.settle(dialog)
    assert chosen(dialog) == ("Example Depths", "Sample Keeper")
    dialog.refresh(query="")
    stage.settle(dialog)
    assert dialog.query_text() == "" and len(listed(dialog)) == 3


def test_copy_and_put_in_chat_draft_use_the_visible_tab_and_send_nothing(stage, tmp_path):
    win = stage.window
    dialog = stage.open(query="warden")
    transcript_before = win.transcript.get("1.0", "end-1c")
    abilities, loot = pane(dialog, "abilities"), pane(dialog, "loot")
    assert abilities != loot and "Abilities:" in abilities and "Loot:" in loot

    dialog.copy_button.invoke()
    assert dialog.root.clipboard_get() == abilities
    assert dialog.notice.get() == "Copied the text to the clipboard."
    show_tab(dialog, "loot")
    dialog.copy_button.invoke()
    assert dialog.root.clipboard_get() == loot

    # Put in chat draft fills an empty draft, then appends after a line break. Nothing is sent.
    changes = []
    win.view.on_change = lambda: changes.append(win.editor.get("1.0", "end-1c"))
    win.editor.insert("1.0", "  \n")
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == loot
    assert dialog.notice.get() == "Put it in your draft. Nothing was sent; edit it and press Send when ready."
    show_tab(dialog, "abilities")
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == loot + "\n" + abilities
    # A draft that would grow past what one message keeps is left as it is.
    win.editor.insert("end", "x" * DRAFT_MAX)
    long_draft = win.editor.get("1.0", "end-1c")
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == long_draft
    assert dialog.notice.get() == "The draft is too long to add this. Nothing was changed."
    # Each change, and only a change, is reported the way a typed draft edit is.
    assert changes == [loot, loot + "\n" + abilities]
    stage.pump()
    assert stage.runner.calls == []
    assert win.transcript.get("1.0", "end-1c") == transcript_before

    # A dungeon with no boss selected: the Abilities tab holds its description, which can be used.
    win.editor.delete("1.0", "end")
    dialog.set_query("citadel")
    dialog.draft_button.invoke()
    assert win.editor.get("1.0", "end-1c") == pane(dialog, "abilities")
    assert win.editor.get("1.0", "end-1c").startswith("Example Citadel (raid, Synthetic Tier One)")


def test_a_long_boss_is_cut_for_the_draft_but_copied_whole(stage, tmp_path):
    win = stage.window
    dialog = stage.open(snap(crowded()), query="invented hall")
    assert chosen(dialog) == (LONG_NAME, "Mock Overseer Of The Invented Hall With A Long Title")
    abilities = pane(dialog, "abilities")
    assert len(abilities) > ui.DRAFT_CUT and "- Synthetic Ability 40: " in abilities
    dialog.draft_button.invoke()
    draft = win.editor.get("1.0", "end-1c")
    assert len(draft) <= 4000 and draft.endswith("\n…") and abilities.startswith(draft[:-2])
    assert dialog.notice.get() == ("Put the first part in your draft; the rest was too long. "
                                   "Nothing was sent; edit it and press Send when ready.")
    dialog.copy_button.invoke()
    assert dialog.root.clipboard_get() == abilities
    stage.pump()
    assert stage.runner.calls == []


def test_voice_reads_the_visible_tab_sets_the_filter_and_chooses_a_kind(stage, tmp_path):
    from wow_helper.voice_commands import MAX_SPOKEN, Interpreter
    dialog = stage.open(query="warden")
    interpreter = Interpreter(stage.manager, stage.window)
    if interpreter.dialog() is None or str(interpreter.dialog()) != str(dialog.root):
        pytest.skip("this desktop does not report window stacking, so voice cannot find the dialog")

    # "read" speaks the notice, the filter and the Abilities tab; the Loot tab is not named.
    assert set(dialog.editors) == {"filter", "abilities"}
    spoken = interpreter.handle("read")
    assert spoken.kind == "done" and len(spoken.detail) <= MAX_SPOKEN
    assert '1 match for "warden"' in spoken.detail and "Filter: warden" in spoken.detail
    assert "Abilities: Test Warden (Example Depths, dungeon)" in spoken.detail
    assert "Loot:" not in spoken.detail and "Example Blade" not in spoken.detail

    # "show loot tab", then "read": the loot is spoken instead of the abilities.
    shown = interpreter.handle("show loot tab")
    assert shown.kind == "done" and shown.detail == "Showing loot."
    assert dialog.visible_tab() == "loot" and set(dialog.editors) == {"filter", "loot"}
    spoken = interpreter.handle("read")
    assert spoken.kind == "done" and "Loot: Test Warden (Example Depths, dungeon)" in spoken.detail
    assert "Example Blade (Main hand)" in spoken.detail and "Synthetic Slam" not in spoken.detail
    assert interpreter.handle("show abilities tab").kind == "done" and dialog.visible_tab() == "abilities"

    # "set filter to …" narrows the lists and selects the match.
    assert interpreter.handle("set filter to overseer").kind == "done"
    dialog.root.update()
    assert names(dialog) == ["Example Citadel"] and chosen(dialog) == ("Example Citadel", "Mock Overseer")
    assert "Synthetic Gaze" in interpreter.read().detail
    # The reading panes are read-only for voice as well.
    refused = interpreter.set_field("abilities", "changed")
    assert refused.kind == "refused" and "changed" not in pane(dialog, "abilities")

    # "choose raids" uses the Show choice; the buttons answer to their labels.
    assert interpreter.set_field("filter", "").kind == "done"
    dialog.root.update()
    assert interpreter.handle("choose raids").kind == "done"
    dialog.root.update()
    assert dialog.kind.get() == "Raids" and names(dialog) == ["Example Citadel"]
    assert interpreter.handle("choose dungeons and raids").kind == "done"
    dialog.root.update()
    assert len(names(dialog)) == 3
    assert interpreter.handle("press copy").kind == "done"
    stage.pump()
    assert dialog.notice.get() == ui.COPIED
    assert stage.runner.calls == [] and stage.window.editor.get("1.0", "end-1c") == ""


STEPS = ui.HOW_TO


@pytest.mark.parametrize("build,message,body", [
    (lambda: snap(source=None), dj.MSG_ADDON, STEPS),
    (lambda: snap(), dj.MSG_NOT_EXPORTED, STEPS),
    (lambda: snap(journal_table(status="partial", stopped="error", errorPhase="tiers")), dj.MSG_FAILED, STEPS),
    (lambda: snap({**journal_table(instance("Example Depths", boss("Test Warden"))), "schema": 2}),
     dj.MSG_SCHEMA, ""),
    (lambda: snap(source="none"), dj.MSG_NO_API + " Nothing more can be done in game.", ""),
    (lambda: snap(journal_table(status="no_api"), source="none"),
     dj.MSG_NO_API + " Nothing more can be done in game.", ""),
    (lambda: snap(journal_table(status="disabled")), dj.MSG_DISABLED + " Nothing more can be done in game.", ""),
    (lambda: snap(journal_table(status="empty")), dj.MSG_EMPTY, ""),
], ids=["addon too old", "not exported", "export failed", "newer layout", "no api", "no api saved",
        "turned off", "empty"])
def test_missing_and_unsupported_states_show_the_message_and_empty_lists(stage, tmp_path, build, message, body):
    dialog = stage.open(build(), query="warden")
    assert dialog.notice.get() == message
    assert listed(dialog) == [] and bosses(dialog) == [] and chosen(dialog) == (None, None)
    assert pane(dialog, "abilities") == body and pane(dialog, "loot") == ""
    assert state(dialog.copy_button) == state(dialog.draft_button) == "disabled"
    assert state(dialog.refresh_button) == "normal"
    # The filter and the kind have nothing to act on; the message stays.
    dialog.set_query("")
    choose_kind(dialog, "Raids")
    assert dialog.notice.get() == message and listed(dialog) == []
    dialog.copy_text()
    dialog.put_in_draft()
    assert stage.window.editor.get("1.0", "end-1c") == ""
    assert "web" not in dialog.notice.get().casefold()      # no promise of a lookup elsewhere
    assert is_private_free(dialog.notice.get() + pane(dialog, "abilities"), tmp_path)


def test_stale_partial_and_filtered_journals_stay_usable_and_say_so(stage, tmp_path):
    # Saved for another client build and stopped at the size limit: listed, with both warnings.
    dialog = stage.open(snap(crowded()))
    notice = dialog.notice.get()
    assert notice.startswith("10 dungeons and 1 raid from the game's Dungeon Journal, saved ")
    assert dj.WARN_STALE in notice
    assert "Boss details were saved for 10 of 11 dungeons and raids (size limit)." in notice
    assert len(listed(dialog)) == 11 and listed(dialog)[1] == ("Example Citadel", "Raid")
    # The dungeon saved without details still lists its bosses.
    dialog.set_query("annex")
    assert chosen(dialog) == ("Sample Annex", None) and bosses(dialog) == ["Mock Sentry", "Test Archivist"]
    assert pane(dialog, "abilities").endswith(dj.NO_DETAIL)
    dialog.close()

    # Other stops, a failed dungeon, a kind the game turned off and settings that were not put back.
    journal = journal_table(
        instance("Example Depths", boss("Test Warden", loot=[item(900101, "Example Blade")])),
        instance("Sample Annex", boss("Mock Sentry"), detail=False, failed=True),
        status="partial", stopped="combat", restoreFailed=True, skipped={"raids": True},
        sources={"loot": "C_EncounterJournal", "lootFilter": "player"})
    dialog = stage.open(snap(journal), query="warden")
    notice = dialog.notice.get()
    for warning in (dj.WARN_PARTIAL["combat"], dj.WARN_FILTER, dj.WARN_SKIPPED.format(kind="raid"), dj.WARN_RESTORE):
        assert warning in notice
    assert dj.WARN_STALE not in notice
    # Loot read with the class filter on carries the warning into what is copied or drafted.
    assert pane(dialog, "loot").endswith("- Example Blade\n\n" + dj.WARN_FILTER)
    assert dj.WARN_FILTER not in pane(dialog, "abilities")
    choose_kind(dialog, "Raids")
    assert listed(dialog) == [] and dialog.notice.get().startswith("The saved Dungeon Journal lists no raids. ")
    assert dj.WARN_SKIPPED.format(kind="raid") in dialog.notice.get()


def test_refresh_follows_a_journal_that_changed_and_keeps_the_selection(stage, tmp_path):
    source = Source(fixture_snap())
    dialog = stage.open(source)
    select(dialog, dialog.tree, 2)
    select(dialog, dialog.boss_tree, 1)
    assert chosen(dialog) == ("Sample Annex", "Test Archivist") and dj.NO_DETAIL in pane(dialog, "abilities")

    # The player ran /wdj for that dungeon and reloaded: the same rows, now with details.
    source.result = snap(journal_table(
        instance("Example Citadel", boss("Mock Overseer"), raid=True, id=900002),
        instance("Sample Annex", boss("Mock Sentry", id=900031),
                 boss("Test Archivist", id=900032, sections=[section("Synthetic Filing", "Sorts the room.")]),
                 id=900003, tier=2)))
    dialog.refresh()
    stage.settle(dialog)
    assert names(dialog) == ["Example Citadel", "Sample Annex"]
    assert chosen(dialog) == ("Sample Annex", "Test Archivist")
    assert "- Synthetic Filing: Sorts the room." in pane(dialog, "abilities")
    assert dj.NO_DETAIL not in pane(dialog, "abilities")

    # The selected dungeon is gone after the next export: the first row, with no boss.
    source.result = snap(journal_table(instance("Example Depths", boss("Test Warden"))))
    dialog.refresh()
    stage.settle(dialog)
    assert chosen(dialog) == ("Example Depths", None)
    # The journal was cleared in game: the lists empty and the steps return.
    source.result = snap()
    dialog.refresh()
    stage.settle(dialog)
    assert listed(dialog) == [] and dialog.notice.get() == dj.MSG_NOT_EXPORTED
    assert pane(dialog, "abilities") == ui.HOW_TO
    assert len(source.calls) == 4


def test_reader_gets_the_edition_and_folders_captured_on_the_tk_thread(stage, tmp_path):
    main = threading.current_thread().name
    source = Source(fixture_snap())
    stage.roots_asked.clear()
    dialog = stage.open(source)
    flavor, roots, worker = source.calls[0]
    assert flavor == stage.window.engine.narrative.data["edition"] == FLAVOR
    assert roots == stage.roots and worker.startswith("dungeon-journal") and worker != main
    # The install lookup ran on the Tk thread, before the worker started; the worker got plain values.
    assert main in stage.roots_asked
    assert not [name for name in stage.roots_asked if name.startswith("dungeon-journal")]

    # A changed edition is picked up by the next refresh, not by the read already done.
    stage.window.engine.narrative.data["edition"] = "_retail_"
    dialog.refresh()
    stage.settle(dialog)
    assert [call[0] for call in source.calls] == [FLAVOR, "_retail_"]
    assert dialog.flavor == "_retail_" and len(listed(dialog)) == 3


def test_default_reader_over_the_install_reports_a_missing_or_broken_file(stage, tmp_path):
    # No file for the session's edition: the fixed text with the edition's name, and the steps.
    stage.window.engine.narrative.data["edition"] = "_retail_"
    dialog = stage.open()
    assert dialog.notice.get() == NO_SNAPSHOT.format(edition="Retail")
    assert listed(dialog) == [] and pane(dialog, "abilities") == ui.HOW_TO
    assert state(dialog.copy_button) == "disabled" and state(dialog.refresh_button) == "normal"
    assert is_private_free(dialog.notice.get(), tmp_path)

    # Back on the edition that has one, Refresh fills the window.
    stage.window.engine.narrative.data["edition"] = FLAVOR
    dialog.refresh_button.invoke()
    stage.settle(dialog)
    assert len(listed(dialog)) == 3 and chosen(dialog) == ("Example Depths", None)

    # The file is replaced by one the parser refuses: its own message, and the old rows are not kept.
    path = stage.roots[0] / FLAVOR / "WTF" / "Account" / ACCOUNT / "SavedVariables" / "WoWCompanion.lua"
    path.write_bytes(b"WoWCompanionDB = { this is not a table")
    dialog.refresh()
    stage.settle(dialog)
    assert listed(dialog) == [] and bosses(dialog) == [] and pane(dialog, "abilities") == ""
    assert dialog.notice.get() and dialog.notice.get() != ui.LOADING
    assert is_private_free(dialog.notice.get(), tmp_path)
    assert state(dialog.copy_button) == "disabled"
    # A filter typed while nothing is loaded changes nothing and does not fail.
    type_filter(dialog, "warden")
    choose_kind(dialog, "Raids")
    assert listed(dialog) == []


def test_load_failures_overlapping_refresh_and_close_while_loading(stage, tmp_path):
    # An unexpected error gets a fixed, path-free message; the parser's own message is shown as is.
    dialog = stage.open(OSError(str(tmp_path / "secret-folder")))
    assert dialog.notice.get() == ui.LOAD_FAILED and is_private_free(dialog.notice.get(), tmp_path)
    assert state(dialog.refresh_button) == "normal" and pane(dialog, "abilities") == ""
    dialog.close()
    dialog = stage.open(SavedVariablesError("The snapshot is still being written. Try again."))
    assert dialog.notice.get() == "The snapshot is still being written. Try again."
    dialog.close()
    dialog = stage.open(ui.NoSnapshot("No WoW snapshot found for Classic Forever. Run /reload in game first."))
    assert dialog.notice.get().startswith("No WoW snapshot found") and pane(dialog, "abilities") == ui.HOW_TO
    dialog.close()
    # A reader that returns something else than a snapshot and a time is a failed read, not a crash.
    odd = Source(None)
    odd.result = "not a snapshot"
    dialog = stage.open(odd)
    assert dialog.notice.get() == ui.LOAD_FAILED and listed(dialog) == []
    dialog.close()

    # The install lookup itself failing is reported the same way, and Refresh still works after.
    source = Source(fixture_snap())
    real = stage.window.engine._wow_roots
    stage.window.engine._wow_roots = lambda: (_ for _ in ()).throw(OSError(str(tmp_path)))
    try:
        dialog = stage.open(source)
        assert dialog.notice.get() == ui.LOAD_FAILED and source.calls == []
    finally:
        stage.window.engine._wow_roots = real
    dialog.refresh()
    stage.settle(dialog)
    assert len(listed(dialog)) == 3
    dialog.close()

    # A refresh asked for during a load is read once more afterwards, not dropped and not stacked.
    gated = Source(fixture_snap())
    gated.gate = threading.Event()
    dialog = stage.open(gated, settle=False)
    dialog.root.update()
    assert dialog.future is not None and state(dialog.refresh_button) == "disabled"
    assert dialog.notice.get() == ui.LOADING
    gated.result = snap(journal_table(instance("Example Depths", boss("Test Warden"))))
    dialog.refresh()
    dialog.refresh(query="warden")
    assert dialog._again is True
    gated.gate.set()
    stage.settle(dialog)
    assert len(gated.calls) == 2
    assert names(dialog) == ["Example Depths"] and chosen(dialog) == ("Example Depths", "Test Warden")
    assert state(dialog.refresh_button) == "normal"

    # Closing clears the manager's reference; closing twice and a late refresh are harmless.
    assert stage.manager._dungeon_journal_dialog is dialog
    dialog.close()
    assert dialog.closed and stage.manager._dungeon_journal_dialog is None
    dialog.close()
    dialog.refresh()
    dialog.refresh(query="again")
    assert dialog.editors == {}

    # Closing while a load is still running stops the polling and leaves the worker to finish.
    slow = Source(fixture_snap())
    slow.gate = threading.Event()
    dialog = stage.open(slow, settle=False)
    dialog.root.update()
    assert dialog.future is not None
    dialog.close()
    assert dialog.closed and dialog.after is None and stage.manager._dungeon_journal_dialog is None
    slow.gate.set()
    stage.pump()
    # Another dialog's close does not clear a newer one's reference.
    first = stage.open(fixture_snap())
    second = stage.open(fixture_snap())
    first.close()
    assert stage.manager._dungeon_journal_dialog is second
    second.close()


def test_a_selection_the_window_made_itself_does_not_reset_the_boss(stage, tmp_path):
    # Tk reports every selection change later, also the ones this window made; the boss must stay.
    dialog = stage.open(query="keeper")
    assert chosen(dialog) == ("Example Depths", "Sample Keeper")
    for _ in range(3):
        dialog.root.update()
        dialog._instance_selected()
    assert chosen(dialog) == ("Example Depths", "Sample Keeper")
    assert "- Sample Volley: " in pane(dialog, "abilities")
    # A selection that is cleared empties the panes and turns the actions off.
    dialog.tree.selection_remove(*dialog.tree.selection())
    dialog.root.update()
    assert chosen(dialog) == (None, None) and bosses(dialog) == []
    assert pane(dialog, "abilities") == "" and state(dialog.copy_button) == "disabled"


# -- Sizes: the minimum size at 125% and larger displays, and with larger text -------------------

def notice_label(dialog):
    return next(child for child in dialog.surface.winfo_children()
                if child.winfo_class() == "Label" and str(child.cget("textvariable")) == str(dialog.notice))


def drawn_font(top, name, fallback):
    """The named font a widget draws with. A copy would be sized at the scaling of this moment,
    while Tk keeps a font in use at the scaling it was first made with."""
    name = str(name or fallback)
    return font.nametofont(name if name in font.names(top) else fallback, root=top)


def measure(stage, dialog):
    """Shrink to the minimum size and check every control, both tabs, the notice and the panes."""
    from test_minimum_size_fit import cut_on_every_tab, skip_unless_screen_holds, visible_lines
    top = dialog.root
    top.update()
    skip_unless_screen_holds(top)
    top.geometry("%dx%d" % top.minsize())
    top.update()
    # The longest notice (the count, another client build, and the size limit) wraps inside the window.
    notice = dialog.notice.get()
    assert dj.WARN_STALE in notice and "(size limit)" in notice
    label = notice_label(dialog)
    line = font.Font(root=label, font=label.cget("font")).metrics("linespace")
    assert label.winfo_reqheight() >= 3 * line, "the notice is on too few lines to have wrapped"
    assert label.winfo_reqwidth() <= dialog.surface.winfo_width()
    cut = cut_on_every_tab(top)
    assert not cut, f"{top.minsize()} wants {top.winfo_reqwidth()}x{top.winfo_reqheight()}: " + "; ".join(cut)
    assert visible_lines(dialog.abilities_text) >= 3, f"{visible_lines(dialog.abilities_text)} lines of abilities show"
    show_tab(dialog, "loot")
    assert visible_lines(dialog.loot_text) >= 3, f"{visible_lines(dialog.loot_text)} lines of loot show"
    show_tab(dialog, "abilities")
    # Both lists keep their place and at least two rows beside the heading.
    row = int(str(dialog.ttk.Style(top).lookup("Journal.Treeview", "rowheight")) or 20)
    for tree in (dialog.tree, dialog.boss_tree):
        assert tree.winfo_ismapped() and tree.winfo_height() >= 3 * row, (tree.winfo_height(), row)
        assert tree.winfo_x() + tree.winfo_width() <= tree.master.winfo_width() + 1
    assert dialog.boss_tree.winfo_width() >= dialog.boss_tree.column("boss", "minwidth")
    # The Show choice has room for its longest label beside the arrow, and the Type column for its words.
    letters = drawn_font(top, dialog.kind_choice.cget("font"), "TkTextFont")      # the box's own font
    room = dialog.kind_choice.winfo_width() - letters.measure("Dungeons and raids")
    assert room >= 5 * letters.measure("0"), (dialog.kind_choice.winfo_width(), room)
    assert dialog.kind_choice.winfo_x() + dialog.kind_choice.winfo_width() <= dialog.refresh_button.winfo_x()
    cells = drawn_font(top, dialog.ttk.Style(top).lookup("Journal.Treeview", "font"), "TkDefaultFont")
    assert dialog.tree.column("kind", "width") >= cells.measure("Dungeon") + cells.measure("0")
    # The other states at this size: no match, and a missing journal with its steps.
    dialog.set_query("no such synthetic words")
    cut = cut_on_every_tab(top)
    assert not cut, "; ".join(cut)
    dialog.reader.result = snap(source=None)
    dialog.refresh(query="")
    stage.settle(dialog)
    assert pane(dialog, "abilities") == ui.HOW_TO
    cut = cut_on_every_tab(top)
    assert not cut, "; ".join(cut)
    assert visible_lines(dialog.abilities_text) >= 3


def open_crowded(stage):
    dialog = stage.open(Source(snap(crowded())), query="invented hall")
    assert chosen(dialog)[1] == "Mock Overseer Of The Invented Hall With A Long Title"
    return dialog


def restore_look(parent, scaling):
    from wow_helper.theme import apply_text_size, apply_theme
    parent.tk.call("tk", "scaling", scaling)
    apply_theme(parent, "classic")
    apply_text_size(parent, 100)


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("classic", 1.67), ("modern", 1.67)])
def test_controls_stay_whole_at_minimum_size(stage, tmp_path, theme, scaling):
    parent = stage.parent
    original = parent.tk.call("tk", "scaling")
    try:
        stage.manager.interface = {**stage.manager.interface, "theme": theme}
        stage.manager.preview_interface(None)
        parent.tk.call("tk", "scaling", scaling)
        dialog = open_crowded(stage)
        assert dialog.root.minsize()[0] >= 480 and dialog.root.minsize()[1] >= 540
        measure(stage, dialog)
    finally:
        restore_look(parent, original)


@pytest.mark.parametrize("theme", ["classic", "modern"])
def test_controls_stay_whole_on_a_125_percent_display(desktop, tmp_path, monkeypatch, theme):
    # Tk's scaling as a 125% display sets it before the first window, so every font and pixel
    # size is made at that scale, as in the launched app. The cases above change it afterwards.
    monkeypatch.setattr(ui, "READ_WAIT", 0)
    tk, parent = desktop
    original = parent.tk.call("tk", "scaling")
    parent.tk.call("tk", "scaling", 1.6662566625666255)
    made = None
    try:
        made = Stage(tk, parent, tmp_path)
        made.manager.interface = {**made.manager.interface, "theme": theme}
        made.manager.preview_interface(None)
        measure(made, open_crowded(made))
    finally:
        if made is not None:
            made.close()
        restore_look(parent, original)


@pytest.mark.parametrize("live", [False, True], ids=["opened at 150%", "grown to 150% while open"])
def test_controls_stay_whole_at_minimum_size_with_larger_text(stage, tmp_path, live):
    parent = stage.parent
    original = parent.tk.call("tk", "scaling")
    try:
        if not live:
            stage.manager.preview_interface({**stage.manager.interface, "text_size": 150})
        dialog = open_crowded(stage)
        before = dialog.tree.column("name", "width")
        if live:
            dialog.root.update()
            stage.manager.preview_interface({**stage.manager.interface, "text_size": 150})
            dialog.root.update()
            # Column widths are pixels: they grow with the text while the window is open.
            assert dialog.tree.column("kind", "width") > 72 and dialog.tree.column("name", "minwidth") > 110
            assert dialog.boss_tree.column("boss", "minwidth") > 100 and before > 0
        measure(stage, dialog)
    finally:
        restore_look(parent, original)


def test_theme_switch_keeps_the_lists_and_fields_in_the_new_colours(stage, tmp_path):
    from wow_helper.theme import apply_theme, palette
    dialog = stage.open(query="warden")
    try:
        stage.manager.interface = {**stage.manager.interface, "theme": "modern"}
        stage.manager.preview_interface(None)
        dialog.root.update()
        colors = palette(dialog.root)
        assert str(dialog.filter.cget("bg")) == colors.EDITOR and str(dialog.filter.cget("fg")) == colors.TEXT
        assert chosen(dialog) == ("Example Depths", "Test Warden") and "Abilities:" in pane(dialog, "abilities")
        assert callable(getattr(dialog.tree, "_companion_theme_refresh", None))
        assert callable(getattr(dialog.boss_tree, "_companion_theme_refresh", None))
    finally:
        apply_theme(stage.parent, "classic")


# -- Tk: wiring into the Active window (menu entry, /dungeon and /boss, voice, quick actions) ----

def menu_labels(menu):
    end = menu.index("end")
    if end is None:
        return []
    return [str(menu.entrycget(i, "label")) for i in range(end + 1)
            if menu.type(i) in ("command", "cascade", "checkbutton")]


def label_index(menu, label):
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and str(menu.entrycget(index, "label")) == label:
            return index
    raise AssertionError(f"{label} is not in the menu")


def opened(stage):
    """The dialog the manager keeps, once it has finished reading."""
    stage.pump()
    dialog = stage.manager._dungeon_journal_dialog
    assert isinstance(dialog, DungeonJournalDialog) and not dialog.closed
    return stage.settle(dialog)


def system_lines(stage, before):
    return [(entry["role"], entry["text"]) for entry in stage.window.engine.meta["transcript"][before:]]


def test_dungeon_journal_entry_is_in_every_menu_after_saved_notes_and_opens_one_window(stage, tmp_path):
    win, manager = stage.window, stage.manager
    for mode in ("beginner", "simple", "advanced"):
        win.set_simple_mode(mode == "simple")
        win.set_advanced_mode(mode == "advanced")
        stage.pump()
        labels = menu_labels(win._settings_groups["Game & setup"] if mode == "beginner" else win.options_menu)
        if mode != "simple":    # Simple chat hides the setup entry
            assert labels[0] == "WoW setup & addon health…" and labels[1] == "AI access & API key…", mode
        assert labels.count("Dungeon journal…") == 1, mode
        assert labels.index("Dungeon journal…") == labels.index("Saved notes…") + 1, mode
        assert labels.index("Saved notes…") == labels.index("Command library…") + 1, mode
    win.set_advanced_mode(False)
    stage.pump()
    assert win.engine.simple_mode is False and win.engine.advanced_mode is False
    # Not an Advanced-only target, so voice never refuses it in Beginner mode.
    assert not [row for row in win.advanced_only_voice_targets() if "dungeon" in row[0].casefold()]

    assert manager._dungeon_journal_dialog is None
    menu = win._settings_groups["Game & setup"]
    menu.invoke(label_index(menu, "Dungeon journal…"))
    dialog = opened(stage)
    assert names(dialog) == ["Example Depths", "Example Citadel", "Sample Annex"]
    assert chosen(dialog) == ("Example Depths", None)

    # Opening again reuses the window: a query replaces the filter, none keeps it and the selection.
    assert manager.show_dungeon_journal(win, query="  mock overseer ") is dialog
    stage.settle(dialog)
    assert dialog.query_text() == "mock overseer" and chosen(dialog) == ("Example Citadel", "Mock Overseer")
    assert manager.show_dungeon_journal(win) is dialog
    stage.settle(dialog)
    assert dialog.query_text() == "mock overseer" and chosen(dialog) == ("Example Citadel", "Mock Overseer")
    menu.invoke(label_index(menu, "Dungeon journal…"))
    stage.pump()
    assert manager._dungeon_journal_dialog is dialog
    stage.settle(dialog)
    assert dialog.query_text() == "mock overseer"

    # Closed, the manager forgets it and the next open is a new window.
    dialog.close()
    assert manager._dungeon_journal_dialog is None
    again = manager.show_dungeon_journal(win, query="warden")
    assert again is not dialog and manager._dungeon_journal_dialog is again
    stage.settle(again)
    assert chosen(again) == ("Example Depths", "Test Warden")

    # Quitting the companion closes it with the other windows; nothing was ever sent.
    manager.close()
    assert again.closed and manager._dungeon_journal_dialog is None
    assert stage.runner.calls == []


def test_dungeon_and_boss_open_the_window_bare_and_answer_in_chat_with_a_name(stage, tmp_path):
    win, manager = stage.window, stage.manager
    before = len(win.engine.meta["transcript"])
    assert win.send_text("/dungeon") is True
    dialog = opened(stage)
    assert system_lines(stage, before) == [("user", "/dungeon"), ("system", "Opened the Dungeon journal.")]
    dialog.set_query("warden")
    select(dialog, dialog.tree, 0)
    select(dialog, dialog.boss_tree, 0)
    assert chosen(dialog) == ("Example Depths", "Test Warden")

    # The bare /boss reuses the open window and keeps what the player chose in it.
    assert win.send_text("/BOSS") is True
    stage.pump()
    assert manager._dungeon_journal_dialog is dialog
    stage.settle(dialog)
    assert dialog.query_text() == "warden" and chosen(dialog) == ("Example Depths", "Test Warden")

    # With a name, the answer is chat text from the same saved file; the window is left alone.
    mark = len(win.engine.meta["transcript"])
    assert win.send_text("/boss Mock Overseer") is True
    assert win.send_text("/dungeon Sample Annex") is True
    stage.pump()
    added = system_lines(stage, mark)
    assert [role for role, _text in added] == ["user", "system", "user", "system"]
    boss_reply, dungeon_reply = added[1][1], added[3][1]
    assert boss_reply.startswith("Mock Overseer (Example Citadel, raid)\n") and "Synthetic Gaze" in boss_reply
    assert dungeon_reply.startswith("Sample Annex (dungeon, Synthetic Tier Two)\n")
    assert dungeon_reply.endswith(dj.NO_DETAIL)
    assert is_private_free(boss_reply + dungeon_reply, tmp_path)
    assert dialog.query_text() == "warden" and chosen(dialog) == ("Example Depths", "Test Warden")
    assert "Mock Overseer" in win.transcript.get("1.0", "end-1c")

    # Closed, /boss opens a new window.
    dialog.close()
    assert win.send_text("/boss") is True
    reopened = opened(stage)
    assert reopened is not dialog and len(names(reopened)) == 3
    assert stage.runner.calls == []


@pytest.mark.parametrize("mode", ["beginner", "advanced", "simple"])
def test_spoken_open_dungeon_journal_dungeon_and_journal_open_the_window(stage, tmp_path, mode):
    from wow_helper.voice_commands import Interpreter
    win, manager = stage.window, stage.manager
    win.set_simple_mode(mode == "simple")
    win.set_advanced_mode(mode == "advanced")
    stage.pump()
    # The spoken help names the entry in this mode.
    from wow_helper.voice_commands import MAX_SPOKEN
    help_text = Interpreter(manager, win).help().detail
    assert "Dungeon journal" in help_text and len(help_text) <= MAX_SPOKEN
    # "open journal" also lands here: no other Active menu label holds the word.
    for phrase in ("open dungeon journal", "open the dungeon journal", "open dungeon", "open journal"):
        interpreter = Interpreter(manager, win)
        assert interpreter.dialog() is None, phrase
        said = interpreter.handle(phrase)
        assert (said.kind, said.detail) == ("done", "Dungeon journal."), phrase
        assert manager._dungeon_journal_dialog is None, phrase    # the action waits for Tk to be idle
        dialog = opened(stage)
        assert len(names(dialog)) == 3, phrase
        dialog.close()
        assert manager._dungeon_journal_dialog is None
    # The palette aliases are not spoken names: these stay ordinary chat.
    for phrase in ("open dungeons", "open bosses", "open adventure guide"):
        said = Interpreter(manager, win).handle(phrase)
        assert said.kind == "chat", phrase
        stage.pump()
        assert manager._dungeon_journal_dialog is None, phrase
    assert stage.runner.calls == []    # the caller sends a chat outcome; the Interpreter never does


def test_quick_actions_find_the_entry_by_label_alias_and_command(stage, tmp_path):
    from wow_helper.palette import PaletteDialog
    win, manager = stage.window, stage.manager

    def run(query, first):
        palette = manager.show_palette(win)
        assert isinstance(palette, PaletteDialog)
        palette.query.set(query)
        palette.root.update()
        shown = [palette.tree.item(iid, "values")[0] for iid in palette.tree.get_children()]
        assert shown and shown[0].startswith(first), (query, shown)
        palette.entry.focus_force()
        palette.root.update()
        palette.entry.event_generate("<Return>")
        palette.root.update()
        assert palette.closed
        return opened(stage)

    dialog = run("dungeon journal", "Dungeon journal…")
    dialog.close()
    for alias in ("adventure guide", "raids", "bosses"):
        dialog = run(alias, "Dungeon journal…")
        dialog.close()
    # The /boss row sends only the bare word, which opens the window without an AI turn.
    before = len(win.engine.meta["transcript"])
    dialog = run("/boss", "/boss — open the Dungeon journal")
    assert system_lines(stage, before) == [("user", "/boss"), ("system", "Opened the Dungeon journal.")]
    dialog.close()
    dialog = run("/dungeon", "/dungeon — open the Dungeon journal")
    assert stage.runner.calls == []
