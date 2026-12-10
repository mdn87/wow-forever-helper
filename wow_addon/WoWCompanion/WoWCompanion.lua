-- WoW Companion: copies the quest log, completed and available quests, and character status into
-- SavedVariables for wow_helper to read, offers display-only /wpin map markers, and copies the game's
-- Dungeon Journal when the player runs /wdj.
-- Read-only gameplay: it never casts, targets, moves, chats, accepts, abandons, or changes a game setting.
-- /wdj selects Dungeon Journal tiers, instances, encounters, a difficulty and loot filters only to read
-- them, then puts back the tier, difficulty and filters. The journal's selected instance and encounter
-- have no read call; they are put back only when the game's own journal window exists.
-- It prints nothing unless the player runs /wpin or /wdj. The game writes WoWCompanionDB and
-- WoWCompanionJournalDB on /reload and logout.

WoWCompanionDB = WoWCompanionDB or {}

local SCHEMA = 1
local ADDON_VERSION = "0.5.0" -- keep equal to the .toc Version line

local function objectives(index, questID)
  local list = {}
  local found = questID and C_QuestLog and C_QuestLog.GetQuestObjectives
      and C_QuestLog.GetQuestObjectives(questID)
  if found then
    for _, o in ipairs(found) do
      list[#list + 1] = { text = o.text, finished = o.finished and true or false,
                          have = o.numFulfilled, need = o.numRequired }
    end
  elseif GetNumQuestLeaderBoards then
    for j = 1, GetNumQuestLeaderBoards(index) or 0 do
      local text, _, finished = GetQuestLogLeaderBoard(j, index)
      list[#list + 1] = { text = text, finished = finished and true or false }
    end
  end
  return list
end

local function distance(questID)
  -- Modern clients only; yards from the player to the nearest objective area.
  if not (questID and C_QuestLog and C_QuestLog.GetDistanceSqToQuest) then return nil end
  local squared, onContinent = C_QuestLog.GetDistanceSqToQuest(questID)
  if squared and onContinent then return math.floor(math.sqrt(squared) + 0.5) end
  return nil
end

local function entry(index, modern)
  if modern then
    local info = C_QuestLog.GetInfo(index)
    if not info or info.isHidden then return nil end
    local complete = not info.isHeader and C_QuestLog.IsComplete and C_QuestLog.IsComplete(info.questID)
    local failed = not info.isHeader and C_QuestLog.IsFailed and C_QuestLog.IsFailed(info.questID)
    return info.title, info.level, info.suggestedGroup, info.isHeader, info.isCollapsed,
           complete, failed, info.questID
  end
  local title, level, group, isHeader, isCollapsed, state, _, questID = GetQuestLogTitle(index)
  return title, level, group, isHeader, isCollapsed, state == 1, state == -1, questID
end

local function itemLevel(link)
  local detailed = (C_Item and C_Item.GetDetailedItemLevelInfo) or GetDetailedItemLevelInfo
  return link and detailed and detailed(link) or nil
end

local function gear()
  -- Equipped items by slot number (1 head ... 19 tabard): IDs and numbers only, no names.
  local list = {}
  for slot = 1, 19 do
    local id = GetInventoryItemID("player", slot)
    if id then
      local current, maximum = GetInventoryItemDurability(slot)
      list[#list + 1] = { slot = slot, id = id, ilvl = itemLevel(GetInventoryItemLink("player", slot)),
                          durability = current, durabilityMax = maximum }
    end
  end
  return list
end

local function bags()
  local numSlots = C_Container and C_Container.GetContainerNumSlots or GetContainerNumSlots
  local numFree = C_Container and C_Container.GetContainerNumFreeSlots or GetContainerNumFreeSlots
  if not (numSlots and numFree) then return nil end
  local free, total = 0, 0
  for bag = 0, 4 do -- the backpack and the four bag slots
    total = total + (numSlots(bag) or 0)
    free = free + (numFree(bag) or 0)
  end
  return { free = free, total = total }
end

local function completedQuests()
  -- Quest IDs this character has turned in. Forever and retail have the modern call;
  -- older classic clients return a table keyed by quest ID instead.
  if C_QuestLog and C_QuestLog.GetAllCompletedQuestIDs then
    return C_QuestLog.GetAllCompletedQuestIDs()
  end
  if GetQuestsCompleted then
    local ids = {}
    for id in pairs(GetQuestsCompleted() or {}) do ids[#ids + 1] = id end
    table.sort(ids)
    return ids
  end
  return nil
end

local requestedMap = nil

local function available()
  -- Quests the game says can be picked up on the current map, with map coordinates (0 to 1).
  -- Listed for Forever and retail; what Forever fills in is untested. The first read of a map
  -- asks the game to load its quest lines; QUESTLINE_UPDATE then triggers a fresh copy.
  if not (C_QuestLine and C_QuestLine.GetAvailableQuestLines and C_Map and C_Map.GetBestMapForUnit) then
    return nil, nil
  end
  local mapID = C_Map.GetBestMapForUnit("player")
  if not mapID then return nil, nil end
  if mapID ~= requestedMap and C_QuestLine.RequestQuestLinesForMap then
    requestedMap = mapID
    C_QuestLine.RequestQuestLinesForMap(mapID)
  end
  local list = {}
  for _, line in ipairs(C_QuestLine.GetAvailableQuestLines(mapID) or {}) do
    if line.questID and not line.isHidden then
      list[#list + 1] = { id = line.questID, title = line.questName, line = line.questLineName,
                          x = line.x, y = line.y, daily = line.isDailyQuest and true or false,
                          campaign = line.isCampaign and true or false }
    end
  end
  return list, mapID
end

local function character()
  return { money = GetMoney(), rested = GetXPExhaustion and GetXPExhaustion() or nil,
           gear = gear(), bags = bags() }
end

local function client()
  -- The running client's version, build, and interface number, so the helper can tell whether
  -- the .toc Interface guess matched. GetBuildInfo returns version, build, date, interface.
  if not GetBuildInfo then return nil end
  local version, build, _, interface = GetBuildInfo()
  return { version = version, build = build, interface = interface }
end

local function sources()
  -- Which API each feature read on this client, so the first real snapshot shows what exists.
  local function pick(modernName, classicName, modern, classic)
    if modern then return modernName elseif classic then return classicName end
    return "none"
  end
  return {
    objectives = pick("C_QuestLog", "leaderboard", C_QuestLog and C_QuestLog.GetQuestObjectives, GetNumQuestLeaderBoards),
    distance = (C_QuestLog and C_QuestLog.GetDistanceSqToQuest) and "C_QuestLog" or "none",
    completed = pick("C_QuestLog", "GetQuestsCompleted", C_QuestLog and C_QuestLog.GetAllCompletedQuestIDs, GetQuestsCompleted),
    available = (C_QuestLine and C_QuestLine.GetAvailableQuestLines and C_Map and C_Map.GetBestMapForUnit)
                and "C_QuestLine" or "none",
    itemLevel = pick("C_Item", "global", C_Item and C_Item.GetDetailedItemLevelInfo, GetDetailedItemLevelInfo),
    bags = pick("C_Container", "global", C_Container and C_Container.GetContainerNumSlots, GetContainerNumSlots),
    -- Whether /wdj has a Dungeon Journal to read. Nothing here reads or selects anything in it.
    journal = (EJ_GetInstanceByIndex and EJ_SelectInstance and EJ_GetEncounterInfoByIndex) and "EJ" or "none",
  }
end

local function playerCoords(mapID)
  if not (mapID and C_Map and C_Map.GetPlayerMapPosition) then return nil, nil end
  local ok, pos = pcall(C_Map.GetPlayerMapPosition, mapID, "player")
  if not (ok and pos) then return nil, nil end
  local px, py = pos.x, pos.y
  if not (px and py) and pos.GetXY then
    local okXY, gx, gy = pcall(pos.GetXY, pos)
    if okXY then px, py = gx, gy end
  end
  if type(px) ~= "number" or type(py) ~= "number" then return nil, nil end
  if px < 0 or px > 1 or py < 0 or py > 1 then return nil, nil end
  return math.floor(px * 1000 + 0.5) / 10, math.floor(py * 1000 + 0.5) / 10
end

-- How large the game draws its interface, so the helper can size its own text to match. Read-only:
-- the effective UI scale, the render size and the chat font size. A client without one of these
-- reads leaves that field out, and any failure leaves the whole table out, never the snapshot.
local function display()
  local ok, result = pcall(function()
    local getCVar = (C_CVar and C_CVar.GetCVar) or GetCVar
    local out = {}
    if getCVar then
      out.uiScale = tonumber(getCVar("uiScale"))
      out.useUiScale = getCVar("useUiScale") == "1"
    end
    if UIParent and UIParent.GetEffectiveScale then out.effectiveScale = UIParent:GetEffectiveScale() end
    if GetPhysicalScreenSize then out.physicalWidth, out.physicalHeight = GetPhysicalScreenSize() end
    local chat = DEFAULT_CHAT_FRAME
    if chat and chat.GetFont then
      local _, size = chat:GetFont()
      out.chatFontSize = tonumber(size)
      if chat.GetEffectiveScale then out.chatScale = chat:GetEffectiveScale() end
    end
    return out
  end)
  return ok and result or nil
end

local function snapshot(trigger)
  local modern = C_QuestLog and C_QuestLog.GetInfo and true or false
  local count = modern and C_QuestLog.GetNumQuestLogEntries() or GetNumQuestLogEntries()
  local quests, collapsed, header = {}, {}, nil
  for index = 1, count or 0 do
    local title, level, group, isHeader, isCollapsed, complete, failed, questID = entry(index, modern)
    if title and isHeader then
      header = title
      if isCollapsed then collapsed[#collapsed + 1] = title end
    elseif title then
      quests[#quests + 1] = {
        id = questID, title = title, level = level, group = group, header = header,
        complete = complete and true or false, failed = failed and true or false,
        distance = distance(questID), objectives = objectives(index, questID),
      }
    end
  end
  local _, class = UnitClass("player")
  local nearby, mapID = available()
  local curMapID = mapID or (C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")) or nil
  local px, py = playerCoords(curMapID)
  return {
    schema = SCHEMA, addon = ADDON_VERSION, trigger = trigger or "event", savedAt = GetServerTime(),
    api = modern and "modern" or "classic",
    client = client(), sources = sources(),
    player = { level = UnitLevel("player"), class = class, xp = UnitXP("player"),
               xpMax = UnitXPMax("player"), zone = GetRealZoneText(), subzone = GetSubZoneText(),
               x = px, y = py },
    quests = quests, collapsedHeaders = collapsed, character = character(),
    completedQuests = completedQuests(), available = nearby, mapID = curMapID, display = display(),
  }
end

local pending = false
local savedThisSession = false
local stopJournalWalk = nil -- set by the Dungeon Journal block at the end of this file

-- The Forever client was reported to read money, experience, and the experience bar as zero while the UI unloads
-- (logout or /reload). Together those zeros are not a real character, so keep the values saved earlier in this
-- session, or leave them out when there are none, and record that it happened so the helper can say so.
local function keepEarlierReads(last, earlier)
  local player, status = last.player, last.character
  if player.xp ~= 0 or player.xpMax ~= 0 or status.money ~= 0 then return end
  local oldPlayer = savedThisSession and type(earlier) == "table" and earlier.player
  local oldStatus = savedThisSession and type(earlier) == "table" and earlier.character
  local kept = type(oldPlayer) == "table" and type(oldStatus) == "table"
      and oldStatus.money ~= nil and oldPlayer.xp ~= nil and oldPlayer.xpMax ~= nil
      and not (oldStatus.money == 0 and oldPlayer.xp == 0 and oldPlayer.xpMax == 0)
  if kept then
    status.money, status.rested, player.xp, player.xpMax = oldStatus.money, oldStatus.rested, oldPlayer.xp, oldPlayer.xpMax
  else
    status.money, status.rested, player.xp, player.xpMax = nil, nil, nil, nil
  end
  last.zeroedReads, last.keptEarlier = true, kept and true or false
end

local frame = CreateFrame("Frame")
for _, event in ipairs({ "PLAYER_ENTERING_WORLD", "QUEST_LOG_UPDATE", "ZONE_CHANGED_NEW_AREA", "PLAYER_LOGOUT",
                         "PLAYER_MONEY", "PLAYER_EQUIPMENT_CHANGED", "UPDATE_INVENTORY_DURABILITY",
                         "BAG_UPDATE_DELAYED", "QUEST_TURNED_IN", "QUESTLINE_UPDATE" }) do
  -- Registering an event a client does not know raises an error; skip it instead.
  pcall(frame.RegisterEvent, frame, event)
end
frame:SetScript("OnEvent", function(_, event)
  if event == "PLAYER_LOGOUT" then
    -- A /wdj walk cut off by logout or /reload puts back the journal settings it changed. Nothing in
    -- the journal is read or saved here.
    if stopJournalWalk then pcall(stopJournalWalk) end
    -- The quest API can come back empty during teardown; keep the last good copy then.
    local last = snapshot("unload")
    keepEarlierReads(last, WoWCompanionDB)
    if #last.quests > 0 or not WoWCompanionDB.quests then WoWCompanionDB = last end
  elseif not pending then
    -- QUEST_LOG_UPDATE fires in bursts; take one copy after the burst settles.
    pending = true
    C_Timer.After(2, function()
      pending = false
      WoWCompanionDB = snapshot()
      savedThisSession = true
    end)
  end
end)

-- Display-only World Map pins triggered explicitly by the player via /wpin.
-- Supports: /wpin <x> <y> [label], /wpin #<mapID> <x> <y> [label], /wpin <Zone> <x> <y> [label],
-- semicolon-separated multi-pins in one line, /wpin list, and /wpin clear.
local MAX_WPINS = 25
local wpins = {}
local wpinFrames = {}
local wpinHooksInstalled = false
local wpinUsedNativeWaypoint = false

local function wpinSay(text)
  if DEFAULT_CHAT_FRAME and DEFAULT_CHAT_FRAME.AddMessage then
    DEFAULT_CHAT_FRAME:AddMessage("|cff58d4ff[WoWCompanion]|r " .. tostring(text))
  end
end

local function trim(s)
  return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

local function mapName(mapID)
  if mapID and C_Map and C_Map.GetMapInfo then
    local info = C_Map.GetMapInfo(mapID)
    if info and info.name then return info.name end
  end
  return mapID and ("map #" .. tostring(mapID)) or "current map"
end

local function resolveMapByName(query)
  local wanted = trim(query):lower()
  if wanted == "" or not (C_Map and C_Map.GetBestMapForUnit and C_Map.GetMapInfo) then
    return nil
  end
  local curID = C_Map.GetBestMapForUnit("player")
  if not curID then return nil end
  local seen = {}
  local function checkMap(id)
    if not id or seen[id] then return nil end
    seen[id] = true
    local info = C_Map.GetMapInfo(id)
    if info and info.name and info.name:lower() == wanted then
      return id
    end
    return nil
  end
  local direct = checkMap(curID)
  if direct then return direct end
  local curInfo = C_Map.GetMapInfo(curID)
  local parentID = curInfo and curInfo.parentMapID
  if parentID and parentID > 0 then
    local hit = checkMap(parentID)
    if hit then return hit end
    if C_Map.GetMapChildrenInfo then
      for _, child in ipairs(C_Map.GetMapChildrenInfo(parentID) or {}) do
        if child and child.mapID and child.name and child.name:lower() == wanted then
          return child.mapID
        end
      end
      local parentInfo = C_Map.GetMapInfo(parentID)
      local grandID = parentInfo and parentInfo.parentMapID
      if grandID and grandID > 0 then
        for _, child in ipairs(C_Map.GetMapChildrenInfo(grandID) or {}) do
          if child and child.mapID and child.name and child.name:lower() == wanted then
            return child.mapID
          end
        end
      end
    end
  end
  return nil
end

local function worldMapCanvas()
  if not WorldMapFrame then return nil end
  if WorldMapFrame.GetCanvas then
    local ok, c = pcall(WorldMapFrame.GetCanvas, WorldMapFrame)
    if ok and c then return c end
  end
  if WorldMapFrame.ScrollContainer and WorldMapFrame.ScrollContainer.Child then
    return WorldMapFrame.ScrollContainer.Child
  end
  return WorldMapDetailFrame
end

local function currentViewedMapID()
  if WorldMapFrame and WorldMapFrame.GetMapID then
    local ok, id = pcall(WorldMapFrame.GetMapID, WorldMapFrame)
    if ok and id then return id end
  end
  return C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player") or nil
end

local refreshWpins

local function acquirePinFrame(index, canvas)
  local btn = wpinFrames[index]
  if btn then
    if btn:GetParent() ~= canvas and btn.SetParent then
      btn:SetParent(canvas)
    end
    return btn
  end
  btn = CreateFrame("Button", nil, canvas)
  btn:SetSize(14, 14)
  if btn.SetFrameStrata then btn:SetFrameStrata("HIGH") end
  if btn.RegisterForClicks then btn:RegisterForClicks("RightButtonUp") end
  if btn.CreateTexture then
    local border = btn:CreateTexture(nil, "BACKGROUND")
    border:SetAllPoints(btn)
    if border.SetColorTexture then border:SetColorTexture(0.06, 0.08, 0.12, 0.95) end
    local fill = btn:CreateTexture(nil, "ARTWORK")
    fill:SetSize(10, 10)
    fill:SetPoint("CENTER", btn, "CENTER", 0, 0)
    if fill.SetColorTexture then fill:SetColorTexture(1.0, 0.82, 0.18, 1.0) end
    local core = btn:CreateTexture(nil, "OVERLAY")
    core:SetSize(4, 4)
    core:SetPoint("CENTER", btn, "CENTER", 0, 0)
    if core.SetColorTexture then core:SetColorTexture(1.0, 1.0, 1.0, 0.95) end
  end
  if btn.CreateFontString then
    local tag = btn:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    tag:SetPoint("BOTTOM", btn, "TOP", 0, 2)
    if tag.SetShadowOffset then tag:SetShadowOffset(1, -1) end
    btn.labelText = tag
  end
  btn:SetScript("OnEnter", function(self)
    local p = self.pinData
    if not (p and GameTooltip and GameTooltip.SetOwner) then return end
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    GameTooltip:SetText(p.label, 1.0, 0.84, 0.25)
    GameTooltip:AddLine(string.format("%s (%.1f, %.1f)", mapName(p.mapID), p.x, p.y), 0.9, 0.9, 0.9)
    GameTooltip:AddLine("Right-click to remove pin", 0.65, 0.72, 0.82)
    GameTooltip:Show()
  end)
  btn:SetScript("OnLeave", function()
    if GameTooltip and GameTooltip.Hide then GameTooltip:Hide() end
  end)
  btn:SetScript("OnClick", function(self, button)
    if button ~= "RightButton" or not self.pinData then return end
    for i = #wpins, 1, -1 do
      if wpins[i] == self.pinData then
        table.remove(wpins, i)
        break
      end
    end
    if GameTooltip and GameTooltip.Hide then GameTooltip:Hide() end
    refreshWpins()
  end)
  wpinFrames[index] = btn
  return btn
end

refreshWpins = function()
  local canvas = worldMapCanvas()
  local viewedMap = currentViewedMapID()
  local width = canvas and canvas.GetWidth and canvas:GetWidth() or 0
  local height = canvas and canvas.GetHeight and canvas:GetHeight() or 0
  local shown = 0
  if canvas and viewedMap and width > 1 and height > 1 then
    local baseLevel = canvas.GetFrameLevel and canvas:GetFrameLevel() or 1
    for _, pin in ipairs(wpins) do
      if pin.mapID == viewedMap then
        shown = shown + 1
        local btn = acquirePinFrame(shown, canvas)
        btn.pinData = pin
        if btn.SetFrameLevel then btn:SetFrameLevel(baseLevel + 20) end
        btn:ClearAllPoints()
        btn:SetPoint("CENTER", canvas, "TOPLEFT", (pin.x / 100) * width, -(pin.y / 100) * height)
        if btn.labelText then
          local short = #pin.label > 28 and (pin.label:sub(1, 27) .. "…") or pin.label
          btn.labelText:SetText(short)
        end
        btn:Show()
      end
    end
  end
  for i = shown + 1, #wpinFrames do
    wpinFrames[i].pinData = nil
    wpinFrames[i]:Hide()
  end
end

local function ensureWpinHooks()
  if wpinHooksInstalled or not WorldMapFrame then return end
  wpinHooksInstalled = true
  if hooksecurefunc and WorldMapFrame.OnMapChanged then
    pcall(hooksecurefunc, WorldMapFrame, "OnMapChanged", refreshWpins)
  end
  if WorldMapFrame.HookScript then
    pcall(WorldMapFrame.HookScript, WorldMapFrame, "OnShow", refreshWpins)
  end
  local canvas = worldMapCanvas()
  if canvas and canvas.HookScript then
    pcall(canvas.HookScript, canvas, "OnSizeChanged", refreshWpins)
  end
end

local function setNativeWaypoint(pin)
  if not (pin and pin.mapID and C_Map and C_Map.SetUserWaypoint and UiMapPoint and UiMapPoint.CreateFromCoordinates) then
    return false
  end
  if C_Map.CanSetUserWaypointOnMap then
    local okCan, canSet = pcall(C_Map.CanSetUserWaypointOnMap, pin.mapID)
    if not okCan or not canSet then return false end
  end
  local okPoint, pt = pcall(UiMapPoint.CreateFromCoordinates, pin.mapID, pin.x / 100, pin.y / 100)
  if not okPoint or not pt then return false end
  local okSet = pcall(C_Map.SetUserWaypoint, pt)
  if okSet then
    wpinUsedNativeWaypoint = true
    if C_SuperTrack and C_SuperTrack.SetSuperTrackedUserWaypoint then
      pcall(C_SuperTrack.SetSuperTrackedUserWaypoint, true)
    end
  end
  return okSet
end

local function parsePinSegment(segment)
  local text = trim(segment)
  if text == "" then return nil, "empty" end
  local explicitMap, zonePrefix, xStr, yStr, rest

  -- Form 1: "#1429 63.2 72.1 Label"
  explicitMap, xStr, yStr, rest = text:match("^#(%d+)%s+(%d+%.?%d*)%s*,?%s*(%d+%.?%d*)%s*(.*)$")
  if not xStr then
    -- Form 2: "63.2 72.1 Label"
    xStr, yStr, rest = text:match("^(%d+%.?%d*)%s*,?%s*(%d+%.?%d*)%s*(.*)$")
  end
  if not xStr then
    -- Form 3: "Zone Name 63.2 72.1 Label"
    zonePrefix, xStr, yStr, rest = text:match("^(.-)%s+(%d+%.?%d*)%s*,?%s*(%d+%.?%d*)%s*(.*)$")
  end
  local x, y = tonumber(xStr), tonumber(yStr)
  if not (x and y) or x < 0 or x > 100 or y < 0 or y > 100 then
    return nil, "Coordinates must be between 0 and 100 (e.g. /wpin 63.2 72.1 Rare Name)."
  end
  local mapID = explicitMap and tonumber(explicitMap) or nil
  if not mapID and zonePrefix and trim(zonePrefix) ~= "" then
    mapID = resolveMapByName(zonePrefix)
  end
  if not mapID and C_Map and C_Map.GetBestMapForUnit then
    mapID = C_Map.GetBestMapForUnit("player")
  end
  if not mapID then
    return nil, "Could not determine your current map ID."
  end
  local label = trim(rest)
  if label == "" then label = "Companion Pin" end
  if #label > 60 then label = label:sub(1, 60) end
  return {
    mapID = mapID,
    x = math.floor(x * 10 + 0.5) / 10,
    y = math.floor(y * 10 + 0.5) / 10,
    label = label,
  }, nil
end

local function addPin(pin)
  for i = #wpins, 1, -1 do
    local p = wpins[i]
    if p.mapID == pin.mapID and p.x == pin.x and p.y == pin.y and p.label == pin.label then
      table.remove(wpins, i)
    end
  end
  wpins[#wpins + 1] = pin
  while #wpins > MAX_WPINS do
    table.remove(wpins, 1)
  end
end

local function handleWpin(raw)
  local msg = trim(raw)
  local low = msg:lower()
  if msg == "" or low == "help" then
    wpinSay("Usage: /wpin <x> <y> [label] | /wpin <Zone> <x> <y> [label] | /wpin list | /wpin clear (separate multiple pins with ';')")
    return
  end
  if low == "clear" then
    local count = #wpins
    wpins = {}
    if wpinUsedNativeWaypoint and C_Map and C_Map.ClearUserWaypoint then
      pcall(C_Map.ClearUserWaypoint)
      wpinUsedNativeWaypoint = false
    end
    refreshWpins()
    wpinSay("Cleared " .. tostring(count) .. " map pin(s).")
    return
  end
  if low == "list" then
    if #wpins == 0 then
      wpinSay("No active map pins. Use /wpin <x> <y> [label] to add one.")
      return
    end
    wpinSay("Active map pins (" .. tostring(#wpins) .. "):")
    for i, p in ipairs(wpins) do
      wpinSay(string.format("  %d. %s — %s (%.1f, %.1f)", i, p.label, mapName(p.mapID), p.x, p.y))
    end
    return
  end

  ensureWpinHooks()
  local added = {}
  local lastErr = nil
  for segment in (msg .. ";"):gmatch("([^;]+);") do
    local seg = trim(segment)
    if seg ~= "" then
      local pin, err = parsePinSegment(seg)
      if pin then
        addPin(pin)
        added[#added + 1] = pin
      else
        lastErr = err
      end
    end
  end
  if #added == 0 then
    wpinSay(lastErr or "Could not read coordinates. Example: /wpin 63.2 72.1 Label")
    return
  end
  refreshWpins()
  local lastPin = added[#added]
  setNativeWaypoint(lastPin)
  if #added == 1 then
    wpinSay(string.format("Pinned %s at %.1f, %.1f (%s). Open World Map (M) to view; /wpin clear to remove.",
      lastPin.label, lastPin.x, lastPin.y, mapName(lastPin.mapID)))
  else
    wpinSay(string.format("Pinned %d locations (total %d active). Open World Map (M) to view; /wpin clear to remove.",
      #added, #wpins))
  end
end

SLASH_WOWCOMPANIONPIN1 = "/wpin"
if SlashCmdList then
  SlashCmdList["WOWCOMPANIONPIN"] = handleWpin
end

-- Dungeon Journal export, run only when the player types /wdj: never at login, at logout, on an event
-- or in combat. It copies the journal's dungeons and raids, their bosses, ability text and loot into
-- WoWCompanionJournalDB in short timed steps and within a fixed size budget.
-- Reading needs a tier, an instance, an encounter, a difficulty and cleared loot filters to be selected.
-- The tier, difficulty and filters are put back on every way out, and a value that cannot be read
-- first is never changed. It never opens the game's journal window, and stops if that window is opened.
local J_SCHEMA = 1
local J_MAX_TIERS, J_MAX_PER_LIST, J_MAX_INSTANCES, J_MAX_ENCOUNTERS = 40, 200, 400, 30
local J_MAX_SECTIONS, J_MAX_SECTION_CALLS, J_MAX_DEPTH, J_MAX_LOOT = 40, 160, 6, 40
local J_NAME_MAX, J_SHORT_MAX, J_TEXT_MAX = 80, 40, 300 -- bytes
local J_BUDGET = 1500000 -- estimated bytes for the whole saved table
local J_HEADER_BYTES = 2400 -- the fixed fields around the lists: status, client, sources, counts
local J_ROW_BYTES = 408 -- an instance row without its name: two tables and six short fields
local J_MAX_MISSES, J_MAX_FAILURES = 3, 5
local J_MAX_SECONDS, J_SLICE_MS, J_STEP_GAP, J_NAME_PASS_DELAY = 180, 12, 0.02, 3
local J_NAME_PASS_MS, J_NAME_PASS_ROWS = 50, 4000
local J_ARG_MAX, J_STUCK_SECONDS = 80, 5
-- Difficulties to try, in order, when the current one is not offered for an instance.
local J_RAID_DIFFICULTIES = { 14, 9, 148, 3, 4, 175, 176, 15, 16 }
local J_DUNGEON_DIFFICULTIES = { 1, 173, 2, 174, 23 }
local J_STOP_WORDS = { combat = "combat started", time = "it took too long", error = "an error",
                       journal_open = "the Adventure Guide was opened" }
local J_EMPTY = "The Dungeon Journal returned no dungeons or raids. Try /wdj once more in a minute."
local J_NOT_RESTORED = "Could not put back every journal setting; check the Adventure Guide's difficulty and loot filter."

local jRun = nil      -- the walk in progress; one at a time
local jStarting = nil -- the run a /wdj call is still setting up, so a failure there can put state back
local jNames = nil    -- the item-name pass that is waiting for its one timer

local function jIndex(t, key) return t[key] end
local function jIsShown(shownFrame) return shownFrame:IsShown() end

local function jMember(t, key)
  -- One field of a game table, read so that a strict table cannot raise.
  if type(t) ~= "table" then return nil end
  local ok, value = pcall(jIndex, t, key)
  if ok then return value end
  return nil
end

local function jPlain(value, max)
  -- Game text without control bytes or the client's inline markup, at most `max` bytes, or nil when
  -- nothing is left. Byte classes only: %s and %c can match bytes above 127 on some clients.
  if type(value) ~= "string" then return nil end
  local s = value:gsub("[%z\1-\31\127]", " ")
  if s:find("|", 1, true) then
    s = s:gsub("||", "\1")
    s = s:gsub("|c[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]", "")
    s = s:gsub("|cn[^:|]*:", "")
    s = s:gsub("|r", "")
    s = s:gsub("|H.-|h", "")
    s = s:gsub("|h", "")
    s = s:gsub("|T.-|t", "")
    s = s:gsub("|A.-|a", "")
    s = s:gsub("|n", " ")
    s = s:gsub("\1", "|")
  end
  s = s:gsub("%$bullet;", "- ")
  s = s:gsub("  +", " ")
  s = s:gsub("^ +", "")
  s = s:gsub(" +$", "")
  if #s > max then
    local cut = max
    -- Never end inside a multi-byte character: step back while the next byte continues one.
    while cut > 0 do
      local following = s:byte(cut + 1)
      if not (following and following >= 128 and following < 192) then break end
      cut = cut - 1
    end
    s = s:sub(1, cut):gsub(" +$", "")
  end
  if s == "" then return nil end
  return s
end

local function jScalar(value)
  if type(value) == "number" then return value end
  return jPlain(value, J_SHORT_MAX)
end

local function jCost(value)
  -- The estimated saved size of one string field; an absent field costs nothing.
  if value == nil then return 0 end
  local _, escaped = value:gsub('["\\]', "")
  return 40 + #value + escaped
end

local function jClock()
  if not GetTime then return nil end
  local ok, now = pcall(GetTime)
  if ok and type(now) == "number" then return now end
  return nil
end

local function jInCombat()
  if not InCombatLockdown then return false end
  local ok, locked = pcall(InCombatLockdown)
  return ok and locked and true or false
end

local function jGuideOpen()
  -- The game's own journal window, when this client has one and it is on screen.
  local guide = EncounterJournal
  if type(guide) ~= "table" then return false end
  local ok, shown = pcall(jIsShown, guide)
  return ok and shown and true or false
end

local function jRuleActive(name)
  -- A game rule that turns the journal off. A missing rule or a failed read counts as not active.
  if not (type(C_GameRules) == "table" and C_GameRules.IsGameRuleActive and type(Enum) == "table") then
    return false
  end
  local rule = jMember(jMember(Enum, "GameRule"), name)
  if rule == nil then return false end
  local ok, active = pcall(C_GameRules.IsGameRuleActive, rule)
  return ok and active and true or false
end

local function jDetect()
  -- What this client offers. A group is used only when every function it needs exists.
  local journal = type(C_EncounterJournal) == "table" and C_EncounterJournal or {}
  local api = {
    after = type(C_Timer) == "table" and C_Timer.After or nil,
    section = journal.GetSectionInfo, loot = journal.GetLootInfoByIndex,
    getSlot = journal.GetSlotFilter, setSlot = journal.SetSlotFilter, resetSlot = journal.ResetSlotFilter,
  }
  local instances = (EJ_GetInstanceByIndex and EJ_SelectInstance and EJ_GetEncounterInfoByIndex) and true or false
  local has = {
    instances = instances,
    required = (instances and api.after) and true or false,
    tiers = (EJ_GetNumTiers and EJ_GetTierInfo and EJ_SelectTier and EJ_GetCurrentTier) and true or false,
    sections = api.section and true or false,
    loot = (EJ_SelectEncounter and EJ_GetNumLoot and api.loot) and true or false,
    difficulty = (EJ_GetDifficulty and EJ_SetDifficulty and EJ_IsValidInstanceDifficulty) and true or false,
    classFilter = (EJ_GetLootFilter and EJ_SetLootFilter) and true or false,
    rules = (type(C_GameRules) == "table" and C_GameRules.IsGameRuleActive
             and type(jMember(Enum, "GameRule")) == "table") and true or false,
  }
  return has, api
end

local function jClient()
  local info = client()
  if not info then return nil end
  return { version = jScalar(info.version), build = jScalar(info.build), interface = jScalar(info.interface) }
end

local function jBare(status, has)
  -- The table for a client that gave no journal: what was asked and why there is nothing.
  return {
    schema = J_SCHEMA, addon = ADDON_VERSION, savedAt = GetServerTime(), client = jClient(), status = status,
    sources = { instances = has.instances and "EJ" or "none", tiers = "none", sections = "none", loot = "none",
                difficulty = "none", rules = has.rules and "C_GameRules" or "none", lootFilter = "none" },
  }
end

local function jBuildOf(db)
  local saved = db.client
  if type(saved) == "table" then return saved.build end
  return nil
end

local function jStore(db)
  -- Save the new table unless an earlier good one for this client build should stay. The file is shared
  -- by every character on the account, so a run that read nothing never erases one that did, and a run
  -- cut short never replaces one that holds more.
  local old = WoWCompanionJournalDB
  local good = type(old) == "table" and old.schema == J_SCHEMA and type(old.instances) == "table"
      and #old.instances >= 1 and jBuildOf(old) == jBuildOf(db)
  if good then
    if not db.instances or #db.instances == 0 then return false end
    local stopped = db.stopped
    if stopped == "combat" or stopped == "time" or stopped == "error" or stopped == "journal_open" then
      local before = type(old.counts) == "table" and tonumber(old.counts.detailed) or 0
      if before > db.counts.detailed then return false end
    end
  end
  WoWCompanionJournalDB = db
  return true
end

local function jPrepare(r)
  -- Remember every piece of journal state the walk may change, then clear the loot filters.
  -- A value whose read fails is left alone for the whole run.
  local has, api, saved, changed = r.has, r.api, r.saved, r.changed
  local guide = EncounterJournal
  if type(guide) == "table" then
    local instanceID, encounterID = jMember(guide, "instanceID"), jMember(guide, "encounterID")
    if type(instanceID) == "number" then saved.instanceID = instanceID end
    if type(encounterID) == "number" then saved.encounterID = encounterID end
  end
  if has.tiers then
    local ok, tier = pcall(EJ_GetCurrentTier)
    if ok and type(tier) == "number" then saved.tier, r.useTiers = tier, true end
  end
  if has.difficulty then
    local ok, difficulty = pcall(EJ_GetDifficulty)
    if ok and type(difficulty) == "number" then saved.difficulty, r.useDifficulty = difficulty, true end
  end
  if not has.loot then return end
  local classCleared, slotCleared = false, false
  if has.classFilter then
    local ok, class, spec = pcall(EJ_GetLootFilter)
    if ok and type(class) == "number" and (spec == nil or type(spec) == "number") then
      saved.class, saved.spec = class, spec or 0
      if class == 0 and saved.spec == 0 then
        classCleared = true
      else
        changed.class = true
        if EJ_ResetLootFilter then pcall(EJ_ResetLootFilter) else pcall(EJ_SetLootFilter, 0, 0) end
        local okNow, classNow, specNow = pcall(EJ_GetLootFilter)
        classCleared = okNow and classNow == 0 and (specNow or 0) == 0
      end
    end
  end
  if not api.getSlot then
    slotCleared = true -- this client has no slot filter
  elseif api.setSlot then
    local ok, slot = pcall(api.getSlot)
    if ok and type(slot) == "number" then
      local none = jMember(jMember(Enum, "ItemSlotFilterType"), "NoFilter")
      if type(none) ~= "number" then none = nil end
      saved.slot = slot
      if none and slot == none then
        slotCleared = true
      elseif api.resetSlot or none then
        changed.slot = true
        local okClear
        if api.resetSlot then okClear = pcall(api.resetSlot) else okClear = pcall(api.setSlot, none) end
        local okNow, slotNow = pcall(api.getSlot)
        slotCleared = okClear and okNow and (none == nil or slotNow == none)
      end
    end
  end
  r.lootFilter = (classCleared and slotCleared) and "cleared" or "player"
end

local function jRestore(r)
  -- Put back what this run changed: instance and encounter (only when the game's own journal window
  -- gave them), difficulty (whenever it differs from the start, even if the walk never set it), class
  -- filter, slot filter, tier. Each call stands alone, so one failure cannot skip the rest, and each
  -- value is read back to see that it took.
  local saved, changed, good = r.saved, r.changed, true
  r.changed = {}
  if changed.selection and saved.instanceID then
    local selected = pcall(EJ_SelectInstance, saved.instanceID)
    good = selected and good
    -- The boss belongs to that instance, so it is only selected once the instance is.
    if selected and saved.encounterID and EJ_SelectEncounter then
      good = pcall(EJ_SelectEncounter, saved.encounterID) and good
    end
  end
  -- The difficulty is compared with the value read at the start, not only put back when the walk set
  -- it: selecting an instance can move it by itself, to one that instance offers.
  local checkDifficulty = r.useDifficulty and type(saved.difficulty) == "number"
  if checkDifficulty then
    local okCur, cur = pcall(EJ_GetDifficulty)
    if changed.difficulty or not okCur or cur ~= saved.difficulty then
      good = pcall(EJ_SetDifficulty, saved.difficulty) and good
      local ok, now = pcall(EJ_GetDifficulty)
      good = ok and now == saved.difficulty and good
    end
  end
  if changed.class then
    good = pcall(EJ_SetLootFilter, saved.class, saved.spec) and good
    local ok, class, spec = pcall(EJ_GetLootFilter)
    good = ok and class == saved.class and (spec or 0) == saved.spec and good
  end
  if changed.slot then
    good = pcall(r.api.setSlot, saved.slot) and good
    local ok, slot = pcall(r.api.getSlot)
    good = ok and slot == saved.slot and good
  end
  if changed.tier then
    good = pcall(EJ_SelectTier, saved.tier) and good
    local ok, tier = pcall(EJ_GetCurrentTier)
    good = ok and tier == saved.tier and good
    if checkDifficulty then
      -- Selecting the tier must not have moved the difficulty again; this only reads.
      local okNow, now = pcall(EJ_GetDifficulty)
      good = okNow and now == saved.difficulty and good
    end
  end
  if not good then r.restoreFailed = true end
end

local function jFailed(r, instance)
  -- One unit raised an error: note where the first one happened, and leave its instance without details.
  r.failures = r.failures + 1
  r.errorPhase = r.errorPhase or r.where
  if instance then instance.failed, instance.detail = true, false end
end

local function jTierUnit(r)
  -- Phase 1, one tier: its name and the dungeons and raids it lists.
  r.where = "tiers"
  if not r.tierCount then
    -- Decide once between the game's tiers and a single pass over whatever tier is selected. The
    -- single pass is set first, so a failed count read still moves the walk on.
    local useTiers = r.useTiers
    r.tierCount, r.tierNext, r.useTiers = 0, 0, false
    if useTiers then
      local count = tonumber(EJ_GetNumTiers()) or 0
      if count >= 1 then
        r.tierCount, r.tierNext, r.useTiers = math.min(math.floor(count), J_MAX_TIERS), 1, true
      end
    end
  end
  local tier = r.tierNext
  r.tierNext = tier + 1
  if tier > 0 then
    r.changed.tier, r.changed.selection = true, true
    EJ_SelectTier(tier)
    local okName, name = pcall(EJ_GetTierInfo, tier)
    name = okName and jPlain(name, J_NAME_MAX) or nil
    local cost = 100 + jCost(name)
    if r.bytes + cost <= J_BUDGET then
      r.tiers[#r.tiers + 1] = { index = tier, name = name }
      r.bytes = r.bytes + cost
    end
  end
  r.where = "instances"
  for pass = 1, 2 do
    local raid = pass == 2
    local skip = (raid and r.skipRaids) or (not raid and r.skipDungeons)
    local previous = nil
    for i = 1, skip and 0 or J_MAX_PER_LIST do
      local id, name, description = EJ_GetInstanceByIndex(i, raid)
      -- The list ends at a missing row, and at a repeated one so a client that keeps answering cannot loop.
      if type(id) ~= "number" or id <= 0 or name == nil or id == previous then break end
      previous = id
      local clean = not r.seen[id] and jPlain(name, J_NAME_MAX) or nil
      if clean then
        local cost = J_ROW_BYTES + jCost(clean)
        if #r.instances >= J_MAX_INSTANCES or r.bytes + cost > J_BUDGET then
          r.instancesCut = true
          return
        end
        r.seen[id] = true
        r.instances[#r.instances + 1] = { id = id, name = clean, raid = raid, tier = tier, detail = false,
                                          encounters = {} }
        r.texts[id] = jPlain(description, J_TEXT_MAX) -- kept in memory until this instance gets its details
        r.bytes = r.bytes + cost
      end
    end
  end
end

local function jIndexUnit(r)
  -- Phase 2a, one instance: its boss names. Every instance is listed before any detail is read.
  r.where = "encounters"
  local position = r.indexNext
  r.indexNext = position + 1
  local instance = r.instances[position]
  if not instance then return end
  local rows, journalIndex, seen, previous = instance.encounters, {}, {}, nil
  r.side[instance] = journalIndex
  r.changed.selection = true
  EJ_SelectInstance(instance.id)
  for i = 1, J_MAX_ENCOUNTERS + 1 do
    local name, _, encounterID = EJ_GetEncounterInfoByIndex(i, instance.id)
    if name == nil or type(encounterID) ~= "number" or encounterID == previous then break end
    previous = encounterID
    local clean = not seen[encounterID] and jPlain(name, J_NAME_MAX) or nil
    if clean then
      local cost = 100 + jCost(clean)
      if #rows >= J_MAX_ENCOUNTERS or r.bytes + cost > J_BUDGET then
        instance.encountersCut = true
        break
      end
      seen[encounterID] = true
      rows[#rows + 1] = { id = encounterID, name = clean }
      journalIndex[#rows] = i
      r.bytes = r.bytes + cost
    end
  end
end

local function jPlace(order, placed, instance)
  if instance.failed or placed[instance] then return end
  placed[instance] = true
  order[#order + 1] = instance
end

local function jOrder(r)
  -- Which instances get details first: the one the player named, the one the player is in, the
  -- tier that was selected before the walk, then the rest as listed.
  local order, placed = {}, {}
  if r.want then
    for _, instance in ipairs(r.instances) do
      if instance.name:lower():find(r.want, 1, true) then jPlace(order, placed, instance) end
    end
  end
  if EJ_GetInstanceForMap and type(C_Map) == "table" and C_Map.GetBestMapForUnit then
    local okMap, mapID = pcall(C_Map.GetBestMapForUnit, "player")
    if okMap and type(mapID) == "number" then
      local okHere, here = pcall(EJ_GetInstanceForMap, mapID)
      if okHere and type(here) == "number" and here > 0 then
        for _, instance in ipairs(r.instances) do
          if instance.id == here then jPlace(order, placed, instance) end
        end
      end
    end
  end
  if r.saved.tier then
    for _, instance in ipairs(r.instances) do
      if instance.tier == r.saved.tier then jPlace(order, placed, instance) end
    end
  end
  for _, instance in ipairs(r.instances) do jPlace(order, placed, instance) end
  r.order = order
end

local function jValidDifficulty(id)
  local ok, valid = pcall(EJ_IsValidInstanceDifficulty, id)
  return ok and valid and true or false
end

local function jDifficulty(r, raid)
  -- For the selected instance: keep the current difficulty when the instance offers it, otherwise
  -- set the first one it offers. Returns the difficulty the details are read at.
  if not r.useDifficulty then return nil end
  local ok, current = pcall(EJ_GetDifficulty)
  if not (ok and type(current) == "number" and jValidDifficulty(current)) then
    for _, id in ipairs(raid and J_RAID_DIFFICULTIES or J_DUNGEON_DIFFICULTIES) do
      if jValidDifficulty(id) then
        r.changed.difficulty = true
        pcall(EJ_SetDifficulty, id)
        break
      end
    end
  end
  ok, current = pcall(EJ_GetDifficulty)
  if ok and type(current) == "number" then return current end
  return nil
end

local function jSections(r, detail, rootID)
  -- One boss's ability sections, in the journal's order, from an explicit stack. Bounded by the
  -- visited set, the call cap and the row cap; returns the rows and whether something was left out.
  local readSection = r.api.section
  local rows, cut = {}, false
  local ids, depths, top = { rootID }, { 0 }, 1
  local visited, calls = {}, 0
  while top > 0 do
    local id, depth = ids[top], depths[top]
    ids[top], depths[top] = nil, nil
    top = top - 1
    if type(id) == "number" and id > 0 and not visited[id] then
      visited[id] = true
      if calls >= J_MAX_SECTION_CALLS then
        cut = true
        break
      end
      calls = calls + 1
      local info = readSection(id)
      if type(info) == "table" then
        -- The sibling goes on the stack first, so the children are read before it.
        if type(info.siblingSectionID) == "number" then
          top = top + 1
          ids[top], depths[top] = info.siblingSectionID, depth
        end
        if not info.filteredByDifficulty then
          local title, text = jPlain(info.title, J_NAME_MAX), jPlain(info.description, J_TEXT_MAX)
          if title or text then
            if #rows >= J_MAX_SECTIONS then
              cut = true
              break
            end
            local level = depth > 0 and math.min(depth, J_MAX_DEPTH) or nil
            rows[#rows + 1] = { depth = level, title = title, text = text }
            detail.bytes = detail.bytes + 48 + (level and 52 or 0) + jCost(title) + jCost(text)
            if detail.bytes > r.room then break end
          end
          if type(info.firstChildSectionID) == "number" then
            top = top + 1
            ids[top], depths[top] = info.firstChildSectionID, depth + 1
          end
        end
      end
    end
  end
  return rows, cut
end

local function jLoot(r, detail, encounterID)
  -- One boss's loot with the filters cleared. A row whose item name is not known yet keeps its item ID.
  local readLoot = r.api.loot
  local rows, cut = {}, false
  r.changed.selection = true
  EJ_SelectEncounter(encounterID)
  local count = tonumber(EJ_GetNumLoot()) or 0
  if count > J_MAX_LOOT then count, cut = J_MAX_LOOT, true end
  for i = 1, count do
    local info = readLoot(i)
    if type(info) == "table" and type(info.itemID) == "number"
        and (info.encounterID == nil or info.encounterID == encounterID) then
      local row = { id = info.itemID, name = jPlain(info.name, J_NAME_MAX), slot = jPlain(info.slot, J_SHORT_MAX),
                    armor = jPlain(info.armorType, J_SHORT_MAX) }
      rows[#rows + 1] = row
      if not row.name then detail.unnamed[#detail.unnamed + 1] = row end
      detail.bytes = detail.bytes + 100 + jCost(row.name) + jCost(row.slot) + jCost(row.armor)
      if detail.bytes > r.room then break end
    end
  end
  return rows, cut
end

local function jAttach(r, detail)
  -- The whole instance fitted: move its details from the work table into the saved rows.
  local instance = detail.instance
  instance.detail, instance.difficulty, instance.text = true, detail.difficulty, detail.text
  for position, read in pairs(detail.rows) do
    local row = instance.encounters[position]
    row.text, row.sections, row.loot = read.text, read.sections, read.loot
    if read.sectionsCut then row.sectionsCut = true end
    if read.lootCut then row.lootCut = true end
  end
  for _, row in ipairs(detail.unnamed) do r.unnamed[#r.unnamed + 1] = row end
  r.bytes = r.bytes + detail.bytes
end

local function jDetailUnit(r)
  -- Phase 2b, one boss: its text, ability sections and loot, collected in a work table with its own
  -- size. An instance gets its details only when all of them fit in what is left of the budget.
  local detail = r.detail
  if not detail then
    local position = r.orderNext
    r.orderNext = position + 1
    local instance = r.order[position]
    if not instance then return end
    r.where = "encounters"
    detail = { instance = instance, bytes = 0, nextRow = 1, rows = {}, unnamed = {} }
    r.detail, r.room, r.reselect = detail, J_BUDGET - r.bytes, false
    r.changed.selection = true
    EJ_SelectInstance(instance.id)
    detail.difficulty = jDifficulty(r, instance.raid)
    detail.text = r.texts[instance.id]
    detail.bytes = (detail.difficulty and 52 or 0) + jCost(detail.text)
  elseif r.reselect then
    -- A new step: something else may have selected another instance since the last one.
    r.where, r.reselect = "encounters", false
    EJ_SelectInstance(detail.instance.id)
  end
  local instance = detail.instance
  local position = detail.nextRow
  detail.nextRow = position + 1
  local row = instance.encounters[position]
  if row then
    r.where = "encounters"
    local _, description, encounterID, rootID = EJ_GetEncounterInfoByIndex(r.side[instance][position], instance.id)
    if encounterID ~= row.id then error("the boss list changed during the walk") end
    local read = { text = jPlain(description, J_TEXT_MAX) }
    detail.bytes = detail.bytes + jCost(read.text)
    if r.has.sections and detail.bytes <= r.room then
      r.where = "sections"
      read.sections, read.sectionsCut = jSections(r, detail, rootID)
      detail.bytes = detail.bytes + 100
    end
    if r.has.loot and detail.bytes <= r.room then
      r.where = "loot"
      read.loot, read.lootCut = jLoot(r, detail, encounterID)
      detail.bytes = detail.bytes + 100
    end
    detail.rows[position] = read
  end
  if detail.bytes > r.room then
    -- It does not fit: the instance stays in the list with its boss names only.
    r.detail = nil
    r.misses = r.misses + 1
  elseif detail.nextRow > #instance.encounters then
    jAttach(r, detail)
    r.detail = nil
  end
end

local function jSlice(r)
  -- One step: units of work until the time slice is used, or one unit where the client has no
  -- fine clock. Before every unit it stops for combat, an opened journal window or the time limit.
  -- Every unit moves its own cursor before it calls the game, so a failed unit is never repeated.
  local clock = debugprofilestop
  local started = clock and clock() or nil
  r.reselect = true
  while true do
    if jInCombat() then
      r.stop = "combat"
    elseif jGuideOpen() then
      r.stop = "journal_open"
    else
      local now = jClock()
      if now and r.deadline and now > r.deadline then r.stop = "time" end
    end
    if r.stop then return end
    if r.phase == 1 then
      if not pcall(jTierUnit, r) then jFailed(r, nil) end
      if r.tierNext > r.tierCount or r.instancesCut then r.phase = 2 end
    elseif r.phase == 2 then
      if not pcall(jIndexUnit, r) then jFailed(r, r.instances[r.indexNext - 1]) end
      if r.indexNext > #r.instances then
        jOrder(r)
        r.phase = 3
      end
    else
      if not pcall(jDetailUnit, r) then
        local detail = r.detail
        r.detail = nil
        jFailed(r, detail and detail.instance)
      end
      if not r.detail and r.orderNext > #r.order then
        r.done = true
        return
      end
    end
    if r.failures >= J_MAX_FAILURES then
      r.stop = "error"
    elseif r.misses >= J_MAX_MISSES then
      r.stop = "budget"
    end
    if r.stop or not started or clock() - started > J_SLICE_MS then return end
  end
end

local function jBuild(r)
  -- The table to save, from what the walk collected. Every instance row is whole: all details or none.
  local instances = r.instances
  local encounters, sections, loot, detailed, failed, unnamed = 0, 0, 0, 0, 0, 0
  for _, instance in ipairs(instances) do
    if instance.detail then detailed = detailed + 1 end
    if instance.failed then failed = failed + 1 end
    for _, row in ipairs(instance.encounters) do
      encounters = encounters + 1
      if row.sections then sections = sections + #row.sections end
      if row.loot then loot = loot + #row.loot end
    end
  end
  for _, row in ipairs(r.unnamed) do
    if not row.name then unnamed = unnamed + 1 end
  end
  local stopped = r.stop
  if not stopped and r.failures > 0 then stopped = "error" end
  if not stopped and detailed < #instances then stopped = r.misses > 0 and "budget" or "error" end
  local status = "ok"
  if stopped then status = "partial" elseif #instances == 0 then status = "empty" end
  local skipped = {}
  if r.skipDungeons then skipped.dungeons = true end
  if r.skipRaids then skipped.raids = true end
  local has = r.has
  return {
    schema = J_SCHEMA, addon = ADDON_VERSION, savedAt = GetServerTime(), client = jClient(),
    status = status, stopped = stopped, errorPhase = r.errorPhase, restoreFailed = r.restoreFailed and true or nil,
    sources = { instances = "EJ", tiers = r.useTiers and "EJ" or "none",
                sections = has.sections and "C_EncounterJournal" or "none",
                loot = has.loot and "C_EncounterJournal" or "none",
                difficulty = r.useDifficulty and "EJ" or "none",
                rules = has.rules and "C_GameRules" or "none", lootFilter = r.lootFilter },
    skipped = skipped, tiers = r.tiers, instancesCut = r.instancesCut and true or nil, instances = instances,
    counts = { instances = #instances, encounters = encounters, sections = sections, loot = loot,
               lootUnnamed = unnamed, detailed = detailed, failed = failed },
    bytes = r.bytes,
  }
end

local function jSayResult(db)
  local counts = db.counts
  local line
  if db.status == "ok" then
    line = string.format("Dungeon Journal saved: %d dungeons and raids, %d bosses, all with details.",
      counts.instances, counts.encounters)
  elseif db.stopped == "budget" then
    line = string.format("Dungeon Journal saved: %d dungeons and raids, %d bosses; %d have details (size limit). "
      .. "For another one, type /wdj and its name.", counts.instances, counts.encounters, counts.detailed)
  else
    line = string.format("Stopped (%s). Saved %d dungeons and raids, %d with details. Run /wdj again out of combat.",
      J_STOP_WORDS[db.stopped] or "an error", counts.instances, counts.detailed)
  end
  if counts.lootUnnamed > 0 then
    line = line .. string.format(" %d item names were not loaded yet; run /wdj again later for them.", counts.lootUnnamed)
  end
  wpinSay(line .. " Type /reload to send it to the companion.")
end

local function jItemName(id)
  local name = nil
  if type(C_Item) == "table" and C_Item.GetItemNameByID then
    local ok, value = pcall(C_Item.GetItemNameByID, id)
    if ok then name = value end
  end
  if type(name) ~= "string" and GetItemInfo then
    local ok, value = pcall(GetItemInfo, id)
    if ok then name = value end
  end
  return jPlain(name, J_NAME_MAX)
end

local function jItemKind(id)
  -- The slot and armor type the game knows without waiting: the slot from the global string its
  -- equip location names, the armor type from the subtype of an armor item (class 4).
  local instant = (type(C_Item) == "table" and C_Item.GetItemInfoInstant) or GetItemInfoInstant
  if not instant then return nil, nil end
  local ok, _, _, subType, equipLocation, _, classID = pcall(instant, id)
  if not ok then return nil, nil end
  local slot = nil
  if type(equipLocation) == "string" and equipLocation:find("^INVTYPE_[A-Z0-9_]+$") then
    slot = jPlain(_G[equipLocation], J_SHORT_MAX)
  end
  return slot, classID == 4 and jPlain(subType, J_SHORT_MAX) or nil
end

local function jFillNames(pass)
  -- Fill item names the game had not sent when the loot was read. Rows that are still unknown keep
  -- their item ID. Bounded by a row cap, a time cap and the size budget; it selects nothing.
  local db, rows = pass.db, pass.rows
  local clock = debugprofilestop
  local started = clock and clock() or nil
  for i = 1, math.min(#rows, J_NAME_PASS_ROWS) do
    local row = rows[i]
    if not row.name then
      local name = jItemName(row.id)
      local slot, armor = nil, nil
      if not (row.slot and row.armor) then slot, armor = jItemKind(row.id) end
      if row.slot then slot = nil end
      if row.armor then armor = nil end
      local cost = jCost(name) + jCost(slot) + jCost(armor)
      if db.bytes + cost > J_BUDGET then break end
      if name then row.name = name end
      if slot then row.slot = slot end
      if armor then row.armor = armor end
      db.bytes = db.bytes + cost
    end
    if started and clock() - started > J_NAME_PASS_MS then break end
  end
end

local function jNamePass(pass)
  -- The single later pass for item names. It does nothing when the saved table is no longer the one
  -- it was scheduled for, and fills nothing in combat.
  if jNames ~= pass then return end
  jNames = nil
  local db = pass.db
  if WoWCompanionJournalDB ~= db then return end
  if not jInCombat() then pcall(jFillNames, pass) end
  local unnamed = 0
  for _, row in ipairs(pass.rows) do
    if not row.name then unnamed = unnamed + 1 end
  end
  db.counts.lootUnnamed = unnamed
  jSayResult(db)
end

local function jFinish(r)
  -- Every way out of a walk comes through here: release the run, put the journal state back, then
  -- build and save the table and tell the player.
  if jRun == r then jRun = nil end
  if not pcall(jRestore, r) then r.restoreFailed = true end
  local built, db = pcall(jBuild, r)
  local stored = false
  if built then
    local okStore, kept = pcall(jStore, db)
    built, stored = okStore, okStore and kept
  end
  if r.restoreFailed then wpinSay(J_NOT_RESTORED) end
  if not built then
    wpinSay(type(WoWCompanionJournalDB) == "table" and "Stopped (an error). Kept the earlier Dungeon Journal."
      or "Stopped (an error). Nothing was changed.")
    return
  end
  if db.status == "empty" then
    wpinSay(J_EMPTY .. (stored and " Type /reload so the companion knows." or " Kept the earlier saved copy."))
    return
  end
  if not stored then
    wpinSay(string.format("Stopped (%s). Kept the earlier Dungeon Journal.", J_STOP_WORDS[db.stopped] or "an error"))
    return
  end
  if #r.unnamed > 0 then
    local pass = { db = db, rows = r.unnamed }
    local now = jClock()
    pass.deadline = now and now + J_NAME_PASS_DELAY or nil
    jNames = pass
    if pcall(r.api.after, J_NAME_PASS_DELAY, function() jNamePass(pass) end) then return end
    jNames = nil
  end
  jSayResult(db)
end

local function jStep(r)
  -- One timer callback. It returns at once when the run it was made for is over.
  if jRun ~= r then return end
  if not pcall(jSlice, r) then
    r.stop, r.errorPhase, r.failures = "error", r.errorPhase or r.where, r.failures + 1
  end
  if not (r.stop or r.done) then
    if pcall(r.api.after, J_STEP_GAP, r.tick) then return end
    r.stop, r.errorPhase, r.failures = "error", r.errorPhase or r.where, r.failures + 1
  end
  pcall(jFinish, r)
end

local function jDropStuck()
  -- A run or name pass whose timer never came back is given up after its time limit, so /wdj works again.
  local now = jClock()
  if not now then return end
  local r = jRun
  if r and r.deadline and now > r.deadline + J_STUCK_SECONDS then
    jRun = nil
    if not pcall(jRestore, r) then r.restoreFailed = true end
    if r.restoreFailed then wpinSay(J_NOT_RESTORED) end
  end
  local pass = jNames
  if pass and pass.deadline and now > pass.deadline + J_STUCK_SECONDS then jNames = nil end
end

local function jStatus()
  local db = WoWCompanionJournalDB
  if type(db) ~= "table" then
    wpinSay("No Dungeon Journal saved yet. Type /wdj.")
    return
  end
  local counts = type(db.counts) == "table" and db.counts or {}
  wpinSay(string.format("Dungeon Journal: %s, %d dungeons and raids, %d with details, saved for build %s.",
    jPlain(db.status, J_SHORT_MAX) or "unknown", tonumber(counts.instances) or 0, tonumber(counts.detailed) or 0,
    tostring(jScalar(jBuildOf(db)) or "unknown")))
end

local function jCommand(raw)
  -- Literal space and tab only: %s can match bytes above 127, which would cut a name short.
  local text = (tostring(raw or ""):gsub("^[ \t]+", ""):gsub("[ \t]+$", ""))
  if #text > J_ARG_MAX then text = (text:sub(1, J_ARG_MAX):gsub("[ \t]+$", "")) end
  local low = text:lower()
  if low == "help" then
    wpinSay("Usage: /wdj | /wdj <dungeon name> (read that one first) | /wdj status | /wdj clear")
    return
  end
  if low == "status" then
    jStatus()
    return
  end
  jDropStuck()
  if jRun or jNames then
    wpinSay("Already reading the Dungeon Journal.")
    return
  end
  if low == "clear" then
    WoWCompanionJournalDB = nil
    wpinSay("Cleared the saved Dungeon Journal. Type /reload.")
    return
  end
  if jInCombat() then
    wpinSay("Not while in combat. Run /wdj again after the fight.")
    return
  end
  if jGuideOpen() then
    wpinSay("Close the Adventure Guide window first, then run /wdj again.")
    return
  end
  local has, api = jDetect()
  if not has.required then
    local stored = jStore(jBare("no_api", has))
    wpinSay("This client has no Dungeon Journal for addons to read."
      .. (stored and " Type /reload so the companion knows." or " Kept the earlier saved copy."))
    return
  end
  local dungeonsOff, raidsOff = jRuleActive("EjDungeonsDisabled"), jRuleActive("EjRaidsDisabled")
  if jRuleActive("EncounterJournalDisabled") or (dungeonsOff and raidsOff) then
    -- The game has turned its journal off here: leave it alone and call nothing in it.
    local stored = jStore(jBare("disabled", has))
    wpinSay("The Dungeon Journal is turned off in this game mode."
      .. (stored and " Type /reload so the companion knows." or " Kept the earlier saved copy."))
    return
  end
  local r = {
    has = has, api = api, saved = {}, changed = {}, want = low ~= "" and low or nil,
    skipDungeons = dungeonsOff, skipRaids = raidsOff, useTiers = false, useDifficulty = false, lootFilter = "none",
    phase = 1, where = "tiers", indexNext = 1, orderNext = 1, order = {},
    tiers = {}, instances = {}, seen = {}, texts = {}, side = {}, unnamed = {},
    bytes = J_HEADER_BYTES, failures = 0, misses = 0,
  }
  r.tick = function() jStep(r) end
  jStarting = r
  jPrepare(r)
  local now = jClock()
  r.deadline = now and now + J_MAX_SECONDS or nil
  jRun = r
  api.after(J_STEP_GAP, r.tick)
  jStarting = nil
  wpinSay("Reading the Dungeon Journal… this can take a minute. Stay out of combat and keep the Adventure Guide closed.")
end

local function handleWdj(raw)
  jStarting = nil
  if pcall(jCommand, raw) then return end
  -- Something raised. A run this call was setting up is released and its journal state put back;
  -- a walk that was already under way is left alone.
  local r = jStarting
  jStarting = nil
  if r then
    if jRun == r then jRun = nil end
    if not pcall(jRestore, r) then r.restoreFailed = true end
  end
  wpinSay("Stopped (an error). Nothing was changed.")
  if r and r.restoreFailed then wpinSay(J_NOT_RESTORED) end
end

stopJournalWalk = function()
  -- Logout or /reload during a walk: drop the run and put its journal state back. The unfinished
  -- table is not saved, so an earlier export stays as it was.
  local r = jRun
  jRun, jStarting, jNames = nil, nil, nil
  if r then jRestore(r) end
end

SLASH_WOWCOMPANIONJOURNAL1 = "/wdj"
if SlashCmdList then
  SlashCmdList["WOWCOMPANIONJOURNAL"] = handleWdj
end
