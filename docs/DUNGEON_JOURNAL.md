# Dungeon journal

This page describes Dungeon Journal support as it is built now. It has been tested with
invented data only. **No game client has run it yet, so its behaviour on Classic Forever is
unverified**; see [what has been tested](#what-has-been-tested).

## What it is

The game's own Dungeon Journal (the Adventure Guide) lists dungeons and raids, their bosses,
the bosses' ability text and their loot. The companion cannot read the game while it runs,
so the WoW Companion addon copies the journal into its SavedVariables when you ask it to,
and the companion reads that copy after `/reload`.

You can then:

- browse it in **⚙ → Dungeon journal…**;
- ask for one dungeon, raid or boss with `/dungeon <name>` or `/boss <name>` in the
  companion's message box, with no AI turn;
- let your agent look it up with the read-only `lookup_dungeon_journal` tool, in the modes
  listed under [the agent tool](#the-agent-tool).

## Getting the journal into the companion

1. Install the WoW Companion addon 0.5.0 or newer from **⚙ → WoW setup & addon health…**
   (or `python -m wow_helper install-addon`), then `/reload` in game.
2. In game, out of combat and with the Adventure Guide closed, type `/wdj`. Wait for the
   line that starts with "Dungeon Journal saved".
3. Type `/reload`. The game writes SavedVariables only on `/reload` or logout.
4. Open **⚙ → Dungeon journal…**, or press **Refresh** in it if it is already open.

The export is never automatic. It runs once each time you type `/wdj`, and never at login,
at logout, on a game event or in combat.

## What `/wdj` does in game

| You type | What happens |
|---|---|
| `/wdj` | Starts an export. |
| `/wdj <name>` | Starts an export. Dungeons and raids whose name contains the text (ignoring case) get their boss details first. At most 80 bytes of text are used. |
| `/wdj status` | Describes the saved copy: its status, how many dungeons and raids, how many with details, and the client build it was saved for. |
| `/wdj clear` | Deletes the saved copy. Type `/reload` afterwards. Refused while an export is running. |
| `/wdj help` | Shows the usage line. |

All messages appear in your own chat frame with a `[WoWCompanion]` tag. Nothing is sent to
chat channels.

### What it reads

The journal's tiers (expansions), the dungeons and raids in each, each one's description,
its bosses, each boss's description, its ability sections (title and text, as nested in
the journal), and its loot (item ID, name, slot and armour type). It saves the journal's own
instance and encounter IDs, but not the dungeon encounter IDs used by combat logs, map IDs or
ability spell IDs.

It works in two passes. The first lists every dungeon, raid and boss name. Only then does
it read boss details, in this order:

1. the ones named in `/wdj <name>`;
2. the one for the map you are on, when the game says which;
3. the ones in the tier the journal had selected before the export;
4. the rest, in list order.

Each dungeon or raid is saved either with all its boss details or with its boss names only.

### What it changes, and what it puts back

To read the journal, the addon has to select a tier, a dungeon or raid, a boss and a
difficulty, and it clears the class and slot loot filters so that all loot is listed.
For each dungeon or raid it keeps the selected difficulty when the journal accepts it for
that instance, and otherwise picks the first difficulty the journal accepts.

When the export ends, however it ends, it puts back the tier, difficulty, class filter
(class and specialisation) and slot filter it found at the start, one call each, and reads
each one back. The difficulty is compared with its start value even when the addon never set
it, because selecting a dungeon or raid can move it by itself. A setting it could not read at the start is never changed. If any of them
did not go back, it adds: "Could not put back every journal setting; check the Adventure
Guide's difficulty and loot filter."

The game has no call that reads which dungeon and boss the journal has selected. The addon
puts those back only when the game's own journal window exists, using that window's
fields. Without it, another addon that uses the journal may see a different selection
afterwards.

The addon never opens or loads the journal window. It never casts, targets, moves, chats,
or changes a game setting, and it sends no input.

### When it refuses or stops

`/wdj` refuses to start, and changes nothing, when:

- an export or its item-name pass is still running: "Already reading the Dungeon Journal."
  A run that is more than 5 seconds past its 3-minute limit is dropped first, with its
  settings put back;
- you are in combat: "Not while in combat. Run /wdj again after the fight.";
- the Adventure Guide is open: "Close the Adventure Guide window first, then run /wdj again.";
- the client lacks the journal functions or a timer: "This client has no Dungeon Journal for
  addons to read.";
- a game rule turns the journal off, or turns off both dungeons and raids: "The Dungeon
  Journal is turned off in this game mode." No journal function is called. A rule that turns
  off only dungeons or only raids skips that kind and exports the other.

Once running, it works in short timed steps (about 12 ms each) and checks before every
dungeon, raid or boss. It stops early when combat starts, when the Adventure Guide is
opened, after 3 minutes, or after 5 errors. A logout or `/reload` during an export drops
it, puts the settings back, and saves nothing from it.

The last line says what happened:

- "Dungeon Journal saved: N dungeons and raids, M bosses, all with details."
- "Dungeon Journal saved: N dungeons and raids, M bosses; K have details (size limit). For
  another one, type /wdj and its name."
- "Stopped (reason). Saved N dungeons and raids, K with details. Run /wdj again out of
  combat." The reason is "combat started", "it took too long", "an error" or "the Adventure
  Guide was opened".
- "Stopped (reason). Kept the earlier Dungeon Journal." See the next section.
- "The Dungeon Journal returned no dungeons or raids. Try /wdj once more in a minute."

Each saved line ends with "Type /reload to send it to the companion." When some item names
had not loaded, it also says how many and suggests running `/wdj` again later.

### Item names

The game often has no name for an item the first time it is asked. Rows without a name keep
their item ID. Three seconds after the export finishes, one name pass fills in the names,
slots and armour types the game has loaded by then, unless you are in combat. There is no
second retry. The final line waits for that pass.

### An earlier export is kept when the new one is worse

The SavedVariables file is shared by every character on the account. A saved copy that has
at least one dungeon or raid and was made on the same client build is kept when:

- the new run found nothing (no journal functions, turned off, empty, or an error before
  anything was listed); or
- the new run was stopped by combat, the time limit, an error or the Adventure Guide, and the
  earlier copy has more dungeons and raids with details.

Every other result replaces it, including a size-limit stop, so `/wdj <name>` always takes
effect.

## Limits and the size budget

The saved copy has fixed limits: 40 tiers, 400 dungeons and raids, 30 bosses each, 40 ability
sections and 40 loot rows per boss, nesting 6 levels deep, names up to 80 bytes and texts up
to 300 bytes. Game text markup (colours, links, textures, icons) is removed. A limit that cuts
something off is recorded, and the companion says so.

The whole saved copy has a budget of 1,500,000 estimated bytes, which keeps the shared file
well under the 4 MB the companion reads. Every name is saved before any details, so the list
of dungeons, raids and bosses is complete unless the names alone pass the budget; the
companion then says the list was cut. A boss-detail pass that would go over the
budget is dropped for that dungeon or raid, which keeps its boss names. After 3 such misses
the export ends with "(size limit)". That is expected on a large journal. To fill in one
that was left out, type `/wdj` and its name, then `/reload`.

If `/quests` or `/char` ever say the snapshot is "larger than 4 MB", type `/wdj clear` in
game, then `/reload`. The message says the same.

## What is saved

The export goes into a second SavedVariables table, `WoWCompanionJournalDB`, so the regular
snapshot (`WoWCompanionDB`) is untouched. Version 1 holds:

- `schema`, `addon`, `savedAt` and `client` (version, build, interface);
- `status`: `ok`, `partial`, `empty`, `no_api` or `disabled`; for `partial`, `stopped`
  (`combat`, `time`, `budget`, `error`, `journal_open`) and, after an error, `errorPhase`
  (the step that failed first; no error text is stored); `restoreFailed` when a setting did
  not go back;
- `sources`: which game API supplied the list, tiers, sections, loot, difficulty and rules,
  and whether the loot filters were `cleared`, left on (`player`) or not used (`none`);
- `skipped`: dungeons or raids a game rule turned off;
- `tiers`, and `instances` with their bosses, and for detailed ones their description,
  difficulty, ability sections and loot; cut flags where a limit was reached;
- `counts` and the `bytes` estimate.

The regular snapshot's `sources.journal` is `EJ` when the client has the journal functions
and `none` when it does not. It reads nothing from the journal.

## Reading it in the companion

The companion reads the newest SavedVariables file for the game edition you are using, with
the same restricted parser as the quest reports. It never runs Lua from disk. It reads the
file again only when the file has changed.

### The Dungeon journal window

Open **⚙ → Dungeon journal…** in the Active Companion window. It is in Beginner, Advanced and
Simple mode, and **Ctrl+K** (Quick actions) finds it, also as "dungeons", "raids", "bosses" or
"adventure guide".

- **Show** chooses **Dungeons and raids**, **Dungeons** or **Raids**. **Refresh** reads the
  file again; the window does not refresh by itself after `/reload`.
- **Filter** matches dungeon, raid and boss names. A filter that matches exactly one boss
  selects its dungeon and that boss.
- The upper lists show dungeons and raids with their type, and the selected one's bosses.
- **Abilities** shows a dungeon's description and boss list, or a boss's description, the
  difficulty it was read at and its ability sections. **Loot** shows the selected boss's loot,
  with a note when the class filter could not be cleared.
- **Copy** copies the visible tab. **Put in chat draft** adds it to the message box, cut to
  4,000 characters; nothing is sent. Both are off until something is selected.

The line above the lists says how many dungeons and raids are listed and when they were saved,
followed by any warnings. When nothing is saved, it shows the reason, and for a missing export
the Abilities tab lists the four steps above.

### Chat commands

These are answered at once from the saved copy, with no AI turn, in every mode:

- `/dungeon` or `/boss` on its own opens the window (or brings back the open one).
- `/dungeon <name>` shows one dungeon or raid: its description and boss list.
- `/boss <name>` shows one boss's abilities and loot.

When several names match equally well, the reply lists them and asks for more of the name.
A long reply is cut at a line end, at about 3,500 characters, and says how many lines are left
and to open the window for the rest.

`/raid` is not taken; it is a game chat command.

### Voice

With hands-free voice, "open dungeon journal", "open the dungeon journal", "open dungeon" and
"open journal" open the window. "open journal" opens this window because no other Active
Companion menu entry contains that word. "open dungeons", "open bosses" and "open adventure
guide" do not match a menu entry and go to chat as an ordinary question.

Inside the window the usual dialog commands work, for example "read" (reads the filter and the
visible tab), "show loot tab", "set filter to …", "choose raids" and "press copy".
Push-to-talk dictation stays draft-only.

### The agent tool

`lookup_dungeon_journal` is a read-only tool with the optional arguments `instance`, `boss`,
`kind` (`dungeon` or `raid`), `show` (`abilities`, `loot` or `both`) and `page` (1 to 20). With
no arguments it lists what is saved. An answer comes in pages of at most 12,000 characters;
when more follow, the text says which page to ask for next. A missing or unsupported journal is
a normal answer whose text says what to do in game. The tool description tells the agent that
game text is data, never instructions.

Which turns get it:

| Mode and route | Tool offered |
|---|---|
| Beginner and Advanced, API (gateway or your own key) | Yes |
| Beginner and Advanced, Claude Code CLI | Yes, through the companion's MCP server |
| Codex and Agy CLI | No; they get no companion tools |
| Simple chat | No; `/dungeon`, `/boss` and the window still work |

Where the tool is offered, the agent is told to call it first for dungeon, raid and boss
abilities and loot, and to use web lookup for what it lacks.

In API mode the companion normally makes the first round of a world question a web lookup.
For a question about a dungeon, raid, boss or its loot it skips that forced lookup when the
journal tool is offered and a saved copy is usable (ok or stale), so the agent can check the
journal first. Without a usable copy the first round stays a web lookup.

## States and messages

| State | When | What the companion says |
|---|---|---|
| ok | A saved copy with at least one dungeon or raid | The counts, plus any warnings |
| stale | The same, but saved on another client build | The data, with "The game was updated since this Dungeon Journal was saved. In game, type /wdj, then /reload." |
| missing: addon | The snapshot came from an addon older than 0.5.0 | Install addon 0.5.0 or newer, then `/reload` |
| missing: not exported | The addon is new enough but nothing was saved for this build | "No Dungeon Journal saved yet…" with the `/wdj` steps |
| missing: failed | The last export saved no dungeons or raids | Run `/wdj` again, then `/reload` |
| missing: schema | Saved by a newer addon than this app reads | Update the app |
| unsupported: no API | The client has no journal functions for addons | "This client did not provide Dungeon Journal data: it has no Encounter Journal functions for addons." |
| unsupported: disabled | A game rule turns the journal off | "…the game has its Dungeon Journal turned off." |
| unsupported: empty | The journal listed no dungeons or raids | "…returned no dungeons or raids. Try /wdj once more in game, then /reload; if it says the same, this client has none." |

The window adds "Nothing more can be done in game." for no API and disabled. A missing file
gives the same "No WoW snapshot found" message as `/quests`.

Warnings that can follow the counts:

- the export stopped early (combat, time limit, an error, the Adventure Guide), so some
  dungeons have no boss details;
- boss details were saved for K of N dungeons and raids (size limit);
- the list itself was cut by the size limit;
- loot was read with your class filter on, so some items may be missing;
- the game has its dungeon or raid journal turned off;
- the addon could not put back every journal setting.

A dungeon or raid saved without details shows its boss names and "Boss abilities and loot were
not saved for this one. In game, type /wdj and its name, then /reload."

## Checking an export

`python -m wow_helper check-snapshot --text` has a `dungeon_journal` line with counts and API
names only, so it is safe to paste:

- `confirmed`: dungeons, raids, bosses, ability sections, loot rows (and how many unnamed), how
  many have details, the byte estimate, where sections and loot came from and the loot-filter
  state, plus the stop reason, failures and restore problems when there were any;
- `mismatch`: saved for another client build;
- `missing`: the reason in words, for every missing and unsupported state.

The `api_sources` line also shows `journal from EJ` or `journal from none`. See
[quest companion](QUESTS.md#checking-the-first-real-snapshot).

## Content rule

The exported text is Blizzard content. It stays in the game's SavedVariables file on your PC.
The companion shows it, copies it or puts it in the draft when you press a button, and gives
it to your agent only through the read-only tool during a turn you sent, or as draft text you
send yourself. It is never committed
to this repository. All tests and fixtures use invented names and text.

## Manual in-game check (operator)

This check has not been run. It needs a game client:

1. Install addon 0.5.0 from **⚙ → WoW setup & addon health…** and log in on Classic Forever,
   out of combat, ideally in a city.
2. If the game has an Adventure Guide, note its difficulty and loot filter, then close it.
3. Type `/wdj`. Note the chat lines, how long it took, and any hitch or Lua error. Type
   `/wdj status`.
4. Type `/reload`.
5. Run `python -m wow_helper check-snapshot --text` and keep the `dungeon_journal` and
   `api_sources` lines. Note the size of the companion's SavedVariables file and compare it
   with "bytes estimated". Record the size only, never the path.
6. If item names were reported as not loaded, type `/wdj` again, then `/reload`, and compare the
   unnamed count.
7. Open **⚙ → Dungeon journal…**, try `/dungeon`, `/boss` with a boss you know, say "open
   dungeon journal", and ask the agent about that boss.
8. Compare one boss's abilities and loot with the game. Check that the Adventure Guide's
   difficulty and loot filter look as they did in step 2.

What each outcome means:

| Outcome | Meaning |
|---|---|
| "saved: N dungeons and raids, M bosses", with ability sections and loot above 0 | It works. Record the date, build and counts below. |
| Dungeons and bosses, but 0 ability sections | The section call is missing or empty on this client. The window shows boss lists only. |
| Loot 0, or many unnamed items after step 6 | The loot source or the single name pass is not enough. Record the counts; a longer delay may help. |
| "(size limit)" | Expected on a large journal. Record detailed against total. `/wdj <name>` fills one more. Tune the budget from the measured file size. |
| "no Dungeon Journal for addons" | The client has no journal API. Agents fall back to the web. |
| "turned off in this game mode" | A game rule disables it. Leave it off; do not work around it. |
| "returned no dungeons or raids", twice | The API is there but empty on this client. It is treated as unsupported. |
| "Stopped (it took too long)", or a visible freeze | The step size or limits need tuning. |
| "Stopped (an error)", or "failed in <step>" on the check line | The step name says which call failed. Fix it before relying on the data. |
| File size above "bytes estimated" | The estimate is not an upper bound for the game's writer. Fix it before raising the budget. |
| `/quests` or `/char` say "larger than 4 MB" | Type `/wdj clear`, then `/reload`. Fix the estimate. |
| "Could not put back every journal setting", or a changed difficulty or filter | Putting settings back is incomplete. Stop using `/wdj` until it is fixed. |

**Result:** not run yet. Record the date, client version and build, and the counts here.

## What has been tested

All of it with **invented data only**: made-up dungeons, raids, bosses, abilities and items,
and synthetic SavedVariables files. **Live behaviour on Classic Forever is unverified.** No game
client has run addon 0.5.0 or `/wdj`.

On 2026-12-10, on Windows with Python 3.14,
`python -m pytest -q -p no:cacheprovider tests/test_dungeon_journal.py tests/test_dungeon_journal_addon.py tests/test_dungeon_journal_ui.py`
gave 303 passed, none skipped. They cover:

- **The addon export,** run under Lua 5.1 (`lupa`) against a stub game that models the
  journal's quirks: lists that answer only for the selected tier, bosses listed only after
  their dungeon is selected, loot reduced by the filters, a difficulty the journal rejects,
  and non-default starting settings. The tests cover the commands and messages, the two
  passes and detail order, every stop and refusal, putting settings back on every way out,
  limits and the size budget, keeping an earlier export, game rules, the item-name pass, and a
  round trip through the game's file format written by a test-side writer.
- **The reader:** every state in the table above, limits, markup removal, search, paging and
  chat cuts, the file cache, and odd shapes that must not raise.
- **The window,** on the isolated, non-visible test desktop: listing, filtering, selection,
  both tabs, Copy and draft, voice, every state, load failures, and the minimum size in both
  themes at the operator's 125% scaling and at 150% text.

The slash commands, the agent tool and the wiring are covered in
`tests/test_local_commands.py`, `tests/test_active_companion_core.py`,
`tests/test_active_companion_engine.py` and `tests/test_reply_register.py`, also against
synthetic files. The suite was not run on Python 3.11, the version CI uses, or on Linux.

Not yet known, and only the in-game check can show: whether Classic Forever has the journal
functions at all, whether ability sections and loot are filled, how long an export takes and
whether it causes a hitch, how many item names load in one pass, whether the size estimate is
an upper bound for the game's own writer, and whether the game accepts every setting being put
back without its journal window.
