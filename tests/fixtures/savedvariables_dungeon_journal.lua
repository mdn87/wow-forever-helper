-- Synthetic fixture: hand-written for tests, not taken from a game client.
-- Every value is invented: the client version and build, the tier, dungeon, raid, boss, ability and item names,
-- every sentence of text, and all IDs (900000+). It is laid out the way the game writes SavedVariables.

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
		["journal"] = "EJ",
	},
	["player"] = {
		["level"] = 12,
		["class"] = "WARRIOR",
	},
	["quests"] = {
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
	["status"] = "partial",
	["stopped"] = "budget",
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
		{
			["index"] = 2,
			["name"] = "Synthetic Tier Two",
		}, -- [2]
	},
	["instances"] = {
		{
			["id"] = 900001,
			["name"] = "Example Depths",
			["raid"] = false,
			["tier"] = 1,
			["detail"] = true,
			["difficulty"] = 1,
			["text"] = "A synthetic dungeon under an invented hill, written for the tests.",
			["encounters"] = {
				{
					["id"] = 900011,
					["name"] = "Test Warden",
					["text"] = "The Test Warden guards the first hall of the Example Depths.",
					["sections"] = {
						{
							["title"] = "Overview",
							["text"] = "Fight the warden away from the hall's edge.",
						}, -- [1]
						{
							["depth"] = 1,
							["title"] = "Synthetic Slam",
							["text"] = "Strikes the current target for heavy damage.",
						}, -- [2]
						{
							["depth"] = 2,
							["title"] = "Mock Aftershock",
							["text"] = "|cffffd200Shakes|r the ground under the target for 3 sec.|n$bullet;Move out of the |Hsynthetic:900201|h[cracked floor]|h.",
						}, -- [3]
						{
							["depth"] = 1,
							["title"] = "Example Shield",
						}, -- [4]
					},
					["loot"] = {
						{
							["id"] = 900101,
							["name"] = "Example Blade",
							["slot"] = "Main hand",
						}, -- [1]
						{
							["id"] = 900102,
							["name"] = "Sample Greaves",
							["slot"] = "Feet",
							["armor"] = "Plate",
						}, -- [2]
						{
							["id"] = 900103,
						}, -- [3]
					},
				}, -- [1]
				{
					["id"] = 900012,
					["name"] = "Sample Keeper",
					["text"] = "The Sample Keeper holds the last room.",
					["sections"] = {
						{
							["depth"] = 1,
							["title"] = "Sample Volley",
							["text"] = "Fires a bolt at every player the keeper can see.",
						}, -- [1]
					},
					["loot"] = {
						{
							["id"] = 900104,
							["name"] = "Example Cloak",
							["slot"] = "Back",
						}, -- [1]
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
			["text"] = "A synthetic raid on an invented peak.",
			["encounters"] = {
				{
					["id"] = 900021,
					["name"] = "Mock Overseer",
					["text"] = "The Mock Overseer watches the citadel gate.",
					["sections"] = {
						{
							["depth"] = 1,
							["title"] = "Synthetic Gaze",
							["text"] = "Looks at a random player, who takes damage until they break line of sight.",
						}, -- [1]
						{
							["depth"] = 1,
							["title"] = "Mock Summons",
							["text"] = "Calls two Example Guards to the gate.",
						}, -- [2]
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
		{
			["id"] = 900003,
			["name"] = "Sample Annex",
			["raid"] = false,
			["tier"] = 2,
			["detail"] = false,
			["encounters"] = {
				{
					["id"] = 900031,
					["name"] = "Mock Sentry",
				}, -- [1]
				{
					["id"] = 900032,
					["name"] = "Test Archivist",
				}, -- [2]
			},
		}, -- [3]
	},
	["counts"] = {
		["instances"] = 3,
		["encounters"] = 5,
		["sections"] = 7,
		["loot"] = 5,
		["lootUnnamed"] = 1,
		["detailed"] = 2,
		["failed"] = 0,
	},
	["bytes"] = 6200,
}
