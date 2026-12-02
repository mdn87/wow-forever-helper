-- WoW Companion: copies the quest log, completed and available quests, and character status into
-- SavedVariables for wow_helper to read, and offers display-only /wpin map markers.
-- Read-only gameplay: it never casts, targets, moves, chats, accepts, abandons, or changes a setting,
-- and it prints nothing unless the player runs /wpin. The game writes WoWCompanionDB on /reload and logout.

WoWCompanionDB = WoWCompanionDB or {}

local SCHEMA = 1
local ADDON_VERSION = "0.4.3" -- keep equal to the .toc Version line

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
