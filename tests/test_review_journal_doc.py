"""The Dungeon Journal guide describes the IDs the export really saves.

The addon stores the journal's own instance and encounter IDs on every dungeon, raid and boss row
(see the full-export test in test_dungeon_journal_addon.py); it does not store the dungeon encounter
IDs used by combat logs, map IDs or ability spell IDs. The synthetic fixture is laid out the same way.
"""

import re
from pathlib import Path

from wow_helper import savedvars

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "DUNGEON_JOURNAL.md"
FIXTURE = ROOT / "tests" / "fixtures" / "savedvariables_dungeon_journal.lua"


def _prose():
    return re.sub(r"\s+", " ", DOC.read_text(encoding="utf-8"))


def test_the_guide_does_not_deny_saving_the_journals_own_encounter_ids():
    prose = _prose()
    assert "the journal's own encounter numbers" not in prose
    assert "It saves the journal's own instance and encounter IDs" in prose
    assert "not the dungeon encounter IDs used by combat logs, map IDs or ability spell IDs" in prose


def test_the_saved_rows_carry_journal_instance_and_encounter_ids():
    journal = savedvars.parse(FIXTURE.read_text(encoding="utf-8"))["WoWCompanionJournalDB"]
    instances = list(journal["instances"].values())       # the parser keeps Lua arrays as index-keyed dicts
    assert instances and all(isinstance(instance["id"], int) for instance in instances)
    encounters = [encounter for instance in instances for encounter in (instance.get("encounters") or {}).values()]
    assert encounters and all(isinstance(encounter["id"], int) for encounter in encounters)
