"""Run the real WoWCompanion.lua /wdj Dungeon Journal export under Lua 5.1 against an invented journal.

No game client, game data or Blizzard code is involved: every tier, dungeon, raid, boss, ability and
item here is made up. The stub models the journal quirks the export depends on (lists that follow
the selected tier, boss lists that need a selected instance, loot that follows the selected
encounter and the loot filters) and queues timers, so a test can stop between steps. What a real
client returns stays unverified until the export is run in game.
"""

import re
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa.lua51")

from test_display_addon import DISPLAY  # noqa: E402
from test_wpin_addon import ADDON_LUA, STUB  # noqa: E402

from wow_helper import dungeon_journal as dj  # noqa: E402
from wow_helper import savedvars  # noqa: E402

ADDON_TOC = ADDON_LUA.with_suffix(".toc")
PREFIX = "|cff58d4ff[WoWCompanion]|r "
BUDGET = 1_500_000

# The journal state before every export: nothing is at its default, so a missed restore shows.
START = {"tier": 2, "difficulty": 23, "class": 7, "spec": 70, "slot": 3}

STARTED = ("Reading the Dungeon Journal… this can take a minute. Stay out of combat and keep the "
           "Adventure Guide closed.")
RELOAD = " Type /reload to send it to the companion."
NOT_RESTORED = "Could not put back every journal setting; check the Adventure Guide's difficulty and loot filter."

JOURNAL = r"""
_TEST_EJ_CALLS = {}
_TEST_TIMERS = {}
_TEST_CLOCK = 5000
_TEST_PROFILE_MS = 0
_TEST_COMBAT = false
_TEST_RULES = {}
_TEST_FAIL = {}
_TEST_NAMELESS = false
_TEST_MAP_INSTANCE = nil
_TEST_ITEM_NAMES = {}
_TEST_ITEM_KINDS = {}
_TEST_NO_FILTER = 77
_TEST_EJ = { tier = 2, difficulty = 23, class = 7, spec = 70, slot = 3, selected = {} }

_TEST_TIERS = {
  { name = "Synthetic Tier One", dungeons = { 900001 }, raids = { 900002 } },
  { name = "Synthetic Tier Two", dungeons = { 900003 }, raids = {} },
}
_TEST_INSTANCES = {
  [900001] = { name = "Example Depths", text = "A synthetic dungeon under an invented hill.",
               valid = { [1] = true, [2] = true, [23] = true }, encounters = { 900011, 900012 } },
  [900002] = { name = "Example Citadel", text = "A synthetic raid on an invented peak.",
               valid = { [14] = true }, encounters = { 900021 } },
  [900003] = { name = "Sample Annex", valid = { [1] = true, [23] = true }, encounters = { 900031 } },
}
_TEST_ENCOUNTERS = {
  [900011] = { name = "Test Warden", text = "The Test Warden guards the first hall.", root = 900201, loot = {
    { itemID = 900101, name = "Example Blade", slot = "Main Hand", armorType = "", class = 0, slotType = 1 },
    { itemID = 900102, name = "Sample Greaves", slot = "Feet", armorType = "Plate", class = 1, slotType = 3 },
    { itemID = 900103, name = "Mock Charm", slot = "Trinket", armorType = "", class = 7, slotType = 5 },
  } },
  [900012] = { name = "Sample Keeper", text = "The Sample Keeper holds the last room.", root = 900211, loot = {
    { itemID = 900104, name = "Example Cloak", slot = "Back", armorType = "", class = 0, slotType = 2 },
  } },
  [900021] = { name = "Mock Overseer", text = "The Mock Overseer watches the gate.", root = 900221, loot = {
    { itemID = 900121, name = "Example Crown", slot = "Head", armorType = "Cloth", class = 0, slotType = 0 },
  } },
  [900031] = { name = "Mock Sentry", loot = {} },
}
_TEST_SECTIONS = {
  [900201] = { title = "Overview", description = "Fight the warden away from the edge.", firstChildSectionID = 900202 },
  [900202] = { title = "Synthetic Slam", description = "Strikes the target for heavy damage.",
               firstChildSectionID = 900203, siblingSectionID = 900204 },
  [900203] = { title = "Mock Aftershock", description = "Shakes the ground under the target." },
  [900204] = { title = "Example Shield", description = "Only on another difficulty.", filteredByDifficulty = true,
               firstChildSectionID = 900206, siblingSectionID = 900205 },
  [900205] = { title = "Sample Roar" },
  [900206] = { title = "Hidden Echo", description = "Under a filtered section, so never read." },
  [900211] = { title = "Sample Volley", description = "Fires a bolt at every player in sight." },
  [900221] = { title = "Synthetic Gaze", description = "Looks at a random player.", siblingSectionID = 900222 },
  [900222] = { title = "Mock Summons", description = "Calls two Example Guards." },
}

local function called(name, ...)
  local parts = {}
  for i = 1, select("#", ...) do parts[i] = tostring((select(i, ...))) end
  _TEST_EJ_CALLS[#_TEST_EJ_CALLS + 1] = name .. "(" .. table.concat(parts, ",") .. ")"
  _TEST_PROFILE_MS = _TEST_PROFILE_MS + 1
  local fail = _TEST_FAIL[name]
  if fail == true or (fail ~= nil and fail == (...)) then error("synthetic failure in " .. name) end
end

local function visibleLoot()
  local encounter = _TEST_ENCOUNTERS[_TEST_EJ.encounter]
  local rows = {}
  for _, row in ipairs(encounter and encounter.loot or {}) do
    local classFits = _TEST_EJ.class == 0 or row.class == 0 or row.class == _TEST_EJ.class
    local slotFits = _TEST_EJ.slot == _TEST_NO_FILTER or row.slotType == _TEST_EJ.slot
    if classFits and slotFits then rows[#rows + 1] = row end
  end
  return rows
end

EJ_GetNumTiers = function() called("EJ_GetNumTiers") return #_TEST_TIERS end
EJ_GetTierInfo = function(index)
  called("EJ_GetTierInfo", index)
  return _TEST_TIERS[index] and _TEST_TIERS[index].name
end
EJ_GetCurrentTier = function() called("EJ_GetCurrentTier") return _TEST_EJ.tier end
EJ_SelectTier = function(index) called("EJ_SelectTier", index) _TEST_EJ.tier = index end
EJ_GetInstanceByIndex = function(index, raid)
  called("EJ_GetInstanceByIndex", index, raid)
  local tier = _TEST_TIERS[_TEST_EJ.tier]
  local id = tier and (raid and tier.raids or tier.dungeons)[index]
  local instance = id and _TEST_INSTANCES[id]
  if not instance then return nil end
  return id, instance.name, instance.text
end
EJ_SelectInstance = function(id)
  called("EJ_SelectInstance", id)
  _TEST_EJ.instance, _TEST_EJ.encounter = id, nil
  _TEST_EJ.selected[id] = true
end
EJ_GetEncounterInfoByIndex = function(index, id)
  called("EJ_GetEncounterInfoByIndex", index, id)
  id = id or _TEST_EJ.instance
  if not _TEST_EJ.selected[id] then return nil end -- nothing until the instance has been selected once
  local instance = _TEST_INSTANCES[id]
  local encounterID = instance and instance.encounters[index]
  local encounter = encounterID and _TEST_ENCOUNTERS[encounterID]
  if not encounter then return nil end
  return encounter.name, encounter.text, encounterID, encounter.root, nil, id
end
EJ_SelectEncounter = function(id)
  called("EJ_SelectEncounter", id)
  -- A boss can only be selected in the instance that is selected.
  local instance = _TEST_INSTANCES[_TEST_EJ.instance]
  _TEST_EJ.encounter = nil
  for _, encounterID in ipairs(instance and instance.encounters or {}) do
    if encounterID == id then _TEST_EJ.encounter = id end
  end
end
EJ_GetDifficulty = function() called("EJ_GetDifficulty") return _TEST_EJ.difficulty end
EJ_SetDifficulty = function(id) called("EJ_SetDifficulty", id) _TEST_EJ.difficulty = id end
EJ_IsValidInstanceDifficulty = function(id)
  called("EJ_IsValidInstanceDifficulty", id)
  local instance = _TEST_INSTANCES[_TEST_EJ.instance]
  return instance and instance.valid[id] or false
end
EJ_GetLootFilter = function() called("EJ_GetLootFilter") return _TEST_EJ.class, _TEST_EJ.spec end
EJ_SetLootFilter = function(class, spec) called("EJ_SetLootFilter", class, spec) _TEST_EJ.class, _TEST_EJ.spec = class, spec end
EJ_ResetLootFilter = function() called("EJ_ResetLootFilter") _TEST_EJ.class, _TEST_EJ.spec = 0, 0 end
EJ_GetNumLoot = function() called("EJ_GetNumLoot", _TEST_EJ.encounter) return #visibleLoot() end
EJ_GetInstanceForMap = function(mapID) called("EJ_GetInstanceForMap", mapID) return _TEST_MAP_INSTANCE end
C_EncounterJournal = {
  GetSectionInfo = function(id)
    called("GetSectionInfo", id)
    return _TEST_SECTIONS[id]
  end,
  GetLootInfoByIndex = function(index)
    called("GetLootInfoByIndex", index)
    local row = visibleLoot()[index]
    if not row then return nil end
    if _TEST_NAMELESS then return { itemID = row.itemID, encounterID = _TEST_EJ.encounter } end
    return { itemID = row.itemID, encounterID = _TEST_EJ.encounter, name = row.name, slot = row.slot,
             armorType = row.armorType }
  end,
  GetSlotFilter = function() called("GetSlotFilter") return _TEST_EJ.slot end,
  SetSlotFilter = function(slot) called("SetSlotFilter", slot) _TEST_EJ.slot = slot end,
  ResetSlotFilter = function() called("ResetSlotFilter") _TEST_EJ.slot = _TEST_NO_FILTER end,
}
Enum = {
  ItemSlotFilterType = { NoFilter = _TEST_NO_FILTER },
  GameRule = { EncounterJournalDisabled = 101, EjDungeonsDisabled = 102, EjRaidsDisabled = 103 },
}
C_GameRules = { IsGameRuleActive = function(rule) return _TEST_RULES[rule] or false end }
C_Item = {
  GetItemNameByID = function(id) return _TEST_ITEM_NAMES[id] end,
  GetItemInfoInstant = function(id)
    local kind = _TEST_ITEM_KINDS[id]
    if not kind then return nil end
    return id, kind.type, kind.subType, kind.equipLocation, 0, kind.classID, 0
  end,
}
INVTYPE_FEET, INVTYPE_HEAD = "Feet", "Head"
debugprofilestop = function() return _TEST_PROFILE_MS end
GetTime = function() return _TEST_CLOCK end
InCombatLockdown = function() return _TEST_COMBAT end
C_Timer = { After = function(delay, fn) _TEST_TIMERS[#_TEST_TIMERS + 1] = { delay = delay, fn = fn } end }

function _TEST_RUN(limit, below)
  -- Run queued timers in order: at most `limit`, and only while the next one waits less than `below` seconds.
  local ran = 0
  while ran < limit and #_TEST_TIMERS > 0 and _TEST_TIMERS[1].delay < below do
    local timer = table.remove(_TEST_TIMERS, 1)
    _TEST_CLOCK = _TEST_CLOCK + timer.delay
    timer.fn()
    ran = ran + 1
  end
  return ran
end
"""

# A client without any Dungeon Journal call, like an older classic client.
NO_JOURNAL = r"""
EJ_GetNumTiers, EJ_GetTierInfo, EJ_GetCurrentTier, EJ_SelectTier = nil, nil, nil, nil
EJ_GetInstanceByIndex, EJ_SelectInstance, EJ_GetEncounterInfoByIndex, EJ_SelectEncounter = nil, nil, nil, nil
EJ_GetDifficulty, EJ_SetDifficulty, EJ_IsValidInstanceDifficulty = nil, nil, nil
EJ_GetLootFilter, EJ_SetLootFilter, EJ_ResetLootFilter, EJ_GetNumLoot, EJ_GetInstanceForMap = nil, nil, nil, nil, nil
C_EncounterJournal = nil
"""

# The game's own journal window, present but closed, with a dungeon and boss selected in it.
GUIDE = r"""
EncounterJournal = { instanceID = 900002, encounterID = 900021, _shown = false,
                     IsShown = function(self) return self._shown end }
_TEST_EJ.instance, _TEST_EJ.encounter = 900002, 900021
_TEST_EJ.selected[900002] = true
"""

ONE_UNIT_PER_STEP = "debugprofilestop = nil\n"

# Thirty dungeons of ten bosses with long ability text, and one dungeon three times that size: far
# more than the size budget holds.
LARGE = r"""
local filler = string.rep("Invented ability text for the size test. ", 8)
_TEST_TIERS = { { name = "Synthetic Tier One", dungeons = {}, raids = {} }, { name = "Synthetic Tier Two", dungeons = {}, raids = {} } }
_TEST_INSTANCES, _TEST_ENCOUNTERS, _TEST_SECTIONS = {}, {}, {}
for d = 1, 31 do
  local id = 910000 + d
  local name = d == 31 and "Mock Hoard" or ("Sample Vault " .. d)
  local instance = { name = name, text = "An invented place.", valid = { [23] = true }, encounters = {} }
  _TEST_INSTANCES[id] = instance
  _TEST_TIERS[1].dungeons[d] = id
  for b = 1, d == 31 and 30 or 10 do
    local encounterID = 920000 + d * 100 + b
    local root = 1000000 + d * 10000 + b * 100
    local loot = {}
    for i = 1, 40 do
      loot[i] = { itemID = root * 10 + i, name = "Example Item " .. i, slot = "Feet", armorType = "Plate", class = 0, slotType = 3 }
    end
    _TEST_ENCOUNTERS[encounterID] = { name = "Test Boss " .. d .. "-" .. b, text = "An invented boss.", root = root + 1, loot = loot }
    instance.encounters[b] = encounterID
    for s = 1, 40 do
      _TEST_SECTIONS[root + s] = { title = "Synthetic Ability " .. s, description = filler, siblingSectionID = s < 40 and root + s + 1 or nil }
    end
  end
end
"""


# ---------------------------------------------------------------- helpers

def game(changes="", journal=JOURNAL):
    """A fresh Lua 5.1 runtime with the stub game, the real addon file loaded, and the login save done."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(STUB + DISPLAY + journal + changes)
    lua.execute(ADDON_LUA.read_text(encoding="utf-8"))
    fire(lua, "PLAYER_ENTERING_WORLD")
    run_timers(lua)
    names = lua.globals()
    assert names.WoWCompanionDB.addon == "0.5.0"
    assert messages(lua) == [] and calls(lua) == []     # loading and saving print nothing and read no journal
    return lua


def fire(lua, event):
    names = lua.globals()
    listener = next(f for f in names._TEST_ALL_FRAMES.values() if f._scripts and f._scripts["OnEvent"])
    listener._scripts["OnEvent"](listener, event)


def run_timers(lua, limit=200_000, below=1e9):
    """Run queued timers; with `below`, stop before one that waits that many seconds or more."""
    return lua.globals()._TEST_RUN(limit, below)


def walk(lua, steps=200_000):
    """Run walk steps only: the 3-second name pass and the 2-second snapshot save stay queued."""
    return run_timers(lua, steps, 1)


def queued(lua):
    return [timer.delay for timer in lua.globals()._TEST_TIMERS.values()]


def wdj(lua, text=""):
    lua.globals().SlashCmdList["WOWCOMPANIONJOURNAL"](text)


def export(lua, text=""):
    wdj(lua, text)
    run_timers(lua)
    assert queued(lua) == []
    return saved(lua)


def saved(lua):
    return to_py(lua.globals().WoWCompanionJournalDB)


def to_py(value):
    """A Lua table as a dict, or as a list when its keys are 1..n. An empty table is an empty dict."""
    if lupa.lua_type(value) != "table":
        return int(value) if isinstance(value, float) and value.is_integer() else value
    keys = list(value.keys())
    if keys and sorted(keys, key=str) == sorted(range(1, len(keys) + 1), key=str):
        return [to_py(value[key]) for key in range(1, len(keys) + 1)]
    return {key: to_py(value[key]) for key in keys}


def messages(lua):
    found = list(lua.globals()._TEST_MESSAGES.values())
    assert all(text.startswith(PREFIX) for text in found)
    return [text[len(PREFIX):] for text in found]


def calls(lua):
    return list(lua.globals()._TEST_EJ_CALLS.values())


def state(lua):
    ej = lua.globals()._TEST_EJ
    return {"tier": ej.tier, "difficulty": ej.difficulty, "class": ej["class"], "spec": ej.spec, "slot": ej.slot}


def selection(lua):
    ej = lua.globals()._TEST_EJ
    return ej.instance, ej.encounter


CHANGING = re.compile(r"(EJ_Select\w+|EJ_Set\w+|EJ_Reset\w+|SetSlotFilter|ResetSlotFilter)\(")


def changing(found):
    """The calls that change journal state, in order."""
    return [call for call in found if CHANGING.match(call)]


def remember(lua):
    lua.execute("_TEST_EARLIER = WoWCompanionJournalDB")


def is_remembered(lua):
    """Whether the saved table is still the very table remember() saw, not an equal copy."""
    return lua.eval("WoWCompanionJournalDB ~= nil and WoWCompanionJournalDB == _TEST_EARLIER")


def by_name(db):
    return {instance["name"]: instance for instance in db["instances"]}


def bosses(instance):
    return [encounter["name"] for encounter in instance["encounters"]]


def lua_text(text):
    """A Python string as a Lua string literal."""
    return '"' + "".join(f"\\{byte}" for byte in text.encode("utf-8")) + '"'


# ---------------------------------------------------------------- a client without the journal

def test_a_client_without_journal_calls_says_so_and_walks_nothing():
    lua = game(NO_JOURNAL)
    assert lua.globals().WoWCompanionDB.sources.journal == "none"
    wdj(lua)
    assert messages(lua) == ["This client has no Dungeon Journal for addons to read. Type /reload so the companion knows."]
    assert queued(lua) == [] and calls(lua) == []
    db = saved(lua)
    assert set(db) == {"schema", "addon", "savedAt", "client", "status", "sources"}
    assert db["status"] == "no_api" and db["schema"] == 1 and db["addon"] == "0.5.0"
    assert db["sources"] == {"instances": "none", "tiers": "none", "sections": "none", "loot": "none",
                             "difficulty": "none", "rules": "C_GameRules", "lootFilter": "none"}
    assert db["client"] == {"version": "1.60.1", "build": "99999", "interface": 16001}


def test_the_main_snapshot_names_the_journal_source_and_reads_nothing_from_it():
    lua = game()
    assert lua.globals().WoWCompanionDB.sources.journal == "EJ"
    assert lua.globals().WoWCompanionJournalDB is None and calls(lua) == []


@pytest.mark.parametrize("missing", ["C_Timer.After = nil", "EJ_SelectInstance = nil", "EJ_GetInstanceByIndex = nil",
                                     "EJ_GetEncounterInfoByIndex = nil"])
def test_each_required_call_is_needed(missing):
    lua = game()
    lua.execute(missing)
    wdj(lua)
    assert saved(lua)["status"] == "no_api" and calls(lua) == [] and queued(lua) == []
    assert state(lua) == START


# ---------------------------------------------------------------- the whole export

def test_a_full_export_saves_the_layout_and_puts_every_setting_back():
    lua = game()
    wdj(lua)
    assert messages(lua) == [STARTED]
    assert lua.globals().WoWCompanionJournalDB is None      # nothing is saved until the walk is over
    run_timers(lua)
    db = saved(lua)
    assert messages(lua) == [STARTED, "Dungeon Journal saved: 3 dungeons and raids, 4 bosses, all with details." + RELOAD]
    assert state(lua) == START

    assert set(db) == {"schema", "addon", "savedAt", "client", "status", "sources", "skipped", "tiers", "instances",
                       "counts", "bytes"}
    assert (db["schema"], db["addon"], db["savedAt"], db["status"]) == (1, "0.5.0", 1790000000, "ok")
    assert db["client"] == {"version": "1.60.1", "build": "99999", "interface": 16001}
    assert db["sources"] == {"instances": "EJ", "tiers": "EJ", "sections": "C_EncounterJournal",
                             "loot": "C_EncounterJournal", "difficulty": "EJ", "rules": "C_GameRules",
                             "lootFilter": "cleared"}
    assert db["skipped"] == {}
    assert db["tiers"] == [{"index": 1, "name": "Synthetic Tier One"}, {"index": 2, "name": "Synthetic Tier Two"}]
    assert db["counts"] == {"instances": 3, "encounters": 4, "sections": 7, "loot": 5, "lootUnnamed": 0,
                            "detailed": 3, "failed": 0}
    assert 2400 < db["bytes"] <= BUDGET
    assert db["instances"] == [
        {"id": 900001, "name": "Example Depths", "raid": False, "tier": 1, "detail": True, "difficulty": 23,
         "text": "A synthetic dungeon under an invented hill.",
         "encounters": [
             {"id": 900011, "name": "Test Warden", "text": "The Test Warden guards the first hall.",
              "sections": [
                  {"title": "Overview", "text": "Fight the warden away from the edge."},
                  {"depth": 1, "title": "Synthetic Slam", "text": "Strikes the target for heavy damage."},
                  {"depth": 2, "title": "Mock Aftershock", "text": "Shakes the ground under the target."},
                  {"depth": 1, "title": "Sample Roar"}],
              "loot": [
                  {"id": 900101, "name": "Example Blade", "slot": "Main Hand"},
                  {"id": 900102, "name": "Sample Greaves", "slot": "Feet", "armor": "Plate"},
                  {"id": 900103, "name": "Mock Charm", "slot": "Trinket"}]},
             {"id": 900012, "name": "Sample Keeper", "text": "The Sample Keeper holds the last room.",
              "sections": [{"title": "Sample Volley", "text": "Fires a bolt at every player in sight."}],
              "loot": [{"id": 900104, "name": "Example Cloak", "slot": "Back"}]}]},
        {"id": 900002, "name": "Example Citadel", "raid": True, "tier": 1, "detail": True, "difficulty": 14,
         "text": "A synthetic raid on an invented peak.",
         "encounters": [
             {"id": 900021, "name": "Mock Overseer", "text": "The Mock Overseer watches the gate.",
              "sections": [{"title": "Synthetic Gaze", "text": "Looks at a random player."},
                           {"title": "Mock Summons", "text": "Calls two Example Guards."}],
              "loot": [{"id": 900121, "name": "Example Crown", "slot": "Head", "armor": "Cloth"}]}]},
        {"id": 900003, "name": "Sample Annex", "raid": False, "tier": 2, "detail": True, "difficulty": 23,
         "encounters": [{"id": 900031, "name": "Mock Sentry", "sections": {}, "loot": {}}]},
    ]


def test_the_restore_calls_come_last_and_in_order():
    lua = game()
    export(lua)
    found = changing(calls(lua))
    # Filters are cleared before anything is read, and the raid gets a difficulty it offers.
    assert found[:2] == ["EJ_ResetLootFilter()", "ResetSlotFilter()"]
    assert "EJ_SetDifficulty(14)" in found
    assert found[-4:] == ["EJ_SetDifficulty(23)", "EJ_SetLootFilter(7,70)", "SetSlotFilter(3)", "EJ_SelectTier(2)"]
    # Without the game's own journal window there is no instance or encounter to put back.
    assert selection(lua) != (None, None)


def test_with_the_games_journal_window_the_selected_instance_and_boss_go_back_first():
    lua = game(GUIDE)
    db = export(lua)
    assert db["status"] == "ok" and state(lua) == START
    assert selection(lua) == (900002, 900021)
    assert changing(calls(lua))[-6:] == ["EJ_SelectInstance(900002)", "EJ_SelectEncounter(900021)", "EJ_SetDifficulty(23)",
                                         "EJ_SetLootFilter(7,70)", "SetSlotFilter(3)", "EJ_SelectTier(2)"]


def test_every_boss_list_is_read_before_any_ability_or_loot():
    lua = game()
    export(lua)
    found = calls(lua)
    first_detail = min(index for index, call in enumerate(found)
                       if call.startswith(("GetSectionInfo(", "GetLootInfoByIndex(", "EJ_GetNumLoot(", "EJ_SelectEncounter(")))
    listed = {call for call in found[:first_detail] if call.startswith("EJ_GetEncounterInfoByIndex(1,")}
    assert listed == {f"EJ_GetEncounterInfoByIndex(1,{instance})" for instance in (900001, 900002, 900003)}
    # No difficulty is touched while listing either.
    assert not any(call.startswith("EJ_SetDifficulty(") for call in found[:first_detail])


def test_a_filtered_section_is_left_out_with_its_children_but_its_sibling_is_kept():
    lua = game()
    db = export(lua)
    titles = [section["title"] for section in by_name(db)["Example Depths"]["encounters"][0]["sections"]]
    assert titles == ["Overview", "Synthetic Slam", "Mock Aftershock", "Sample Roar"]
    assert "GetSectionInfo(900204)" in calls(lua) and "GetSectionInfo(900206)" not in calls(lua)


def test_the_time_slice_puts_several_units_in_one_step_and_one_without_a_fine_clock():
    sliced = game()
    wdj(sliced)
    with_clock = walk(sliced)
    single = game(ONE_UNIT_PER_STEP)
    wdj(single)
    without_clock = walk(single)
    assert saved(sliced) == saved(single) and saved(single)["status"] == "ok"
    # Two tiers, three boss lists, then one boss per unit (four bosses), each in its own step.
    assert without_clock == 2 + 3 + 4 and 1 < with_clock < without_clock


def test_each_step_selects_its_instance_again_in_case_something_else_changed_it():
    lua = game(ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, 7)                                         # the first dungeon's first boss is read
    assert calls(lua)[-1].startswith("GetLootInfoByIndex(") and queued(lua) == [0.02]
    lua.execute("EJ_SelectInstance(900003)")             # as another addon might between two frames
    run_timers(lua)
    db = saved(lua)
    assert db["status"] == "ok" and state(lua) == START
    assert by_name(db)["Example Depths"]["encounters"][1]["loot"] == [{"id": 900104, "name": "Example Cloak", "slot": "Back"}]


def test_the_named_dungeon_and_the_one_the_player_is_in_get_details_first():
    def first_detailed(text="", changes=""):
        lua = game(changes)
        export(lua, text)
        first = next(call for call in calls(lua) if call.startswith("EJ_IsValidInstanceDifficulty("))
        position = calls(lua).index(first)
        return next(call for call in reversed(calls(lua)[:position]) if call.startswith("EJ_SelectInstance("))

    assert first_detailed() == "EJ_SelectInstance(900003)"                    # the tier that was selected
    assert first_detailed("  CITADEL \t") == "EJ_SelectInstance(900002)"      # the name the player typed
    assert first_detailed(changes="_TEST_MAP_INSTANCE = 900001\n") == "EJ_SelectInstance(900001)"   # where the player is
    assert first_detailed("citadel", "_TEST_MAP_INSTANCE = 900001\n") == "EJ_SelectInstance(900002)"


# ---------------------------------------------------------------- text

MARKUP = ("|cffffd200Shakes|r the ground.|n$bullet;Move out of the |Hsynthetic:900201|h[cracked floor]|h. "
          "|T123456:16:16|t|A:synthetic-atlas:16:16|a |cnHIGHLIGHT_FONT_COLOR:Bright|r 5 || 6\tend\nline")


def test_markup_and_control_bytes_are_removed_like_the_reader_removes_them():
    lua = game(f"_TEST_SECTIONS[900211].description = {lua_text(MARKUP)}\n"
               f"_TEST_SECTIONS[900211].title = {lua_text('|cff00ff00Sample|r   Volley')}\n"
               f"_TEST_INSTANCES[900003].name = {lua_text('|cffff0000Sample|r Annex')}\n")
    db = export(lua)
    section = by_name(db)["Example Depths"]["encounters"][1]["sections"][0]
    assert section == {"title": "Sample Volley",
                       "text": "Shakes the ground. - Move out of the [cracked floor]. Bright 5 | 6 end line"}
    assert section["text"] == dj.clean(MARKUP, 300)
    assert "Sample Annex" in by_name(db)


@pytest.mark.parametrize("text, kept", [
    ("a" + "é" * 500, "a" + "é" * 149),          # 1,001 bytes: the cut would land inside a two-byte character
    ("…" * 400, "…" * 100),                      # three-byte characters, cut on a boundary
    ("ab" + "…" * 400, "ab" + "…" * 99),         # three-byte characters, cut two bytes in
    ("x" * 1000, "x" * 300),
    ("word " * 200, ("word " * 60).rstrip()),    # a cut that lands after a space does not keep it
])
def test_long_text_is_clipped_to_300_bytes_without_splitting_a_character(text, kept):
    lua = game(f"_TEST_SECTIONS[900211].description = {lua_text(text)}\n")
    section = by_name(export(lua))["Example Depths"]["encounters"][1]["sections"][0]
    assert section["text"] == kept and len(section["text"].encode("utf-8")) <= 300


def test_names_are_clipped_to_80_bytes_and_text_that_cleans_to_nothing_is_left_out():
    lua = game(f"_TEST_INSTANCES[900003].name = {lua_text('Sample Annex ' + 'n' * 200)}\n"
               f"_TEST_ENCOUNTERS[900031].text = {lua_text('|T1:0|t  |r')}\n"
               f"_TEST_SECTIONS[900211].title = {lua_text('  ')}\n")
    db = export(lua)
    annex = db["instances"][2]
    assert annex["name"] == "Sample Annex " + "n" * 67 and "text" not in annex["encounters"][0]
    assert by_name(db)["Example Depths"]["encounters"][1]["sections"] == [{"text": "Fires a bolt at every player in sight."}]


# ---------------------------------------------------------------- caps and runaway data

CAPS = r"""
-- One dungeon whose single interesting boss has more of everything than the caps allow.
local many = { name = "Sample Sprawl", valid = { [23] = true }, encounters = {} }
_TEST_INSTANCES[900004] = many
_TEST_TIERS[2].dungeons[2] = 900004
for b = 1, 35 do
  _TEST_ENCOUNTERS[930000 + b] = { name = "Test Boss " .. b, loot = {} }
  many.encounters[b] = 930000 + b
end
local loot = {}
for i = 1, 50 do loot[i] = { itemID = 940000 + i, name = "Example Item " .. i, slot = "Feet", armorType = "", class = 0, slotType = 3 } end
_TEST_ENCOUNTERS[930001].loot = loot
_TEST_ENCOUNTERS[930001].root = 950001
for s = 1, 50 do
  _TEST_SECTIONS[950000 + s] = { title = "Synthetic Ability " .. s, siblingSectionID = s < 50 and 950000 + s + 1 or nil }
end
-- Boss 2: a section that names itself as its sibling.
_TEST_ENCOUNTERS[930002].root = 951001
_TEST_SECTIONS[951001] = { title = "Mock Loop", siblingSectionID = 951001, firstChildSectionID = 951001 }
-- Boss 3: 500 siblings in a row that are all filtered out.
_TEST_ENCOUNTERS[930003].root = 952001
for s = 1, 500 do
  _TEST_SECTIONS[952000 + s] = { title = "Filtered " .. s, filteredByDifficulty = true, siblingSectionID = 952000 + s + 1 }
end
-- Boss 4: a sibling the game has no section for, and nesting deeper than the depth cap.
_TEST_ENCOUNTERS[930004].root = 953001
_TEST_SECTIONS[953001] = { title = "Sample Start", siblingSectionID = 953999, firstChildSectionID = 953002 }
for s = 2, 9 do
  _TEST_SECTIONS[953000 + s] = { title = "Nested " .. s, firstChildSectionID = s < 9 and 953000 + s + 1 or nil }
end
-- Boss 5: odd answers where IDs and rows should be.
_TEST_ENCOUNTERS[930005].root = "not a number"
_TEST_ENCOUNTERS[930006].root = -4
"""


def test_caps_cut_long_lists_and_say_so():
    lua = game(CAPS)
    db = export(lua)
    sprawl = by_name(db)["Sample Sprawl"]
    assert db["status"] == "ok" and state(lua) == START
    assert len(sprawl["encounters"]) == 30 and sprawl["encountersCut"] is True
    assert bosses(sprawl)[-1] == "Test Boss 30"
    first = sprawl["encounters"][0]
    assert len(first["sections"]) == 40 and first["sectionsCut"] is True
    assert len(first["loot"]) == 40 and first["lootCut"] is True
    assert "encountersCut" not in by_name(db)["Example Depths"]
    assert "sectionsCut" not in by_name(db)["Example Depths"]["encounters"][0]


def test_section_walks_end_on_loops_filtered_chains_missing_sections_and_deep_nesting():
    lua = game(CAPS)
    db = export(lua)
    found = calls(lua)
    loop, filtered, nested, odd, negative = by_name(db)["Sample Sprawl"]["encounters"][1:6]
    assert loop["sections"] == [{"title": "Mock Loop"}] and "sectionsCut" not in loop
    assert found.count("GetSectionInfo(951001)") == 1
    # 500 filtered siblings: nothing to record, and the walk stops at the call cap and says it was cut.
    assert filtered["sections"] == {} and filtered["sectionsCut"] is True
    assert sum(1 for call in found if call.startswith("GetSectionInfo(952")) == 160
    # A sibling without a section ends that branch; children deeper than the cap keep the cap's depth.
    assert "GetSectionInfo(953999)" in found
    assert [section.get("depth") for section in nested["sections"]] == [None, 1, 2, 3, 4, 5, 6, 6, 6]
    assert odd["sections"] == {} and negative["sections"] == {}


RUNAWAY_SAME = r"""
EJ_GetInstanceByIndex = function(index, raid)
  _TEST_EJ_CALLS[#_TEST_EJ_CALLS + 1] = "EJ_GetInstanceByIndex(" .. index .. "," .. tostring(raid) .. ")"
  return 900001, "Example Depths", "The same row for every index."
end
"""
RUNAWAY_TWO = r"""
EJ_GetInstanceByIndex = function(index, raid)
  _TEST_EJ_CALLS[#_TEST_EJ_CALLS + 1] = "EJ_GetInstanceByIndex(" .. index .. "," .. tostring(raid) .. ")"
  if index % 2 == 1 then return 900001, "Example Depths", nil end
  return 900003, "Sample Annex", nil
end
"""


def test_a_list_that_never_ends_is_bounded_and_adds_each_instance_once():
    lua = game(RUNAWAY_SAME)
    db = export(lua)
    asked = [call for call in calls(lua) if call.startswith("EJ_GetInstanceByIndex(")]
    assert len(asked) == 2 * 2 * 2                      # two tiers, two kinds: the repeat is seen on the second row
    assert bosses(db["instances"][0]) == ["Test Warden", "Sample Keeper"] and len(db["instances"]) == 1
    assert db["status"] == "ok" and state(lua) == START

    lua = game(RUNAWAY_TWO)
    db = export(lua)
    asked = [call for call in calls(lua) if call.startswith("EJ_GetInstanceByIndex(")]
    assert len(asked) == 2 * 2 * 200                    # the per-list cap
    assert [instance["name"] for instance in db["instances"]] == ["Example Depths", "Sample Annex"]
    assert db["status"] == "ok" and state(lua) == START


def test_more_instances_than_the_cap_are_cut_and_flagged():
    lua = game(r"""
for d = 1, 450 do
  _TEST_INSTANCES[960000 + d] = { name = "Sample Vault " .. d, valid = { [23] = true }, encounters = {} }
  _TEST_TIERS[1 + d % 2].dungeons[#_TEST_TIERS[1 + d % 2].dungeons + 1] = 960000 + d
end
""")
    db = export(lua)
    assert len(db["instances"]) == 400 and db["instancesCut"] is True and db["counts"]["instances"] == 400
    assert state(lua) == START


# ---------------------------------------------------------------- stops: combat, the journal window, time

def test_combat_at_the_start_refuses_and_changes_nothing():
    lua = game()
    lua.execute("_TEST_COMBAT = true")
    wdj(lua)
    assert messages(lua) == ["Not while in combat. Run /wdj again after the fight."]
    assert calls(lua) == [] and queued(lua) == [] and state(lua) == START
    assert lua.globals().WoWCompanionJournalDB is None


def test_the_journal_window_open_at_the_start_refuses_and_changes_nothing():
    lua = game(GUIDE)
    lua.execute("EncounterJournal._shown = true")
    wdj(lua)
    assert messages(lua) == ["Close the Adventure Guide window first, then run /wdj again."]
    assert calls(lua) == [] and queued(lua) == [] and state(lua) == START
    assert lua.globals().WoWCompanionJournalDB is None


STOPS = {
    "combat": ("_TEST_COMBAT = true", "combat started"),
    "journal_open": ("EncounterJournal._shown = true", "the Adventure Guide was opened"),
    "time": ("_TEST_CLOCK = _TEST_CLOCK + 181", "it took too long"),
}


@pytest.mark.parametrize("reason", sorted(STOPS))
@pytest.mark.parametrize("after", range(0, 9))
def test_a_stop_after_any_step_puts_every_setting_back(reason, after):
    trigger, words = STOPS[reason]
    lua = game(GUIDE + ONE_UNIT_PER_STEP)
    wdj(lua)
    assert walk(lua, after) == after and queued(lua) == [0.02]
    lua.execute(trigger)
    assert walk(lua) == 1 and queued(lua) == []          # the next step stops; nothing polls or resumes
    assert state(lua) == START and selection(lua) == (900002, 900021)
    db = saved(lua)
    assert (db["status"], db["stopped"]) == ("partial", reason)
    assert "errorPhase" not in db and "restoreFailed" not in db
    detailed = [instance for instance in db["instances"] if instance["detail"]]
    assert db["counts"]["detailed"] == len(detailed) < 3
    for instance in db["instances"]:                     # whole or index-only, never half an instance
        for encounter in instance["encounters"]:
            assert ("sections" in encounter) == instance["detail"] == ("loot" in encounter)
    assert messages(lua)[-1] == (f"Stopped ({words}). Saved {len(db['instances'])} dungeons and raids, "
                                 f"{len(detailed)} with details. Run /wdj again out of combat." + RELOAD)
    # The stop ends the run: a later /wdj starts a new one.
    lua.execute("_TEST_COMBAT = false; EncounterJournal._shown = false")
    assert export(lua)["status"] == "ok" and state(lua) == START


# The fine clock never advances, so without a stop the whole walk would run in one step. The stop is
# set off inside the raid's boss-list unit, as combat or the player could between two calls.
IN_ONE_STEP = r"""
debugprofilestop = function() return 0 end
local realSelect = EJ_SelectInstance
EJ_SelectInstance = function(id)
  realSelect(id)
  if id == 900002 and _TEST_TRIGGER then
    _TEST_TRIGGER = nil
    _TEST_TRIGGER_RUN()
  end
end
"""


@pytest.mark.parametrize("reason", sorted(STOPS))
def test_a_stop_inside_a_step_is_seen_before_the_next_unit(reason):
    trigger, words = STOPS[reason]
    lua = game(GUIDE + IN_ONE_STEP + f"function _TEST_TRIGGER_RUN() {trigger} end\n")
    lua.execute("_TEST_TRIGGER = true")
    wdj(lua)
    assert walk(lua) == 1 and queued(lua) == []          # the same step stopped: no further unit, no new timer
    found = calls(lua)
    assert "EJ_GetEncounterInfoByIndex(1,900002)" in found       # the unit that was under way finished
    assert "EJ_GetEncounterInfoByIndex(1,900003)" not in found   # the next one never started
    assert not any(call.startswith(("GetSectionInfo(", "EJ_SetDifficulty(")) for call in found)   # no detail was read
    assert state(lua) == START and selection(lua) == (900002, 900021)
    db = saved(lua)
    assert (db["status"], db["stopped"], db["counts"]["detailed"]) == ("partial", reason, 0)
    assert bosses(by_name(db)["Example Citadel"]) == ["Mock Overseer"] and bosses(by_name(db)["Sample Annex"]) == []
    assert messages(lua)[-1] == f"Stopped ({words}). Saved 3 dungeons and raids, 0 with details. Run /wdj again out of combat." + RELOAD


def test_an_error_in_a_step_outside_any_unit_ends_the_run_with_everything_put_back():
    lua = game(GUIDE + "local fine = debugprofilestop\n"
                       "debugprofilestop = function() if _TEST_BAD_CLOCK then error('synthetic failure') end return fine() end\n")
    wdj(lua)
    assert walk(lua, 1) == 1 and queued(lua) == [0.02]
    lua.execute("_TEST_BAD_CLOCK = true")
    assert walk(lua) == 1 and queued(lua) == []
    db = saved(lua)
    assert (db["status"], db["stopped"]) == ("partial", "error") and db["errorPhase"] in dj.PHASES
    assert state(lua) == START and selection(lua) == (900002, 900021)
    assert messages(lua)[-1].startswith("Stopped (an error). Saved ")
    lua.execute("_TEST_BAD_CLOCK = false")
    assert export(lua)["status"] == "ok" and state(lua) == START


@pytest.mark.parametrize("after", range(0, 9))
def test_logout_or_reload_during_a_walk_puts_every_setting_back_and_saves_nothing(after):
    lua = game(GUIDE + ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, after)
    read_before = [call for call in calls(lua) if not CHANGING.match(call)]
    fire(lua, "PLAYER_LOGOUT")
    assert state(lua) == START and selection(lua) == (900002, 900021)
    assert lua.globals().WoWCompanionJournalDB is None and messages(lua) == [STARTED]
    # Putting back only sets and checks the settings: no list, boss, section or loot is read at unload.
    read_at_unload = [call for call in calls(lua) if not CHANGING.match(call)][len(read_before):]
    assert set(read_at_unload) <= {"EJ_GetDifficulty()", "EJ_GetLootFilter()", "GetSlotFilter()", "EJ_GetCurrentTier()"}
    asked = len(calls(lua))
    run_timers(lua)                                      # the walk's queued step finds its run gone
    assert len(calls(lua)) == asked and lua.globals().WoWCompanionJournalDB is None and messages(lua) == [STARTED]


def test_logout_with_a_name_pass_pending_keeps_the_saved_table_and_ends_the_pass():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    remember(lua)
    lua.execute('_TEST_ITEM_NAMES = { [900101] = "Example Blade" }')
    fire(lua, "PLAYER_LOGOUT")
    run_timers(lua)
    assert is_remembered(lua) and saved(lua)["counts"]["lootUnnamed"] == 5 and messages(lua) == [STARTED]
    assert state(lua) == START


def test_a_stop_leaves_an_earlier_better_export_in_place():
    lua = game(ONE_UNIT_PER_STEP)
    first = export(lua)
    assert first["status"] == "ok"
    remember(lua)
    wdj(lua)
    walk(lua, 7)                                         # into the details: one instance done, two to go
    lua.execute("_TEST_COMBAT = true")
    run_timers(lua)
    assert is_remembered(lua) and saved(lua) == first
    assert messages(lua)[-1] == "Stopped (combat started). Kept the earlier Dungeon Journal."
    assert state(lua) == START


def test_a_stop_replaces_an_earlier_export_that_holds_no_more():
    lua = game(ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, 6)
    lua.execute("_TEST_COMBAT = true")
    run_timers(lua)
    assert saved(lua)["counts"]["detailed"] == 1
    lua.execute("_TEST_COMBAT = false")
    wdj(lua)
    walk(lua, 7)                                         # the same point one unit later: also one detailed
    lua.execute("_TEST_CLOCK = _TEST_CLOCK + 181")
    run_timers(lua)
    assert (saved(lua)["stopped"], saved(lua)["counts"]["detailed"]) == ("time", 1)


# ---------------------------------------------------------------- item names

NAMELESS = "_TEST_NAMELESS = true\n"


def test_item_names_come_in_one_later_pass_after_the_table_is_saved_and_the_state_restored():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    # The walk is over: the table is saved and every setting is back before the name timer runs.
    assert queued(lua) == [3] and state(lua) == START
    assert messages(lua) == [STARTED]
    waiting = saved(lua)
    assert waiting["status"] == "ok" and waiting["counts"]["lootUnnamed"] == 5
    assert by_name(waiting)["Example Depths"]["encounters"][0]["loot"] == [{"id": 900101}, {"id": 900102}, {"id": 900103}]

    lua.execute("""
_TEST_ITEM_NAMES = { [900101] = "Example Blade", [900102] = "|cffa335eeSample Greaves|r", [900121] = "Example Crown" }
_TEST_ITEM_KINDS = {
  [900102] = { type = "Armor", subType = "Plate", equipLocation = "INVTYPE_FEET", classID = 4 },
  [900121] = { type = "Armor", subType = "Cloth", equipLocation = "INVTYPE_HEAD", classID = 4 },
  [900101] = { type = "Weapon", subType = "Synthetic Swords", equipLocation = "INVTYPE_UNKNOWN_SLOT", classID = 2 },
  [900104] = { type = "Armor", subType = "Cloth", equipLocation = "SlashCmdList", classID = 4 },
}""")
    before = len(calls(lua))
    assert run_timers(lua) == 1 and queued(lua) == []
    assert len(calls(lua)) == before and state(lua) == START        # the name pass touches no journal call
    db = saved(lua)
    assert by_name(db)["Example Depths"]["encounters"][0]["loot"] == [
        {"id": 900101, "name": "Example Blade"},                     # a weapon: no armor type, no known slot text
        {"id": 900102, "name": "Sample Greaves", "slot": "Feet", "armor": "Plate"},
        {"id": 900103}]                                               # still unknown: the ID stays
    assert by_name(db)["Example Depths"]["encounters"][1]["loot"] == [{"id": 900104, "armor": "Cloth"}]
    assert by_name(db)["Example Citadel"]["encounters"][0]["loot"] == [
        {"id": 900121, "name": "Example Crown", "slot": "Head", "armor": "Cloth"}]
    assert db["counts"]["lootUnnamed"] == 2 and db["counts"]["loot"] == 5
    assert waiting["bytes"] < db["bytes"] <= BUDGET
    assert messages(lua)[1:] == ["Dungeon Journal saved: 3 dungeons and raids, 4 bosses, all with details. "
                                 "2 item names were not loaded yet; run /wdj again later for them." + RELOAD]


def test_a_pending_name_pass_counts_as_busy_and_fills_nothing_in_combat():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    wdj(lua)
    wdj(lua, "clear")
    assert messages(lua)[1:] == ["Already reading the Dungeon Journal."] * 2
    assert queued(lua) == [3] and lua.globals().WoWCompanionJournalDB is not None
    lua.execute('_TEST_COMBAT = true; _TEST_ITEM_NAMES = { [900101] = "Example Blade" }')
    run_timers(lua)
    assert saved(lua)["counts"]["lootUnnamed"] == 5
    assert messages(lua)[-1].endswith("5 item names were not loaded yet; run /wdj again later for them." + RELOAD)
    # The pass is over, so the next export starts.
    lua.execute("_TEST_COMBAT = false; _TEST_NAMELESS = false")
    assert export(lua)["counts"]["lootUnnamed"] == 0


def test_the_name_pass_does_nothing_for_a_table_that_was_replaced():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    lua.execute('WoWCompanionJournalDB = { schema = 1, marker = "another table" }; _TEST_ITEM_NAMES = { [900101] = "Example Blade" }')
    said = len(messages(lua))
    run_timers(lua)
    assert saved(lua) == {"schema": 1, "marker": "another table"} and len(messages(lua)) == said
    lua.execute("WoWCompanionJournalDB = nil; _TEST_NAMELESS = false")
    assert export(lua)["status"] == "ok"                 # and it no longer counts as busy


def test_a_name_pass_whose_timer_never_comes_back_stops_counting_as_busy():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    lua.execute("_TEST_TIMERS = {}; _TEST_CLOCK = _TEST_CLOCK + 7")
    wdj(lua)
    assert messages(lua)[-1] == "Already reading the Dungeon Journal."
    lua.execute("_TEST_CLOCK = _TEST_CLOCK + 2; _TEST_NAMELESS = false")
    assert export(lua)["status"] == "ok" and messages(lua)[-2] == STARTED


def test_names_that_would_pass_the_size_budget_are_left_for_a_later_run():
    lua = game(NAMELESS)
    wdj(lua)
    walk(lua)
    lua.execute('_TEST_ITEM_NAMES = { [900101] = "Example Blade", [900102] = "Sample Greaves" }')
    lua.globals().WoWCompanionJournalDB.bytes = BUDGET - 60      # room for one 13-byte name, not for two
    run_timers(lua)
    db = saved(lua)
    assert by_name(db)["Example Depths"]["encounters"][0]["loot"][:2] == [{"id": 900101, "name": "Example Blade"}, {"id": 900102}]
    assert db["bytes"] <= BUDGET and db["counts"]["lootUnnamed"] == 4


# ---------------------------------------------------------------- the size budget

def test_a_journal_larger_than_the_budget_lists_everything_and_details_what_fits():
    lua = game(LARGE)
    db = export(lua)
    assert (db["status"], db["stopped"]) == ("partial", "budget") and state(lua) == START
    assert db["bytes"] <= BUDGET
    assert len(db["instances"]) == 31 and "instancesCut" not in db
    assert [len(instance["encounters"]) for instance in db["instances"]] == [10] * 30 + [30]
    detailed = [instance["name"] for instance in db["instances"] if instance["detail"]]
    assert detailed == [f"Sample Vault {n}" for n in range(1, len(detailed) + 1)] and 2 <= len(detailed) < 31
    for instance in db["instances"]:
        for encounter in instance["encounters"]:
            if instance["detail"]:
                assert len(encounter["sections"]) == 40 and len(encounter["loot"]) == 40
            else:
                assert set(encounter) == {"id", "name"}
        assert ("text" in instance) == instance["detail"] == ("difficulty" in instance)
    assert db["counts"]["detailed"] == len(detailed) and db["counts"]["encounters"] == 330
    assert messages(lua)[-1] == (f"Dungeon Journal saved: 31 dungeons and raids, 330 bosses; {len(detailed)} have details "
                                 "(size limit). For another one, type /wdj and its name." + RELOAD)
    # It stopped after three instances that did not fit, not after trying all of them.
    assert calls(lua).count("EJ_IsValidInstanceDifficulty(23)") == len(detailed) + 3

    # Naming one puts it first, and the result replaces the table even though it details fewer.
    named = export(lua, "vault 30")
    assert by_name(named)["Sample Vault 30"]["detail"] is True and named["counts"]["detailed"] == len(detailed)
    fewer = export(lua, "hoard")
    assert by_name(fewer)["Mock Hoard"]["detail"] is True
    assert fewer["counts"]["detailed"] < len(detailed) and fewer["stopped"] == "budget" and fewer["bytes"] <= BUDGET
    assert by_name(fewer)["Sample Vault 30"]["detail"] is False
    assert state(lua) == START


# ---------------------------------------------------------------- game rules

def test_the_rule_that_turns_the_journal_off_is_respected_without_one_journal_call():
    for rules in ("_TEST_RULES[101] = true", "_TEST_RULES[102] = true; _TEST_RULES[103] = true"):
        lua = game()
        lua.execute(rules)
        wdj(lua)
        assert messages(lua) == ["The Dungeon Journal is turned off in this game mode. Type /reload so the companion knows."]
        assert calls(lua) == [] and queued(lua) == [] and state(lua) == START
        db = saved(lua)
        assert set(db) == {"schema", "addon", "savedAt", "client", "status", "sources"} and db["status"] == "disabled"
        assert db["sources"]["instances"] == "EJ" and db["sources"]["rules"] == "C_GameRules"


@pytest.mark.parametrize("rule, key, kept", [(102, "dungeons", ["Example Citadel"]),
                                             (103, "raids", ["Example Depths", "Sample Annex"])])
def test_a_rule_for_one_kind_skips_that_kind_only(rule, key, kept):
    lua = game()
    lua.execute(f"_TEST_RULES[{rule}] = true")
    db = export(lua)
    assert [instance["name"] for instance in db["instances"]] == kept
    assert db["skipped"] == {key: True} and db["status"] == "ok" and state(lua) == START
    asked = {call.rsplit(",", 1)[1] for call in calls(lua) if call.startswith("EJ_GetInstanceByIndex(")}
    assert asked == {"true)" if key == "dungeons" else "false)"}


@pytest.mark.parametrize("change", [
    'C_GameRules.IsGameRuleActive = function() error("synthetic failure") end',
    "Enum.GameRule = { }",
    "Enum.GameRule = nil",
    "C_GameRules = nil",
    "Enum = nil",
])
def test_a_rule_that_cannot_be_read_counts_as_not_active(change):
    lua = game()
    lua.execute("_TEST_RULES[101] = true; " + change)
    db = export(lua)
    assert db["status"] == "ok" and len(db["instances"]) == 3 and state(lua) == START
    assert db["sources"]["rules"] == ("C_GameRules" if "IsGameRuleActive" in change or "{ }" in change else "none")


# ---------------------------------------------------------------- a run without data never erases a good export

NO_DATA = {
    "disabled": ("_TEST_RULES[101] = true", "The Dungeon Journal is turned off in this game mode."),
    "no_api": ("EJ_GetInstanceByIndex = nil", "This client has no Dungeon Journal for addons to read."),
    "empty": ("_TEST_TIERS = { { name = 'Synthetic Tier One', dungeons = {}, raids = {} } }",
              "The Dungeon Journal returned no dungeons or raids. Try /wdj once more in a minute."),
}


@pytest.mark.parametrize("status", sorted(NO_DATA))
def test_a_run_without_data_keeps_an_earlier_export_of_the_same_build(status):
    change, line = NO_DATA[status]
    lua = game()
    first = export(lua)
    remember(lua)
    lua.execute(change)
    export(lua)
    assert is_remembered(lua) and saved(lua) == first
    assert messages(lua)[-1] == line + " Kept the earlier saved copy."
    assert state(lua) == START


@pytest.mark.parametrize("status", sorted(NO_DATA))
def test_a_run_without_data_replaces_an_export_from_another_build_or_none(status):
    change, line = NO_DATA[status]
    lua = game()
    export(lua)
    lua.execute('GetBuildInfo = function() return "1.60.2", "88888", "", 16001 end; ' + change)
    db = export(lua)
    assert db["status"] == status and db["client"]["build"] == "88888" and not db.get("instances")
    assert messages(lua)[-1] == line + " Type /reload so the companion knows."
    assert state(lua) == START


def test_an_empty_journal_saves_the_empty_state_when_nothing_better_exists():
    lua = game()
    lua.execute(NO_DATA["empty"][0])
    db = export(lua)
    assert db["status"] == "empty" and "stopped" not in db and db["instances"] == {}
    assert db["counts"] == {"instances": 0, "encounters": 0, "sections": 0, "loot": 0, "lootUnnamed": 0,
                            "detailed": 0, "failed": 0}
    assert state(lua) == START
    # A table that is not a good export (another layout, or no instances) does not block a new one.
    for junk in ('{ schema = 2, instances = { { id = 1 } }, client = { build = "99999" } }', '{ schema = 1, instances = {} }',
                 '{ schema = 1, instances = "odd", counts = "odd" }', '"text"'):
        lua.execute("WoWCompanionJournalDB = " + junk)
        assert export(lua)["status"] == "empty"


# ---------------------------------------------------------------- errors

def test_an_instance_whose_boss_list_fails_is_marked_and_the_walk_goes_on():
    lua = game()
    lua.execute('_TEST_FAIL["EJ_SelectInstance"] = 900002')
    db = export(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", "encounters")
    citadel = by_name(db)["Example Citadel"]
    assert citadel == {"id": 900002, "name": "Example Citadel", "raid": True, "tier": 1, "detail": False,
                       "failed": True, "encounters": {}}
    assert by_name(db)["Example Depths"]["detail"] is True and by_name(db)["Sample Annex"]["detail"] is True
    assert db["counts"]["failed"] == 1 and db["counts"]["detailed"] == 2 and state(lua) == START
    assert messages(lua)[-1] == ("Stopped (an error). Saved 3 dungeons and raids, 2 with details. "
                                 "Run /wdj again out of combat." + RELOAD)


@pytest.mark.parametrize("call, value, phase", [("GetSectionInfo", 900222, "sections"),
                                                ("EJ_SelectEncounter", 900021, "loot"),
                                                ("GetLootInfoByIndex", True, "loot")])
def test_an_instance_whose_details_fail_keeps_its_boss_names_only(call, value, phase):
    lua = game()
    lua.globals()._TEST_FAIL[call] = value
    db = export(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", phase)
    citadel = by_name(db)["Example Citadel"]
    assert citadel["failed"] is True and citadel["detail"] is False
    assert citadel["encounters"] == [{"id": 900021, "name": "Mock Overseer"}] and "text" not in citadel
    assert by_name(db)["Sample Annex"]["detail"] is True       # it has no loot rows, so no loot call fails
    assert state(lua) == START


def test_a_boss_list_that_changes_between_listing_and_reading_fails_that_instance():
    lua = game(ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, 5)                                             # both tiers and all three boss lists
    lua.execute("_TEST_INSTANCES[900001].encounters = { 900012, 900011 }")
    run_timers(lua)
    db = saved(lua)
    depths = by_name(db)["Example Depths"]
    assert depths["failed"] is True and depths["detail"] is False and db["errorPhase"] == "encounters"
    assert bosses(depths) == ["Test Warden", "Sample Keeper"] and "sections" not in depths["encounters"][0]


def test_the_walk_stops_after_five_failed_instances():
    lua = game(r"""
for d = 1, 8 do
  _TEST_INSTANCES[970000 + d] = { name = "Sample Vault " .. d, valid = { [23] = true }, encounters = { 900031 } }
  _TEST_TIERS[1].dungeons[d] = 970000 + d
end
_TEST_TIERS[1].raids, _TEST_TIERS[2].dungeons = {}, {}
""")
    lua.execute('_TEST_FAIL["EJ_GetNumLoot"] = true')
    db = export(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", "loot")
    assert [instance.get("failed", False) for instance in db["instances"]] == [True] * 5 + [False] * 3
    assert db["counts"] == {"instances": 8, "encounters": 8, "sections": 0, "loot": 0, "lootUnnamed": 0,
                            "detailed": 0, "failed": 5}
    assert sum(1 for call in calls(lua) if call.startswith("EJ_GetNumLoot(")) == 5
    assert state(lua) == START


@pytest.mark.parametrize("answer", ["nil", "0", '"none"', "-3"])
def test_no_tier_count_reads_the_selected_tier_in_one_pass(answer):
    lua = game()
    lua.execute(f"EJ_GetNumTiers = function() return {answer} end")
    db = export(lua)
    assert [instance["name"] for instance in db["instances"]] == ["Sample Annex"]     # tier 2 was selected
    assert db["instances"][0]["tier"] == 0 and db["tiers"] == {} and db["sources"]["tiers"] == "none"
    assert db["status"] == "ok" and state(lua) == START
    assert not any(call.startswith("EJ_SelectTier(") for call in calls(lua))


def test_a_client_without_tier_calls_reads_one_pass_and_selects_no_tier():
    lua = game()
    lua.execute("EJ_SelectTier = nil; EJ_GetCurrentTier = function() error('synthetic failure') end")
    db = export(lua)
    assert [instance["name"] for instance in db["instances"]] == ["Sample Annex"] and db["sources"]["tiers"] == "none"
    assert state(lua) == START


def test_a_tier_whose_current_value_cannot_be_read_is_never_selected():
    lua = game()
    lua.execute("EJ_GetCurrentTier = function() return nil end")
    db = export(lua)
    assert db["sources"]["tiers"] == "none" and state(lua) == START
    assert not any(call.startswith("EJ_SelectTier(") for call in calls(lua))


def test_a_failed_tier_count_is_an_error_but_the_single_pass_still_runs():
    lua = game()
    lua.execute('_TEST_FAIL["EJ_GetNumTiers"] = true')
    db = export(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", "tiers")
    assert [instance["name"] for instance in db["instances"]] == ["Sample Annex"] and db["counts"]["detailed"] == 1
    assert state(lua) == START


def test_an_error_while_listing_with_nothing_found_is_partial_not_empty_and_the_snapshot_still_saves():
    lua = game()
    lua.execute('_TEST_FAIL["EJ_GetInstanceByIndex"] = true')
    db = export(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", "instances")
    assert db["instances"] == {} and db["counts"]["failed"] == 0
    assert messages(lua)[-1] == ("Stopped (an error). Saved 0 dungeons and raids, 0 with details. "
                                 "Run /wdj again out of combat." + RELOAD)
    assert state(lua) == START
    lua.execute("WoWCompanionDB = {}")
    fire(lua, "QUEST_LOG_UPDATE")
    run_timers(lua)
    assert lua.globals().WoWCompanionDB.addon == "0.5.0" and lua.globals().WoWCompanionDB.sources.journal == "EJ"


def test_a_failed_listing_does_not_replace_a_good_export():
    lua = game()
    first = export(lua)
    lua.execute('_TEST_FAIL["EJ_GetInstanceByIndex"] = true')
    export(lua)
    assert saved(lua) == first and messages(lua)[-1] == "Stopped (an error). Kept the earlier Dungeon Journal."
    assert state(lua) == START


def test_an_error_stop_with_fewer_details_keeps_the_earlier_export():
    lua = game()
    first = export(lua)
    lua.execute('_TEST_FAIL["GetSectionInfo"] = 900221')
    export(lua)
    assert saved(lua) == first and messages(lua)[-1] == "Stopped (an error). Kept the earlier Dungeon Journal."
    assert state(lua) == START


# ---------------------------------------------------------------- restore failures

def test_a_restore_call_that_fails_is_reported_and_the_other_settings_still_go_back():
    lua = game(GUIDE)
    lua.execute('_TEST_FAIL["EJ_SetDifficulty"] = 23')
    db = export(lua)
    assert db["restoreFailed"] is True and db["status"] == "ok"
    assert {**state(lua), "difficulty": 23} == START and state(lua)["difficulty"] == 14
    assert selection(lua) == (900002, 900021)
    assert changing(calls(lua))[-6:] == ["EJ_SelectInstance(900002)", "EJ_SelectEncounter(900021)", "EJ_SetDifficulty(23)",
                                         "EJ_SetLootFilter(7,70)", "SetSlotFilter(3)", "EJ_SelectTier(2)"]
    assert messages(lua)[-2] == NOT_RESTORED and messages(lua)[-1].startswith("Dungeon Journal saved: 3")


def test_a_selected_instance_that_cannot_be_put_back_is_reported_and_its_boss_is_not_selected():
    lua = game(GUIDE)
    lua.execute('_TEST_FAIL["EJ_SelectInstance"] = 900002')
    db = export(lua)
    assert db["restoreFailed"] is True and by_name(db)["Example Citadel"]["failed"] is True
    assert state(lua) == START
    # The raid was never read, so no difficulty was set and none is put back.
    assert changing(calls(lua))[-4:] == ["EJ_SelectInstance(900002)", "EJ_SetLootFilter(7,70)", "SetSlotFilter(3)",
                                         "EJ_SelectTier(2)"]
    assert "EJ_SelectEncounter(900021)" not in calls(lua) and "EJ_SetDifficulty(23)" not in calls(lua)
    assert messages(lua)[-2] == NOT_RESTORED and messages(lua)[-1].startswith("Stopped (an error). Saved 3")


# Each setter ignores the one value the walk has to put back, as a client that refuses it would.
REFUSES = {
    "difficulty": "local set = EJ_SetDifficulty; EJ_SetDifficulty = function(id) if id ~= 23 then set(id) end end\n",
    "class": ("local set = EJ_SetLootFilter; "
              "EJ_SetLootFilter = function(class, spec) if class ~= 7 then set(class, spec) end end\n"),
    "slot": ("local set = C_EncounterJournal.SetSlotFilter; "
             "C_EncounterJournal.SetSlotFilter = function(slot) if slot ~= 3 then set(slot) end end\n"),
    "tier": "local set = EJ_SelectTier; EJ_SelectTier = function(tier) if tier ~= 2 then set(tier) end end\n",
}


@pytest.mark.parametrize("setting", sorted(REFUSES))
def test_a_setting_that_does_not_take_is_reported_and_the_others_still_go_back(setting):
    lua = game(REFUSES[setting])
    db = export(lua)
    assert db["restoreFailed"] is True and NOT_RESTORED in messages(lua)
    assert state(lua)[setting] != START[setting]
    paired = {"class": ("class", "spec")}.get(setting, (setting,))      # the class filter is one call for two values
    assert {key: value for key, value in state(lua).items() if key not in paired} == {
        key: value for key, value in START.items() if key not in paired}
    report = dj.report(dj.snapshot_of({"WoWCompanionJournalDB": savedvars.parse(game_file({"J": db}))["J"]}), 0, now=0)
    assert report["restore_failed"] is True and dj.WARN_RESTORE in report["warnings"]


# Selecting an instance that does not offer the current difficulty moves the journal to one it does, as
# a client may do by itself. The walk then never sets a difficulty, but the start value must still come back.
MOVES_DIFFICULTY = r"""
local select = EJ_SelectInstance
EJ_SelectInstance = function(id)
  select(id)
  local instance = _TEST_INSTANCES[id]
  if instance and not instance.valid[_TEST_EJ.difficulty] then
    for _, d in ipairs({1, 2, 14, 23}) do if instance.valid[d] then _TEST_EJ.difficulty = d break end end
  end
end
"""


@pytest.mark.parametrize("changes", ["", GUIDE], ids=["no_window", "window"])
def test_a_difficulty_moved_by_selecting_an_instance_is_put_back(changes):
    lua = game(changes + MOVES_DIFFICULTY)
    db = export(lua)
    found = changing(calls(lua))
    assert not any(call.startswith("EJ_SetDifficulty(") and call != "EJ_SetDifficulty(23)" for call in found)
    assert "EJ_SetDifficulty(23)" in found                 # the walk set none; the restore puts the start one back
    assert state(lua) == START and "restoreFailed" not in db
    assert NOT_RESTORED not in messages(lua) and messages(lua)[-1].startswith("Dungeon Journal saved: 3")


def test_a_moved_difficulty_that_cannot_be_put_back_is_reported():
    lua = game(MOVES_DIFFICULTY + REFUSES["difficulty"])
    db = export(lua)
    assert db["restoreFailed"] is True and state(lua)["difficulty"] != 23
    assert messages(lua)[-2] == NOT_RESTORED


def test_a_difficulty_left_alone_is_not_set_again():
    lua = game("_TEST_EJ.difficulty = 14\n" + MOVES_DIFFICULTY)
    lua.execute("for _, instance in pairs(_TEST_INSTANCES) do instance.valid[14] = true end")
    db = export(lua)
    assert not any(call.startswith("EJ_SetDifficulty(") for call in calls(lua))
    assert state(lua)["difficulty"] == 14 and "restoreFailed" not in db


def test_a_difficulty_moved_by_putting_the_tier_back_is_reported():
    restoring = ("local select = EJ_SelectTier\n"
                 "EJ_SelectTier = function(tier) select(tier) if tier == 2 then _TEST_EJ.difficulty = 1 end end\n")
    lua = game(restoring)
    db = export(lua)
    assert changing(calls(lua))[-1] == "EJ_SelectTier(2)" and state(lua)["difficulty"] == 1
    assert db["restoreFailed"] is True and messages(lua)[-2] == NOT_RESTORED


# ---------------------------------------------------------------- awkward input

@pytest.mark.parametrize("text", ["a(b", "%", "[", "%s", "citadel)", ".*", "x" * 300, "é" * 100, "\t  ", None])
def test_awkward_arguments_complete(text):
    lua = game()
    db = export(lua, text)
    assert db["status"] == "ok" and len(db["instances"]) == 3 and state(lua) == START


def test_a_name_with_pattern_characters_is_matched_as_plain_text():
    lua = game('_TEST_INSTANCES[900002].name = "Example (Mock) Citadel%"\n')
    export(lua, "(mock) citadel%")
    first = next(call for call in calls(lua) if call.startswith("EJ_IsValidInstanceDifficulty("))
    assert calls(lua)[calls(lua).index(first) - 2] == "EJ_SelectInstance(900002)"


def test_an_unknown_map_is_never_passed_to_the_journal():
    lua = game()
    lua.execute("_TEST_PLAYER_MAP = nil")
    assert export(lua)["status"] == "ok"
    assert not any(call.startswith("EJ_GetInstanceForMap(") for call in calls(lua))
    known = game()
    assert export(known)["status"] == "ok" and "EJ_GetInstanceForMap(9001)" in calls(known)


# ---------------------------------------------------------------- stuck runs

def test_an_error_while_building_the_table_leaves_no_run_behind():
    lua = game()
    lua.execute('GetServerTime = function() error("synthetic failure") end')
    wdj(lua)
    run_timers(lua)
    assert messages(lua) == [STARTED, "Stopped (an error). Nothing was changed."]
    assert lua.globals().WoWCompanionJournalDB is None and state(lua) == START
    lua.execute("GetServerTime = function() return 1790000000 end")
    assert export(lua)["status"] == "ok" and messages(lua)[2] == STARTED


def test_an_error_while_building_keeps_an_earlier_export():
    lua = game()
    first = export(lua)
    lua.execute('GetServerTime = function() error("synthetic failure") end')
    export(lua)
    assert saved(lua) == first and messages(lua)[-1] == "Stopped (an error). Kept the earlier Dungeon Journal."
    assert state(lua) == START


def test_a_failure_while_starting_puts_the_filters_back_and_leaves_no_run_behind():
    lua = game()
    lua.execute('local after = C_Timer.After; C_Timer.After = function(...) if _TEST_NO_TIMERS then error("synthetic failure") end after(...) end')
    lua.execute("_TEST_NO_TIMERS = true")
    wdj(lua)
    assert messages(lua) == ["Stopped (an error). Nothing was changed."]
    assert state(lua) == START and queued(lua) == [] and lua.globals().WoWCompanionJournalDB is None
    assert changing(calls(lua)) == ["EJ_ResetLootFilter()", "ResetSlotFilter()", "EJ_SetLootFilter(7,70)", "SetSlotFilter(3)"]
    lua.execute("_TEST_NO_TIMERS = false")
    assert export(lua)["status"] == "ok"


def test_a_timer_that_fails_mid_walk_ends_the_run_with_everything_put_back():
    lua = game(ONE_UNIT_PER_STEP)
    lua.execute('local after = C_Timer.After; C_Timer.After = function(...) if _TEST_NO_TIMERS then error("synthetic failure") end after(...) end')
    wdj(lua)
    walk(lua, 3)
    lua.execute("_TEST_NO_TIMERS = true")
    run_timers(lua)
    db = saved(lua)
    assert (db["status"], db["stopped"], db["errorPhase"]) == ("partial", "error", "encounters")
    assert state(lua) == START and queued(lua) == []
    lua.execute("_TEST_NO_TIMERS = false")
    assert export(lua)["status"] == "ok"


def test_a_second_request_during_a_walk_is_refused_and_clear_too():
    lua = game(ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, 2)
    wdj(lua)
    wdj(lua, "citadel")
    wdj(lua, "clear")
    assert messages(lua)[1:] == ["Already reading the Dungeon Journal."] * 3 and queued(lua) == [0.02]
    run_timers(lua)
    assert saved(lua)["status"] == "ok" and state(lua) == START


def test_a_run_past_its_time_limit_is_dropped_by_the_next_request():
    lua = game(ONE_UNIT_PER_STEP)
    wdj(lua)
    walk(lua, 6)                                             # mid-details: a difficulty may be set by now
    lua.execute("_TEST_CLOCK = _TEST_CLOCK + 184")           # past the limit, but not by the five seconds of grace
    wdj(lua)
    assert messages(lua)[-1] == "Already reading the Dungeon Journal."
    lua.execute("_TEST_CLOCK = _TEST_CLOCK + 2; _TEST_OLD = #_TEST_EJ_CALLS")
    wdj(lua)
    assert messages(lua)[-1] == STARTED
    # The old run's state went back before the new run read anything.
    since = calls(lua)[lua.globals()._TEST_OLD:]
    assert changing(since)[:3] == ["EJ_SetLootFilter(7,70)", "SetSlotFilter(3)", "EJ_SelectTier(2)"]
    assert queued(lua) == [0.02, 0.02]                       # the old run's timer is still queued and does nothing
    run_timers(lua)
    assert saved(lua)["status"] == "ok" and state(lua) == START
    assert sum(1 for text in messages(lua) if text.startswith("Dungeon Journal saved")) == 1


# ---------------------------------------------------------------- loot filters

def test_a_class_filter_that_cannot_be_read_is_left_alone_and_the_export_says_so():
    lua = game()
    lua.execute("EJ_GetLootFilter = nil")
    db = export(lua)
    assert db["sources"]["lootFilter"] == "player" and db["status"] == "ok"
    assert not any(call.startswith(("EJ_SetLootFilter(", "EJ_ResetLootFilter(")) for call in calls(lua))
    # Loot is still read, through the player's class filter: the item for another class is missing.
    assert [item["name"] for item in by_name(db)["Example Depths"]["encounters"][0]["loot"]] == ["Example Blade", "Mock Charm"]
    assert state(lua) == START and "SetSlotFilter(3)" in calls(lua)


@pytest.mark.parametrize("change, source, cleared_with", [
    ("C_EncounterJournal.ResetSlotFilter = nil", "cleared", "SetSlotFilter(77)"),     # the enum value, never a fixed 15
    ("C_EncounterJournal.ResetSlotFilter = nil; Enum.ItemSlotFilterType = nil", "player", None),
    ("C_EncounterJournal.SetSlotFilter = nil", "player", None),
    ("C_EncounterJournal.GetSlotFilter = function() return nil end", "player", None),
    ("C_EncounterJournal.GetSlotFilter = nil; C_EncounterJournal.SetSlotFilter = nil", "cleared", None),
    ("EJ_ResetLootFilter = nil", "cleared", "EJ_SetLootFilter(0,0)"),
    ("EJ_SetLootFilter = nil", "player", None),
    ("EJ_GetLootFilter = function() return nil end", "player", None),
    ("EJ_ResetLootFilter = function() end", "player", None),                          # a clear that does not take
    ("_TEST_EJ.class, _TEST_EJ.spec, _TEST_EJ.slot = 0, 0, 77", "cleared", None),      # nothing to clear
])
def test_each_filter_is_cleared_only_when_it_can_be_put_back(change, source, cleared_with):
    lua = game()
    lua.execute(change)
    before = state(lua)
    db = export(lua)
    assert db["sources"]["lootFilter"] == source and db["status"] == "ok"
    assert state(lua) == before
    if cleared_with:
        assert cleared_with in calls(lua)
    assert "SetSlotFilter(15)" not in calls(lua)
    if "nothing" in change or "= 0, 0, 77" in change:
        assert not any(call.startswith(("EJ_SetLootFilter(", "EJ_ResetLootFilter(", "SetSlotFilter(", "ResetSlotFilter("))
                       for call in calls(lua))


def test_without_loot_calls_no_filter_is_touched_and_sections_are_still_read():
    lua = game()
    lua.execute("EJ_GetNumLoot = nil")
    db = export(lua)
    assert db["sources"]["loot"] == "none" and db["sources"]["lootFilter"] == "none" and db["status"] == "ok"
    warden = by_name(db)["Example Depths"]["encounters"][0]
    assert "loot" not in warden and len(warden["sections"]) == 4
    assert not any(call.startswith(("EJ_SetLootFilter(", "EJ_ResetLootFilter(", "SetSlotFilter(", "ResetSlotFilter(",
                                    "GetSlotFilter(", "EJ_GetLootFilter(", "EJ_SelectEncounter(")) for call in calls(lua))
    assert state(lua) == START


def test_without_section_or_difficulty_calls_the_rest_is_still_exported():
    lua = game()
    lua.execute("C_EncounterJournal.GetSectionInfo = nil; EJ_IsValidInstanceDifficulty = nil")
    db = export(lua)
    assert db["sources"]["sections"] == "none" and db["sources"]["difficulty"] == "none" and db["status"] == "ok"
    citadel = by_name(db)["Example Citadel"]
    assert "difficulty" not in citadel and "sections" not in citadel["encounters"][0]
    assert citadel["encounters"][0]["loot"] == [{"id": 900121, "name": "Example Crown", "slot": "Head", "armor": "Cloth"}]
    assert not any(call.startswith(("EJ_SetDifficulty(", "EJ_GetDifficulty(")) for call in calls(lua))
    assert state(lua) == START


def test_a_difficulty_that_cannot_be_read_first_is_never_set():
    lua = game()
    lua.execute("local real = EJ_GetDifficulty; EJ_GetDifficulty = function() real() return nil end")
    db = export(lua)
    assert db["sources"]["difficulty"] == "none" and db["status"] == "ok"
    assert not any(call.startswith("EJ_SetDifficulty(") for call in calls(lua))


def test_an_instance_with_no_difficulty_from_the_list_keeps_the_current_one():
    lua = game("_TEST_INSTANCES[900002].valid = { [999] = true }\n")
    db = export(lua)
    assert by_name(db)["Example Citadel"]["difficulty"] == 23 and db["status"] == "ok"
    assert not any(call.startswith("EJ_SetDifficulty(") for call in calls(lua)) and state(lua) == START


# ---------------------------------------------------------------- events and the other forms of the command

def test_events_and_logout_never_touch_the_journal_or_its_saved_table():
    lua = game()
    for event in ("PLAYER_ENTERING_WORLD", "QUEST_LOG_UPDATE", "PLAYER_LOGOUT"):
        fire(lua, event)
        run_timers(lua)
    assert lua.globals().WoWCompanionJournalDB is None and calls(lua) == [] and messages(lua) == []
    first = export(lua)
    remember(lua)
    asked = len(calls(lua))
    for event in ("PLAYER_ENTERING_WORLD", "ZONE_CHANGED_NEW_AREA", "PLAYER_LOGOUT"):
        fire(lua, event)
        run_timers(lua)
    assert is_remembered(lua) and saved(lua) == first and len(calls(lua)) == asked
    main = to_py(lua.globals().WoWCompanionDB)
    assert "journal" not in main and "instances" not in main and main["sources"]["journal"] == "EJ"


def test_status_clear_and_help():
    lua = game()
    wdj(lua, "status")
    wdj(lua, " HELP ")
    assert messages(lua) == ["No Dungeon Journal saved yet. Type /wdj.",
                             "Usage: /wdj | /wdj <dungeon name> (read that one first) | /wdj status | /wdj clear"]
    export(lua)
    wdj(lua, "status")
    assert messages(lua)[-1] == "Dungeon Journal: ok, 3 dungeons and raids, 3 with details, saved for build 99999."
    wdj(lua, "Clear")
    assert messages(lua)[-1] == "Cleared the saved Dungeon Journal. Type /reload."
    # Status and clear read no journal: the last calls are still the export's final read-backs.
    assert lua.globals().WoWCompanionJournalDB is None and calls(lua)[-2:] == ["EJ_GetCurrentTier()", "EJ_GetDifficulty()"]
    wdj(lua, "status")
    assert messages(lua)[-1] == "No Dungeon Journal saved yet. Type /wdj."
    assert queued(lua) == [] and state(lua) == START


def test_status_reads_any_saved_table_without_failing():
    lua = game()
    for table, line in (('{ status = "no_api" }', "Dungeon Journal: no_api, 0 dungeons and raids, 0 with details, saved for build unknown."),
                        ('{ status = 7, counts = "odd", client = { build = 12345 } }',
                         "Dungeon Journal: unknown, 0 dungeons and raids, 0 with details, saved for build 12345."),
                        ('{ status = "|cffff0000partial|r", counts = { instances = "4", detailed = {} } }',
                         "Dungeon Journal: partial, 4 dungeons and raids, 0 with details, saved for build unknown.")):
        lua.execute("WoWCompanionJournalDB = " + table)
        wdj(lua, "status")
        assert messages(lua)[-1] == line
    assert calls(lua) == []


def test_clear_works_in_combat_and_reads_nothing():
    lua = game()
    export(lua)
    asked = len(calls(lua))
    lua.execute("_TEST_COMBAT = true")
    wdj(lua, "clear")
    assert lua.globals().WoWCompanionJournalDB is None and len(calls(lua)) == asked


# ---------------------------------------------------------------- the saved file

def game_file(tables):
    """Text in the layout the game writes SavedVariables in: tabs, ["key"] = value, -- [n] and CRLF."""
    def scalar(value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, str):
            return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
        return repr(value)

    def write(value, depth, out):
        tabs = "\t" * depth
        if isinstance(value, list):
            for number, item in enumerate(value, 1):
                if isinstance(item, (list, dict)):
                    out.append(f"{tabs}{{")
                    write(item, depth + 1, out)
                    out.append(f"{tabs}}}, -- [{number}]")
                else:
                    out.append(f"{tabs}{scalar(item)}, -- [{number}]")
            return
        for key, item in value.items():
            if isinstance(item, (list, dict)):
                out.append(f'{tabs}["{key}"] = {{')
                write(item, depth + 1, out)
                out.append(f"{tabs}}},")
            else:
                out.append(f'{tabs}["{key}"] = {scalar(item)},')

    out = [""]
    for name, table in tables.items():
        out.append(f"{name} = {{")
        write(table, 1, out)
        out.append("}")
    return "\r\n".join(out) + "\r\n"


def test_the_saved_table_reads_back_through_the_parser_and_the_reader():
    lua = game(NAMELESS + "_TEST_MAP_INSTANCE = 900001\n")
    db = export(lua, "citadel")
    text = game_file({"WoWCompanionDB": to_py(lua.globals().WoWCompanionDB), "WoWCompanionJournalDB": db})
    snap = dj.snapshot_of(savedvars.parse(text))
    report = dj.report(snap, 1790000000, now=1790000030)
    assert (report["status"], report["reason"], report["partial"], report["warnings"]) == ("ok", None, False, [])
    assert report["counts"] == {"dungeons": 2, "raids": 1, "encounters": 4, "sections": 7, "loot": 5, "loot_unnamed": 5,
                                "detailed": 3, "failed": 0, "bytes": db["bytes"]}
    assert report["sources"] == db["sources"] and report["build"] == "99999" == snap.main_build
    assert snap.main_source == "EJ"
    journal = snap.journal
    # The raid was named, so it was read first and set its own difficulty; the dungeons after it do not
    # offer that one and got the first one they do offer.
    assert [(i.name, i.raid, i.tier_name, i.difficulty) for i in journal.instances] == [
        ("Example Depths", False, "Synthetic Tier One", 1), ("Example Citadel", True, "Synthetic Tier One", 14),
        ("Sample Annex", False, "Synthetic Tier Two", 1)]
    warden = journal.instances[0].encounters[0]
    assert [(s.depth, s.title) for s in warden.sections] == [(0, "Overview"), (1, "Synthetic Slam"),
                                                             (2, "Mock Aftershock"), (1, "Sample Roar")]
    assert [(item.id, item.name) for item in warden.loot] == [(900101, None), (900102, None), (900103, None)]
    found = dj.lookup(snap, 1790000000, boss="overseer", now=1790000030)
    assert found["found"] == "boss" and "Synthetic Gaze: Looks at a random player." in found["text"]


def test_a_partial_export_reads_back_with_its_stop_and_failure():
    lua = game()
    lua.execute('_TEST_FAIL["GetSectionInfo"] = 900222; _TEST_RULES[103] = false; _TEST_RULES[102] = false')
    db = export(lua)
    text = game_file({"WoWCompanionDB": to_py(lua.globals().WoWCompanionDB), "WoWCompanionJournalDB": db})
    report = dj.report(dj.snapshot_of(savedvars.parse(text)), 1790000000, now=1790000030)
    assert (report["status"], report["partial"], report["stopped"], report["error_phase"]) == ("ok", True, "error", "sections")
    assert report["counts"]["failed"] == 1 and report["counts"]["detailed"] == 2
    assert report["warnings"] == [dj.WARN_PARTIAL["error"].format(failed=1)]


QUOTES = r"""
local worst = string.rep('"\\', 150)
for _, encounter in pairs(_TEST_ENCOUNTERS) do
  encounter.text = worst
  for _, row in ipairs(encounter.loot) do row.name, row.slot, row.armorType = worst, worst, worst end
end
for _, section in pairs(_TEST_SECTIONS) do section.title, section.description = worst, worst end
for _, instance in pairs(_TEST_INSTANCES) do instance.text = worst end
"""


@pytest.mark.parametrize("changes", ["", QUOTES, LARGE, LARGE + QUOTES, CAPS], ids=["small", "quotes", "large", "large-quotes", "caps"])
def test_the_size_estimate_is_never_below_the_file_the_table_makes(changes):
    lua = game(changes)
    db = export(lua)
    text = game_file({"WoWCompanionJournalDB": db})
    assert len(text.encode("utf-8")) <= db["bytes"] <= BUDGET
    snap = dj.snapshot_of(savedvars.parse(text))
    assert len(snap.journal.instances) == db["counts"]["instances"]
    assert snap.journal.counts["sections"] == db["counts"]["sections"] and snap.journal.counts["loot"] == db["counts"]["loot"]
    if QUOTES in changes:
        deepest = max(line.count("\t") for line in text.splitlines() if '\\"' in line)
        assert deepest == 7                                  # quotes and backslashes at the deepest level the table has


# ---------------------------------------------------------------- the files themselves

def test_the_addon_files_declare_both_tables_and_name_nothing_forbidden():
    lua = ADDON_LUA.read_text(encoding="utf-8")
    toc = ADDON_TOC.read_text(encoding="utf-8")
    assert "## SavedVariables: WoWCompanionDB, WoWCompanionJournalDB" in toc.splitlines()
    assert "## Version: 0.5.0" in toc.splitlines() and "/wdj" in toc
    assert [line for line in toc.splitlines() if line.endswith(".lua")] == ["WoWCompanion.lua"]
    for forbidden in ("EncounterJournal_LoadUI", "LoadAddOn", "ToggleEncounterJournal", "C_EncounterJournal.OnOpen",
                      "SetTab", "print(", "loadstring", "RegisterEvent(\"EJ_", "EJ_LOOT_DATA_RECIEVED"):
        assert forbidden not in lua
    assert not re.search(r"\bload\s*\(", lua)
    # The saved table is never created when the file runs, and the walk is only reachable from the slash command.
    assert not re.search(r"^WoWCompanionJournalDB\s*=", lua, re.M)
    assert lua.count("handleWdj") == 2 and 'SlashCmdList["WOWCOMPANIONJOURNAL"] = handleWdj' in lua
    assert 'SLASH_WOWCOMPANIONJOURNAL1 = "/wdj"' in lua
    assert "15" not in re.findall(r"SetSlotFilter[^\n]*", lua.split("local function jPrepare")[1].split("local function jRestore")[0])


def test_the_addon_constants_match_the_reader():
    lua = ADDON_LUA.read_text(encoding="utf-8")

    def constants(names):
        line = re.search(rf"^local {re.escape(names)} = ([^\n-]+)", lua, re.M).group(1)
        return tuple(float(part) if "." in part else int(part) for part in line.split(","))

    assert constants("J_SCHEMA") == (dj.SCHEMA,)
    assert constants("J_MAX_TIERS, J_MAX_PER_LIST, J_MAX_INSTANCES, J_MAX_ENCOUNTERS") == (
        dj.MAX_TIERS, 200, dj.MAX_INSTANCES, dj.MAX_ENCOUNTERS)
    assert constants("J_MAX_SECTIONS, J_MAX_SECTION_CALLS, J_MAX_DEPTH, J_MAX_LOOT") == (
        dj.MAX_SECTIONS, 160, dj.MAX_DEPTH, dj.MAX_LOOT)
    assert constants("J_NAME_MAX, J_SHORT_MAX, J_TEXT_MAX") == (dj.NAME_MAX, dj.SHORT_MAX, dj.TEXT_MAX)
    assert constants("J_BUDGET") == (BUDGET,) and BUDGET < savedvars.MAX_BYTES
    assert constants("J_MAX_MISSES, J_MAX_FAILURES") == (3, 5)
    assert constants("J_MAX_SECONDS, J_SLICE_MS, J_STEP_GAP, J_NAME_PASS_DELAY") == (180, 12, 0.02, 3)
    assert re.search(r'^local ADDON_VERSION = "([^"]+)"', lua, re.M).group(1) == dj.MIN_ADDON
