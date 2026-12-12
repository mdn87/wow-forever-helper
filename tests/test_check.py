"""The snapshot check that turns the first real /reload into a checklist result. Synthetic data only."""

import json
import re
from pathlib import Path

import pytest

from wow_helper import __main__ as cli
from wow_helper import check
from wow_helper import dungeon_journal
from wow_helper.savedvars import SavedVariablesError, parse

FIXTURES = Path(__file__).parent / "fixtures"
CURRENT = FIXTURES / "savedvariables_check.lua"      # addon 0.5.0, modern API, with a Dungeon Journal export
OLDER = FIXTURES / "savedvariables_quests.lua"       # a snapshot from before client info existed
ADDON = Path(__file__).resolve().parents[1] / "wow_addon" / "WoWCompanion"


def result(path=CURRENT, **kwargs):
    kwargs.setdefault("interfaces", [16001, 120001])
    kwargs.setdefault("now", 1030)
    return check.report(parse(path.read_text(encoding="utf-8")), 1000, **kwargs)


def by_name(report):
    return {c["check"]: c for c in report["checks"]}


def test_current_addon_on_a_modern_client_confirms_every_check():
    report = result()
    assert report["counts"] == {"confirmed": 15, "missing": 0, "mismatch": 0}
    checks = by_name(report)
    assert checks["client_build"]["detail"] == "client 1.60.1 build 99999, interface 16001"
    assert checks["toc_interface"]["detail"] == "the .toc lists interface 16001"
    assert checks["quest_log"]["detail"] == "2 quests saved, 1 collapsed headers"
    assert checks["objective_counts"]["detail"] == "2 of 3 objectives carry counts"
    assert checks["distance"]["detail"] == "distance reported for 1 of 2 quests"
    assert checks["completed_quests"]["detail"] == "2 completed quest IDs"
    assert checks["available_quests"]["detail"].startswith("0 quests listed for map 9001; the game may list only")
    assert checks["character_status"]["detail"] == "money, 1 gear slots, 12 of 40 bag slots free"
    assert checks["player"]["detail"] == "level 12 warrior"
    assert checks["display"]["detail"] == "interface scale 0.90, chat text size 14"
    assert checks["api_sources"]["detail"] == ("available from C_QuestLine, bags from C_Container, completed from C_QuestLog, "
                                               "distance from C_QuestLog, itemLevel from C_Item, journal from EJ, "
                                               "objectives from C_QuestLog")
    assert checks["dungeon_journal"]["detail"] == (
        "1 dungeons, 1 raids, 3 bosses, 4 ability sections, 3 loot rows (1 unnamed), 2 with details, "
        "5600 bytes estimated; sections from C_EncounterJournal, loot from C_EncounterJournal, loot filter cleared")
    assert [c["check"] for c in report["checks"]][-2:] == ["api_sources", "dungeon_journal"]
    assert report["client"] == {"version": "1.60.1", "build": "99999", "interface": 16001}
    assert report["warnings"] == []


def test_older_addon_snapshot_names_what_is_missing():
    report = result(OLDER)
    checks = by_name(report)
    assert {name for name, c in checks.items() if c["result"] == "missing"} == {
        "addon_version", "client_build", "toc_interface", "distance", "display", "api_sources", "dungeon_journal"}
    assert checks["addon_version"]["detail"] == "saved by an addon older than 0.5.0; run install-addon and /reload"
    assert checks["dungeon_journal"]["detail"] == "the snapshot records no Dungeon Journal source; needs addon 0.5.0 or newer"
    assert checks["toc_interface"]["detail"] == "unknown until the addon saves the client build"
    assert checks["objective_counts"]["result"] == "confirmed"  # the older fixture already carried counts
    assert report["counts"]["mismatch"] == 0


def test_interface_outside_the_toc_is_a_mismatch_with_the_fix_spelled_out():
    parsed = parse(CURRENT.read_text(encoding="utf-8"))
    parsed["WoWCompanionDB"]["client"]["interface"] = 11507
    parsed["WoWCompanionDB"]["addon"] = "0.3.9"
    parsed["WoWCompanionDB"]["schema"] = 2
    report = check.report(parsed, 1000, now=1030, interfaces=[16001, 120001])
    checks = by_name(report)
    assert checks["toc_interface"]["result"] == "mismatch"
    assert checks["toc_interface"]["detail"] == ("the client reports interface 11507 but the .toc lists 16001, 120001; "
                                                 "tick Load out of date AddOns, then update the .toc")
    assert checks["addon_version"]["detail"] == "addon 0.3.9 saved it; this helper ships 0.5.0; run install-addon and /reload"
    assert checks["schema"]["detail"] == "data version 2; this helper reads 1"
    assert report["counts"]["mismatch"] == 3


def test_empty_or_classic_shapes_do_not_crash():
    parsed = {"WoWCompanionDB": {"schema": 1, "api": "classic", "quests": [], "player": {}}}
    checks = by_name(check.report(parsed, 1000, now=1030, interfaces=[16001]))
    assert checks["quest_log"]["result"] == "missing"
    assert checks["objective_counts"]["detail"] == "no objectives saved; pick up a quest with a counter, then /reload"
    assert checks["completed_quests"]["result"] == "missing"
    assert checks["available_quests"]["result"] == "missing"
    assert checks["character_status"]["result"] == "missing"
    assert checks["player"]["result"] == "missing"
    with pytest.raises(SavedVariablesError):
        check.report(parse("Other = 1"), 1000, now=1030, interfaces=[16001])


def test_stale_snapshot_warns():
    report = result(now=1000 + 20 * 60)
    assert report["warnings"] == ["The snapshot is 20 minutes old; /reload in game and check again."]


def test_text_and_json_carry_no_zone_quest_title_or_path():
    report = result(flavor="_classic_beta_")
    text = check.as_text(report)
    lines = text.splitlines()
    assert lines[0] == "Snapshot check from just now (Classic Forever): 15 confirmed, 0 missing, 0 mismatched."
    assert lines[1] == "  confirmed  addon_version: addon 0.5.0 saved this snapshot"
    assert lines[-1].startswith("  confirmed  dungeon_journal: 1 dungeons, 1 raids, 3 bosses, ")
    assert len(lines) == 16
    for leak in ("Testvale", "Example", "Synthetic", "Otherfield", "\\", "/"):
        assert leak not in text and leak not in json.dumps(report)


def test_toc_version_and_interfaces_match_the_helper_and_the_addon():
    interfaces, version = check.toc_lines()
    assert interfaces == [16001, 120001]
    assert version == check.ADDON_VERSION
    lua = (ADDON / "WoWCompanion.lua").read_text(encoding="utf-8")
    assert re.search(r'^local ADDON_VERSION = "([^"]+)"', lua, re.M).group(1) == check.ADDON_VERSION


def test_cli_check_snapshot(capsys):
    assert cli.main(["check-snapshot", "--file", str(CURRENT)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "ok" and report["counts"]["confirmed"] == 15 and report["flavor"] is None
    assert cli.main(["check-snapshot", "--file", str(CURRENT), "--text"]) == 0
    assert capsys.readouterr().out.startswith("Snapshot check from ")
    assert cli.main(["check-snapshot", "--file", str(CURRENT), "--flavor", "_retail_"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "refused"


def snapshot(**changes):
    """The current fixture as a parsed snapshot, with top-level fields replaced or removed (None)."""
    parsed = parse(CURRENT.read_text(encoding="utf-8"))
    for key, value in changes.items():
        if value is None:
            parsed["WoWCompanionDB"].pop(key, None)
        else:
            parsed["WoWCompanionDB"][key] = value
    return parsed


def zero_reads(parsed):
    parsed["WoWCompanionDB"]["player"].update(xp=0, xpMax=0)
    parsed["WoWCompanionDB"]["character"]["money"] = 0
    return parsed


def test_money_and_experience_reading_zero_together_do_not_confirm_character_status():
    parsed = zero_reads(snapshot(addon="0.4.0", trigger=None))
    report = check.report(parsed, 1000, now=1030, interfaces=[16001, 120001])
    detail = by_name(report)["character_status"]
    assert detail["result"] == "missing"
    assert detail["detail"] == ("money and experience read zero together, which this client does at logout or reload; "
                                "run install-addon for the current addon and /reload")
    assert "unload_reads" not in by_name(report)


def test_event_snapshots_add_no_unload_check_and_trust_their_zeros():
    plain = result()
    assert len(plain["checks"]) == 15 and "unload_reads" not in by_name(plain)
    parsed = zero_reads(snapshot(trigger="event"))
    report = check.report(parsed, 1000, now=1030, interfaces=[16001, 120001])
    assert by_name(report)["character_status"]["result"] == "confirmed" and "unload_reads" not in by_name(report)


def test_an_unload_save_records_whether_the_client_read_zeros():
    normal = check.report(snapshot(trigger="unload"), 1000, now=1030, interfaces=[16001, 120001])
    assert by_name(normal)["unload_reads"] == {"check": "unload_reads", "result": "confirmed",
                                               "detail": "money and experience read normally while the addon saved at unload"}
    kept = check.report(snapshot(trigger="unload", zeroedReads=True, keptEarlier=True), 1000, now=1030, interfaces=[16001, 120001])
    assert by_name(kept)["unload_reads"]["result"] == "mismatch"
    assert by_name(kept)["unload_reads"]["detail"] == ("the client read zero money and experience while the addon saved at unload; "
                                                       "the addon kept the earlier values")
    assert by_name(kept)["character_status"]["result"] == "confirmed" and kept["counts"]["mismatch"] == 1
    cleared = snapshot(trigger="unload", zeroedReads=True, keptEarlier=False)
    del cleared["WoWCompanionDB"]["character"]["money"]
    report = check.report(cleared, 1000, now=1030, interfaces=[16001, 120001])
    assert by_name(report)["unload_reads"]["detail"].endswith("the addon had no earlier values and left them unknown")
    assert by_name(report)["character_status"]["result"] == "missing"


def test_the_addon_keeps_earlier_reads_when_the_unload_save_reads_zero():
    lua = (ADDON / "WoWCompanion.lua").read_text(encoding="utf-8")
    handler = lua[lua.index('event == "PLAYER_LOGOUT"'):]
    assert handler.index('snapshot("unload")') < handler.index("keepEarlierReads(") < handler.index("WoWCompanionDB = last")
    assert "zeroedReads" in lua and "keptEarlier" in lua and "savedThisSession" in lua


# ---------------------------------------------------------------- the Dungeon Journal check

def journal(**changes):
    """The current fixture with its Dungeon Journal table changed: a value replaces a field, None removes it."""
    parsed = parse(CURRENT.read_text(encoding="utf-8"))
    for key, value in changes.items():
        if value is None:
            parsed[dungeon_journal.VARIABLE].pop(key, None)
        else:
            parsed[dungeon_journal.VARIABLE][key] = value
    return parsed


def journal_line(parsed):
    found = by_name(check.report(parsed, 1000, now=1030, interfaces=[16001, 120001]))["dungeon_journal"]
    return found["result"], found["detail"]


COUNTS = ("1 dungeons, 1 raids, 3 bosses, 4 ability sections, 3 loot rows (1 unnamed), {detailed} with details, "
          "5600 bytes estimated; sections from C_EncounterJournal, loot from C_EncounterJournal, loot filter {filter}")


def index_only(parsed, name):
    """Make one saved instance index-only, as a size-limit or failed export leaves it."""
    for instance in parsed[dungeon_journal.VARIABLE]["instances"].values():
        if instance["name"] == name:
            instance["detail"] = False
    return parsed


def test_a_partial_export_is_confirmed_with_its_stop_failure_and_restore_notes():
    stopped = index_only(journal(status="partial", stopped="budget"), "Example Citadel")
    assert journal_line(stopped) == ("confirmed", (
        "1 dungeons, 1 raids, 3 bosses, 3 ability sections, 2 loot rows (1 unnamed), 1 with details, 5600 bytes estimated; "
        "sections from C_EncounterJournal, loot from C_EncounterJournal, loot filter cleared; stopped: budget"))
    failed = index_only(journal(status="partial", stopped="error", errorPhase="sections", restoreFailed=True),
                        "Example Citadel")
    for instance in failed[dungeon_journal.VARIABLE]["instances"].values():
        if instance["name"] == "Example Citadel":
            instance["failed"] = True
    result, detail = journal_line(failed)
    assert result == "confirmed"
    assert detail.endswith("loot filter cleared; stopped: error; 1 failed in sections; restore failed")
    # An error while listing marks no instance, but the phase still shows where it happened.
    listing = journal(status="partial", stopped="error", errorPhase="tiers")
    assert journal_line(listing)[1].endswith("loot filter cleared; stopped: error; 0 failed in tiers")


def test_the_journal_line_names_the_loot_filter_state_and_a_kind_the_game_turned_off():
    parsed = journal(skipped={"raids": True})
    parsed[dungeon_journal.VARIABLE]["sources"]["lootFilter"] = "player"
    parsed[dungeon_journal.VARIABLE]["sources"]["sections"] = "none"
    result, detail = journal_line(parsed)
    assert result == "confirmed"
    assert detail == ("1 dungeons, 1 raids, 3 bosses, 4 ability sections, 3 loot rows (1 unnamed), 2 with details, "
                      "5600 bytes estimated; sections from none, loot from C_EncounterJournal, loot filter player; "
                      "raids turned off by a game rule")


def test_a_journal_saved_for_another_client_build_is_a_mismatch():
    parsed = journal(client={"version": "1.60.0", "build": "88888", "interface": 16001})
    assert journal_line(parsed) == ("mismatch", "saved for another client build; run the export again in game, then reload")
    report = check.report(parsed, 1000, now=1030, interfaces=[16001, 120001])
    assert report["counts"] == {"confirmed": 14, "missing": 0, "mismatch": 1}


def without_journal(source="EJ"):
    parsed = parse(CURRENT.read_text(encoding="utf-8"))
    del parsed[dungeon_journal.VARIABLE]
    if source is None:
        del parsed["WoWCompanionDB"]["sources"]["journal"]
    else:
        parsed["WoWCompanionDB"]["sources"]["journal"] = source
    return parsed


NO_ROWS = {"instances": {}, "counts": None, "tiers": None}


@pytest.mark.parametrize("parsed, detail", [
    (without_journal(None), "the snapshot records no Dungeon Journal source; needs addon 0.5.0 or newer"),
    (without_journal("EJ"), "no export is saved for this client build; run the export in game, then reload"),
    (without_journal("none"), "this client has no Encounter Journal functions for addons"),
    (journal(status="no_api", **NO_ROWS), "no export is saved for this client build; run the export in game, then reload"),
    (journal(status="disabled", **NO_ROWS), "the game has its Dungeon Journal turned off"),
    (journal(status="empty", **NO_ROWS),
     "the Encounter Journal returned no dungeons or raids; run the export once more in game, then reload"),
    (journal(status="disabled", client={"build": "88888"}, **NO_ROWS),
     "no export is saved for this client build; run the export in game, then reload"),
    (journal(schema=2), "saved in a data version this helper does not read; update the helper"),
    (journal(status="partial", stopped="error", errorPhase="instances", **NO_ROWS),
     "the last export saved no dungeons or raids; stopped: error; failed in instances; "
     "run the export again in game, then reload"),
    (journal(status="partial", stopped="combat", restoreFailed=True, **NO_ROWS),
     "the last export saved no dungeons or raids; stopped: combat; restore failed; "
     "run the export again in game, then reload"),
    (journal(status="ok", **NO_ROWS),
     "the last export saved no dungeons or raids; run the export again in game, then reload"),
])
def test_a_missing_or_unsupported_journal_says_why(parsed, detail):
    assert journal_line(parsed) == ("missing", detail)


def test_a_client_without_the_journal_that_saved_so_is_reported_as_unsupported():
    parsed = journal(status="no_api", **NO_ROWS)
    parsed["WoWCompanionDB"]["sources"]["journal"] = "none"
    assert journal_line(parsed) == ("missing", "this client has no Encounter Journal functions for addons")


def test_no_journal_line_carries_a_command_a_path_or_game_text():
    odd = journal(status="partial", stopped="Example Stop", errorPhase="C:\\Synthetic", restoreFailed=True)
    odd[dungeon_journal.VARIABLE]["sources"] = {"sections": "Example Depths/x", "loot": "a\\b", "lootFilter": "/wdj"}
    lines = [journal_line(parsed)[1] for parsed in (
        odd, journal(), journal(schema=2), journal(status="disabled", **NO_ROWS), journal(status="empty", **NO_ROWS),
        journal(status="partial", stopped="error", errorPhase="tiers", **NO_ROWS), journal(client={"build": "88888"}),
        without_journal(None), without_journal("EJ"), without_journal("none"), journal(instances="odd", counts=7),
        {"WoWCompanionDB": {"schema": 1}, dungeon_journal.VARIABLE: {1: "odd"}})]
    for line in lines:
        for leak in ("/", "\\", "Example", "Synthetic", "Test", "Sample", "Mock", "wdj"):
            assert leak not in line, line
    # Values this app has no word for are shown as unknown or none, never as the text the file held.
    assert lines[0].endswith("sections from none, loot from none, loot filter none; stopped: unknown; "
                             "0 failed in unknown; restore failed")
