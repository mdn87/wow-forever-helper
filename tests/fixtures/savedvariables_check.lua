-- Synthetic fixture: hand-written for tests, not taken from a game client or a real account.
-- A snapshot from addon 0.5.0, saved during play, on a modern-API client, with a small Dungeon Journal export
-- after it. Every value is fake: the client version, build, zone, quest titles, the dungeon, raid, boss, ability
-- and item names, every sentence of text, and all IDs (900000+) are invented.

WoWCompanionDB = {
	["schema"] = 1,
	["addon"] = "0.5.0",
	["trigger"] = "event",
	["savedAt"] = 1790000000,
	["api"] = "modern",
	["client"] = {
		["version"] = "1.60.1",
		["build"] = "99999",
		["interface"] = 16001,
	},
	["sources"] = {
		["objectives"] = "C_QuestLog",
		["distance"] = "C_QuestLog",
		["completed"] = "C_QuestLog",
		["available"] = "C_QuestLine",
		["itemLevel"] = "C_Item",
		["bags"] = "C_Container",
		["journal"] = "EJ",
	},
	["player"] = {
		["level"] = 12,
		["class"] = "WARRIOR",
		["xp"] = 3400,
		["xpMax"] = 8800,
		["zone"] = "Testvale",
		["subzone"] = "Example Crossing",
	},
	["quests"] = {
		{
			["id"] = 900001,
			["title"] = "Synthetic Delivery",
			["level"] = 11,
			["group"] = 0,
			["header"] = "Testvale",
			["complete"] = true,
			["failed"] = false,
			["distance"] = 120,
			["objectives"] = {
				{
					["text"] = "Synthetic Parcel delivered",
					["finished"] = true,
					["have"] = 1,
					["need"] = 1,
				}, -- [1]
			},
		}, -- [1]
		{
			["id"] = 900002,
			["title"] = "Gather Synthetic Pelts",
			["level"] = 12,
			["group"] = 0,
			["header"] = "Testvale",
			["complete"] = false,
			["failed"] = false,
			["objectives"] = {
				{
					["text"] = "Synthetic Pelt: 3/8",
					["finished"] = false,
					["have"] = 3,
					["need"] = 8,
				}, -- [1]
				{
					["text"] = "Speak to the Example Trapper",
					["finished"] = false,
				}, -- [2]
			},
		}, -- [2]
	},
	["collapsedHeaders"] = {
		"Otherfield", -- [1]
	},
	["mapID"] = 9001,
	["completedQuests"] = {
		900010, -- [1]
		900011, -- [2]
	},
	["available"] = {
	},
	["character"] = {
		["money"] = 123456,
		["rested"] = 4400,
		["gear"] = {
			{
				["slot"] = 1,
				["id"] = 900101,
				["ilvl"] = 14,
				["durability"] = 30,
				["durabilityMax"] = 40,
			}, -- [1]
		},
		["bags"] = {
			["free"] = 12,
			["total"] = 40,
		},
	},
	["display"] = {
		["uiScale"] = 1,
		["useUiScale"] = false,
		["effectiveScale"] = 0.8999999761581421,
		["physicalWidth"] = 2560,
		["physicalHeight"] = 1440,
		["chatFontSize"] = 14,
		["chatScale"] = 0.8999999761581421,
	},
}
WoWCompanionJournalDB = {
	["schema"] = 1,
	["addon"] = "0.5.0",
	["savedAt"] = 1790000000,
	["client"] = {
		["version"] = "1.60.1",
		["build"] = "99999",
		["interface"] = 16001,
	},
	["status"] = "ok",
	["sources"] = {
		["instances"] = "EJ",
		["tiers"] = "EJ",
		["sections"] = "C_EncounterJournal",
		["loot"] = "C_EncounterJournal",
		["difficulty"] = "EJ",
		["rules"] = "C_GameRules",
		["lootFilter"] = "cleared",
	},
	["skipped"] = {
	},
	["tiers"] = {
		{
			["index"] = 1,
			["name"] = "Synthetic Tier One",
		}, -- [1]
	},
	["instances"] = {
		{
			["id"] = 900001,
			["name"] = "Example Depths",
			["raid"] = false,
			["tier"] = 1,
			["detail"] = true,
			["difficulty"] = 1,
			["text"] = "A synthetic dungeon under an invented hill.",
			["encounters"] = {
				{
					["id"] = 900011,
					["name"] = "Test Warden",
					["text"] = "The Test Warden guards the first hall.",
					["sections"] = {
						{
							["title"] = "Overview",
							["text"] = "Fight the warden away from the edge.",
						}, -- [1]
						{
							["depth"] = 1,
							["title"] = "Synthetic Slam",
							["text"] = "Strikes the target for heavy damage.",
						}, -- [2]
					},
					["loot"] = {
						{
							["id"] = 900101,
							["name"] = "Example Blade",
							["slot"] = "Main Hand",
						}, -- [1]
						{
							["id"] = 900103,
						}, -- [2]
					},
				}, -- [1]
				{
					["id"] = 900012,
					["name"] = "Sample Keeper",
					["sections"] = {
						{
							["depth"] = 1,
							["title"] = "Sample Volley",
							["text"] = "Fires a bolt at every player in sight.",
						}, -- [1]
					},
					["loot"] = {
					},
				}, -- [2]
			},
		}, -- [1]
		{
			["id"] = 900002,
			["name"] = "Example Citadel",
			["raid"] = true,
			["tier"] = 1,
			["detail"] = true,
			["difficulty"] = 14,
			["encounters"] = {
				{
					["id"] = 900021,
					["name"] = "Mock Overseer",
					["sections"] = {
						{
							["title"] = "Synthetic Gaze",
							["text"] = "Looks at a random player.",
						}, -- [1]
					},
					["loot"] = {
						{
							["id"] = 900121,
							["name"] = "Example Crown",
							["slot"] = "Head",
							["armor"] = "Cloth",
						}, -- [1]
					},
				}, -- [1]
			},
		}, -- [2]
	},
	["counts"] = {
		["instances"] = 2,
		["encounters"] = 3,
		["sections"] = 4,
		["loot"] = 3,
		["lootUnnamed"] = 1,
		["detailed"] = 2,
		["failed"] = 0,
	},
	["bytes"] = 5600,
}
