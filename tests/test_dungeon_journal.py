"""Dungeon Journal reader: load, caps, states, search, lookups and the read cache.

Synthetic data only: every dungeon, raid, boss, ability and item name here is invented. No Tk, no real install.
"""

import copy
import json
import os
import random
import re
import threading
from pathlib import Path

import pytest

from wow_helper import dungeon_journal as dj
from wow_helper import savedvars
from wow_helper.savedvars import SavedVariablesError

FIXTURE = Path(__file__).parent / "fixtures" / "savedvariables_dungeon_journal.lua"
MTIME = 1_790_000_000.0
NOW = MTIME + 300
LOOKUP_KEYS = ["status", "reason", "found", "match", "page", "pages", "counts", "warnings", "text"]
REPORT_KEYS = ["status", "reason", "message", "age_seconds", "saved_age_seconds", "build", "partial", "stopped",
               "error_phase", "restore_failed", "counts", "sources", "skipped", "warnings"]
COUNT_KEYS = ["dungeons", "raids", "encounters", "sections", "loot", "loot_unnamed", "detailed", "failed", "bytes"]


@pytest.fixture(autouse=True)
def fresh_cache():
    dj.clear_cache()
    yield
    dj.clear_cache()


def fixture_parsed():
    return savedvars.parse(FIXTURE.read_text(encoding="utf-8"))


def rows(*items):
    """A Lua array as the parser returns it: a dict keyed 1..n."""
    return {index: item for index, item in enumerate(items, 1)}


def section(title, text=None, depth=1):
    return {key: value for key, value in (("depth", depth), ("title", title), ("text", text)) if value is not None}


def item(item_id, name=None, slot=None, armor=None):
    return {key: value for key, value in (("id", item_id), ("name", name), ("slot", slot), ("armor", armor))
            if value is not None}


def boss(name, *, sections=(), loot=(), **extra):
    return {"id": 900500 + len(name), "name": name, "sections": rows(*sections), "loot": rows(*loot), **extra}


def instance(name, *bosses, raid=False, tier=1, detail=True, **extra):
    return {"id": 900400 + len(name), "name": name, "raid": raid, "tier": tier, "detail": detail,
            "encounters": rows(*bosses), **extra}


def journal_table(*instances, status="ok", build="99999", **extra):
    return {"schema": 1, "addon": "0.5.0", "savedAt": MTIME, "client": {"version": "1.60.1", "build": build},
            "status": status, "tiers": rows({"index": 1, "name": "Synthetic Tier One"},
                                            {"index": 2, "name": "Synthetic Tier Two"}),
            "instances": rows(*instances), **extra}


def main_table(*, build="99999", source="EJ"):
    main = {"schema": 1, "addon": "0.5.0", "client": {"build": build}, "sources": {"objectives": "C_QuestLog"}}
    if source is not None:
        main["sources"]["journal"] = source
    return main


def snapshot(journal=None, **main):
    parsed = {"WoWCompanionDB": main_table(**main)}
    if journal is not None:
        parsed[dj.VARIABLE] = journal
    return dj.snapshot_of(parsed)


def small():
    """Two dungeons and a raid, all detailed, built in memory."""
    return journal_table(
        instance("Example Depths",
                 boss("Test Warden", sections=[section("Synthetic Slam", "Hits hard.")],
                      loot=[item(900101, "Example Blade", "Main hand")]),
                 boss("Sample Keeper")),
        instance("Example Citadel", boss("Mock Overseer"), raid=True),
        instance("Sample Annex", boss("Mock Sentry"), tier=2))


def fixture_snapshot():
    return dj.snapshot_of(fixture_parsed())


def ask(snap, **kwargs):
    return dj.lookup(snap, MTIME, now=NOW, **kwargs)


# ---------------------------------------------------------------- load and caps

def test_the_fixture_is_labelled_synthetic_and_parses():
    assert FIXTURE.read_text(encoding="utf-8").splitlines()[0] == (
        "-- Synthetic fixture: hand-written for tests, not taken from a game client.")
    assert set(fixture_parsed()) == {"WoWCompanionDB", "WoWCompanionJournalDB"}


def test_the_fixture_loads_into_instances_bosses_abilities_and_loot():
    snap = fixture_snapshot()
    assert (snap.main_present, snap.main_build, snap.main_source) == (True, "99999", "EJ")
    journal = snap.journal
    assert (journal.schema, journal.addon, journal.saved_at, journal.build) == (1, "0.5.0", 1790000000, "99999")
    assert (journal.status, journal.stopped, journal.error_phase, journal.restore_failed) == (
        "partial", "budget", None, False)
    assert journal.sources == {"instances": "EJ", "tiers": "EJ", "sections": "C_EncounterJournal",
                               "loot": "C_EncounterJournal", "difficulty": "EJ", "rules": "C_GameRules",
                               "lootFilter": "cleared"}
    assert journal.skipped == {"dungeons": False, "raids": False} and journal.instances_cut is False
    assert [(i.id, i.name, i.raid, i.tier, i.tier_name, i.detail, i.failed, i.encounters_cut)
            for i in journal.instances] == [
        (900001, "Example Depths", False, 1, "Synthetic Tier One", True, False, False),
        (900002, "Example Citadel", True, 1, "Synthetic Tier One", True, False, False),
        (900003, "Sample Annex", False, 2, "Synthetic Tier Two", False, False, False)]
    depths, citadel, annex = journal.instances
    assert (depths.difficulty, citadel.difficulty, annex.difficulty) == (1, 14, None)
    assert depths.text.startswith("A synthetic dungeon") and annex.text is None
    assert [(e.id, e.name) for e in depths.encounters] == [(900011, "Test Warden"), (900012, "Sample Keeper")]
    warden = depths.encounters[0]
    assert warden.text == "The Test Warden guards the first hall of the Example Depths."
    assert [(s.depth, s.title) for s in warden.sections] == [
        (0, "Overview"), (1, "Synthetic Slam"), (2, "Mock Aftershock"), (1, "Example Shield")]
    assert warden.sections[3].text is None
    assert [(x.id, x.name, x.slot, x.armor) for x in warden.loot] == [
        (900101, "Example Blade", "Main hand", None), (900102, "Sample Greaves", "Feet", "Plate"),
        (900103, None, None, None)]
    assert (warden.sections_cut, warden.loot_cut) == (False, False)
    assert journal.counts == {"dungeons": 2, "raids": 1, "encounters": 5, "sections": 7, "loot": 5,
                              "loot_unnamed": 1, "detailed": 2, "failed": 0, "bytes": 6200}


def test_leftover_markup_in_the_file_is_cleaned_on_load():
    aftershock = fixture_snapshot().journal.instances[0].encounters[0].sections[2]
    assert aftershock.text == "Shakes the ground under the target for 3 sec. - Move out of the [cracked floor]."


def test_an_index_only_instance_keeps_boss_names_and_nothing_below_them():
    table = journal_table(instance("Sample Annex",
                                   boss("Mock Sentry", sections=[section("Synthetic Slam", "Hits hard.")],
                                        loot=[item(900101, "Example Blade")], text="Sentry text."),
                                   detail=False, difficulty=1, text="Annex text."), status="partial")
    annex = snapshot(table).journal.instances[0]
    assert (annex.detail, annex.text, annex.difficulty) == (False, None, None)
    sentry = annex.encounters[0]
    assert (sentry.name, sentry.text, sentry.sections, sentry.loot) == ("Mock Sentry", None, (), ())


def test_every_cap_applies_whatever_the_file_holds():
    many_sections = [section(f"Synthetic Slam {n}", "x" * 1000, depth=99) for n in range(50)]
    many_loot = [item(900100 + n, "Example Blade " + "y" * 200, "s" * 100, "a" * 100) for n in range(50)]
    first = instance("Example Depths " + "z" * 200,
                     *[boss(f"Test Warden {n}", sections=many_sections, loot=many_loot, text="t" * 1000)
                       for n in range(35)],
                     text="d" * 1000)
    table = journal_table(first, *[instance(f"Sample Annex {n}") for n in range(450)])
    table["tiers"] = rows(*[{"index": n, "name": f"Synthetic Tier {n}"} for n in range(1, 61)])
    table["instances"][5]["tier"] = 55
    table["instances"][6]["tier"] = 40
    journal = snapshot(table).journal
    assert len(journal.instances) == dj.MAX_INSTANCES == 400 and journal.instances_cut is True
    assert journal.instances[4].tier_name is None           # tier rows past the cap of 40 are not read
    assert journal.instances[5].tier_name == "Synthetic Tier 40"
    big = journal.instances[0]
    assert len(big.name) == dj.NAME_MAX == 80 and len(big.text) == dj.TEXT_MAX == 300
    assert len(big.encounters) == dj.MAX_ENCOUNTERS == 30 and big.encounters_cut is True
    warden = big.encounters[0]
    assert len(warden.text) == 300
    assert len(warden.sections) == dj.MAX_SECTIONS == 40 and warden.sections_cut is True
    assert len(warden.loot) == dj.MAX_LOOT == 40 and warden.loot_cut is True
    assert {s.depth for s in warden.sections} == {dj.MAX_DEPTH} and len(warden.sections[0].text) == 300
    assert (len(warden.loot[0].name), len(warden.loot[0].slot), len(warden.loot[0].armor)) == (80, 40, 40)
    assert journal.counts["encounters"] == 30 and journal.counts["dungeons"] == 400


def test_exactly_the_cap_is_not_reported_as_cut_and_the_addon_flags_are_kept():
    table = journal_table(instance("Example Depths", *[boss(f"Test Warden {n}") for n in range(30)]))
    assert snapshot(table).journal.instances[0].encounters_cut is False
    flagged = journal_table(instance("Example Depths", boss("Test Warden", sectionsCut=True, lootCut=True),
                                     encountersCut=True), instancesCut=True)
    journal = snapshot(flagged).journal
    warden = journal.instances[0].encounters[0]
    assert (journal.instances_cut, journal.instances[0].encounters_cut, warden.sections_cut, warden.loot_cut) == (
        True, True, True, True)


def test_sparse_tier_rows_map_by_their_index_field_not_by_position():
    table = journal_table(instance("Example Depths", tier=1), instance("Example Citadel", tier=3),
                          instance("Sample Annex", tier=2), instance("Mock Vault", tier=0))
    table["tiers"] = {1: {"index": 1, "name": "Synthetic Tier One"}, 2: {"index": 2},
                      4: {"index": 3, "name": "Synthetic Tier Three"}, 5: "Synthetic Tier Loose",
                      6: {"index": 3, "name": "Synthetic Tier Repeat"}, 7: {"name": "Synthetic Tier Nowhere"}}
    assert [i.tier_name for i in snapshot(table).journal.instances] == [
        "Synthetic Tier One", "Synthetic Tier Three", None, None]


def test_rows_without_a_name_are_dropped_and_unnamed_loot_needs_an_id():
    table = journal_table(
        instance("Example Depths",
                 boss("Test Warden",
                      sections=[section(None, None), section("Synthetic Slam"), section(None, "Text only.", depth=0),
                                "not a row", section("|cffffd200|r")],
                      loot=[item(None), item(900103), item(None, "Example Blade"), item(-4), item(True), 12]),
                 {"id": 900013}, boss("   "), "not a row", boss("|r")),
        {"id": 900009, "raid": True}, instance(""), 7)
    journal = snapshot(table).journal
    assert [i.name for i in journal.instances] == ["Example Depths"]
    assert [e.name for e in journal.instances[0].encounters] == ["Test Warden"]
    warden = journal.instances[0].encounters[0]
    assert [(s.title, s.text) for s in warden.sections] == [("Synthetic Slam", None), (None, "Text only.")]
    assert [(x.id, x.name) for x in warden.loot] == [(900103, None), (None, "Example Blade")]


def test_status_words_and_sources_come_from_fixed_vocabularies():
    table = journal_table(instance("Example Depths"), status="sideways", stopped="because C:" + "\\" + "x",
                          errorPhase="tiers", restoreFailed=True,
                          sources={"instances": "EJ", "loot": "a path / with spaces", "lootFilter": "player",
                                   "extra": "EJ", "sections": 5},
                          skipped={"raids": True, "dungeons": "yes"})
    journal = snapshot(table).journal
    assert (journal.status, journal.stopped, journal.error_phase, journal.restore_failed) == (
        None, "unknown", "tiers", True)
    assert journal.sources == {"instances": "EJ", "tiers": "none", "sections": "none", "loot": "none",
                               "difficulty": "none", "rules": "none", "lootFilter": "player"}
    assert journal.skipped == {"dungeons": False, "raids": True}
    assert snapshot(journal_table(errorPhase="elsewhere")).journal.error_phase == "unknown"


def test_another_schema_is_not_read_as_this_layout():
    table = journal_table(instance("Example Depths", boss("Test Warden")))
    table["schema"] = 2
    journal = snapshot(table).journal
    assert journal.schema == 2 and journal.instances == () and journal.counts["dungeons"] == 0


def test_the_main_snapshot_fields_are_read_beside_the_journal():
    assert dj.snapshot_of({}) == dj.Snapshot(None, None, None, False)
    assert dj.snapshot_of({"WoWCompanionDB": None}) == dj.Snapshot(None, None, None, False)
    old = dj.snapshot_of({"WoWCompanionDB": {"client": {"build": 12345}, "sources": {"bags": "C_Container"}}})
    assert old == dj.Snapshot(None, "12345", None, True)
    assert snapshot(source="none").main_source == "none"
    assert dj.snapshot_of({"WoWCompanionDB": {"sources": {"journal": 3}}}).main_source is None


@pytest.mark.parametrize("parsed", [
    None, 5, "text", [], {"WoWCompanionJournalDB": None}, {"WoWCompanionJournalDB": {}},
    {"WoWCompanionJournalDB": "x", "WoWCompanionDB": 4},
    {"WoWCompanionJournalDB": {"schema": 1, "instances": "many", "tiers": 3, "sources": [], "skipped": 1,
                               "client": "c", "counts": None, "bytes": "big", "savedAt": "then"}},
    {"WoWCompanionJournalDB": {"schema": 1, "status": "ok", "savedAt": float("nan"), "bytes": float("inf"),
                               "instances": {1: {"name": "Example Depths", "tier": float("inf"), "id": 1e300,
                                                 "difficulty": -3, "encounters": {"a": 1, 2: {"name": 9},
                                                                                  3: {"name": "Test Warden",
                                                                                      "sections": {1: {"depth": "x",
                                                                                                       "title": "T"}},
                                                                                      "loot": "none"}},
                                                 "detail": True}}}},
])
def test_odd_shapes_never_raise(parsed):
    snap = dj.snapshot_of(parsed)
    info = dj.report(snap, MTIME, now=NOW)
    assert list(info) == REPORT_KEYS
    json.dumps(info, allow_nan=False)
    for paged in (False, True):
        json.dumps(ask(snap, boss="warden", paged=paged), allow_nan=False)
        json.dumps(ask(snap, paged=paged), allow_nan=False)


def test_randomly_damaged_tables_only_ever_load_or_report_cleanly():
    odd = [None, True, False, 0, -1, 1.5, 10 ** 30, float("inf"), float("nan"), "", "x" * 5000, "|T", {},
           {1: "a"}, {"k": {}}, {2: {"name": "Loose"}}, []]
    rng = random.Random(20261209)
    source = fixture_parsed()

    def damage(node, depth=0):
        for key in list(node):
            roll = rng.random()
            if roll < 0.06:
                node[key] = copy.deepcopy(rng.choice(odd))
            elif roll < 0.09:
                del node[key]
            elif isinstance(node[key], dict):
                damage(node[key], depth + 1)

    for _ in range(400):
        parsed = copy.deepcopy(source)
        damage(parsed)
        snap = dj.snapshot_of(parsed)
        info = dj.report(snap, rng.choice([MTIME, None, "soon", float("inf")]), now=NOW)
        json.dumps(info, allow_nan=False)
        assert info["status"] in {"ok", "stale", "missing", "unsupported"}
        for kwargs in ({}, {"instance": "example"}, {"boss": "warden"}, {"instance": "depths", "boss": "keeper"}):
            for paged in (False, True):
                result = ask(snap, paged=paged, **kwargs)
                assert list(result) == LOOKUP_KEYS and isinstance(result["text"], str)
                json.dumps(result, allow_nan=False)


# ---------------------------------------------------------------- clean

@pytest.mark.parametrize("raw, expected", [
    ("|cffffd200Synthetic Slam|r", "Synthetic Slam"),
    ("|cFFFFD200Upper|r hex", "Upper hex"),
    ("|cnHIGHLIGHT_FONT_COLOR:Named colour|r", "Named colour"),
    ("|Hsynthetic:900201:0|h[Example Blade]|h", "[Example Blade]"),
    ("icon |TInterface\\Icons\\Example:16:16|t here", "icon here"),
    ("atlas |A:example-atlas:16:16|a here", "atlas here"),
    ("line one|nline two", "line one line two"),
    ("a || b", "a | b"),
    ("||cffffd200 is kept as text", "|cffffd200 is kept as text"),
    ("$bullet;First point", "- First point"),
    ("tab\tand\nnewline\rand\x00nul\x7fdel", "tab and newline and nul del"),
    ("  spaced    out  ", "spaced out"),
    ("no\u2028line\u2029breaks\x85here", "no line breaks here"),
    ("|T unterminated texture", "|T unterminated texture"),
    ("plain text, 100% ordinary: yes", "plain text, 100% ordinary: yes"),
])
def test_clean_removes_each_markup_form(raw, expected):
    assert dj.clean(raw, 300) == expected


def test_clean_clips_by_characters_and_returns_none_for_nothing():
    assert dj.clean("é" * 500, 300) == "é" * 300
    assert dj.clean("word " * 100, 12) == "word word wo"
    assert dj.clean("abcd efgh", 5) == "abcd"                 # no trailing space after a clip
    for nothing in ("", "   ", "|r", "|cffffd200|r", "\n\t", None, 5, 1.5, True, {}, []):
        assert dj.clean(nothing, 300) is None
    for bad_limit in (0, -1, None, True, "9", 1.5):
        assert dj.clean("text", bad_limit) is None


# ---------------------------------------------------------------- status and report

EXPORTED = [instance("Example Depths", boss("Test Warden"))]


@pytest.mark.parametrize("journal, main, status, reason, message", [
    (journal_table(*EXPORTED), {}, "ok", None, None),
    (journal_table(*EXPORTED, status="partial", stopped="combat"), {}, "ok", None, None),
    (journal_table(*EXPORTED), {"build": "88888"}, "stale", None, None),
    (journal_table(*EXPORTED, status="partial", stopped="time"), {"build": "88888"}, "stale", None, None),
    (journal_table(status="ok"), {}, "missing", "failed", dj.MSG_FAILED),
    (journal_table(status="partial", stopped="error", errorPhase="tiers"), {}, "missing", "failed", dj.MSG_FAILED),
    (journal_table(status="sideways"), {}, "missing", "failed", dj.MSG_FAILED),
    (None, {"source": None}, "missing", "addon", dj.MSG_ADDON),
    (None, {"source": "EJ"}, "missing", "not_exported", dj.MSG_NOT_EXPORTED),
    (None, {"source": "none"}, "unsupported", "no_api", dj.MSG_NO_API),
    (journal_table(status="no_api"), {"build": "88888", "source": "none"}, "missing", "not_exported",
     dj.MSG_NOT_EXPORTED),
    (journal_table(status="disabled"), {"build": "88888"}, "missing", "not_exported", dj.MSG_NOT_EXPORTED),
    (journal_table(status="empty"), {"build": "88888"}, "missing", "not_exported", dj.MSG_NOT_EXPORTED),
    (journal_table(status="no_api"), {"source": "EJ"}, "missing", "not_exported", dj.MSG_NOT_EXPORTED),
    (journal_table(status="no_api"), {"source": "none"}, "unsupported", "no_api", dj.MSG_NO_API),
    (journal_table(status="no_api"), {"source": None}, "unsupported", "no_api", dj.MSG_NO_API),
    # A no-data answer for the same build stays, even though the main snapshot says the functions exist.
    (journal_table(status="disabled"), {"source": "EJ"}, "unsupported", "disabled", dj.MSG_DISABLED),
    (journal_table(status="empty"), {"source": "EJ"}, "unsupported", "empty", dj.MSG_EMPTY),
    (journal_table(status="disabled"), {"source": "none"}, "unsupported", "disabled", dj.MSG_DISABLED),
    (journal_table(*EXPORTED, schema=2), {}, "missing", "schema", dj.MSG_SCHEMA),
    (journal_table(*EXPORTED, schema=None), {}, "missing", "schema", dj.MSG_SCHEMA),
    (journal_table(status="no_api", schema=2), {"source": "none"}, "missing", "schema", dj.MSG_SCHEMA),
])
def test_every_row_of_the_status_table(journal, main, status, reason, message):
    snap = snapshot(copy.deepcopy(journal), **main)
    info = dj.report(snap, MTIME, now=NOW)
    assert (info["status"], info["reason"], info["message"]) == (status, reason, message)
    result = ask(snap, boss="warden")
    assert (result["status"], result["reason"]) == (status, reason)
    if message:
        assert result["text"] == message and result["found"] == "none"
        assert ask(snap, boss="warden", paged=True)["text"] == message
    else:
        assert result["found"] == "boss"        # a stale journal still answers


def test_the_states_without_a_main_snapshot():
    assert dj.report(dj.snapshot_of({}), MTIME, now=NOW)["reason"] == "addon"
    only_journal = dj.snapshot_of({dj.VARIABLE: journal_table(*EXPORTED)})
    assert dj.report(only_journal, MTIME, now=NOW)["status"] == "ok"     # no main build to compare with
    no_build = journal_table(*EXPORTED)
    del no_build["client"]
    assert dj.report(snapshot(no_build), MTIME, now=NOW)["status"] == "ok"
    numeric = journal_table(*EXPORTED, build=99999)
    assert dj.report(snapshot(numeric, build="99999"), MTIME, now=NOW)["status"] == "ok"


def test_report_shape_counts_and_ages():
    info = dj.report(fixture_snapshot(), MTIME, flavor="_forever_", now=NOW)
    assert list(info) == REPORT_KEYS and list(info["counts"]) == COUNT_KEYS
    assert (info["status"], info["reason"], info["message"], info["build"]) == ("ok", None, None, "99999")
    assert (info["age_seconds"], info["saved_age_seconds"]) == (300, 300)
    assert (info["partial"], info["stopped"], info["error_phase"], info["restore_failed"]) == (
        True, "budget", None, False)
    assert info["counts"] == {"dungeons": 2, "raids": 1, "encounters": 5, "sections": 7, "loot": 5,
                              "loot_unnamed": 1, "detailed": 2, "failed": 0, "bytes": 6200}
    assert info["sources"]["lootFilter"] == "cleared" and info["skipped"] == {"dungeons": False, "raids": False}
    assert info["warnings"] == [dj.WARN_PARTIAL["budget"].format(detailed=2, total=3, failed=0)]
    assert "2 of 3 dungeons and raids" in info["warnings"][0]
    json.dumps(info, allow_nan=False)
    # Counts and source names only: no dungeon, boss, ability or item text.
    assert not re.search(r"Example|Synthetic|Test |Sample|Mock", json.dumps(info))


def test_report_is_a_copy_the_caller_may_change():
    snap = fixture_snapshot()
    info = dj.report(snap, MTIME, now=NOW)
    info["counts"]["dungeons"] = 99
    info["sources"]["loot"] = "changed"
    info["skipped"]["raids"] = True
    again = dj.report(snap, MTIME, now=NOW)
    assert (again["counts"]["dungeons"], again["sources"]["loot"], again["skipped"]["raids"]) == (
        2, "C_EncounterJournal", False)


def test_report_for_a_missing_journal_has_empty_counts_and_no_ages_it_cannot_know():
    info = dj.report(snapshot(source="EJ"), MTIME, now=NOW)
    assert info["counts"] == dict.fromkeys(COUNT_KEYS, 0)
    assert (info["age_seconds"], info["saved_age_seconds"], info["build"], info["partial"]) == (300, None, None, False)
    assert info["sources"] == dict.fromkeys(dj.SOURCE_KEYS, "none") and info["warnings"] == []
    future = dj.report(fixture_snapshot(), NOW + 50, now=NOW)
    assert future["age_seconds"] == 0
    assert dj.report(fixture_snapshot(), None, now=NOW)["age_seconds"] is None


def test_every_warning():
    detailed = instance("Example Depths", boss("Test Warden"))
    bare = instance("Sample Annex", boss("Mock Sentry"), detail=False)
    failed = instance("Mock Vault", detail=False, failed=True)

    def warnings(*instances, main=None, **extra):
        return dj.report(snapshot(journal_table(*copy.deepcopy(instances), **extra), **(main or {})),
                         MTIME, now=NOW)["warnings"]

    assert warnings(detailed) == []
    assert warnings(detailed, main={"build": "88888"}) == [dj.WARN_STALE]
    assert warnings(detailed, bare, status="partial", stopped="combat") == [dj.WARN_PARTIAL["combat"]]
    assert warnings(detailed, bare, status="partial", stopped="time") == [dj.WARN_PARTIAL["time"]]
    assert warnings(detailed, bare, status="partial", stopped="journal_open") == [dj.WARN_PARTIAL["journal_open"]]
    assert warnings(detailed, bare, status="partial", stopped="budget") == [
        "Boss details were saved for 1 of 2 dungeons and raids (size limit). For one that is missing, type /wdj "
        "and its name in game, then /reload."]
    assert warnings(detailed, failed, status="partial", stopped="error", errorPhase="sections") == [
        "The export skipped 1 dungeons or raids after an error; they have no boss details."]
    # An error stop that marked nothing as failed, a stop with no word, and a table that says ok but is not.
    assert warnings(detailed, bare, status="partial", stopped="error") == [dj.WARN_PARTIAL_OTHER]
    assert warnings(detailed, bare, status="partial", stopped="sideways") == [dj.WARN_PARTIAL_OTHER]
    assert warnings(detailed, bare, status="ok") == [dj.WARN_PARTIAL_OTHER]
    assert warnings(detailed, sources={"lootFilter": "player"}) == [dj.WARN_FILTER]
    assert warnings(detailed, skipped={"dungeons": True, "raids": True}) == [
        "The game has its dungeon journal turned off, so none are listed.",
        "The game has its raid journal turned off, so none are listed."]
    assert warnings(detailed, restoreFailed=True) == [dj.WARN_RESTORE]
    assert warnings(detailed, instancesCut=True) == [dj.WARN_CUT]
    assert warnings(detailed, bare, main={"build": "88888"}, status="partial", stopped="budget",
                    restoreFailed=True)[0::2] == [dj.WARN_STALE, dj.WARN_RESTORE]
    # A run that read nothing still says when the journal's settings were not put back.
    assert warnings(status="partial", stopped="error", restoreFailed=True) == [dj.WARN_RESTORE]


# ---------------------------------------------------------------- search

def ranked():
    return snapshot(journal_table(
        instance("Example Depths", boss("Test Warden"), boss("Mockwardens"), boss("Warden"),
                 boss("Mock Test Warden Sample"), boss("Warden Example")),
        instance("Warden Citadel", boss("Sample Warden"), boss("Mock Overseer"), raid=True),
        instance("Sample Annex", boss("Warden"), tier=2))).journal


def names(matches):
    return [(m.kind, m.instance.name, m.encounter.name if m.encounter else None, m.rank) for m in matches]


def test_search_ranks_exact_prefix_word_substring_then_all_words():
    journal = ranked()
    assert names(dj.search(journal, "warden")) == [
        ("boss", "Example Depths", "Warden", 0),
        ("boss", "Sample Annex", "Warden", 0),
        ("boss", "Example Depths", "Warden Example", 1),
        ("instance", "Warden Citadel", None, 1),
        ("boss", "Example Depths", "Test Warden", 2),
        ("boss", "Example Depths", "Mock Test Warden Sample", 2),
        ("boss", "Warden Citadel", "Sample Warden", 2),
        ("boss", "Example Depths", "Mockwardens", 3),
    ]
    assert names(dj.search(journal, "sample mock")) == [("boss", "Example Depths", "Mock Test Warden Sample", 4)]
    assert names(dj.search(journal, "test w")) == [("boss", "Example Depths", "Test Warden", 1),
                                                    ("boss", "Example Depths", "Mock Test Warden Sample", 3)]
    assert dj.search(journal, "overseer keeper") == []      # every word must be there


def test_search_filters_by_kind_scope_and_limit():
    journal = ranked()
    assert names(dj.search(journal, "warden", kind="raid")) == [
        ("instance", "Warden Citadel", None, 1), ("boss", "Warden Citadel", "Sample Warden", 2)]
    assert {m.instance.name for m in dj.search(journal, "warden", kind="dungeon")} == {"Example Depths", "Sample Annex"}
    assert names(dj.search(journal, "warden", scope="instance")) == [("instance", "Warden Citadel", None, 1)]
    assert all(m.kind == "boss" for m in dj.search(journal, "warden", scope="boss"))
    assert len(dj.search(journal, "warden", scope="boss")) == 7
    assert len(dj.search(journal, "warden", limit=3)) == 3 and len(dj.search(journal, "warden", limit=None)) == 8
    assert dj.search(journal, "warden", limit=0) == []
    assert len(dj.search(journal, "warden", kind="neither", scope="neither")) == 8     # unknown filters do nothing


def test_search_ignores_case_accents_punctuation_and_extra_spaces():
    journal = snapshot(journal_table(instance("Exämple Dépths: The Lower Hall",
                                              boss("Tést-Wardén's Echo")))).journal
    for query in ("example depths", "EXAMPLE   DEPTHS", "exämple dépths", "Example Depths, the lower hall!",
                  "example\tdepths"):
        assert [m.instance.name for m in dj.search(journal, query, scope="instance")] == [
            "Exämple Dépths: The Lower Hall"], query
    for query in ("test wardens echo", "Test-Warden's", "TEST WARDEN’S ECHO", "ｔｅｓｔ wardens"):
        assert [m.encounter.name for m in dj.search(journal, query, scope="boss")] == ["Tést-Wardén's Echo"], query


def test_search_with_nothing_to_look_for_finds_nothing():
    journal = ranked()
    for query in ("", "   ", "?!", "…", None, 5, ["warden"]):
        assert dj.search(journal, query) == []
    assert dj.search(None, "warden") == []
    assert dj.search(journal, "nothing like it") == []


def test_words_from_the_dungeon_or_tier_tell_equal_names_apart():
    journal = ranked()
    assert names(dj.search(journal, "warden annex")) == [("boss", "Sample Annex", "Warden", 4)]
    assert names(dj.search(journal, "citadel overseer")) == [("boss", "Warden Citadel", "Mock Overseer", 4)]
    # The dungeon's name alone never matches its bosses: one word has to be in the boss's own name.
    assert names(dj.search(journal, "sample annex")) == [("instance", "Sample Annex", None, 0)]
    assert dj.search(journal, "sample annex", scope="boss") == []
    twins = snapshot(journal_table(instance("Example Depths", tier=1), instance("Example Depths", tier=2))).journal
    assert [m.rank for m in dj.search(twins, "example depths")] == [0, 0]
    assert [(m.instance.tier, m.rank) for m in dj.search(twins, "example depths tier two")] == [(2, 4)]


# ---------------------------------------------------------------- renderers

def test_index_lines_group_by_tier_and_filter_by_kind():
    journal = fixture_snapshot().journal
    assert dj.index_lines(journal) == [
        "Saved Dungeon Journal: 2 dungeons and 1 raid.",
        "Synthetic Tier One:",
        "- Example Depths (dungeon, 2 bosses)",
        "- Example Citadel (raid, 1 boss)",
        "Synthetic Tier Two:",
        "- Sample Annex (dungeon, 2 bosses, no boss details saved)",
    ]
    assert dj.index_lines(journal, kind="raid") == [
        "Saved Dungeon Journal: 1 raid.", "Synthetic Tier One:", "- Example Citadel (raid, 1 boss)"]
    assert dj.index_lines(journal, kind="dungeon")[0] == "Saved Dungeon Journal: 2 dungeons."
    only_dungeons = snapshot(journal_table(instance("Example Depths"), instance("Mock Vault", tier=9))).journal
    assert dj.index_lines(only_dungeons, kind="raid") == ["The saved Dungeon Journal lists no raids."]
    assert dj.index_lines(only_dungeons) == [
        "Saved Dungeon Journal: 2 dungeons.", "Synthetic Tier One:", "- Example Depths (dungeon, no bosses listed)",
        "Other:", "- Mock Vault (dungeon, no bosses listed)"]


def test_instance_lines():
    depths, _citadel, annex = fixture_snapshot().journal.instances
    assert dj.instance_lines(depths) == [
        "Example Depths (dungeon, Synthetic Tier One)",
        "A synthetic dungeon under an invented hill, written for the tests.",
        "Bosses (2):", "1. Test Warden", "2. Sample Keeper",
        "Read at Normal difficulty.",
    ]
    assert dj.instance_lines(annex) == [
        "Sample Annex (dungeon, Synthetic Tier Two)", "Bosses (2):", "1. Mock Sentry", "2. Test Archivist",
        dj.NO_DETAIL]
    odd = snapshot(journal_table(instance("Mock Vault", raid=True, tier=7, difficulty=987, encountersCut=True))).journal
    assert dj.instance_lines(odd.instances[0]) == [
        "Mock Vault (raid)", dj.NO_BOSSES, dj.MORE_BOSSES, "Read at difficulty 987."]


def test_boss_lines_give_head_abilities_and_loot():
    depths = fixture_snapshot().journal.instances[0]
    head, abilities, loot = dj.boss_lines(depths, depths.encounters[0])
    assert head == ["Test Warden (Example Depths, dungeon)",
                    "The Test Warden guards the first hall of the Example Depths.", "Read at Normal difficulty."]
    assert abilities == [
        "- Overview: Fight the warden away from the hall's edge.",
        "  - Synthetic Slam: Strikes the current target for heavy damage.",
        "    - Mock Aftershock: Shakes the ground under the target for 3 sec. - Move out of the [cracked floor].",
        "  - Example Shield",
    ]
    assert loot == ["- Example Blade (Main hand)", "- Sample Greaves (Feet, Plate)", "- item 900103"]
    assert dj.boss_lines(depths, depths.encounters[0], show="abilities") == (head, abilities, [])
    assert dj.boss_lines(depths, depths.encounters[0], show="loot") == (head, [], loot)
    assert dj.boss_lines(depths, depths.encounters[0], show="everything") == (head, abilities, loot)


def test_boss_lines_for_empty_cut_and_index_only_bosses():
    journal = snapshot(journal_table(
        instance("Example Depths", boss("Test Warden"),
                 boss("Sample Keeper", sections=[section(None, "Text only.", depth=0)],
                      loot=[item(None, "Example Blade", None, "Plate")], sectionsCut=True, lootCut=True)),
        instance("Sample Annex", boss("Mock Sentry"), detail=False), status="partial", stopped="budget")).journal
    depths, annex = journal.instances
    assert dj.boss_lines(depths, depths.encounters[0]) == (
        ["Test Warden (Example Depths, dungeon)"], [dj.NO_ABILITIES], [dj.NO_LOOT])
    assert dj.boss_lines(depths, depths.encounters[1])[1:] == (
        ["- Text only.", dj.MORE_ABILITIES], ["- Example Blade (Plate)", dj.MORE_LOOT])
    head = ["Mock Sentry (Sample Annex, dungeon)"]
    assert dj.boss_lines(annex, annex.encounters[0]) == (head, [dj.NO_DETAIL], [dj.NO_DETAIL])
    assert dj.boss_lines(annex, annex.encounters[0], show="loot") == (head, [], [dj.NO_DETAIL])
    assert dj.boss_lines(annex, annex.encounters[0], show="abilities") == (head, [dj.NO_DETAIL], [])


def test_difficulty_labels():
    assert dj.difficulty_label(1) == "Normal" and dj.difficulty_label(16) == "Mythic"
    assert dj.difficulty_label(4242) == "difficulty 4242"
    assert dj.difficulty_label(None) is None and dj.difficulty_label(0) is None
    assert dj.kind_label(fixture_snapshot().journal.instances[1]) == "raid"


# ---------------------------------------------------------------- pages

def test_pages_break_only_between_lines_and_stay_within_the_limit():
    lines = [f"line {n:03d} " + "x" * (n % 37) for n in range(200)]
    for limit in (400, 1000, 2500):
        chunks = dj.pages(lines, limit)
        assert all(len(chunk) <= limit for chunk in chunks)
        assert [line for chunk in chunks for line in chunk.split("\n")] == lines
        assert len(chunks) > 1
    assert dj.pages(lines, 10 ** 6) == ["\n".join(lines)]
    assert dj.pages([], 100) == [] and dj.pages(["", ""], 100) == []


def test_pages_do_not_start_or_end_with_a_blank_line():
    lines = ["a" * 40, "", "b" * 40, "", "c" * 40]
    assert dj.pages(lines, 45) == ["a" * 40, "b" * 40, "c" * 40]
    assert dj.pages(lines, 90) == ["a" * 40 + "\n\n" + "b" * 40, "c" * 40]


def test_pages_clip_a_line_longer_than_a_page_and_stop_at_the_page_cap():
    assert dj.pages(["y" * 500, "short"], 100) == ["y" * 99 + "…", "short"]
    many = [f"row {n:04d}" for n in range(1000)]
    chunks = dj.pages(many, 50)
    assert len(chunks) == dj.MAX_PAGES == 20 and all(len(chunk) <= 50 for chunk in chunks)
    assert chunks[0] == "row 0000\nrow 0001\nrow 0002\nrow 0003\nrow 0004"
    assert chunks[-1] == "row 0095\nrow 0096\n" + dj.PAGES_CUT    # rows give way so the notice fits the page
    exact = dj.pages(many[:100], 50)
    assert len(exact) == 20 and exact[-1].endswith("row 0099")  # exactly twenty pages lose nothing
    assert dj.pages(many, 10)[-1] == dj.PAGES_CUT[:10]          # a page too small for the notice still ends


# ---------------------------------------------------------------- lookup

def test_lookup_key_order_and_the_index():
    result = ask(fixture_snapshot())
    assert list(result) == LOOKUP_KEYS and list(result)[-1] == "text"
    assert (result["status"], result["reason"], result["found"], result["page"], result["pages"]) == (
        "ok", None, "index", 1, 1)
    assert result["match"] == {"instance": None, "boss": None}
    assert result["counts"]["dungeons"] == 2 and len(result["warnings"]) == 1
    assert result["text"].split("\n") == dj.index_lines(fixture_snapshot().journal) + [
        dj.HINT_DUNGEON, result["warnings"][0]]
    assert ask(fixture_snapshot(), kind="raid")["text"].split("\n")[:3] == [
        "Saved Dungeon Journal: 1 raid.", "Synthetic Tier One:", "- Example Citadel (raid, 1 boss)"]
    json.dumps(result, allow_nan=False)


def test_lookup_resolves_an_instance_a_boss_or_both():
    snap = fixture_snapshot()
    one = ask(snap, instance="example depths")
    assert (one["found"], one["match"]) == ("instance", {"instance": "Example Depths", "boss": None})
    assert one["text"].split("\n") == dj.instance_lines(snap.journal.instances[0]) + [dj.HINT_BOSS]
    boss_only = ask(snap, boss="overseer")
    assert (boss_only["found"], boss_only["match"]) == ("boss", {"instance": "Example Citadel",
                                                                 "boss": "Mock Overseer"})
    assert boss_only["text"].split("\n") == [
        "Mock Overseer (Example Citadel, raid)", "The Mock Overseer watches the citadel gate.",
        "Read at Normal difficulty.", "", "Abilities:",
        "  - Synthetic Gaze: Looks at a random player, who takes damage until they break line of sight.",
        "  - Mock Summons: Calls two Example Guards to the gate.", "", "Loot:", "- Example Crown (Head, Cloth)"]
    both = ask(snap, instance="depths", boss="keeper")
    assert (both["found"], both["match"]) == ("boss", {"instance": "Example Depths", "boss": "Sample Keeper"})
    assert ask(snap, instance="Depths")["found"] == "instance"      # a substring is enough when only one matches
    # `instance` never resolves a boss, and `boss` never resolves an instance.
    assert ask(snap, instance="warden")["found"] == "none" and ask(snap, boss="citadel")["found"] == "none"


def test_lookup_show_picks_the_parts_of_a_boss():
    snap = fixture_snapshot()
    abilities = ask(snap, boss="test warden", show="abilities")["text"]
    loot = ask(snap, boss="test warden", show="loot")["text"]
    assert "Abilities:" in abilities and "Loot:" not in abilities and "Example Blade" not in abilities
    assert "Loot:" in loot and "Abilities:" not in loot and "Synthetic Slam" not in loot
    assert ask(snap, boss="test warden", show="sideways")["text"] == ask(snap, boss="test warden")["text"]


def test_one_dungeon_or_boss_leaves_out_the_warnings_about_the_whole_list():
    table = fixture_parsed()
    table["WoWCompanionDB"]["client"]["build"] = "88888"
    table[dj.VARIABLE]["sources"]["lootFilter"] = "player"
    table[dj.VARIABLE]["skipped"] = {"raids": True}
    snap = dj.snapshot_of(table)
    whole = [dj.WARN_STALE, dj.WARN_PARTIAL["budget"].format(detailed=2, total=3, failed=0), dj.WARN_FILTER,
             dj.WARN_SKIPPED.format(kind="raid")]
    index = ask(snap)
    assert index["status"] == "stale" and index["warnings"] == whole
    assert index["text"].split("\n")[-4:] == whole
    one = ask(snap, boss="test warden")
    assert one["warnings"] == whole                         # the key always carries every warning
    assert one["text"].split("\n")[-2:] == [dj.WARN_STALE, dj.WARN_FILTER]
    assert whole[1] not in one["text"] and whole[3] not in one["text"]
    assert ask(snap, boss="zzz")["text"].split("\n") == [dj.NO_MATCH.format(query="zzz")] + whole
    paged = ask(snap, boss="test warden", paged=True)
    assert paged["warnings"] == whole and dj.WARN_STALE not in paged["text"]


def test_lookup_gives_choices_when_several_match_equally():
    snap = fixture_snapshot()
    result = ask(snap, boss="test")
    assert (result["found"], result["match"]) == ("choices", {"instance": None, "boss": None})
    assert result["text"].split("\n")[:3] == [dj.CHOICES, "- Test Warden (Example Depths)",
                                              "- Test Archivist (Sample Annex)"]
    instances = ask(snap, instance="example")
    assert instances["found"] == "choices"
    assert instances["text"].split("\n")[1:3] == ["- Example Depths (dungeon, Synthetic Tier One)",
                                                  "- Example Citadel (raid, Synthetic Tier One)"]
    assert ask(snap, instance="example", kind="raid")["found"] == "instance"        # the type narrows it to one
    # A better rank wins outright: an exact name beats names that only contain it.
    journal = ranked()
    exact = dj.lookup(dj.Snapshot(journal, None, None, False), MTIME, now=NOW, boss="mockwardens")
    assert exact["match"]["boss"] == "Mockwardens"


def test_choices_list_at_most_twenty_and_count_the_rest():
    table = journal_table(*[instance(f"Example Depths {n:02d}", boss("Test Warden")) for n in range(26)])
    result = ask(snapshot(table), boss="test warden")
    lines = result["text"].split("\n")
    assert result["found"] == "choices" and lines[0] == dj.CHOICES
    assert len(lines) == 22 and lines[1] == "- Test Warden (Example Depths 00)" and lines[-1] == "… and 6 more."
    # Words from the dungeon's name settle it, in chat and for the agent's two arguments alike.
    assert ask(snapshot(table), boss="test warden depths 07")["match"] == {"instance": "Example Depths 07",
                                                                           "boss": "Test Warden"}
    assert ask(snapshot(table), instance="example depths 07", boss="warden")["match"]["instance"] == "Example Depths 07"


def test_lookup_with_both_names_searches_the_named_instances_first():
    snap = snapshot(small())
    missing_boss = ask(snap, instance="citadel", boss="warden")
    assert (missing_boss["found"], missing_boss["match"]) == ("none", {"instance": "Example Citadel", "boss": None})
    assert missing_boss["text"].split("\n") == [dj.NO_MATCH.format(query="warden"),
                                                "Bosses in Example Citadel: Mock Overseer."]
    # An instance name that matches nothing does not hide the boss.
    assert ask(snap, instance="nowhere at all", boss="overseer")["match"] == {"instance": "Example Citadel",
                                                                              "boss": "Mock Overseer"}
    # Several instances match "example": the boss is looked for in each of them.
    assert ask(snap, instance="example", boss="overseer")["match"]["instance"] == "Example Citadel"
    nothing = ask(snap, instance="example", boss="nobody")
    assert (nothing["found"], nothing["text"]) == ("none", dj.NO_MATCH.format(query="nobody"))


def test_lookup_reports_no_match_with_the_cleaned_query():
    snap = snapshot(small())
    assert ask(snap, boss="zzz")["text"] == 'Nothing in the saved Dungeon Journal matches "zzz".'
    assert ask(snap, instance="  |cffffd200zzz|r\n")["text"] == 'Nothing in the saved Dungeon Journal matches "zzz".'
    long_query = ask(snap, boss="q" * 500)["text"]
    assert long_query == dj.NO_MATCH.format(query="q" * 80)
    assert ask(snap, boss="{0} {query} %s")["found"] == "none"
    for odd in (None, 5, ["x"], {"a": 1}):
        assert ask(snap, instance=odd, boss=odd)["found"] == "index"


def test_an_index_only_boss_says_how_to_get_its_details():
    result = ask(fixture_snapshot(), boss="mock sentry")
    assert (result["found"], result["match"]["boss"]) == ("boss", "Mock Sentry")
    assert result["text"].split("\n") == ["Mock Sentry (Sample Annex, dungeon)", dj.NO_DETAIL]
    instance_view = ask(fixture_snapshot(), instance="annex")["text"].split("\n")
    assert instance_view[-1] == dj.NO_DETAIL and dj.HINT_BOSS not in instance_view


def long_boss(sections=40, loot=10, loot_width=20):
    abilities = [section(f"Synthetic Slam {n:02d}", f"{n:02d} " + "w" * 290) for n in range(sections)]
    drops = [item(900100 + n, f"Example Blade {n:02d} " + "k" * loot_width, "Main hand") for n in range(loot)]
    return snapshot(journal_table(instance("Example Depths", boss("Test Warden", sections=abilities, loot=drops,
                                                                   text="Warden text."))))


def test_a_long_boss_in_chat_keeps_its_loot_and_cuts_at_line_ends():
    snap = long_boss()
    depths = snap.journal.instances[0]
    head, abilities, loot = dj.boss_lines(depths, depths.encounters[0])
    result = ask(snap, boss="test warden")
    lines = result["text"].split("\n")
    assert len(result["text"]) <= dj.CHAT_MAX and (result["page"], result["pages"]) == (1, 1)
    assert lines[:len(head)] == head
    assert lines[lines.index("Loot:") + 1:-1] == loot       # every loot row survived the long abilities
    kept = lines[lines.index("Abilities:") + 1:lines.index("Loot:") - 1]
    assert kept == abilities[:len(kept)] and 0 < len(kept) < len(abilities)
    assert lines[-1] == f"… ({len(abilities) - len(kept)} more lines; open ⚙ → Dungeon journal… to read all)"
    assert len(result["text"]) > dj.CHAT_MAX - 400          # the room is used, not wasted


def test_long_loot_gets_about_a_third_and_short_abilities_stay_whole():
    snap = long_boss(sections=40, loot=40, loot_width=58)
    depths = snap.journal.instances[0]
    _head, abilities, loot = dj.boss_lines(depths, depths.encounters[0])
    lines = ask(snap, boss="test warden")["text"].split("\n")
    kept_loot = lines[lines.index("Loot:") + 1:-1]
    kept_abilities = lines[lines.index("Abilities:") + 1:lines.index("Loot:") - 1]
    assert kept_loot == loot[:len(kept_loot)] and 0 < len(kept_loot) < len(loot)
    assert 0.2 * dj.CHAT_MAX < len("\n".join(kept_loot)) <= 0.3 * dj.CHAT_MAX
    assert kept_abilities == abilities[:len(kept_abilities)] and len(kept_abilities) >= 5
    lost = (len(loot) - len(kept_loot)) + (len(abilities) - len(kept_abilities))
    assert lines[-1].startswith(f"… ({lost} more lines; ")
    assert len("\n".join(lines)) <= dj.CHAT_MAX

    short = long_boss(sections=2, loot=40, loot_width=58)
    lines = ask(short, boss="test warden", limit=1500)["text"].split("\n")
    assert len("\n".join(lines)) <= 1500
    assert len(lines[lines.index("Abilities:") + 1:lines.index("Loot:") - 1]) == 2      # both abilities kept
    assert len(lines[lines.index("Loot:") + 1:-1]) > 5 and lines[-1].endswith("to read all)")
    only_loot = ask(short, boss="test warden", show="loot", limit=1000)["text"]
    assert len(only_loot) <= 1000 and "Abilities:" not in only_loot and only_loot.endswith("to read all)")


def test_one_line_left_out_is_counted_in_the_singular():
    assert dj._more(1) == "… (1 more line; open ⚙ → Dungeon journal… to read all)"
    assert dj._more(2) == "… (2 more lines; open ⚙ → Dungeon journal… to read all)"


def test_a_long_index_in_chat_is_cut_at_a_line_end_and_keeps_its_warnings():
    table = journal_table(*[instance(f"Example Depths {n:03d}", boss("Test Warden")) for n in range(300)],
                          instance("Sample Annex", detail=False), status="partial", stopped="combat")
    result = ask(snapshot(table))
    full = dj.index_lines(snapshot(table).journal)
    lines = result["text"].split("\n")
    assert len(result["text"]) <= dj.CHAT_MAX and result["found"] == "index"
    assert lines[-2:] == [dj.HINT_DUNGEON, dj.WARN_PARTIAL["combat"]]
    kept = lines[:-3]
    assert kept == full[:len(kept)] and len(kept) > 50
    assert lines[-3] == f"… ({len(full) - len(kept)} more lines; open ⚙ → Dungeon journal… to read all)"
    # A silly limit is raised to a workable floor, and the text never passes that either.
    for tiny in (5, 0, -40, None, True, "big"):
        floor = dj.CHAT_MAX if tiny in (None, True, "big") else dj.MIN_LIMIT
        assert len(ask(snapshot(table), limit=tiny)["text"]) <= floor
        assert len(ask(long_boss(), boss="test warden", limit=tiny)["text"]) <= floor
    stale = snapshot(table, build="88888")
    squeezed = ask(stale, limit=dj.MIN_LIMIT)["text"]
    assert len(squeezed) == dj.MIN_LIMIT and squeezed.endswith("…")


def test_paged_lookup_returns_whole_lines_page_by_page():
    snap = long_boss()
    depths = snap.journal.instances[0]
    head, abilities, loot = dj.boss_lines(depths, depths.encounters[0])
    every = head + ["", "Abilities:"] + abilities + ["", "Loot:"] + loot
    first = ask(snap, boss="test warden", paged=True, limit=dj.AGENT_MAX)
    assert list(first) == LOOKUP_KEYS and (first["found"], first["page"], first["pages"]) == ("boss", 1, 2)
    assert len(first["text"]) <= dj.AGENT_MAX
    assert first["text"].endswith("\n… (page 1 of 2; call again with page 2)")
    second = ask(snap, boss="test warden", paged=True, limit=dj.AGENT_MAX, page=2)
    assert (second["page"], second["pages"]) == (2, 2) and "call again" not in second["text"]
    joined = first["text"].rsplit("\n", 1)[0].split("\n") + second["text"].split("\n")
    assert joined == every
    assert "Dungeon journal…" not in first["text"] and dj.HINT_BOSS not in first["text"]
    for page, expected in ((99, 2), (0, 1), (-3, 1), ("2", 1), (None, 1), (True, 1), (2.0, 2)):
        assert ask(snap, boss="test warden", paged=True, limit=dj.AGENT_MAX, page=page)["page"] == expected, page
    short = ask(fixture_snapshot(), boss="test warden", paged=True, limit=dj.AGENT_MAX)
    assert (short["page"], short["pages"]) == (1, 1) and "call again" not in short["text"]
    index = ask(fixture_snapshot(), paged=True, limit=dj.AGENT_MAX)
    assert index["text"].split("\n") == dj.index_lines(fixture_snapshot().journal)


def test_paged_lookup_at_every_page_size_loses_nothing():
    snap = long_boss(sections=40, loot=40)
    depths = snap.journal.instances[0]
    head, abilities, loot = dj.boss_lines(depths, depths.encounters[0])
    every = head + ["", "Abilities:"] + abilities + ["", "Loot:"] + loot
    for limit in (2000, 5000):
        total = ask(snap, boss="test warden", paged=True, limit=limit)["pages"]
        assert 1 < total <= dj.MAX_PAGES
        seen = []
        for page in range(1, total + 1):
            text = ask(snap, boss="test warden", paged=True, limit=limit, page=page)["text"]
            assert len(text) <= limit
            lines = text.split("\n")
            if page < total:
                assert lines.pop() == f"… (page {page} of {total}; call again with page {page + 1})"
            seen += lines
        assert [line for line in every if line] == [line for line in seen if line]
    # Pages too small to hold it all stop at the page cap and say so.
    capped = ask(snap, boss="test warden", paged=True, limit=700, page=99)
    assert (capped["page"], capped["pages"]) == (dj.MAX_PAGES, dj.MAX_PAGES)
    assert capped["text"].endswith(dj.PAGES_CUT) and len(capped["text"]) <= 700


# ---------------------------------------------------------------- messages

def every_fixed_string():
    found = []
    for name, value in vars(dj).items():
        if name.startswith("_") or not name.isupper():
            continue
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            found += [v for v in value.values() if isinstance(v, str)]
    return found


def test_no_message_holds_a_path_or_a_drive_letter():
    texts = every_fixed_string()
    assert len(texts) > 30 and dj.MSG_ADDON in texts and dj.WARN_PARTIAL["budget"] in texts
    snap = fixture_snapshot()
    for kwargs in ({}, {"instance": "depths"}, {"boss": "warden"}, {"boss": "zzz"}, {"boss": "test"}):
        texts.append(ask(snap, **kwargs)["text"])
        texts.append(ask(snap, paged=True, **kwargs)["text"])
    texts += dj.report(snap, MTIME, now=NOW)["warnings"]
    for text in texts:
        assert "\\" not in text and not re.search(r"\b[A-Za-z]:[\\/]", text), text
        assert "000000000" not in text and "Account" not in text


def test_the_fixed_strings_the_other_parts_quote():
    assert dj.VARIABLE == "WoWCompanionJournalDB" and dj.SCHEMA == 1 and dj.MIN_ADDON == "0.5.0"
    assert (dj.CHAT_MAX, dj.AGENT_MAX, dj.MAX_PAGES) == (3500, 12000, 20)
    assert dj.MIN_ADDON in dj.MSG_ADDON and "⚙ → WoW setup & addon health…" in dj.MSG_ADDON
    assert '"Dungeon Journal saved"' in dj.MSG_NOT_EXPORTED and "/wdj" in dj.MSG_NOT_EXPORTED
    assert dj.NO_MATCH.format(query="x") == 'Nothing in the saved Dungeon Journal matches "x".'
    assert dj.CHOICES == "Several match; type more of the name:"
    assert set(dj.WARN_PARTIAL) == set(dj.STOPPED)
    assert set(dj.MESSAGES) == {"addon", "not_exported", "failed", "schema", "no_api", "disabled", "empty"}
    for message in (dj.MSG_NO_API, dj.MSG_DISABLED, dj.MSG_EMPTY):
        assert message.startswith("This client did not provide Dungeon Journal data")


def test_the_oversized_file_message_says_how_to_clear_the_journal(tmp_path):
    with pytest.raises(SavedVariablesError) as parsed:
        savedvars.parse("X = { " + " " * savedvars.MAX_BYTES + " }")
    path = tmp_path / "WoWCompanion.lua"
    path.write_bytes(b" " * (savedvars.MAX_BYTES + 1))
    with pytest.raises(SavedVariablesError) as read:
        dj.read_cached(path, wait=0, sleep=lambda _: None)
    for caught in (parsed, read):
        assert str(caught.value) == ("The SavedVariables file is larger than 4 MB. If you saved the Dungeon "
                                     "Journal, type /wdj clear in game, then /reload.")


def test_the_reader_is_pure():
    source = Path(dj.__file__).read_text(encoding="utf-8")
    assert "tkinter" not in source and "subprocess" not in source and "open(" not in source


# ---------------------------------------------------------------- cache

def counted(monkeypatch):
    calls = []
    real = savedvars.read_stable

    def read(path, **kwargs):
        calls.append(kwargs)
        return real(path, **kwargs)
    monkeypatch.setattr(dj.savedvars, "read_stable", read)
    return calls


def saved(tmp_path, name="WoWCompanion.lua"):
    folder = tmp_path / "Account" / "000000000" / "SavedVariables"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(FIXTURE.read_bytes())
    return path


def test_an_unchanged_file_is_parsed_once(tmp_path, monkeypatch):
    calls = counted(monkeypatch)
    path = saved(tmp_path)
    waits = []
    first = dj.read_cached(path, wait=0.25, sleep=waits.append)
    assert len(calls) == 1 and calls[0]["wait"] == 0.25      # wait and sleep are handed to read_stable
    assert waits == [0.25]                                   # the stability wait happens on a miss only
    snap, mtime = first
    assert isinstance(snap, dj.Snapshot) and mtime == path.stat().st_mtime
    assert snap.journal.instances[0].name == "Example Depths"
    for _ in range(5):
        again = dj.read_cached(path, wait=5, sleep=waits.append)
        assert again[0] is snap and again[1] == mtime
    assert len(calls) == 1 and waits == [0.25]
    assert dj.read_cached(str(path), sleep=waits.append)[0] is snap      # a str path is the same file


def test_a_changed_mtime_or_size_is_read_again(tmp_path, monkeypatch):
    calls = counted(monkeypatch)
    path = saved(tmp_path)
    quiet = {"wait": 0, "sleep": lambda _: None}
    first, _ = dj.read_cached(path, **quiet)
    stamp = path.stat()
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 7_000_000_000))
    second, mtime = dj.read_cached(path, **quiet)
    assert len(calls) == 2 and second is not first and second == first and mtime == path.stat().st_mtime
    # Same mtime, another size: the game rewrote the file within one clock tick.
    stamp = path.stat()
    path.write_bytes(FIXTURE.read_bytes().replace(b"Example Depths", b"Example Deeps"))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert path.stat().st_mtime_ns == stamp.st_mtime_ns and path.stat().st_size != stamp.st_size
    third, _ = dj.read_cached(path, **quiet)
    assert len(calls) == 3 and third.journal.instances[0].name == "Example Deeps"
    assert dj.read_cached(path, **quiet)[0] is third and len(calls) == 3


def test_the_cache_holds_one_file(tmp_path, monkeypatch):
    calls = counted(monkeypatch)
    one, two = saved(tmp_path), saved(tmp_path, "Other.lua")
    quiet = {"wait": 0, "sleep": lambda _: None}
    dj.read_cached(one, **quiet)
    dj.read_cached(two, **quiet)
    dj.read_cached(two, **quiet)
    assert len(calls) == 2
    dj.read_cached(one, **quiet)
    assert len(calls) == 3
    dj.clear_cache()
    dj.read_cached(one, **quiet)
    assert len(calls) == 4


def test_read_errors_pass_through_unchanged_and_are_not_remembered(tmp_path, monkeypatch):
    calls = counted(monkeypatch)
    quiet = {"wait": 0, "sleep": lambda _: None}
    path = tmp_path / "Account" / "000000000" / "SavedVariables" / "WoWCompanion.lua"
    with pytest.raises(SavedVariablesError, match="No SavedVariables file yet") as missing:
        dj.read_cached(path, **quiet)
    assert str(tmp_path) not in str(missing.value) and "000000000" not in str(missing.value)
    path = saved(tmp_path)
    path.write_text("WoWCompanionJournalDB = { broken", encoding="utf-8")
    for _ in range(2):
        with pytest.raises(SavedVariablesError, match="Unsupported SavedVariables content") as broken:
            dj.read_cached(path, **quiet)
        assert type(broken.value) is SavedVariablesError and str(tmp_path) not in str(broken.value)
    assert len(calls) == 3                                   # a failure is tried again every time
    path.write_bytes(FIXTURE.read_bytes())
    assert dj.read_cached(path, **quiet)[0].journal.instances[0].name == "Example Depths"

    dj.clear_cache()

    def rewrite(_):
        path.write_text("X = { 1 }", encoding="utf-8")
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
    with pytest.raises(SavedVariablesError, match="still writing"):
        dj.read_cached(path, wait=0, sleep=rewrite)


def test_a_file_that_changed_around_the_read_is_not_remembered(tmp_path, monkeypatch):
    path = saved(tmp_path)
    real = savedvars.read_stable
    calls = []

    def read_then_change(target, **kwargs):
        calls.append(1)
        result = real(target, **kwargs)
        if len(calls) == 1:
            stamp = path.stat()
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 9_000_000_000))
        return result
    monkeypatch.setattr(dj.savedvars, "read_stable", read_then_change)
    quiet = {"wait": 0, "sleep": lambda _: None}
    first, _ = dj.read_cached(path, **quiet)
    second, _ = dj.read_cached(path, **quiet)
    assert len(calls) == 2 and second is not first           # the first result described an older file
    assert dj.read_cached(path, **quiet)[0] is second and len(calls) == 2


def test_the_cache_is_safe_to_use_from_several_threads(tmp_path):
    path = saved(tmp_path)
    results, errors = [], []

    def read():
        try:
            for _ in range(20):
                results.append(dj.read_cached(path, wait=0, sleep=lambda _: None)[0])
        except Exception as error:    # collected so the main thread can fail the test
            errors.append(error)
    threads = [threading.Thread(target=read) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert errors == [] and len(results) == 120
    assert all(snap == results[0] for snap in results)
    assert dj.read_cached(path, wait=0, sleep=lambda _: None)[0] in results


def test_a_loaded_snapshot_cannot_be_reassigned_by_one_of_its_readers():
    snap = fixture_snapshot()
    with pytest.raises(AttributeError):
        snap.journal = None
    with pytest.raises(AttributeError):
        snap.journal.instances[0].name = "Changed"
    assert isinstance(snap.journal.instances, tuple) and isinstance(snap.journal.instances[0].encounters, tuple)
