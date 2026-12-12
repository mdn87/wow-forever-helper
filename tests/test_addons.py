"""Addon inventory, planning and the bounded addon-list write.

Everything here is synthetic: account 000000000, realm ExampleRealm, character Testchar,
made-up addon folders, and trees built under tmp_path. No real install is read.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import random
import re
import stat

import pytest

from wow_helper import addons

FIXTURE = Path(__file__).parent / "fixtures" / "addon_toc_example.toc"
FLAVOR = "_forever_"
PRIVATE = ("000000000", "ExampleRealm", "Testchar")
KEY = "0123456789abcdef"
START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
BACKUP_NAME = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{8}\.txt")


def toc(title="", interface="16001", deps="", optional="", version="1.0"):
    lines = []
    if interface:
        lines.append(f"## Interface: {interface}")
    if title:
        lines.append(f"## Title: {title}")
    if version:
        lines.append(f"## Version: {version}")
    if deps:
        lines.append(f"## Dependencies: {deps}")
    if optional:
        lines.append(f"## OptionalDeps: {optional}")
    return ("\r\n".join(lines) + "\r\nCore.lua\r\n").encode("utf-8")


ADDONS = {
    "ExampleAddon": toc("Example Addon", deps="ExampleLib, Blizzard_ExampleUI", optional="ExampleFresh"),
    "ExampleLib": toc("Example Lib"),
    "ExampleOld": toc("Example Old", interface="11507"),
    "ExampleLoose": None,
    "ExampleFresh": toc("Example Fresh", version="2.5"),
    "WoWCompanion": toc("WoW Companion", interface="16001, 120001"),
}
STATE = (b"Blizzard_ExampleUI: enabled\r\n"
         b"ExampleAddon: enabled\r\n"
         b"this line is not an addon entry\r\n"
         b"ExampleLib: disabled\r\n"
         b"Caf\xe9\xff Addon: enabled\r\n"
         b"ExampleOld: enabled\r\n"
         b"ExampleGone: enabled\r\n"
         b"WoWCompanion: enabled\r\n")


def closed():
    return "closed"


def install(tmp_path, addon_map=None, state=STATE, *, flavor=FLAVOR, account="000000000",
            realm="ExampleRealm", name="Testchar", root=None):
    root = root or tmp_path / "Games" / "Example Game"
    base = root / flavor
    (base / "Interface" / "AddOns").mkdir(parents=True, exist_ok=True)
    for folder, data in (addon_map or {}).items():
        target = base / "Interface" / "AddOns" / folder
        target.mkdir(exist_ok=True)
        if data is not None:
            (target / f"{folder}.toc").write_bytes(data)
    person = base / "WTF" / "Account" / account / realm / name
    person.mkdir(parents=True, exist_ok=True)
    if state is not None:
        (person / "AddOns.txt").write_bytes(state)
    return root


def world(tmp_path, addon_map=ADDONS, state=STATE):
    root = install(tmp_path, addon_map, state)
    return addons.scan([root], FLAVOR), addons.characters([root], FLAVOR)[0]


def read(character):
    return addons.read_state(character, wait=0)


def planned(character, wanted, inventory=None, **options):
    return addons.plan(character, read(character), wanted, inventory=inventory, **options)


def backups(tmp_path):
    return tmp_path / "runtime" / "addons" / "backups"


def folder_names(path):
    return sorted(entry.name for entry in path.iterdir())


def is_private_free(text, tmp_path):
    return str(tmp_path) not in text and tmp_path.name not in text and not any(word in text for word in PRIVATE)


def somebody(key=KEY):
    return addons.Character(key, "ExampleRealm", "Testchar", 1, Path("nowhere") / "AddOns.txt", True)


def link_or_skip(link, target, *, is_dir=False, junction=False):
    """A symbolic link, or for a folder on Windows a junction, which needs no privilege."""
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        if not (junction and is_dir and os.name == "nt"):
            pytest.skip("symbolic links are not available here")
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


# ---- text ----

def test_clean_title_strips_game_codes_and_control_characters():
    assert addons.clean_title("|cff33ccffExample|r Addon") == "Example Addon"
    assert addons.clean_title("|TInterface/Icons/ExampleIcon:16|t Example |A:example-atlas:16:16|a") == "Example"
    assert addons.clean_title("One|nTwo") == "One Two"
    assert addons.clean_title("A || B") == "A | B"
    assert addons.clean_title("|cnEXAMPLE_COLOR:Named|r colour") == "Named colour"
    assert addons.clean_title("Bell\x07 and\ttab\r\n" + chr(0x200B) + "end") == "Bell and tab end"
    assert addons.clean_title("  spaced   out  ") == "spaced out"
    assert len(addons.clean_title("x" * 200)) == addons.TITLE_MAX == 80
    assert addons.clean_title("|cff000000|r", "ExampleFolder") == "ExampleFolder"
    assert addons.clean_title(None, "ExampleFolder") == "ExampleFolder"
    assert addons.clean_title("") == ""


def test_the_fixture_is_labelled_synthetic_and_parses():
    data = FIXTURE.read_bytes()
    assert data.startswith(b"# SYNTHETIC FIXTURE: hand-written")
    info = addons.parse_toc(data)
    assert info.title == "Example Addon"
    assert info.notes == "A made-up addon used only by the tests. Second line of notes."
    assert info.version == "1.2.3"
    assert info.author == "Example Author"
    assert info.interfaces == (11507, 16001, 120001)
    assert info.required == ("ExampleLib", "ExampleCore", "ExampleBase")
    assert info.optional == ("ExampleExtra", "ExampleOther")
    assert info.load_on_demand is True
    assert info.saved_variables == ("ExampleAddonDB", "ExampleAddonSettings", "ExampleAddonCharDB")


def test_a_byte_order_mark_does_not_hide_the_first_header():
    plain = b"## Title: Bom Addon\r\n## Interface: 16001\r\n"
    assert addons.parse_toc(b"\xef\xbb\xbf" + plain) == addons.parse_toc(plain)
    assert addons.parse_toc(b"\xef\xbb\xbf" + plain).title == "Bom Addon"


def test_toc_parsing_is_tolerant():
    info = addons.parse_toc(b"##TITLE:Loud\n##interface:16001 , 11507\n## Deps: One\n## RequiredDeps: Two, one\n"
                            b"## Dependencies: Three\n## OptionalDependencies: Four\n## LoadOnDemand: 0\n"
                            b"## Notes: caf\xe9 \xff\n# ## Title: commented out\nTitle: not a header\n")
    assert info.title == "Loud" and info.interfaces == (16001, 11507)
    assert info.required == ("One", "Two", "Three") and info.optional == ("Four",)
    assert info.load_on_demand is False and info.notes.startswith("caf")
    empty = addons.parse_toc(b"")
    assert empty == addons.TocInfo() and empty.interfaces == () and empty.title == ""
    assert addons.parse_toc(b"\x00\xff\xfe garbage \r\r\n ## : nothing").title == ""
    padded = b"\n" * addons.TOC_MAX_BYTES + b"## Title: Too Far\n"
    assert addons.parse_toc(padded).title == ""
    bad_deps = addons.parse_toc(b"## Dependencies: Good, bad:name, ../up, , " + b"x" * 200 + b"\n")
    assert bad_deps.required == ("Good",)


# ---- picking a .toc and scanning ----

def addon_folder(tmp_path, files, name="ExampleAddon"):
    folder = tmp_path / name
    folder.mkdir()
    for file_name, data in files.items():
        (folder / file_name).write_bytes(data)
    return folder


def test_the_suffixed_toc_is_preferred(tmp_path):
    folder = addon_folder(tmp_path, {"ExampleAddon.toc": toc("Plain"),
                                     "examplEaddon_forever.TOC": toc("Suffixed", interface="11507")})
    assert addons.pick_toc(folder, FLAVOR).name == "examplEaddon_forever.TOC"
    assert addons.pick_toc(folder, "_classic_beta_").name == "examplEaddon_forever.TOC"
    assert addons.pick_toc(folder, "_retail_").name == "ExampleAddon.toc"


def test_a_toc_listing_the_client_number_beats_the_plain_one(tmp_path):
    folder = addon_folder(tmp_path, {"ExampleAddon.toc": toc("Plain", interface="11507"),
                                     "ExampleAddon_Other.toc": toc("Other", interface="16001")})
    assert addons.pick_toc(folder, FLAVOR).name == "ExampleAddon_Other.toc"
    assert addons.pick_toc(folder, "_retail_").name == "ExampleAddon.toc"


def test_the_plain_toc_is_the_fallback_and_none_is_none(tmp_path):
    plain = addon_folder(tmp_path, {"ExampleAddon.toc": toc("Plain", interface="11507"),
                                    "Unrelated.toc": toc("Unrelated", interface="11507")})
    assert addons.pick_toc(plain, FLAVOR).name == "ExampleAddon.toc"
    stray = addon_folder(tmp_path, {"Unrelated.toc": toc("Unrelated", interface="11507"),
                                    "Core.lua": b"-- nothing"}, name="ExampleStray")
    assert addons.pick_toc(stray, FLAVOR) is None
    assert addons.pick_toc(tmp_path / "missing", FLAVOR) is None


def test_an_oversize_toc_is_skipped(tmp_path):
    big = toc("Big") + b"#" * addons.TOC_MAX_BYTES
    folder = addon_folder(tmp_path, {"ExampleAddon_Forever.toc": big, "ExampleAddon.toc": toc("Plain")})
    assert addons.pick_toc(folder, FLAVOR).name == "ExampleAddon.toc"


def test_a_linked_toc_is_skipped(tmp_path):
    outside = tmp_path / "outside.toc"
    outside.write_bytes(toc("Outside"))
    folder = addon_folder(tmp_path, {"ExampleAddon.toc": toc("Plain")})
    link_or_skip(folder / "ExampleAddon_Forever.toc", outside)
    assert addons.pick_toc(folder, FLAVOR).name == "ExampleAddon.toc"


def test_scan_lists_addons_with_kind_and_compatibility(tmp_path):
    extra = dict(ADDONS, ExampleNew=toc("Example New", interface="170000"),
                 ExampleBare=toc("Example Bare", interface=""), Blizzard_ExampleUI=toc("Built in"))
    root = install(tmp_path, extra)
    (root / FLAVOR / "Interface" / "AddOns" / "notes.txt").write_bytes(b"not a folder")
    (root / FLAVOR / "Interface" / "AddOns" / ".hidden").mkdir()
    inventory = addons.scan([root], FLAVOR)
    assert inventory.found and inventory.flavor == FLAVOR
    assert [addon.folder for addon in inventory.addons] == [
        "ExampleAddon", "ExampleBare", "ExampleFresh", "ExampleLib", "ExampleLoose", "ExampleNew",
        "ExampleOld", "WoWCompanion"]
    assert {addon.folder: addon.compat for addon in inventory.addons} == {
        "ExampleAddon": "ok", "ExampleBare": "unknown", "ExampleFresh": "ok", "ExampleLib": "ok",
        "ExampleLoose": "unknown", "ExampleNew": "newer", "ExampleOld": "older", "WoWCompanion": "ok"}
    assert inventory.get("wowcompanion").kind == "companion"
    assert inventory.get("EXAMPLELOOSE").kind == "no_toc" and inventory.get("ExampleLoose").toc is None
    assert inventory.get("ExampleLoose").title == "ExampleLoose"
    assert inventory.get("ExampleAddon").kind == "addon" and inventory.get("ExampleAddon").title == "Example Addon"
    assert inventory.get("ExampleAddon").toc.required == ("ExampleLib", "Blizzard_ExampleUI")
    assert inventory.get("Blizzard_ExampleUI") is None and inventory.get("missing") is None
    assert inventory.get(None) is None
    assert set(addons.OWN) == {"WoWCompanion", "WoWCompanionProbe"}


def test_compatibility_is_unknown_for_an_edition_without_a_known_client_number(tmp_path):
    root = install(tmp_path, ADDONS, flavor="_retail_")
    inventory = addons.scan([root], "_retail_")
    assert inventory.found and {addon.compat for addon in inventory.addons} == {"unknown"}
    assert addons.CLIENT_INTERFACE == {"_forever_": 16001, "_classic_beta_": 16001}


def test_scan_uses_the_first_install_and_reports_a_missing_one(tmp_path):
    first = install(tmp_path, {"ExampleFirst": toc("First")}, root=tmp_path / "one")
    second = install(tmp_path, {"ExampleSecond": toc("Second")}, root=tmp_path / "two")
    assert [addon.folder for addon in addons.scan([first, second], FLAVOR).addons] == ["ExampleFirst"]
    assert [addon.folder for addon in addons.scan([tmp_path / "none", second], FLAVOR).addons] == ["ExampleSecond"]
    for roots, flavor in (([], FLAVOR), ([tmp_path / "none"], FLAVOR), ([first], "_retail_"),
                          ([first], "../" + FLAVOR), ([first], None), (None, FLAVOR)):
        empty = addons.scan(roots, flavor)
        assert empty.addons == () and empty.found is False
        assert addons.characters(roots, flavor) == ()


def test_a_linked_addon_folder_is_skipped(tmp_path):
    root = install(tmp_path, {"ExampleAddon": toc("Example Addon")})
    outside = tmp_path / "elsewhere" / "ExampleLinked"
    outside.mkdir(parents=True)
    (outside / "ExampleLinked.toc").write_bytes(toc("Linked"))
    link_or_skip(root / FLAVOR / "Interface" / "AddOns" / "ExampleLinked", outside, is_dir=True)
    assert [addon.folder for addon in addons.scan([root], FLAVOR).addons] == ["ExampleAddon"]


# ---- characters ----

def test_characters_are_listed_without_account_names(tmp_path):
    root = install(tmp_path, ADDONS)
    install(tmp_path, state=None, name="Otherchar")
    install(tmp_path, state=b"ExampleAddon: disabled\r\n", account="EXAMPLE2", realm="OtherRealm", name="Thirdchar")
    account = root / FLAVOR / "WTF" / "Account" / "000000000"
    (account / "SavedVariables" / "NotACharacter").mkdir(parents=True)
    (account / "ExampleRealm" / "macros-cache.txt").write_bytes(b"not a character")
    found = addons.characters([root], FLAVOR)
    assert [(item.realm, item.name, item.account_index, item.has_state) for item in found] == [
        ("ExampleRealm", "Otherchar", 1, False), ("ExampleRealm", "Testchar", 1, True),
        ("OtherRealm", "Thirdchar", 2, True)]
    assert all(re.fullmatch(r"[0-9a-f]{16}", item.key) for item in found)
    assert len({item.key for item in found}) == 3
    assert [item.key for item in addons.characters([root], FLAVOR)] == [item.key for item in found]
    assert all(item.path.name == "AddOns.txt" for item in found)
    shown = repr(found)
    assert str(tmp_path) not in shown and "000000000" not in shown and "EXAMPLE2" not in shown
    other = install(tmp_path, flavor="_classic_beta_")
    assert addons.characters([other], "_classic_beta_")[0].key not in {item.key for item in found}


def test_a_linked_character_folder_is_not_listed(tmp_path):
    root = install(tmp_path, ADDONS)
    outside = tmp_path / "elsewhere" / "Linkedchar"
    outside.mkdir(parents=True)
    (outside / "AddOns.txt").write_bytes(STATE)
    realm = root / FLAVOR / "WTF" / "Account" / "000000000" / "ExampleRealm"
    link_or_skip(realm / "Linkedchar", outside, is_dir=True, junction=True)
    assert [item.name for item in addons.characters([root], FLAVOR)] == ["Testchar"]


# ---- reading the addon list ----

def test_parse_state_keeps_every_byte_and_marks_only_real_entries():
    state = addons.parse_state(STATE + b"Trailing: disabled  \t\r\nNoSpace:enabled\r\nLoud: Enabled\r\n"
                                       b"Two: parts: enabled\r\n: enabled\r\n lead: enabled\r\nUnix: enabled\n"
                                       b"NoEnd: disabled")
    assert b"".join(line.raw for line in state.lines) == STATE + (
        b"Trailing: disabled  \t\r\nNoSpace:enabled\r\nLoud: Enabled\r\nTwo: parts: enabled\r\n: enabled\r\n"
        b" lead: enabled\r\nUnix: enabled\nNoEnd: disabled")
    listed = [(line.folder, line.value) for line in state.lines if line.folder is not None]
    assert listed == [("Blizzard_ExampleUI", "enabled"), ("ExampleAddon", "enabled"), ("ExampleLib", "disabled"),
                      ("Caf\xe9\xff Addon", "enabled"), ("ExampleOld", "enabled"), ("ExampleGone", "enabled"),
                      ("WoWCompanion", "enabled"), ("Trailing", "disabled"), ("Unix", "enabled"),
                      ("NoEnd", "disabled")]
    assert state.fingerprint[1:] == (len(b"".join(line.raw for line in state.lines)),
                                     hashlib.sha256(b"".join(line.raw for line in state.lines)).hexdigest())
    assert addons.parse_state(b"").lines == ()
    utf8 = addons.parse_state("Caf\xe9Addon: enabled\r\n".encode("utf-8"))
    assert utf8.lines[0].folder == "Caf\xe9Addon"


def test_unlisted_is_a_third_state():
    state = addons.parse_state(STATE + b"Twice: enabled\r\ntwice: disabled\r\n")
    assert addons.state_of(state, "ExampleAddon") == "enabled"
    assert addons.state_of(state, "examplelib") == "disabled"
    assert addons.state_of(state, "ExampleFresh") == "unlisted"
    assert addons.state_of(state, "Twice") == "disabled"
    assert addons.state_of(None, "ExampleAddon") == "unlisted"
    assert addons.state_of(state, None) == "unlisted"
    assert addons.effective_state(state, "ExampleFresh") == "unlisted"
    assert addons.effective_state(state, "ExampleFresh", {"examplefresh": True}) == "enabled"
    assert addons.effective_state(state, "ExampleAddon", {"ExampleAddon": False}) == "disabled"
    assert addons.STATE_LABELS["unlisted"] == "not set"


def test_read_state_returns_lines_and_a_fingerprint(tmp_path):
    _, character = world(tmp_path)
    state = read(character)
    status = os.stat(character.path)
    assert state.fingerprint == (status.st_mtime_ns, len(STATE), hashlib.sha256(STATE).hexdigest())
    assert b"".join(line.raw for line in state.lines) == STATE
    waits = []
    assert addons.read_state(character, sleep=waits.append).fingerprint == state.fingerprint
    assert waits == [0.3]


def test_read_state_refuses_a_missing_growing_or_oversize_file(tmp_path):
    root = install(tmp_path, ADDONS, state=None)
    character = addons.characters([root], FLAVOR)[0]
    assert character.has_state is False
    with pytest.raises(addons.NoStateFile, match="no addon list yet"):
        read(character)
    character.path.write_bytes(STATE)
    with pytest.raises(addons.ReadFailed, match="still writing"):
        addons.read_state(character, wait=0.3, sleep=lambda _: character.path.write_bytes(STATE + b"More: enabled\r\n"))
    with pytest.raises(addons.NoStateFile):
        addons.read_state(character, wait=0.3, sleep=lambda _: character.path.unlink())
    character.path.write_bytes(b"x" * (addons.STATE_MAX_BYTES + 1))
    with pytest.raises(addons.ReadFailed, match="too large"):
        read(character)
    character.path.unlink()
    character.path.mkdir()
    with pytest.raises(addons.ReadFailed):
        read(character)


def test_read_state_refuses_a_linked_file(tmp_path):
    root = install(tmp_path, ADDONS, state=None)
    character = addons.characters([root], FLAVOR)[0]
    outside = tmp_path / "outside.txt"
    outside.write_bytes(STATE)
    link_or_skip(character.path, outside)
    assert addons.characters([root], FLAVOR)[0].has_state is False
    with pytest.raises(addons.ReadFailed):
        read(character)


# ---- planning ----

def test_plan_holds_only_what_was_asked_and_drops_no_ops():
    state = addons.parse_state(STATE)
    plan = addons.plan(somebody(), state, {"ExampleAddon": True, "examplelib": True, "ExampleOld": False,
                                         "ExampleFresh": False, "ExampleGone": True})
    assert plan.character_key == KEY and plan.fingerprint == state.fingerprint and plan.notes == ()
    assert plan.changes == (
        addons.Change("ExampleFresh", "unlisted", "disabled", "you"),
        addons.Change("ExampleLib", "disabled", "enabled", "you"),
        addons.Change("ExampleOld", "enabled", "disabled", "you"))
    assert addons.plan(somebody(), state, {}).changes == ()
    assert addons.plan(somebody(), state, None).changes == ()


def test_plan_refuses_names_that_cannot_be_written():
    state = addons.parse_state(STATE)
    for wanted in ({"": True}, {"Bad:Name": True}, {"Line\nBreak": True}, {"../Up": True}, {" Padded": True},
                   {"Dots.": True}, {7: True}, {"ExampleAddon": "yes"}, {"ExampleAddon": 1}):
        with pytest.raises(addons.AddonsError, match="not valid"):
            addons.plan(somebody(), state, wanted)
    with pytest.raises(addons.NoStateFile):
        addons.plan(somebody(), None, {"ExampleAddon": False})
    left = addons.plan(somebody(), state, {"Blizzard_ExampleUI": False, "blizzard_other": True})
    assert left.changes == () and left.notes == ("Blizzard addons are left as they are.",)


def test_an_unlisted_addon_is_planned_only_when_asked_for(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    assert [item.folder for item in plan.changes] == ["ExampleOld"]
    assert b"ExampleFresh" not in addons.render(read(character), plan)
    asked = planned(character, {"examplefresh": True}, inventory)
    assert asked.changes == (addons.Change("ExampleFresh", "unlisted", "enabled", "you"),)
    assert addons.render(read(character), asked) == STATE + b"ExampleFresh: enabled\r\n"
    absent = planned(character, {"ExampleNowhere": True, "ExampleGone": False}, inventory)
    assert [item.folder for item in absent.changes] == ["ExampleGone"]
    assert absent.notes == ("ExampleNowhere is not installed and not in the list, so it was left out.",)


def cycle(tmp_path, state):
    return world(tmp_path, {"ExampleA": toc("Example A", deps="ExampleB"),
                            "ExampleB": toc("Example B", deps="ExampleA, ExampleC"),
                            "ExampleC": toc("Example C", deps="ExampleMissing", optional="ExampleD"),
                            "ExampleD": toc("Example D")}, state)


def test_required_addons_are_added_once_through_a_cycle(tmp_path):
    inventory, character = cycle(tmp_path, b"ExampleA: disabled\r\nExampleB: disabled\r\n")
    plan = planned(character, {"ExampleA": True}, inventory)
    assert plan.changes == (
        addons.Change("ExampleA", "disabled", "enabled", "you"),
        addons.Change("ExampleB", "disabled", "enabled", "dependency", "ExampleA"),
        addons.Change("ExampleC", "unlisted", "enabled", "dependency", "ExampleB"))
    assert plan.notes == ("Example C needs ExampleMissing, which is not installed.",)
    assert "ExampleD" not in [item.folder for item in plan.changes]


def test_requirements_are_followed_through_an_enabled_addon(tmp_path):
    inventory, character = cycle(tmp_path, b"ExampleA: disabled\r\nexampleb: enabled\r\nExampleC: disabled\r\n")
    plan = planned(character, {"ExampleA": True}, inventory)
    assert plan.changes == (
        addons.Change("ExampleA", "disabled", "enabled", "you"),
        addons.Change("ExampleC", "disabled", "enabled", "dependency", "ExampleB"))


def test_without_include_deps_requirements_are_only_noted(tmp_path):
    inventory, character = cycle(tmp_path, b"ExampleA: disabled\r\nExampleB: disabled\r\n")
    plan = planned(character, {"ExampleA": True}, inventory, include_deps=False)
    assert plan.changes == (addons.Change("ExampleA", "disabled", "enabled", "you"),)
    assert plan.notes == ("Example A needs Example B, which is disabled.",)
    unset = cycle(tmp_path / "unset", b"ExampleA: disabled\r\nExampleB: enabled\r\n")
    plan = planned(unset[1], {"ExampleA": True}, unset[0], include_deps=False)
    assert [item.folder for item in plan.changes] == ["ExampleA"]
    assert plan.notes == ("Example B needs Example C, which is not set.",)
    bare = planned(character, {"ExampleA": True})
    assert bare.changes == (addons.Change("ExampleA", "disabled", "enabled", "you"),) and bare.notes == ()


def test_an_explicit_choice_beats_a_requirement(tmp_path):
    inventory, character = cycle(tmp_path, b"ExampleA: disabled\r\nExampleB: enabled\r\nExampleC: enabled\r\n")
    plan = planned(character, {"ExampleA": True, "ExampleB": False}, inventory)
    assert plan.changes == (
        addons.Change("ExampleA", "disabled", "enabled", "you"),
        addons.Change("ExampleB", "enabled", "disabled", "you"))
    assert plan.notes == ("Example A needs Example B, which you are turning off.",)


def test_disabling_notes_enabled_dependents(tmp_path):
    inventory, character = world(tmp_path, ADDONS, STATE.replace(b"ExampleLib: disabled", b"ExampleLib: enabled"))
    plan = planned(character, {"ExampleLib": False}, inventory)
    assert plan.changes == (addons.Change("ExampleLib", "enabled", "disabled", "you"),)
    assert plan.notes == ("Example Addon needs Example Lib and stays enabled.",)
    both = planned(character, {"ExampleLib": False, "ExampleAddon": False}, inventory)
    assert len(both.changes) == 2 and both.notes == ()


def test_a_very_deep_chain_stops_with_a_note(tmp_path):
    chain = {f"Example{index:02d}": toc(f"Example {index:02d}", deps=f"Example{index + 1:02d}") for index in range(24)}
    chain["Example24"] = toc("Example 24")
    inventory, character = world(tmp_path, chain, b"Example00: disabled\r\n")
    plan = planned(character, {"Example00": True}, inventory)
    folders = [item.folder for item in plan.changes]
    assert folders[0] == "Example00" and "Example24" not in folders
    assert len(folders) <= addons.DEPTH_MAX + 2
    assert plan.notes == ("Some required addons are nested too deeply to follow.",)


# ---- rendering ----

def test_render_changes_only_planned_lines_byte_for_byte():
    state = addons.parse_state(STATE)
    plan = addons.plan(somebody(), state, {"examplelib": True, "ExampleOld": False, "ExampleFresh": True})
    assert addons.render(state, plan) == (
        b"Blizzard_ExampleUI: enabled\r\n"
        b"ExampleAddon: enabled\r\n"
        b"this line is not an addon entry\r\n"
        b"ExampleLib: enabled\r\n"
        b"Caf\xe9\xff Addon: enabled\r\n"
        b"ExampleOld: disabled\r\n"
        b"ExampleGone: enabled\r\n"
        b"WoWCompanion: enabled\r\n"
        b"ExampleFresh: enabled\r\n")


def test_render_keeps_spelling_line_endings_and_odd_bytes():
    data = (b"exampleADDON: enabled   \n"
            b"Caf\xe9 Addon: enabled\r\n"
            b"\xff\xfe\x00 binary junk\r\n"
            b"\r\n"
            b"Twice: enabled\r"
            b"twice: disabled\r\n"
            b"Last: disabled")
    state = addons.parse_state(data)
    plan = addons.plan(somebody(), state, {"ExampleAddon": False, "Caf\xe9 Addon": False, "TWICE": True,
                                         "last": True, "New One": False})
    assert addons.render(state, plan) == (
        b"exampleADDON: disabled\n"
        b"Caf\xe9 Addon: disabled\r\n"
        b"\xff\xfe\x00 binary junk\r\n"
        b"\r\n"
        b"Twice: enabled\r"
        b"twice: enabled\r\n"
        b"Last: enabled\r\n"
        b"New One: disabled\r\n")


def test_render_endings_for_new_lines_and_a_missing_final_newline():
    unix = addons.parse_state(b"One: enabled\nTwo: enabled\n")
    assert addons.render(unix, addons.plan(somebody(), unix, {"Three": True})) == (
        b"One: enabled\nTwo: enabled\nThree: enabled\n")
    open_end = addons.parse_state(b"One: enabled\r\nTwo: enabled")
    assert addons.render(open_end, addons.plan(somebody(), open_end, {"One": False})) == (
        b"One: disabled\r\nTwo: enabled\r\n")
    assert addons.render(open_end, addons.plan(somebody(), open_end, {"Three": True})) == (
        b"One: enabled\r\nTwo: enabled\r\nThree: enabled\r\n")
    empty = addons.parse_state(b"")
    assert addons.render(empty, addons.plan(somebody(), empty, {"One": True})) == b"One: enabled\r\n"
    accented = addons.render(empty, addons.plan(somebody(), empty, {"Caf\xe9": True}))
    assert accented == "Caf\xe9: enabled\r\n".encode("utf-8")


def test_a_byte_order_mark_stays_at_the_start_of_the_file():
    mark = b"\xef\xbb\xbf"
    state = addons.parse_state(mark + b"ExampleAddon: enabled\r\n" + mark + b"Odd: enabled\r\nExampleLib: disabled\r\n")
    assert addons.state_of(state, "ExampleAddon") == "enabled" and state.lines[0].raw.startswith(mark)
    assert state.lines[1].folder is None
    off = addons.render(state, addons.plan(somebody(), state, {"ExampleAddon": False}))
    assert off == mark + b"ExampleAddon: disabled\r\n" + mark + b"Odd: enabled\r\nExampleLib: disabled\r\n"
    other = addons.render(state, addons.plan(somebody(), state, {"ExampleLib": True, "ExampleFresh": True}))
    assert other == (mark + b"ExampleAddon: enabled\r\n" + mark + b"Odd: enabled\r\nExampleLib: enabled\r\n"
                     b"ExampleFresh: enabled\r\n")


def test_names_with_unseen_characters_are_not_entries():
    hidden = ("Example" + chr(0x200B) + "Addon: enabled\r\n").encode("utf-8")
    state = addons.parse_state(hidden + b"Odd\x85Name: enabled\r\n")
    assert [line.folder for line in state.lines] == [None, None]
    assert not addons.valid_folder("Example" + chr(0x202E) + "Addon") and addons.valid_folder("Example Addon-2")
    with pytest.raises(addons.AddonsError, match="not valid"):
        addons.plan(somebody(), state, {"Example" + chr(0x200B) + "Addon": True})


def test_render_refuses_a_hand_made_state_or_plan_with_a_bad_line():
    forged = addons.StateFile((addons.StateLine(b"not an entry\r\n", "ExampleAddon", "enabled"),))
    change = addons.Change("ExampleAddon", "enabled", "disabled")
    with pytest.raises(addons.AddonsError, match="not valid"):
        addons.render(forged, addons.Plan(KEY, forged.fingerprint, (change,)))
    state = addons.parse_state(STATE)
    for change in (addons.Change("Bad\r\nName", "unlisted", "enabled"),
                   addons.Change("Blizzard_ExampleUI", "enabled", "disabled"),
                   addons.Change("ExampleAddon", "enabled", "deleted")):
        with pytest.raises(addons.AddonsError, match="not valid"):
            addons.render(state, addons.Plan(KEY, state.fingerprint, (change,)))


def test_random_files_keep_every_untouched_line():
    rng = random.Random(20261209)
    pieces = [b"abc", b"Zed", b": ", b":", b"enabled", b"disabled", b"\r\n", b"\n", b"\r", b" ", b"\t", b"\x0b",
              b"\x0c", b"\x1c", b"\x85", b"\xff", b"\x00", b"Blizzard_X", b"caf\xc3\xa9"]
    for _ in range(400):
        data = b"".join(rng.choice(pieces) for _ in range(rng.randrange(0, 40)))
        state = addons.parse_state(data)
        assert b"".join(line.raw for line in state.lines) == data
        plan = addons.plan(somebody(), state, {"abc": rng.random() < 0.5, "Zed": rng.random() < 0.5})
        new = addons.render(state, plan)
        addons._check_render(state, plan, new)
        after = addons.parse_state(new)
        touched = {item.folder.casefold() for item in plan.changes}

        def untouched(lines):
            return [line.raw for line in lines if line.folder is None or line.folder.casefold() not in touched]

        before_lines, after_lines = untouched(state.lines), untouched(after.lines)
        if before_lines and before_lines[-1] is state.lines[-1].raw and not before_lines[-1].endswith((b"\n", b"\r")):
            assert after_lines[-1].startswith(before_lines[-1])
            before_lines, after_lines = before_lines[:-1], after_lines[:-1]
        assert before_lines == after_lines
        for item in plan.changes:
            assert addons.state_of(after, item.folder) == item.after
        if not plan.changes:
            assert new.rstrip(b"\r\n") == data.rstrip(b"\r\n") or new.startswith(data)


def test_the_render_check_catches_a_wrong_rendering():
    state = addons.parse_state(STATE)
    plan = addons.plan(somebody(), state, {"ExampleOld": False})
    good = addons.render(state, plan)
    addons._check_render(state, plan, good)
    for bad in (STATE, good.replace(b"ExampleGone: enabled\r\n", b""),
                good.replace(b"Blizzard_ExampleUI: enabled", b"Blizzard_ExampleUI: disabled"),
                good +b"Extra: enabled\r\n", good.replace(b"not an addon entry", b"not an addon entry "), good[:-2]):
        with pytest.raises(addons.WriteFailed):
            addons._check_render(state, plan, bad)


# ---- apply ----

def test_apply_writes_the_planned_lines_and_keeps_a_backup(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleFresh": True, "ExampleOld": False}, inventory)
    statuses = []
    receipt = addons.apply(character, plan, status_fn=lambda: statuses.append(1) or "closed",
                           backup_root=backups(tmp_path), now=START)
    expected = STATE.replace(b"ExampleOld: enabled", b"ExampleOld: disabled") + b"ExampleFresh: enabled\r\n"
    assert character.path.read_bytes() == expected
    assert statuses == [1]
    assert receipt == addons.Receipt(character.key, receipt.backup_name, hashlib.sha256(expected).hexdigest(), 2)
    assert receipt.backup_name == "20260101T120000000000Z-" + hashlib.sha256(STATE).hexdigest()[:8] + ".txt"
    assert BACKUP_NAME.fullmatch(receipt.backup_name)
    assert folder_names(backups(tmp_path)) == [character.key]
    assert (backups(tmp_path) / character.key / receipt.backup_name).read_bytes() == STATE
    assert folder_names(character.path.parent) == ["AddOns.txt"]
    assert addons.state_of(read(character), "ExampleFresh") == "enabled"


def test_apply_adds_required_addons_listed_in_the_plan(tmp_path):
    inventory, character = world(tmp_path)
    state = STATE.replace(b"ExampleAddon: enabled", b"ExampleAddon: disabled")
    character.path.write_bytes(state)
    plan = planned(character, {"ExampleAddon": True}, inventory)
    assert [(item.folder, item.reason, item.needed_by) for item in plan.changes] == [
        ("ExampleAddon", "you", ""), ("ExampleLib", "dependency", "ExampleAddon")]
    addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE.replace(b"ExampleLib: disabled", b"ExampleLib: enabled")


@pytest.mark.parametrize("status, error", [("running", addons.GameRunning), ("unknown", addons.GameUnknown),
                                           ("", addons.GameUnknown), (None, addons.GameUnknown),
                                           (True, addons.GameUnknown), ("CLOSED", addons.GameUnknown)])
def test_apply_refuses_unless_the_game_is_positively_closed(tmp_path, status, error):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    before = os.stat(character.path).st_mtime_ns
    with pytest.raises(error) as caught:
        addons.apply(character, plan, status_fn=lambda: status, backup_root=backups(tmp_path))
    assert type(caught.value) is error
    assert character.path.read_bytes() == STATE and os.stat(character.path).st_mtime_ns == before
    assert folder_names(character.path.parent) == ["AddOns.txt"] and not backups(tmp_path).exists()


def test_a_failing_status_check_counts_as_unknown_and_comes_first(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)

    def broken():
        raise RuntimeError("status went wrong at " + str(tmp_path))

    with pytest.raises(addons.GameUnknown) as caught:
        addons.apply(character, plan, status_fn=broken, backup_root=backups(tmp_path))
    assert is_private_free(str(caught.value), tmp_path) and caught.value.__suppress_context__
    character.path.unlink()
    with pytest.raises(addons.GameRunning):
        addons.apply(character, plan, status_fn=lambda: "running", backup_root=backups(tmp_path))
    with pytest.raises(addons.GameRunning):
        addons.apply(character, replace(plan, changes=()), status_fn=lambda: "running", backup_root=backups(tmp_path))
    assert not character.path.exists()


def test_apply_refuses_after_an_external_rewrite(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    rewritten = STATE + b"ExampleLate: enabled\r\n"
    character.path.write_bytes(rewritten)
    with pytest.raises(addons.StaleState, match="changed since it was read"):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == rewritten and not backups(tmp_path).exists()
    assert folder_names(character.path.parent) == ["AddOns.txt"]


def test_apply_refuses_when_only_the_timestamp_moved(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    status = os.stat(character.path)
    os.utime(character.path, ns=(status.st_atime_ns, status.st_mtime_ns + 2_000_000_000))
    with pytest.raises(addons.StaleState):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE and not backups(tmp_path).exists()


def test_apply_refuses_a_change_made_between_the_backup_and_the_swap(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    late = STATE + b"ExampleLate: enabled\r\n"
    real = addons._save_backup

    def backup_then_rewrite(*args):
        name = real(*args)
        character.path.write_bytes(late)
        return name

    monkeypatch.setattr(addons, "_save_backup", backup_then_rewrite)
    with pytest.raises(addons.StaleState):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == late
    assert folder_names(character.path.parent) == ["AddOns.txt"]


def test_apply_never_creates_a_missing_file(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    character.path.unlink()
    with pytest.raises(addons.NoStateFile):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert folder_names(character.path.parent) == [] and not backups(tmp_path).exists()
    character.path.write_bytes(STATE)
    plan = planned(character, {"ExampleOld": False}, inventory)
    real = addons._save_backup

    def backup_then_delete(*args):
        name = real(*args)
        character.path.unlink()
        return name

    monkeypatch.setattr(addons, "_save_backup", backup_then_delete)
    with pytest.raises(addons.NoStateFile):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert folder_names(character.path.parent) == []


def test_apply_refuses_another_characters_plan_and_an_empty_plan(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    with pytest.raises(addons.StaleState, match="different character"):
        addons.apply(character, replace(plan, character_key=KEY), status_fn=closed, backup_root=backups(tmp_path))
    with pytest.raises(addons.StaleState):
        addons.apply(character, None, status_fn=closed, backup_root=backups(tmp_path))
    with pytest.raises(addons.AddonsError, match="no changes"):
        addons.apply(character, replace(plan, changes=()), status_fn=closed, backup_root=backups(tmp_path))
    already = replace(plan, changes=(addons.Change("ExampleOld", "disabled", "enabled"),))
    with pytest.raises(addons.AddonsError, match="no changes"):
        addons.apply(character, already, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE and not backups(tmp_path).exists()


def test_backups_are_trimmed_to_the_newest_ten(tmp_path):
    inventory, character = world(tmp_path)
    folder = backups(tmp_path) / character.key
    originals, receipt = [], None
    for index in range(13):
        originals.append(character.path.read_bytes())
        plan = planned(character, {"ExampleOld": index % 2 == 1}, inventory)
        receipt = addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path),
                               now=START + timedelta(seconds=index))
    names = folder_names(folder)
    assert len(names) == addons.BACKUP_KEEP == 10
    assert names[0].startswith("20260101T120003") and names[-1] == receipt.backup_name
    assert (folder / receipt.backup_name).read_bytes() == originals[-1]
    (folder / "keep-me.txt").write_bytes(b"not a backup")
    plan = planned(character, {"ExampleFresh": True}, inventory)
    early = addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path),
                         now=START - timedelta(days=1))
    names = folder_names(folder)
    assert early.backup_name in names and "keep-me.txt" in names and len(names) == 11
    assert not any(name.startswith("20260101T120003") for name in names)


def test_a_failed_swap_leaves_the_file_and_no_temporary_file(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    before = os.stat(character.path).st_mtime_ns
    attempts = []

    def refuse(source, target):
        attempts.append(Path(source).name)
        assert Path(source).parent == character.path.parent and Path(source).exists()
        raise PermissionError("denied: " + str(target))

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "replace", refuse)
        with pytest.raises(addons.WriteFailed) as caught:
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert len(attempts) == 1 and attempts[0].startswith("AddOns.txt.") and attempts[0].endswith(".tmp")
    assert character.path.read_bytes() == STATE and os.stat(character.path).st_mtime_ns == before
    assert folder_names(character.path.parent) == ["AddOns.txt"]
    assert str(caught.value) == "The addon list could not be written. Nothing was changed."
    assert caught.value.__suppress_context__ and is_private_free(str(caught.value), tmp_path)
    # The attempt's own backup is a copy of the unchanged list, so it is removed again.
    assert folder_names(backups(tmp_path) / character.key) == []
    assert caught.value.receipt is None


def test_failed_applies_never_push_out_the_backup_behind_the_last_receipt(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    folder = backups(tmp_path) / character.key
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path), now=START)
    written = character.path.read_bytes()

    def refuse(source, target):
        raise PermissionError("denied")

    for index in range(addons.BACKUP_KEEP + 3):
        plan = planned(character, {"ExampleFresh": index % 2 == 0}, inventory)
        with monkeypatch.context() as patch:
            patch.setattr(addons.os, "replace", refuse)
            with pytest.raises(addons.WriteFailed, match="Nothing was changed"):
                addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path),
                             now=START + timedelta(seconds=index + 1))
    assert character.path.read_bytes() == written
    assert folder_names(folder) == [receipt.backup_name]
    addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE


def test_a_stale_swap_removes_its_backup_but_keeps_an_identical_older_one(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    folder = backups(tmp_path) / character.key
    plan = planned(character, {"ExampleOld": False}, inventory)
    name = addons._save_backup(backups(tmp_path), character.key, STATE, START)[0]

    def stale(*args):
        raise addons.StaleState()

    with monkeypatch.context() as patch:
        patch.setattr(addons, "_replace", stale)
        with pytest.raises(addons.StaleState):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path), now=START)
        # Same moment and same bytes: the backup was already there, so the failure keeps it.
        assert folder_names(folder) == [name]
        with pytest.raises(addons.StaleState):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path),
                         now=START + timedelta(seconds=1))
    assert folder_names(folder) == [name] and character.path.read_bytes() == STATE


def test_a_disk_error_changes_nothing_and_leaves_no_partial_file(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    real, calls = os.fsync, []

    def fail_from(first_failure):
        def sync(handle):
            calls.append(handle)
            if len(calls) >= first_failure:
                raise OSError("disk full")
            return real(handle)
        return sync

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "fsync", fail_from(1))
        with pytest.raises(addons.WriteFailed, match="backup could not be saved"):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE and folder_names(character.path.parent) == ["AddOns.txt"]
    assert folder_names(backups(tmp_path) / character.key) == []
    calls.clear()
    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "fsync", fail_from(2))
        with pytest.raises(addons.WriteFailed, match="could not be written. Nothing was changed"):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert len(calls) == 2
    assert character.path.read_bytes() == STATE and folder_names(character.path.parent) == ["AddOns.txt"]


def test_a_backup_that_cannot_be_saved_stops_the_write(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"a file where the backup folder should go")
    with pytest.raises(addons.WriteFailed, match="backup could not be saved") as caught:
        addons.apply(character, plan, status_fn=closed, backup_root=blocked)
    assert character.path.read_bytes() == STATE and folder_names(character.path.parent) == ["AddOns.txt"]
    assert is_private_free(str(caught.value), tmp_path)
    with pytest.raises(addons.WriteFailed, match="backup could not be saved"):
        addons.apply(replace(character, key="../escape"), replace(plan, character_key="../escape"),
                     status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE and not (tmp_path / "runtime" / "addons" / "escape").exists()


def test_a_read_only_file_is_refused_without_a_partial_write(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    os.chmod(character.path, stat.S_IREAD)
    try:
        with pytest.raises(addons.WriteFailed, match="read-only"):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
        assert character.path.read_bytes() == STATE
        assert not os.stat(character.path).st_mode & stat.S_IWRITE
        assert folder_names(character.path.parent) == ["AddOns.txt"] and not backups(tmp_path).exists()
    finally:
        os.chmod(character.path, stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.skipif(os.name != "nt", reason="a read-only attribute only blocks the swap on Windows")
def test_the_read_only_attribute_is_never_cleared_by_the_swap(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    monkeypatch.setattr(addons, "_require_writable", lambda _path: None)
    os.chmod(character.path, stat.S_IREAD)
    try:
        with pytest.raises(addons.WriteFailed):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
        assert character.path.read_bytes() == STATE
        assert not os.stat(character.path).st_mode & stat.S_IWRITE
        assert folder_names(character.path.parent) == ["AddOns.txt"]
    finally:
        os.chmod(character.path, stat.S_IREAD | stat.S_IWRITE)


def test_a_write_that_cannot_be_confirmed_is_reported(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    real = os.replace

    def swap_then_scribble(source, target):
        real(source, target)
        Path(target).write_bytes(b"Scribble: enabled\r\n")

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "replace", swap_then_scribble)
        with pytest.raises(addons.WriteFailed, match="could not be confirmed"):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path), now=START)
    assert folder_names(character.path.parent) == ["AddOns.txt"]
    saved = folder_names(backups(tmp_path) / character.key)
    assert len(saved) == 1 and (backups(tmp_path) / character.key / saved[0]).read_bytes() == STATE


def test_an_unconfirmed_write_still_carries_a_receipt_for_undo(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    real, calls = addons._current, []

    def read_back_fails(path):
        calls.append(path)
        if len(calls) == 2:
            raise addons.ReadFailed()
        return real(path)

    with monkeypatch.context() as patch:
        patch.setattr(addons, "_current", read_back_fails)
        with pytest.raises(addons.WriteFailed, match="could not be confirmed") as caught:
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path), now=START)
    receipt = caught.value.receipt
    written = character.path.read_bytes()
    assert written != STATE and isinstance(receipt, addons.Receipt)
    assert receipt.character_key == character.key and receipt.changed == 1
    assert receipt.written_sha256 == hashlib.sha256(written).hexdigest()
    assert receipt.backup_name in folder_names(backups(tmp_path) / character.key)
    addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE


def test_an_undo_that_cannot_be_confirmed_is_reported(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path))
    real = os.replace

    def swap_then_scribble(source, target):
        real(source, target)
        Path(target).write_bytes(b"Scribble: enabled\r\n")

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "replace", swap_then_scribble)
        with pytest.raises(addons.WriteFailed, match="could not be confirmed"):
            addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert folder_names(character.path.parent) == ["AddOns.txt"]


def test_undo_refuses_a_read_only_file(tmp_path):
    inventory, character = world(tmp_path)
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path))
    written = character.path.read_bytes()
    os.chmod(character.path, stat.S_IREAD)
    try:
        with pytest.raises(addons.WriteFailed, match="read-only"):
            addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
        assert character.path.read_bytes() == written
        assert not os.stat(character.path).st_mode & stat.S_IWRITE
        assert folder_names(character.path.parent) == ["AddOns.txt"]
    finally:
        os.chmod(character.path, stat.S_IREAD | stat.S_IWRITE)


def _deny_writes_or_skip(path):
    import shutil
    import subprocess

    if os.name != "nt" or shutil.which("icacls") is None:
        pytest.skip("write-deny access lists are a Windows feature")
    user = os.environ.get("USERNAME")
    if not user:
        pytest.skip("no user name to deny")
    done = subprocess.run(["icacls", str(path), "/deny", user + ":(WD,AD)"], capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    if done.returncode != 0:
        pytest.skip("icacls could not deny writing here")
    try:
        with open(path, "r+b"):
            pass
    except PermissionError:
        return lambda: subprocess.run(["icacls", str(path), "/remove:d", user], capture_output=True,
                                      creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    subprocess.run(["icacls", str(path), "/remove:d", user], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    pytest.skip("the access list did not block writing")


def test_a_write_deny_access_list_is_respected_by_apply_and_undo(tmp_path):
    inventory, character = world(tmp_path)
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path))
    written = character.path.read_bytes()
    plan = planned(character, {"ExampleFresh": True}, inventory)
    undeny = _deny_writes_or_skip(character.path)
    try:
        with pytest.raises(addons.WriteFailed, match="read-only"):
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
        with pytest.raises(addons.WriteFailed, match="read-only"):
            addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
        assert character.path.read_bytes() == written
        assert folder_names(character.path.parent) == ["AddOns.txt"]
        # The lock is still there: a direct write is still refused.
        with pytest.raises(PermissionError):
            with open(character.path, "r+b"):
                pass
    finally:
        undeny()


def test_a_linked_addon_list_is_refused(tmp_path):
    root = install(tmp_path, ADDONS, state=None)
    character = addons.characters([root], FLAVOR)[0]
    outside = tmp_path / "outside.txt"
    outside.write_bytes(STATE)
    link_or_skip(character.path, outside)
    state = addons.parse_state(STATE, (os.stat(outside).st_mtime_ns, len(STATE), hashlib.sha256(STATE).hexdigest()))
    plan = addons.plan(character, state, {"ExampleOld": False})
    with pytest.raises(addons.WriteFailed, match="not a regular file"):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert outside.read_bytes() == STATE and character.path.is_symlink() and not backups(tmp_path).exists()


def test_a_file_reported_as_a_link_is_refused_everywhere(tmp_path, monkeypatch):
    """The same refusals as the real-link tests, for machines that cannot create links."""
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleOld": False}, inventory)
    receipt = addons.Receipt(character.key, "20260101T120000000000Z-" + hashlib.sha256(STATE).hexdigest()[:8] + ".txt",
                             hashlib.sha256(STATE).hexdigest(), 1)
    real = os.path.islink
    for linked in (character.path, character.path.parent, character.path.parents[1], character.path.parents[2]):
        with monkeypatch.context() as patch:
            patch.setattr(addons.os.path, "islink", lambda path: Path(path) == linked or real(path))
            with pytest.raises(addons.WriteFailed, match="not a regular file"):
                addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
            with pytest.raises(addons.WriteFailed, match="not a regular file"):
                addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(addons.os.path, "islink", lambda path: Path(path) == character.path or real(path))
        with pytest.raises(addons.ReadFailed):
            read(character)
    assert character.path.read_bytes() == STATE and not backups(tmp_path).exists()
    assert folder_names(character.path.parent) == ["AddOns.txt"]


def test_a_linked_character_folder_is_refused(tmp_path):
    root = install(tmp_path, ADDONS)
    outside = tmp_path / "elsewhere" / "Linkedchar"
    outside.mkdir(parents=True)
    (outside / "AddOns.txt").write_bytes(STATE)
    realm = root / FLAVOR / "WTF" / "Account" / "000000000" / "ExampleRealm"
    link_or_skip(realm / "Linkedchar", outside, is_dir=True, junction=True)
    character = addons.Character(KEY, "ExampleRealm", "Linkedchar", 1, realm / "Linkedchar" / "AddOns.txt", True)
    plan = addons.plan(character, read(character), {"ExampleOld": False})
    with pytest.raises(addons.WriteFailed, match="not a regular file"):
        addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert (outside / "AddOns.txt").read_bytes() == STATE and folder_names(outside) == ["AddOns.txt"]


def test_a_path_outside_the_account_tree_is_refused(tmp_path):
    places = [tmp_path / "loose" / "AddOns.txt",
              tmp_path / FLAVOR / "WTF" / "Account" / "000000000" / "ExampleRealm" / "Testchar" / "Other.txt",
              tmp_path / FLAVOR / "WTF" / "Elsewhere" / "000000000" / "ExampleRealm" / "Testchar" / "AddOns.txt",
              tmp_path / "plain" / "WTF" / "Account" / "000000000" / "ExampleRealm" / "Testchar" / "AddOns.txt",
              tmp_path / FLAVOR / "WTF" / "Account" / "ExampleRealm" / "Testchar" / "AddOns.txt"]
    for place in places:
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(STATE)
        character = addons.Character(KEY, "ExampleRealm", "Testchar", 1, place, True)
        plan = addons.plan(character, read(character), {"ExampleOld": False})
        with pytest.raises(addons.WriteFailed, match="not a regular file") as caught:
            addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
        assert place.read_bytes() == STATE and is_private_free(str(caught.value), tmp_path)
    assert not backups(tmp_path).exists()


# ---- undo ----

def test_undo_restores_the_original_bytes(tmp_path):
    inventory, character = world(tmp_path)
    plan = planned(character, {"ExampleFresh": True, "ExampleOld": False, "ExampleAddon": False}, inventory)
    receipt = addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() != STATE
    restored = addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE and restored == hashlib.sha256(STATE).hexdigest()
    assert folder_names(character.path.parent) == ["AddOns.txt"]
    with pytest.raises(addons.StaleState, match="changed after the last apply"):
        addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == STATE


def test_undo_refuses_after_an_external_rewrite(tmp_path):
    inventory, character = world(tmp_path)
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path))
    rewritten = character.path.read_bytes() + b"ExampleLate: enabled\r\n"
    character.path.write_bytes(rewritten)
    with pytest.raises(addons.StaleState):
        addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == rewritten and folder_names(character.path.parent) == ["AddOns.txt"]


def test_undo_has_the_same_gate_and_checks(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    receipt = addons.apply(character, planned(character, {"ExampleOld": False}, inventory),
                           status_fn=closed, backup_root=backups(tmp_path))
    written = character.path.read_bytes()
    for status, error in (("running", addons.GameRunning), ("unknown", addons.GameUnknown)):
        with pytest.raises(error):
            addons.undo(character, receipt, status_fn=lambda: status, backup_root=backups(tmp_path))
    with pytest.raises(addons.StaleState, match="different character"):
        addons.undo(character, replace(receipt, character_key=KEY), status_fn=closed, backup_root=backups(tmp_path))
    with pytest.raises(addons.StaleState):
        addons.undo(character, None, status_fn=closed, backup_root=backups(tmp_path))
    for name in ("../../../outside.txt", "nothing.txt", "", None, "20260101T120000000000Z-00000000.txt"):
        with pytest.raises(addons.ReadFailed, match="missing or damaged"):
            addons.undo(character, replace(receipt, backup_name=name), status_fn=closed, backup_root=backups(tmp_path))
    with pytest.raises(addons.ReadFailed, match="missing or damaged"):
        addons.undo(character, receipt, status_fn=closed, backup_root=tmp_path / "no-backups")

    def refuse(source, target):
        raise PermissionError("denied: " + str(target))

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "replace", refuse)
        with pytest.raises(addons.WriteFailed):
            addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == written and folder_names(character.path.parent) == ["AddOns.txt"]
    backup = backups(tmp_path) / character.key / receipt.backup_name
    backup.write_bytes(b"Tampered: enabled\r\n")
    with pytest.raises(addons.ReadFailed, match="missing or damaged"):
        addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert character.path.read_bytes() == written
    character.path.unlink()
    backup.write_bytes(STATE)
    with pytest.raises(addons.NoStateFile):
        addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    assert folder_names(character.path.parent) == []


# ---- problems and report ----

def test_problems_name_what_would_stop_an_addon_loading(tmp_path):
    extra = dict(ADDONS, ExampleNeedy=toc("Example Needy", deps="ExampleMissing, ExampleFresh, ExampleNeedy"))
    inventory, character = world(tmp_path, extra, STATE + b"ExampleNeedy: enabled\r\n")
    state = read(character)
    assert addons.problems(inventory, state) == (
        addons.Problem("ExampleAddon", "disabled_dep", "ExampleLib"),
        addons.Problem("ExampleLoose", "no_toc", ""),
        addons.Problem("ExampleNeedy", "missing_dep", "ExampleMissing"),
        addons.Problem("ExampleOld", "out_of_date", ""))
    fixed = addons.problems(inventory, state, {"examplelib": True, "ExampleOld": False, "ExampleNeedy": False})
    assert fixed == (addons.Problem("ExampleLoose", "no_toc", ""),)
    worse = addons.problems(inventory, state, {"ExampleFresh": False})
    assert addons.Problem("ExampleNeedy", "disabled_dep", "ExampleFresh") in worse
    without_state = addons.problems(inventory, None)
    assert addons.Problem("ExampleOld", "out_of_date", "") in without_state
    assert not any(problem.kind == "disabled_dep" for problem in without_state)
    assert addons.listed_not_installed(inventory, state) == ("Caf\xe9\xff Addon", "ExampleGone")
    assert addons.listed_not_installed(inventory, None) == ()


def test_report_text_lists_addons_without_identity(tmp_path):
    inventory, character = world(tmp_path)
    text = addons.report_text(inventory, read(character))
    assert text.splitlines() == [
        "Addons (Classic Forever): 6 installed",
        "Example Addon  1.0  enabled",
        "Example Fresh  2.5  not set",
        "Example Lib  1.0  disabled",
        "Example Old  1.0  enabled  [out of date]",
        "ExampleLoose  not set  [no toc file]",
        "WoW Companion  1.0  enabled"]
    assert is_private_free(text, tmp_path)
    bare = addons.report_text(inventory)
    assert bare.splitlines()[1] == "Example Addon  1.0" and "enabled" not in bare and is_private_free(bare, tmp_path)
    short = addons.report_text(inventory, read(character), max_chars=120)
    assert len(short) <= 120 and short.splitlines()[-1].endswith("more.") and short.startswith("Addons (")
    assert addons.report_text(addons.Inventory("_retail_", (), False)) == "Addons (Retail): 0 installed"


# ---- sets ----

def test_clean_set_name():
    assert addons.clean_set_name("  Raid \t night\n ") == "Raid night"
    assert addons.clean_set_name("Ra\x00id" + chr(0x200B) + "\x7f") == "Raid"
    assert addons.clean_set_name("x" * 90) == "x" * addons.SET_NAME_MAX and addons.SET_NAME_MAX == 40
    assert addons.clean_set_name("a" * 39 + " bcd") == "a" * 39
    for empty in ("", "   ", "\x00\t\n", None, 5):
        with pytest.raises(addons.AddonsError) as caught:
            addons.clean_set_name(empty)
        assert str(caught.value) == "Give the set a name."


def test_a_set_records_only_explicit_states_of_installed_addons(tmp_path):
    inventory, character = world(tmp_path)
    state = read(character)
    assert addons.set_from_state(inventory, state) == {
        "ExampleAddon": True, "ExampleLib": False, "ExampleOld": True, "WoWCompanion": True}
    pending = addons.set_from_state(inventory, state, {"examplefresh": True, "ExampleAddon": False,
                                                       "ExampleGone": False})
    assert pending == {"ExampleAddon": False, "ExampleFresh": True, "ExampleLib": False, "ExampleOld": True,
                       "WoWCompanion": True}
    assert addons.set_from_state(inventory, None) == {}
    assert addons.set_from_state(inventory, None, {"ExampleLoose": True}) == {"ExampleLoose": True}


def test_loading_a_set_stages_only_the_needed_toggles(tmp_path):
    inventory, character = world(tmp_path)
    state = read(character)
    addon_set = {"examplEaddon": True, "ExampleLib": True, "ExampleFresh": False, "ExampleOld": False,
                 "ExampleGone": False, "ExampleNowhere": True, "Blizzard_ExampleUI": False, "Bad:Name": True}
    wanted, missing = addons.wanted_for_set(addon_set, inventory, state)
    assert wanted == {"ExampleLib": True, "ExampleFresh": False, "ExampleOld": False}
    assert missing == ["ExampleGone", "ExampleNowhere"]
    assert character.path.read_bytes() == STATE
    same, none_missing = addons.wanted_for_set(addons.set_from_state(inventory, state), inventory, state)
    assert same == {} and none_missing == []
    plan = addons.plan(character, state, wanted, inventory=inventory)
    assert [(item.folder, item.after) for item in plan.changes] == [
        ("ExampleFresh", "disabled"), ("ExampleLib", "enabled"), ("ExampleOld", "disabled")]


def test_copying_another_characters_setup_goes_through_a_set(tmp_path):
    inventory, character = world(tmp_path)
    install(tmp_path, state=b"ExampleAddon: disabled\r\nExampleFresh: enabled\r\nExampleLib: disabled\r\n",
            name="Otherchar")
    root = tmp_path / "Games" / "Example Game"
    other = next(item for item in addons.characters([root], FLAVOR) if item.name == "Otherchar")
    copied = addons.set_from_state(inventory, read(other))
    wanted, missing = addons.wanted_for_set(copied, inventory, read(character))
    assert wanted == {"ExampleAddon": False, "ExampleFresh": True} and missing == []
    assert character.path.read_bytes() == STATE


def test_sets_are_saved_replaced_capped_and_deleted():
    empty = addons.load_store(Path("nowhere") / "addons.json")
    store = addons.save_set(empty, "  Raid   night ", {"ExampleAddon": True, "ExampleLib": False,
                                                       "Blizzard_ExampleUI": True, "Bad:Name": True})
    assert empty["sets"] == {} and store["sets"] == {"Raid night": {"ExampleAddon": True, "ExampleLib": False}}
    replaced = addons.save_set(store, "RAID NIGHT", {"ExampleOld": True})
    assert replaced["sets"] == {"RAID NIGHT": {"ExampleOld": True}}
    assert store["sets"] == {"Raid night": {"ExampleAddon": True, "ExampleLib": False}}
    assert addons.set_names(addons.save_set(replaced, "alpha", {"ExampleOld": False})) == ["alpha", "RAID NIGHT"]
    for bad in ({}, None, {"Blizzard_ExampleUI": True}, {"ExampleAddon": "yes"}):
        with pytest.raises(addons.AddonsError, match="nothing to save"):
            addons.save_set(store, "Empty", bad)
    with pytest.raises(addons.AddonsError, match="Give the set a name."):
        addons.save_set(store, "  ", {"ExampleOld": True})
    full = empty
    for index in range(addons.SETS_MAX):
        full = addons.save_set(full, f"Set {index}", {"ExampleOld": True})
    assert len(full["sets"]) == addons.SETS_MAX == 30
    with pytest.raises(addons.AddonsError) as caught:
        addons.save_set(full, "One more", {"ExampleOld": True})
    assert str(caught.value) == "Too many sets. Delete one first."
    assert addons.save_set(full, "SET 3", {"ExampleOld": False})["sets"]["SET 3"] == {"ExampleOld": False}
    smaller = addons.delete_set(full, " set   3 ")
    assert len(smaller["sets"]) == 29 and len(full["sets"]) == 30 and "Set 3" not in smaller["sets"]
    assert addons.delete_set(smaller, "missing")["sets"] == smaller["sets"]
    assert addons.delete_set(smaller, None)["sets"] == smaller["sets"]


# ---- local store ----

def test_the_store_round_trips_and_drops_junk(tmp_path):
    path = tmp_path / "runtime" / "addons" / "addons.json"
    assert addons.load_store(path) == {"version": 1, "last_character": "", "receipts": {}, "sets": {}}
    receipt = addons.Receipt(KEY, "20260101T120000000000Z-0123abcd.txt", "a" * 64, 3)
    store = addons.remember_receipt(addons.load_store(path), receipt)
    store = addons.save_set(store, "Raid night", {"ExampleAddon": True})
    store["last_character"] = KEY
    addons.save_store(path, store)
    loaded = addons.load_store(path)
    assert loaded == store and addons.receipt_for(loaded, KEY) == receipt
    assert addons.receipt_for(loaded, "f" * 16) is None and addons.receipt_for(loaded, None) is None
    assert addons.forget_receipt(loaded, KEY)["receipts"] == {} and loaded["receipts"] != {}
    assert folder_names(path.parent) == ["addons.json"]
    path.write_text(json.dumps({
        "version": 9, "last_character": "../../somewhere", "extra": "dropped",
        "receipts": {KEY: {"backup_name": "../escape.txt", "written_sha256": "a" * 64},
                     "not-a-key": {"backup_name": receipt.backup_name, "written_sha256": "a" * 64},
                     "f" * 16: {"backup_name": receipt.backup_name, "written_sha256": "a" * 64, "changed": "many"}},
        "sets": {"  ": {"ExampleAddon": True}, "Good": {"ExampleAddon": True, "Bad/Name": True, "ExampleLib": 1},
                 "Empty": {}, "good": {"ExampleOld": False}, "List": ["ExampleAddon"]}}), encoding="utf-8")
    assert addons.load_store(path) == {
        "version": 1, "last_character": "",
        "receipts": {"f" * 16: {"backup_name": receipt.backup_name, "written_sha256": "a" * 64, "changed": 0}},
        "sets": {"Good": {"ExampleAddon": True}}}
    path.write_text("not json", encoding="utf-8")
    assert addons.load_store(path)["sets"] == {}
    with pytest.raises(addons.AddonsError, match="not valid"):
        addons.remember_receipt(store, replace(receipt, backup_name="../escape.txt"))


def test_a_store_that_cannot_be_saved_gives_a_plain_message(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"a file where a folder should go")
    with pytest.raises(addons.AddonsError) as caught:
        addons.save_store(blocked / "addons" / "addons.json", {})
    assert str(caught.value) == "Addon settings could not be saved." and caught.value.__suppress_context__


def test_default_locations_are_under_the_runtime_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("WFH_DATA_DIR", str(tmp_path / "data"))
    assert addons.default_store_path() == tmp_path / "data" / "addons" / "addons.json"
    assert addons.default_backup_root() == tmp_path / "data" / "addons" / "backups"
    assert addons.load_store() == {"version": 1, "last_character": "", "receipts": {}, "sets": {}}


# ---- privacy ----

def test_nothing_that_leaves_the_module_names_the_player_or_a_path(tmp_path, monkeypatch):
    inventory, character = world(tmp_path)
    store_path = tmp_path / "runtime" / "addons" / "addons.json"
    texts = []

    def refused(call):
        with pytest.raises(addons.AddonsError) as caught:
            call()
        assert caught.value.__cause__ is None and caught.value.__suppress_context__ in (True, False)
        assert caught.value.__context__ is None or caught.value.__suppress_context__
        texts.append(str(caught.value))
        texts.append(repr(caught.value))

    plan = planned(character, {"ExampleOld": False, "ExampleAddon": False, "ExampleFresh": True}, inventory)
    noted = planned(character, {"ExampleNowhere": True, "ExampleLib": True, "ExampleAddon": False}, inventory)
    assert len(noted.notes) == 1
    texts.extend(noted.notes)
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"a file where the backup folder should go")
    refused(lambda: addons.apply(character, plan, status_fn=lambda: "running", backup_root=backups(tmp_path)))
    refused(lambda: addons.apply(character, plan, status_fn=lambda: "unknown", backup_root=backups(tmp_path)))
    refused(lambda: addons.apply(character, replace(plan, character_key=KEY), status_fn=closed,
                                 backup_root=backups(tmp_path)))
    refused(lambda: addons.apply(character, plan, status_fn=closed, backup_root=blocked))
    receipt = addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path))
    refused(lambda: addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path)))
    refused(lambda: addons.undo(character, replace(receipt, backup_name="missing.txt"), status_fn=closed,
                                backup_root=backups(tmp_path)))

    def refuse(source, target):
        raise PermissionError("denied: " + str(target))

    with monkeypatch.context() as patch:
        patch.setattr(addons.os, "replace", refuse)
        refused(lambda: addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path)))
    store = addons.remember_receipt(addons.load_store(store_path), receipt)
    store = addons.save_set(store, "Raid night", addons.set_from_state(inventory, read(character)))
    store["last_character"] = character.key
    addons.save_store(store_path, store)
    addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path))
    refused(lambda: addons.undo(character, receipt, status_fn=closed, backup_root=backups(tmp_path)))
    character.path.unlink()
    refused(lambda: read(character))
    refused(lambda: addons.apply(character, plan, status_fn=closed, backup_root=backups(tmp_path)))
    refused(lambda: addons.plan(character, None, {}))
    refused(lambda: addons.plan(character, addons.parse_state(STATE), {str(tmp_path): True}))
    refused(lambda: addons.clean_set_name(""))
    texts.append(addons.report_text(inventory, addons.parse_state(STATE)))
    texts.append(store_path.read_text(encoding="utf-8"))
    texts.append(repr(plan))
    texts.append(repr(receipt))
    texts.append(repr(inventory))
    texts.extend(name for name in folder_names(backups(tmp_path)))
    texts.extend(name for name in folder_names(backups(tmp_path) / character.key))
    assert len(texts) > 25
    leaks = [index for index, text in enumerate(texts) if not is_private_free(text, tmp_path)]
    assert leaks == []
    stored = json.loads(store_path.read_text(encoding="utf-8"))
    assert set(stored) == {"version", "last_character", "receipts", "sets"}
    assert stored["last_character"] == character.key and set(stored["receipts"]) == {character.key}
    assert set(stored["receipts"][character.key]) == {"backup_name", "written_sha256", "changed"}


def test_every_fixed_message_is_plain_text():
    messages = [value for name, value in vars(addons).items()
                if name.startswith("_") and name.isupper() and isinstance(value, str) and len(value) > 10]
    messages += [error.message for error in (addons.AddonsError, addons.GameRunning, addons.GameUnknown,
                                              addons.StaleState, addons.NoStateFile, addons.ReadFailed,
                                              addons.WriteFailed)]
    assert len(messages) > 15
    for message in messages:
        assert message and not re.search(r"[\\/{}%]|\.txt|:\s*$", message), message
        assert str(addons.AddonsError(message)) == message
    assert issubclass(addons.GameRunning, addons.AddonsError) and issubclass(addons.WriteFailed, addons.AddonsError)
    assert str(addons.NoStateFile()) == ("This character has no addon list yet. Log in once and change any addon "
                                         "in game.")


def test_the_module_has_no_window_toolkit_and_does_not_print():
    source = inspect.getsource(addons)
    assert "tkinter" not in source and "subprocess" not in source
    assert not re.search(r"(?<![A-Za-z_.])print\(", source)
    # One swap call and no loop around it: the game file is written in a single attempt.
    assert source.count("os.replace(") == 1 and "while True" not in source
