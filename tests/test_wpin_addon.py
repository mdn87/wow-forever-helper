"""Execute the real WoWCompanion.lua /wpin slash command under Lua 5.1 with a synthetic map stub.

No real WoW client runs here; live in-game World Map visual verification stays separate until tested in game.
"""

from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa.lua51")

ADDON_LUA = Path(__file__).resolve().parents[1] / "wow_addon" / "WoWCompanion" / "WoWCompanion.lua"

STUB = r"""
local function makeFrame(kind, name, parent)
  local f = {
    _kind = kind, _parent = parent, _scripts = {}, _shown = false,
    _width = 1000, _height = 600, _level = 1, _points = {}, _children = {},
  }
  function f:RegisterEvent() end
  function f:SetScript(ev, fn) self._scripts[ev] = fn end
  function f:HookScript(ev, fn)
    local prev = self._scripts[ev]
    self._scripts[ev] = function(...) if prev then prev(...) end fn(...) end
  end
  function f:GetParent() return self._parent end
  function f:SetParent(p) self._parent = p end
  function f:SetSize(w, h) self._width, self._height = w, h end
  function f:GetWidth() return self._width end
  function f:GetHeight() return self._height end
  function f:SetFrameStrata(s) self._strata = s end
  function f:SetFrameLevel(l) self._level = l end
  function f:GetFrameLevel() return self._level end
  function f:RegisterForClicks() end
  function f:ClearAllPoints() self._points = {} end
  function f:SetPoint(point, rel, relPoint, x, y)
    self._points[#self._points + 1] = { point = point, rel = rel, relPoint = relPoint, x = x, y = y }
  end
  function f:Show() self._shown = true end
  function f:Hide() self._shown = false end
  function f:IsShown() return self._shown end
  function f:CreateTexture()
    local tex = {}
    function tex:SetAllPoints() end
    function tex:SetSize() end
    function tex:SetPoint() end
    function tex:SetColorTexture() end
    return tex
  end
  function f:CreateFontString()
    local fs = { _text = "" }
    function fs:SetPoint() end
    function fs:SetShadowOffset() end
    function fs:SetText(t) self._text = t end
    function fs:GetText() return self._text end
    return fs
  end
  if parent and parent._children then
    parent._children[#parent._children + 1] = f
  end
  return f
end

_TEST_MESSAGES = {}
_TEST_NATIVE_WP = nil
_TEST_SUPERTRACKED = false
_TEST_PLAYER_MAP = 9001
_TEST_VIEWED_MAP = 9001
_TEST_PLAYER_POS = { x = 0.632, y = 0.721 }
_TEST_MAPS = {
  [9000] = { mapID = 9000, name = "Synthetic Continent", parentMapID = 0 },
  [9001] = { mapID = 9001, name = "Testvale", parentMapID = 9000 },
  [9002] = { mapID = 9002, name = "Otherfield", parentMapID = 9000 },
}

DEFAULT_CHAT_FRAME = {
  AddMessage = function(_, text) _TEST_MESSAGES[#_TEST_MESSAGES + 1] = text end,
}
SlashCmdList = {}
CreateFrame = makeFrame
C_Timer = { After = function(_, fn) fn() end }
GetServerTime = function() return 1790000000 end
UnitLevel = function() return 12 end
UnitClass = function() return "Warrior", "WARRIOR" end
UnitXP = function() return 100 end
UnitXPMax = function() return 1000 end
GetRealZoneText = function() return "Testvale" end
GetSubZoneText = function() return "North Camp" end
GetMoney = function() return 100 end
GetInventoryItemID = function() return nil end
GetBuildInfo = function() return "1.60.1", "99999", "", 16001 end
GetNumQuestLogEntries = function() return 0 end

UiMapPoint = {
  CreateFromCoordinates = function(mapID, x, y)
    return { uiMapID = mapID, position = { x = x, y = y } }
  end,
}

C_Map = {
  GetBestMapForUnit = function() return _TEST_PLAYER_MAP end,
  GetMapInfo = function(id) return _TEST_MAPS[id] end,
  GetMapChildrenInfo = function(parentID)
    local out = {}
    for _, info in pairs(_TEST_MAPS) do
      if info.parentMapID == parentID then out[#out + 1] = info end
    end
    return out
  end,
  CanSetUserWaypointOnMap = function(mapID) return _TEST_MAPS[mapID] ~= nil end,
  SetUserWaypoint = function(pt) _TEST_NATIVE_WP = pt end,
  ClearUserWaypoint = function() _TEST_NATIVE_WP = nil end,
  GetPlayerMapPosition = function(mapID, unit)
    if unit ~= "player" or not _TEST_PLAYER_POS then return nil end
    return _TEST_PLAYER_POS
  end,
}

C_SuperTrack = {
  SetSuperTrackedUserWaypoint = function(flag) _TEST_SUPERTRACKED = flag end,
}

GameTooltip = {
  SetOwner = function() end,
  SetText = function() end,
  AddLine = function() end,
  Show = function() end,
  Hide = function() end,
}

local canvas = makeFrame("Frame", "Canvas", nil)
canvas._width, canvas._height = 1000, 500
WorldMapFrame = makeFrame("Frame", "WorldMapFrame", nil)
WorldMapFrame.ScrollContainer = { Child = canvas }
function WorldMapFrame:GetCanvas() return canvas end
function WorldMapFrame:GetMapID() return _TEST_VIEWED_MAP end
function WorldMapFrame:OnMapChanged() end

function hooksecurefunc(tbl, name, fn)
  local orig = tbl[name]
  tbl[name] = function(...)
    if orig then orig(...) end
    fn(...)
  end
end
"""


def _load_addon():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(STUB)
    lua.execute(ADDON_LUA.read_text(encoding="utf-8"))
    return lua


def test_wpin_single_multi_zone_right_click_list_and_clear():
    lua = _load_addon()
    g = lua.globals()
    # Addon loads silently without printing anything to chat.
    assert len(list(g._TEST_MESSAGES.values())) == 0
    wpin = g.SlashCmdList["WOWCOMPANIONPIN"]
    assert wpin is not None

    # 1. Single pin on current map (Testvale, map 9001).
    wpin("63.2 72.1 Synthetic Frostfang")
    canvas = g.WorldMapFrame.GetCanvas(g.WorldMapFrame)
    shown = [c for c in canvas._children.values() if c._shown]
    assert len(shown) == 1
    pt = shown[0]._points[1]
    assert round(pt.x, 1) == 632.0 and round(pt.y, 1) == -360.5
    assert shown[0].labelText._text == "Synthetic Frostfang"
    assert g._TEST_NATIVE_WP.uiMapID == 9001
    assert g._TEST_SUPERTRACKED is True

    # 2. Semicolon batch with second zone resolved by name (Otherfield -> map 9002) + explicit #mapID.
    wpin("48.2 35.6 Camp Crates ; Otherfield 12.5 88.0 Far Rare ; #9002 22.0 44.0 Explicit Pin")
    shown_9001 = [c for c in canvas._children.values() if c._shown]
    assert len(shown_9001) == 2  # Frostfang + Camp Crates on Testvale

    # Switching viewed World Map to Otherfield (9002) shows Otherfield's 2 pins and hides Testvale's!
    g._TEST_VIEWED_MAP = 9002
    g.WorldMapFrame.OnMapChanged(g.WorldMapFrame)
    shown_9002 = [c for c in canvas._children.values() if c._shown]
    assert len(shown_9002) == 2
    labels_9002 = {c.labelText._text for c in shown_9002}
    assert labels_9002 == {"Far Rare", "Explicit Pin"}

    # 3. Right-click removes just that pin.
    shown_9002[0]._scripts["OnClick"](shown_9002[0], "RightButton")
    shown_after_rm = [c for c in canvas._children.values() if c._shown]
    assert len(shown_after_rm) == 1

    # 4. /wpin list prints remaining 3 pins; /wpin clear removes all pins and native waypoint.
    wpin("list")
    msgs = list(g._TEST_MESSAGES.values())
    assert any("Active map pins (3):" in m for m in msgs)

    wpin("clear")
    assert [c for c in canvas._children.values() if c._shown] == []
    assert g._TEST_NATIVE_WP is None

    # 5. Invalid coordinates are rejected cleanly without adding any pin.
    wpin("150 50 Bad Coords")
    assert [c for c in canvas._children.values() if c._shown] == []
    assert "between 0 and 100" in list(g._TEST_MESSAGES.values())[-1]

    # 6. Snapshot records player x/y (0..100) from C_Map.GetPlayerMapPosition and nil when unavailable.
    ev_frames = [f for f in []]
    # Trigger the addon's PLAYER_ENTERING_WORLD listener via CreateFrame capture:
    lua2 = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua2.execute(STUB + "\n_TEST_ALL_FRAMES = {}\nlocal _origCF = CreateFrame\nCreateFrame = function(...) local f = _origCF(...) _TEST_ALL_FRAMES[#_TEST_ALL_FRAMES+1] = f return f end\n")
    lua2.execute(ADDON_LUA.read_text(encoding="utf-8"))
    g2 = lua2.globals()
    listener = next(f for f in g2._TEST_ALL_FRAMES.values() if f._scripts and f._scripts["OnEvent"])
    listener._scripts["OnEvent"](listener, "PLAYER_ENTERING_WORLD")
    assert round(g2.WoWCompanionDB.player.x, 1) == 63.2
    assert round(g2.WoWCompanionDB.player.y, 1) == 72.1
    g2._TEST_PLAYER_POS = None
    listener._scripts["OnEvent"](listener, "ZONE_CHANGED_NEW_AREA")
    assert g2.WoWCompanionDB.player.x is None and g2.WoWCompanionDB.player.y is None
