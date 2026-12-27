"""Local slash commands answered without an AI turn. Synthetic data only; no Tk, no real install."""

import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from wow_helper import dungeon_journal, local_commands, quests, savedvars, wtf

FIXTURE = Path(__file__).parent / "fixtures" / "savedvariables_quests.lua"
JOURNAL_FIXTURE = Path(__file__).parent / "fixtures" / "savedvariables_dungeon_journal.lua"
NOW = 1_790_000_000.0
NO_SNAPSHOT = "No WoW snapshot found for Classic Forever. Run /reload in game first."


@pytest.fixture(autouse=True)
def no_real_install(monkeypatch):
    """No registered or default install is visible, and the stable-read wait costs nothing."""
    monkeypatch.setattr(wtf, "registry_roots", lambda: [])
    monkeypatch.setattr(wtf, "DEFAULT_ROOTS", ())
    monkeypatch.setattr("time.sleep", lambda _seconds: None)


def install(tmp_path, flavor="_forever_", *, age=300, content=None):
    """A synthetic install with one companion snapshot saved `age` seconds before NOW."""
    root = tmp_path / "install"
    folder = root / flavor / "WTF" / "Account" / "000000000" / "SavedVariables"
    folder.mkdir(parents=True)
    target = folder / "WoWCompanion.lua"
    if content is None:
        shutil.copyfile(FIXTURE, target)
    else:
        target.write_text(content, encoding="utf-8")
    os.utime(target, (NOW - age, NOW - age))
    return root


def fake_engine(root=None, *, edition="_forever_", transcript=(), simple=False, advanced=False, armed=False,
                wow_status="paused"):
    events = []
    return SimpleNamespace(
        narrative=SimpleNamespace(data={"edition": edition}),
        meta={"transcript": list(transcript)},
        simple_mode=simple,
        advanced_mode=advanced,
        armed=armed,
        wow_status=wow_status,
        api_status_summary=lambda: "Synthetic AI access",
        _wow_roots=lambda: wtf.roots(str(root)) if root is not None else [],
        _emit=lambda kind, **payload: events.append((kind, payload)),
        emitted=events,
    )


def private(text, tmp_path):
    return str(tmp_path) not in text and tmp_path.name not in text and "000000000" not in text


def test_quests_answers_from_the_snapshot_without_events_or_paths(tmp_path):
    engine = fake_engine(install(tmp_path))
    reply = local_commands.handle(engine, "/quests", now=NOW)
    expected = quests.as_text(quests.report(
        quests.load(savedvars.parse(FIXTURE.read_text(encoding="utf-8"))), NOW - 300, flavor="_forever_", now=NOW))
    assert reply == expected
    assert reply.startswith("Quest log from 5 minutes ago: level 12 Warrior in Testvale, 6 quests.")
    assert "1. Turn in: Synthetic Delivery" in reply
    assert engine.emitted == []
    assert private(reply, tmp_path)


def test_commands_match_the_whole_message_in_any_case(tmp_path):
    engine = fake_engine(install(tmp_path))
    plain = local_commands.handle(engine, "/quests", now=NOW)
    assert local_commands.handle(engine, "  /QUESTS \n", now=NOW) == plain
    assert local_commands.handle(engine, "/Quests", now=NOW) == plain


def test_char_and_character_give_the_same_status(tmp_path):
    engine = fake_engine(install(tmp_path))
    reply = local_commands.handle(engine, "/char", now=NOW)
    assert reply == local_commands.handle(engine, "/Character", now=NOW)
    assert reply.startswith("Character status from 5 minutes ago: 12g 34s 56c, rested for 50% of a level, "
                            "2 of 40 bag slots free")
    assert "Repair soon: the legs item is at 20%." in reply and "Bags nearly full: 2 free slots." in reply
    assert engine.emitted == []
    assert private(reply, tmp_path)


def test_a_stale_snapshot_says_so(tmp_path):
    engine = fake_engine(install(tmp_path, age=3 * 3600))
    assert "Snapshot is stale; /reload in game for current quests." in local_commands.handle(engine, "/quests", now=NOW)
    assert "Snapshot is stale; /reload in game for current status." in local_commands.handle(engine, "/char", now=NOW)


def test_now_defaults_to_the_wall_clock(tmp_path, monkeypatch):
    engine = fake_engine(install(tmp_path, age=7200))
    monkeypatch.setattr("time.time", lambda: NOW)
    assert local_commands.handle(engine, "/quests").startswith("Quest log from 2 hours ago")
    assert local_commands.handle(engine, "/char").startswith("Character status from 2 hours ago")
    assert "- Snapshot: 2 hours ago" in local_commands.handle(engine, "/status")


@pytest.mark.parametrize("command", ["/quests", "/char", "/character"])
def test_a_missing_snapshot_gives_the_fixed_text(tmp_path, command):
    assert local_commands.handle(fake_engine(), command, now=NOW) == NO_SNAPSHOT
    other_edition = fake_engine(install(tmp_path, "_classic_era_"))
    assert local_commands.handle(other_edition, command, now=NOW) == NO_SNAPSHOT
    named = fake_engine(install(tmp_path / "second"), edition="_retail_")
    assert local_commands.handle(named, command, now=NOW) == "No WoW snapshot found for Retail. Run /reload in game first."


@pytest.mark.parametrize("command, message", [
    ("/quests", "The addon has not saved a quest log yet: /reload in game."),
    ("/char", "The addon has not saved character status yet: update it, then /reload in game."),
])
def test_a_snapshot_without_the_addon_table_gives_the_parser_message(tmp_path, command, message):
    engine = fake_engine(install(tmp_path, content="OtherAddonDB = {}\n"))
    assert local_commands.handle(engine, command, now=NOW) == message


@pytest.mark.parametrize("command", ["/quests", "/char"])
def test_an_unparseable_snapshot_gives_a_path_free_message(tmp_path, command):
    engine = fake_engine(install(tmp_path, content="WoWCompanionDB = function() end\n"))
    with pytest.raises(savedvars.SavedVariablesError) as raised:
        savedvars.parse("WoWCompanionDB = function() end\n")
    reply = local_commands.handle(engine, command, now=NOW)
    assert reply == str(raised.value)
    assert private(reply, tmp_path)


@pytest.mark.parametrize("command", ["/quests", "/char"])
def test_a_file_still_being_written_is_not_trusted(tmp_path, monkeypatch, command):
    root = install(tmp_path)
    target = next(root.rglob("WoWCompanion.lua"))

    def grow(_seconds):
        with target.open("ab") as stream:
            stream.write(b"\n-- synthetic late write\n")

    monkeypatch.setattr("time.sleep", grow)
    reply = local_commands.handle(fake_engine(root), command, now=NOW)
    assert reply == "The game is still writing SavedVariables; try again in a moment."


@pytest.mark.parametrize("command", ["/quests", "/char"])
def test_an_os_error_while_reading_gives_the_fixed_text(tmp_path, monkeypatch, command):
    engine = fake_engine(install(tmp_path))

    def denied(path, **_options):
        raise PermissionError(13, "synthetic denial", str(path))

    monkeypatch.setattr(savedvars, "read_stable", denied)
    assert local_commands.handle(engine, command, now=NOW) == "Snapshot could not be read."


def test_an_install_folder_that_vanished_gives_the_fixed_text(tmp_path):
    engine = fake_engine()
    engine._wow_roots = lambda: [tmp_path / "gone"]
    for command in ("/quests", "/char"):
        assert local_commands.handle(engine, command, now=NOW) == "Snapshot could not be read."
    assert "- Snapshot: could not be read." in local_commands.handle(engine, "/status", now=NOW)


def test_the_stable_read_uses_a_short_wait(tmp_path, monkeypatch):
    engine = fake_engine(install(tmp_path))
    waits = []
    monkeypatch.setattr("time.sleep", waits.append)
    local_commands.handle(engine, "/quests", now=NOW)
    assert waits == [0.3]


def test_status_lists_edition_access_mode_observer_and_snapshot_age(tmp_path):
    engine = fake_engine(install(tmp_path))
    reply = local_commands.handle(engine, "/status", now=NOW)
    assert reply.splitlines() == [
        "Companion status:",
        "- Game edition: Classic Forever",
        "- AI access: Synthetic AI access",
        "- Mode: Beginner",
        "- Observer: paused",
        "- Snapshot: 5 minutes ago",
    ]
    assert engine.emitted == []
    assert private(reply, tmp_path)


@pytest.mark.parametrize("options, line", [
    ({"simple": True}, "- Mode: Simple"),
    ({"advanced": True}, "- Mode: Advanced"),
    ({}, "- Mode: Beginner"),
    ({"armed": True, "wow_status": "observing"}, "- Observer: observing"),
    ({"armed": True, "wow_status": "waiting_for_wow"}, "- Observer: on, waiting for WoW"),
    ({"armed": False, "wow_status": "paused"}, "- Observer: paused"),
])
def test_status_reports_mode_and_observer(options, line):
    assert line in local_commands.handle(fake_engine(**options), "/status", now=NOW).splitlines()


def test_status_works_without_a_snapshot_and_without_reading_it(tmp_path, monkeypatch):
    reply = local_commands.handle(fake_engine(), "/status", now=NOW)
    assert "- Snapshot: none found. Run /reload in game first." in reply.splitlines()

    def unexpected(*_args, **_options):
        raise AssertionError("/status must not parse the snapshot")

    monkeypatch.setattr(savedvars, "read_stable", unexpected)
    engine = fake_engine(install(tmp_path, age=30))
    assert "- Snapshot: just now" in local_commands.handle(engine, "/status", now=NOW).splitlines()


def test_status_survives_an_engine_without_a_wow_status():
    engine = fake_engine(armed=True)
    del engine.wow_status
    assert "- Observer: observing" in local_commands.handle(engine, "/status", now=NOW)


@pytest.mark.parametrize("command, event, opened", [
    ("/addons", "open_addons", "Opened the addon manager."),
    ("/notes", "open_notes", "Opened saved notes."),
    ("/dungeon", "open_dungeon_journal", "Opened the Dungeon journal."),
    ("/boss", "open_dungeon_journal", "Opened the Dungeon journal."),
])
def test_openers_emit_one_event_with_an_empty_query(command, event, opened):
    engine = fake_engine()
    assert local_commands.handle(engine, command.upper() + "  ") == opened
    assert engine.emitted == [(event, {"query": ""})]


@pytest.mark.parametrize("command, event, opened", [
    ("/addons", "open_addons", 'Opened the addon manager filtered for "Example Bars".'),
    ("/notes", "open_notes", 'Opened saved notes filtered for "Example Bars".'),
])
def test_openers_keep_the_query_as_typed(command, event, opened):
    engine = fake_engine()
    assert local_commands.handle(engine, f" {command}\t  Example Bars  ") == opened
    assert engine.emitted == [(event, {"query": "Example Bars"})]


def test_an_opener_query_is_bounded():
    engine = fake_engine()
    local_commands.handle(engine, "/addons " + "x" * 500)
    assert engine.emitted == [("open_addons", {"query": "x" * local_commands.QUERY_LIMIT})]


def test_copy_asks_the_window_only_when_there_is_a_reply():
    empty = fake_engine(transcript=[{"role": "user", "text": "/copy"}, {"role": "system", "text": "note"},
                                    {"role": "assistant", "text": "   "}, "junk"])
    assert local_commands.handle(empty, "/copy") == "There is no reply to copy yet."
    assert empty.emitted == []
    ready = fake_engine(transcript=[{"role": "user", "text": "hi"}, {"role": "assistant", "text": "Synthetic reply"}])
    assert local_commands.handle(ready, "/COPY") == "Copying the last reply to the clipboard."
    assert ready.emitted == [("copy_last_reply", {})]


def test_copy_survives_a_session_that_is_not_loaded():
    engine = fake_engine()
    for meta in (None, {}, {"transcript": None}):
        engine.meta = meta
        assert local_commands.handle(engine, "/copy") == "There is no reply to copy yet."
    assert engine.emitted == []


@pytest.mark.parametrize("text", [
    "/quests now", "/quests\nand more", "/char sheet", "/status?", "/copy that", "/addons\nfilter", "/notes one\ntwo",
    "/dungeon\nExample Depths", "/boss Test\nWarden", "/dungeons", "/bosses", "/boss's loot", "/dungeon-depths",
    "quests", "/quest", "/ quests", "//quests", "/questss", "what does /quests do", "", "   ", "/reload", "/console foo",
    None, 7,
])
def test_anything_else_is_not_handled(text):
    engine = fake_engine()
    assert local_commands.handle(engine, text) is None
    assert engine.emitted == []


def test_handle_owns_every_own_name_and_none_of_the_engines():
    engine = fake_engine()
    for name in local_commands.NAMES:
        assert isinstance(local_commands.handle(engine, f"/{name}", now=NOW), str), name
    for name in local_commands.KNOWN_ELSEWHERE:
        assert local_commands.handle(engine, f"/{name}") is None, name
    assert local_commands.KNOWN_ELSEWHERE == (
        "help", "feedback", "bug", "commands", "instructions", "memory", "model", "wowcompanion")
    assert not set(local_commands.NAMES) & set(local_commands.KNOWN_ELSEWHERE)


@pytest.mark.parametrize("typed, meant", [
    ("/quest", "quests"), ("/QUEST", "quests"), ("  /qeusts ", "quests"), ("/stats", "status"), ("/statu", "status"),
    ("/addon", "addons"), ("/note", "notes"), ("/charcter", "character"), ("/hlep", "help"), ("/comands", "commands"),
    ("/feedbak", "feedback"), ("/memroy", "memory"), ("/instruction", "instructions"), ("/modl", "model"),
    ("/dungeons", "dungeon"), ("/Dungeons", "dungeon"), ("/dugeon", "dungeon"), ("/bosses", "boss"), ("/bos", "boss"),
])
def test_a_near_miss_gets_a_local_hint(typed, meant):
    assert local_commands.unknown_slash(typed) == (
        f"Not a companion command. Did you mean `/{meant}`? Type /help for the list.")


@pytest.mark.parametrize("text", [
    "/console foo", "/way 45 60 what is here?", "/reload", "/quest\nwhere do I go?", "/quest please", "/cast", "/dance",
    "/chat", "/bg", "/questie", "/q", "/", "/quest2", "/quest!", "quest", "hello there", "", None, 7,
    "/quests", "/char", "/help", "/commands", "/wowcompanion",
])
def test_everything_else_still_reaches_the_ai(text):
    assert local_commands.unknown_slash(text) is None


def test_no_real_game_command_in_the_pass_list_is_a_companion_name():
    known = set(local_commands.NAMES) | set(local_commands.KNOWN_ELSEWHERE)
    assert not known & local_commands.GAME_COMMANDS


def test_help_lines_cover_every_command_once():
    lines = local_commands.help_lines()
    assert lines == local_commands.help_lines() and lines is not local_commands.help_lines()
    assert all(line.startswith("- `/") and "\n" not in line for line in lines)
    text = "\n".join(lines)
    for name in local_commands.NAMES:
        assert len(re.findall(rf"`/{name}(?:`| \[)", text)) == 1, name
    assert "`/addons [filter]`" in text and "`/notes [search]`" in text
    assert "`/dungeon [name]`" in text and "`/boss [name]`" in text


# -- /dungeon and /boss: the saved Dungeon Journal, as text, from the same SavedVariables file ----

@pytest.fixture
def journal_cache():
    """The reader keeps one parsed file in memory; every test starts and ends without it."""
    dungeon_journal.clear_cache()
    yield
    dungeon_journal.clear_cache()


def journal_install(tmp_path, *, content=None, age=300):
    return install(tmp_path, age=age, content=JOURNAL_FIXTURE.read_text(encoding="utf-8") if content is None else content)


def expected_lookup(**names):
    snap = dungeon_journal.snapshot_of(savedvars.parse(JOURNAL_FIXTURE.read_text(encoding="utf-8")))
    return dungeon_journal.lookup(snap, NOW - 300, flavor="_forever_", now=NOW, **names)["text"]


def test_boss_and_dungeon_answer_from_the_saved_journal_without_events_or_paths(tmp_path, journal_cache):
    engine = fake_engine(journal_install(tmp_path))
    boss = local_commands.handle(engine, "/boss test warden", now=NOW)
    assert boss == expected_lookup(boss="test warden")
    assert boss.splitlines()[0] == "Test Warden (Example Depths, dungeon)"
    assert "  - Synthetic Slam: Strikes the current target for heavy damage." in boss
    assert "- Sample Greaves (Feet, Plate)" in boss and "- item 900103" in boss
    assert "|c" not in boss and "|H" not in boss
    dungeon = local_commands.handle(engine, "/DUNGEON   Example Depths ", now=NOW)
    assert dungeon == expected_lookup(instance="Example Depths")
    assert dungeon.splitlines()[:5] == [
        "Example Depths (dungeon, Synthetic Tier One)",
        "A synthetic dungeon under an invented hill, written for the tests.",
        "Bosses (2):", "1. Test Warden", "2. Sample Keeper"]
    assert dungeon.endswith(dungeon_journal.HINT_BOSS)
    raid = local_commands.handle(engine, "/dungeon citadel", now=NOW)
    assert raid.splitlines()[0] == "Example Citadel (raid, Synthetic Tier One)"
    assert engine.emitted == []
    for reply in (boss, dungeon, raid):
        assert private(reply, tmp_path)


def test_boss_and_dungeon_say_what_is_missing_or_ambiguous(tmp_path, journal_cache):
    engine = fake_engine(journal_install(tmp_path))
    index_only = local_commands.handle(engine, "/boss Mock Sentry", now=NOW)
    assert index_only.splitlines() == ["Mock Sentry (Sample Annex, dungeon)", dungeon_journal.NO_DETAIL]
    choices = local_commands.handle(engine, "/boss mock", now=NOW).splitlines()
    assert choices[:3] == [dungeon_journal.CHOICES, "- Mock Overseer (Example Citadel)", "- Mock Sentry (Sample Annex)"]
    nothing = local_commands.handle(engine, "/dungeon Nowhere Synthetic", now=NOW)
    assert nothing.splitlines()[0] == dungeon_journal.NO_MATCH.format(query="Nowhere Synthetic")
    # The partial export's warning follows a list-level answer.
    assert nothing.splitlines()[1].startswith("Boss details were saved for 2 of 3 dungeons and raids")
    assert engine.emitted == []


def test_a_boss_query_is_cut_to_the_journal_name_limit(tmp_path, monkeypatch, journal_cache):
    engine = fake_engine(journal_install(tmp_path))
    asked = []
    real = dungeon_journal.lookup

    def recording(snap, mtime, **options):
        asked.append(options)
        return real(snap, mtime, **options)

    monkeypatch.setattr(dungeon_journal, "lookup", recording)
    reply = local_commands.handle(engine, "/boss " + "x" * 500, now=NOW)
    local_commands.handle(engine, "/dungeon  " + "Example Depths " * 20, now=NOW)
    assert asked[0] == {"flavor": "_forever_", "now": NOW, "boss": "x" * dungeon_journal.NAME_MAX}
    assert asked[1]["instance"] == ("Example Depths " * 20)[:dungeon_journal.NAME_MAX].strip()
    assert reply.splitlines()[0] == dungeon_journal.NO_MATCH.format(query="x" * dungeon_journal.NAME_MAX)
    assert engine.emitted == []


def test_a_long_boss_is_cut_for_chat_and_points_at_the_window(tmp_path, journal_cache):
    sections = "".join(
        f'{{ ["depth"] = 1, ["title"] = "Synthetic Ability {number}", '
        f'["text"] = "{"Invented ability text for the tests. " * 7}" }},\n' for number in range(1, 41))
    loot = "".join(f'{{ ["id"] = {900600 + number}, ["name"] = "Example Item {number}", ["slot"] = "Main hand" }},\n'
                   for number in range(1, 41))
    content = (
        "-- Synthetic fixture text written by the test.\n"
        'WoWCompanionDB = { ["client"] = { ["build"] = "99999" }, ["sources"] = { ["journal"] = "EJ" } }\n'
        'WoWCompanionJournalDB = { ["schema"] = 1, ["addon"] = "0.5.0", ["client"] = { ["build"] = "99999" },\n'
        '["status"] = "ok", ["instances"] = { { ["id"] = 900001, ["name"] = "Example Depths", ["detail"] = true,\n'
        '["encounters"] = { { ["id"] = 900011, ["name"] = "Test Warden",\n'
        f'["sections"] = {{ {sections} }}, ["loot"] = {{ {loot} }} }} }} }} }} }}\n')
    engine = fake_engine(journal_install(tmp_path, content=content))
    reply = local_commands.handle(engine, "/boss test warden", now=NOW)
    assert len(reply) <= dungeon_journal.CHAT_MAX
    assert "Open ⚙ → Dungeon journal… to read all".casefold() in reply.casefold()
    assert "- Example Item 1 (Main hand)" in reply and "- Synthetic Ability 1: Invented" in reply


@pytest.mark.parametrize("main, message", [
    ('WoWCompanionDB = { ["client"] = { ["build"] = "99999" } }\n', dungeon_journal.MSG_ADDON),
    ('WoWCompanionDB = { ["client"] = { ["build"] = "99999" }, ["sources"] = { ["journal"] = "EJ" } }\n',
     dungeon_journal.MSG_NOT_EXPORTED),
    ('WoWCompanionDB = { ["client"] = { ["build"] = "99999" }, ["sources"] = { ["journal"] = "none" } }\n',
     dungeon_journal.MSG_NO_API),
])
@pytest.mark.parametrize("command", ["/boss Test Warden", "/dungeon Example Depths"])
def test_without_a_saved_journal_the_reply_says_what_to_do_in_game(tmp_path, journal_cache, main, message, command):
    engine = fake_engine(journal_install(tmp_path, content=main))
    assert local_commands.handle(engine, command, now=NOW) == message
    assert engine.emitted == []


def test_a_journal_saved_for_another_build_is_still_shown_with_a_warning(tmp_path, journal_cache):
    content = JOURNAL_FIXTURE.read_text(encoding="utf-8").replace('["build"] = "99999"', '["build"] = "11111"', 1)
    engine = fake_engine(journal_install(tmp_path, content=content))
    reply = local_commands.handle(engine, "/boss Test Warden", now=NOW)
    assert reply.splitlines()[0] == "Test Warden (Example Depths, dungeon)"
    assert reply.endswith(dungeon_journal.WARN_STALE)


@pytest.mark.parametrize("command", ["/boss Test Warden", "/dungeon Example Depths"])
def test_journal_lookups_fail_with_the_same_fixed_texts(tmp_path, monkeypatch, journal_cache, command):
    # No file for this edition.
    assert local_commands.handle(fake_engine(), command, now=NOW) == NO_SNAPSHOT
    other = fake_engine(journal_install(tmp_path / "other"), edition="_retail_")
    assert local_commands.handle(other, command, now=NOW) == "No WoW snapshot found for Retail. Run /reload in game first."
    # A folder that vanished.
    gone = fake_engine()
    gone._wow_roots = lambda: [tmp_path / "gone"]
    assert local_commands.handle(gone, command, now=NOW) == "Snapshot could not be read."
    # A file the parser refuses: its own path-free message.
    broken = fake_engine(journal_install(tmp_path / "broken", content="WoWCompanionDB = function() end\n"))
    with pytest.raises(savedvars.SavedVariablesError) as raised:
        savedvars.parse("WoWCompanionDB = function() end\n")
    reply = local_commands.handle(broken, command, now=NOW)
    assert reply == str(raised.value) and private(reply, tmp_path)
    # Any other read failure.
    engine = fake_engine(journal_install(tmp_path / "denied"))

    def denied(path, **_options):
        raise PermissionError(13, "synthetic denial", str(path))

    monkeypatch.setattr(dungeon_journal, "read_cached", denied)
    assert local_commands.handle(engine, command, now=NOW) == "Snapshot could not be read."
    assert engine.emitted == []


def test_a_journal_file_still_being_written_is_not_trusted(tmp_path, monkeypatch, journal_cache):
    root = journal_install(tmp_path)
    target = next(root.rglob("WoWCompanion.lua"))

    def grow(_seconds):
        with target.open("ab") as stream:
            stream.write(b"\n-- synthetic late write\n")

    monkeypatch.setattr("time.sleep", grow)
    reply = local_commands.handle(fake_engine(root), "/boss Test Warden", now=NOW)
    assert reply == "The game is still writing SavedVariables; try again in a moment."


def test_journal_lookups_wait_briefly_once_per_saved_file(tmp_path, monkeypatch, journal_cache):
    engine = fake_engine(journal_install(tmp_path))
    waits = []
    monkeypatch.setattr("time.sleep", waits.append)
    first = local_commands.handle(engine, "/boss Test Warden", now=NOW)
    second = local_commands.handle(engine, "/dungeon Example Citadel", now=NOW)
    assert first.startswith("Test Warden") and second.startswith("Example Citadel")
    assert waits == [local_commands.READ_WAIT] == [0.3]
    # A new save of the file is read again.
    target = next(Path(engine._wow_roots()[0]).rglob("WoWCompanion.lua"))
    os.utime(target, (NOW - 10, NOW - 10))
    assert local_commands.handle(engine, "/boss Sample Keeper", now=NOW).startswith("Sample Keeper")
    assert waits == [0.3, 0.3]


@pytest.mark.parametrize("text", ["/wdj", "/WDJ", "  /wdj  ", "/wdj mock hoard", "/wdj Example Depths\nplease", "/wdj\tstop"])
def test_the_game_only_journal_command_is_answered_here_and_never_sent(text):
    engine = fake_engine()
    assert local_commands.handle(engine, text) == (
        "Type /wdj in the game's chat, not here. Then /reload so the companion can read it.")
    assert engine.emitted == []


@pytest.mark.parametrize("text", ["/wdjx", "/wd", "what does /wdj do", "wdj"])
def test_only_the_journal_command_itself_gets_the_in_game_answer(text):
    assert local_commands.handle(fake_engine(), text) is None
