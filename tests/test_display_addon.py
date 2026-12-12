"""Run the real WoWCompanion.lua snapshot under Lua 5.1 and check the interface-size table it saves.

The game here is the synthetic stub from test_wpin_addon plus invented interface answers; no game
client, game data or Blizzard code is involved.
"""

import pytest

lupa = pytest.importorskip("lupa.lua51")

from test_wpin_addon import ADDON_LUA, STUB  # noqa: E402

# Invented interface answers: a 2560x1440 render at UI scale 0.75 with 14-unit chat text.
DISPLAY = r"""
_TEST_ALL_FRAMES = {}
local makeFrame = CreateFrame
CreateFrame = function(...)
  local f = makeFrame(...)
  _TEST_ALL_FRAMES[#_TEST_ALL_FRAMES + 1] = f
  return f
end
_TEST_CVARS = { uiScale = "0.75", useUiScale = "1" }
C_CVar = { GetCVar = function(name) return _TEST_CVARS[name] end }
UIParent = { GetEffectiveScale = function() return 0.75 end }
GetPhysicalScreenSize = function() return 2560, 1440 end
DEFAULT_CHAT_FRAME.GetFont = function() return "SyntheticFont", 14, "" end
DEFAULT_CHAT_FRAME.GetEffectiveScale = function() return 0.75 end
"""


def saved_after_login(changes=""):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(STUB + DISPLAY + changes)
    lua.execute(ADDON_LUA.read_text(encoding="utf-8"))
    names = lua.globals()
    listener = next(f for f in names._TEST_ALL_FRAMES.values() if f._scripts and f._scripts["OnEvent"])
    listener._scripts["OnEvent"](listener, "PLAYER_ENTERING_WORLD")
    return names.WoWCompanionDB


def as_dict(table):
    return {key: table[key] for key in table.keys()}


def test_snapshot_saves_the_interface_scale_render_size_and_chat_text_size():
    db = saved_after_login()
    assert db.addon == "0.5.0"
    assert as_dict(db.display) == {"uiScale": 0.75, "useUiScale": True, "effectiveScale": 0.75,
                                   "physicalWidth": 2560, "physicalHeight": 1440,
                                   "chatFontSize": 14, "chatScale": 0.75}


def test_an_older_client_falls_back_to_getcvar_and_leaves_out_what_it_cannot_read():
    db = saved_after_login("""
C_CVar = nil
GetCVar = function(name) return ({ uiScale = "1", useUiScale = "0" })[name] end
GetPhysicalScreenSize = nil
DEFAULT_CHAT_FRAME.GetEffectiveScale = nil
""")
    assert as_dict(db.display) == {"uiScale": 1, "useUiScale": False, "effectiveScale": 0.75, "chatFontSize": 14}


def test_a_failing_read_drops_only_the_display_table():
    db = saved_after_login('UIParent.GetEffectiveScale = function() error("unavailable") end\n')
    assert db.display is None
    assert db.player.level == 12 and db.addon == "0.5.0"
