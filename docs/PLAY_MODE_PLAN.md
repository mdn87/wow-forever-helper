# Play mode UX plan

**Status: Slices 1–6 implemented (verified on synthetic isolated-desktop tests; live in-game verification on a clean Windows test machine is not yet run).**
This document records the design, approved decisions, surface audit, and slice delivery of **Play mode** (default single-window companion for fresh installs) alongside **Dev mode** (today's full multi-window workspace with every existing feature preserved). Current shipped behavior is documented in [README.md](../README.md), [CHAT.md](CHAT.md), [QUESTS.md](QUESTS.md), [HANDSFREE.md](HANDSFREE.md), and [UX_IMPROVEMENT_PLAN.md](UX_IMPROVEMENT_PLAN.md). Code audit baseline: `main` at `a121109`. Live in-game verification on a clean Windows test machine has **not** been run yet.

---

## 1. Goals and non-negotiables

### Goals
Turn the companion from a multi-window workbench into a single, calm helper a player keeps open while playing World of Warcraft:
- **One always-on-top window by default** (an ordinary desktop window via the desktop window manager, never a game overlay or injection).
- **Immediate "Next up" guidance** from the latest local snapshot, reusing `quests.plan` ordering (turn-ins, restarts, current zone, close to finish), with a single unambiguous snapshot age and `/reload` hint.
- **One running Ask conversation** where the app selects the provider and manages the session—no window chooser, session dropdown, model/effort plumbing bar, or truncated session IDs in Play mode.
- **Targetable Quests list** that can stay docked in the window or pop out cleanly beside it; clicking a quest adds a removable `About: <quest>` chip to the composer, attaches `quest_chat.quest_context` on the next question, and offers 2–3 one-click quick questions.
- **Glanceable Character status** (gold, bags, rested XP, durability warnings, expandable aligned gear table) in the same window.
- **In-play Actions** (Live gear comparison, Screen adviser, Ask about the last fight, Journal) opened as focused dialogs from the Play window—not separate workspace window types.
- **Guided First run** that detects WoW, explicitly installs the addon, explains enabling at character select + `/reload`, and confirms the snapshot via `setup_health_ui`.
- **Full Dev mode retention** via a Settings switch: every current window kind, toolbar, menu item, dialog, layout, session, journal, and setting remains reachable without data loss.
- **Fix verified friction and copy defects** observed during live smoke testing:
  1. Overlapping translucent windows when `+ New` stacks a chooser + new window at `+32/+32` offset (`workspace.py`).
  2. Overlapping ways to ask (`Chat` tab, `Ask agent`, `Quest chat`, `Research quest`, and cross-type session switching renaming chat titles in `task_window.py` / `chat_window.py`).
  3. On-screen plumbing (`Next message via Claude · model set in Claude (unknown) · Low effort` in `model_settings.py` and 8-char session IDs in `chat_window.py`).
  4. Buried setup & addon health under `⚙ → Preferences` with no first-run flow (`workspace.py`).
  5. Verified copy and table issues:
     - Raw `_forever_` folder names in notices (`setup_health_ui.py:66,332`, `check.py:158`) instead of `Classic Forever`.
     - Money formatting appending `" gold"` to silver/copper strings (`character.py:93` produces `"13s 79c gold"`).
     - `"most worn item 100%"` shown even when no durability is lost (`character.py:98-99`).
     - Snapshot age stated twice across report text, warnings, and notices (`quests.py:218-219,258`, `character.py:66-67,102`, `task_window.py:651-652`).
     - Gear table displaying raw item IDs in space-padded columns that drift in proportional `Segoe UI` (`task_window.py:615-631`).

### Non-negotiables (from [AGENTS.md](../AGENTS.md))
- **Public-repo safety:** No account identifiers, BattleTags, character/realm/quest names, real play data, machine names, or local paths in code, docs, commits, tests, or stdout. All examples and fixtures are synthetic.
- **No game input** outside the existing explicit assistive-input path (`wow_helper/windows_input.py`). Play mode adds zero game input, hooks, memory reads, or focus stealing.
- **Explicit Send** for anything leaving the machine: no auto-send on startup/restore, no automatic `guide_auto` web research on expand/click, no actions inferred from replies, screenshots, or chat.
- **Restricted SavedVariables parser** (`wow_helper/savedvars.py`) only; never execute Lua from disk.
- **Windowless helpers** (`CREATE_NO_WINDOW`, `pythonw.exe`).
- **Hands-free voice parity:** `wow_helper/voice_commands.py` and `wow_helper/handsfree.py` must work in both Play mode and Dev mode.
- **Isolated UI testing:** All automated UI checks use the shared `desktop` fixture (`python -m pytest -q -p no:cacheprovider`).
- **No unapproved dependencies, file deletions, or persisted-format breaks.**

---

## 2. Current surface audit and Play/Dev mapping

Audited directly from code (`workspace.py`, `task_window.py`, `chat_window.py`, `activities.py`, `pinned_advice.py`, `wow_displays.py`, `search.py`, `setup_health_ui.py`, `voice_commands.py`, and all dialog modules).

### 2.1 Window kinds (9 current kinds in `workspace.py:432`)

| Current window kind | Code location | Play mode mapping | Dev mode mapping |
| --- | --- | --- | --- |
| `chat` (**Agent chat**) | `task_window.py`, `chat_window.py` | **Merge** into the Play window's single **Ask** conversation (no session/model/window-type pickers). | **Keep** unchanged. |
| `quests` (**Quest guide**) | `task_window.py`, `quest_tree.py`, `quest_chat.py` | **Merge** into **Next up** card + **Quests** panel (docked or pop-out) with composer quest-targeting chip & quick questions. No `Guide on expand` auto-research; no separate `Quest chat` tabs. | **Keep** unchanged. |
| `character` (**Character status**) | `task_window.py`, `character.py` | **Merge** into compact **Character strip** (gold, bags, rested XP, durability warning) + expandable aligned gear table & explicit "Ask about gear" action. | **Keep** unchanged. |
| `screen` (**Screen adviser**) | `task_window.py`, `screen_capture.py`, `image_markup.py` | **Merge as dialog** (`Screen adviser…` under **Actions**): manual Capture/Paste/Open + `Edit image` + explicit Send into Play's running conversation. | **Keep** unchanged. |
| `journal` (**Journal**) | `task_window.py`, `journal_ui.py` | **Merge as dialog** (`Journal…` under **Actions**): notes, named journal switcher, `Bookmark this moment`, and `Resume / Goals`. | **Keep** unchanged. |
| `chooser` (**+ New chooser**) | `workspace.py:181` | **Dev only.** Play mode never opens a window chooser. | **Keep** unchanged. |
| `play` (**Pinned advice · Play/Desk**) | `pinned_advice.py`, `workspace.py:39` | **Dev only** for standalone floating cards (optional future quick-pin); **Rename** UI labels to avoid colliding with Play mode (see §2.6). | **Keep** unchanged on disk (`kind: "play"`, `mode: "play"\|"desk"`), with reconciled UI labels. |
| `questlog` (**Quest log display**) | `wow_displays.py` | **Dev only.** | **Keep** unchanged. |
| `activities` (**Activity cards display**) | `wow_displays.py` | **Dev only.** | **Keep** unchanged. |

### 2.2 Toolbars and chrome

| Current control / strip | Code location | Play mode mapping | Dev mode mapping |
| --- | --- | --- | --- |
| Custom `WindowFrame` titlebar (`−`, `□`, `×`, resize grip) | `window_frame.py` | **Keep**; title reads `WoW Forever Helper` (or edition badge `Classic Forever`). | **Keep** unchanged. |
| `+ New` button | `workspace.py:67` | **Dev only** (hidden in Play mode). | **Keep** unchanged. |
| `session_picker` combobox (`Use an existing chat…`) | `chat_window.py:155` | **Dev only** (hidden in Play mode). | **Keep** unchanged. |
| `+ Chat` / `Chats…` button | `chat_window.py:145` | **Dev only** (hidden in Play mode). | **Keep** unchanged. |
| `↻` session refresh button | `chat_window.py:143` | **Dev only** (Play mode has snapshot `Refresh` on Next up/Quests instead). | **Keep** unchanged. |
| `Search` (`Ctrl+K`) button | `workspace.py:72` | **Dev only** in toolbar (`Ctrl+K` remains bound if needed, or scoped to quests/notes/commands in Dev). | **Keep** unchanged. |
| `⚙` Settings menubutton | `workspace.py:69` | **Keep** with a compact Play menu (see §2.3). | **Keep** full Dev menu + `Switch to Play mode`. |
| Active-mode badges (`● Hands-free`, `● Mic (Keypad -)`, `● Live gear (Ctrl+Alt+F9)`) | `workspace.py:279` | **Keep** (essential safety visibility when voice or live capture is armed). | **Keep** unchanged. |
| Notice banner | `workspace.py:126` | **Keep** (clear, single-copy notices; no `_forever_` tokens). | **Keep** unchanged. |
| Chat `subtitle_label` (`Codex · project · idle · 00000000`) | `chat_window.py:168,589` | **Dev only** (hide raw provider/project/session ID; keep `BusyBar` + elapsed wait indicator only while waiting). | **Keep** unchanged. |
| Route bar (`Next message via …` + `Change model` / `Find active sessions`) | `chat_window.py:171-179` | **Dev only** (hidden in Play mode). | **Keep** unchanged. |
| `browser_bar` (validated browser link receipt / `Stop browser openings`) | `chat_window.py:185-214` | **Keep** when active (safety & link visibility). | **Keep** unchanged. |
| Transcript (`Markdown`, links, `Ctrl+F`, smart scroll + `Jump to latest ↓`, `Copy reply` / `Copy: /cmd` / `Save`) | `chat_window.py:215-260` | **Keep** (hide `Pin` button on reply bar in Play mode unless Pinned cards are enabled; keep `Copy reply`, `Save`, and 1-click `/cmd` copy). | **Keep** unchanged. |
| Auto-growing composer (2–6 lines) + `Send ↵` + `View saved draft` | `chat_window.py:261-281` | **Keep**, adding removable `About: <quest> [×]` target chip directly above composer when a quest is targeted. | **Keep** unchanged. |
| Per-activity toolbars (`Refresh`, `Ask agent`, `Setup`, `Quest chat`, `Guide on expand`, tier dropdown, `Retry guide`, `Find better gear`) | `task_window.py:157-247` | **Merge/Replace** with Play's unified top bar (`Quests`, `Actions ▾`, `Refresh`, `⚙`) and inline quick-question chips. | **Keep** unchanged. |

### 2.3 The `⚙` Settings menu and its submenus

Current `TaskWindow` `⚙` menu has **9 top-level entries** across 4 submenus plus **9 items in Preferences** (`workspace.py:85-122`, `task_window.py:108-123,173-174,208`, `chat_window.py:142,148-153`):

| Current `⚙` path | Entry | Play mode mapping | Dev mode mapping |
| --- | --- | --- | --- |
| Top | `Bookmark this moment…` | **Merge** into **Actions** (and Journal dialog). | **Keep** unchanged. |
| Top | `Ask about the last fight…` | **Keep** under **Actions → Fight question…**. | **Keep** unchanged. |
| Top | `Search companion…  Ctrl+K` | **Dev only** (shortcut `Ctrl+K` may stay bound in Dev; optional in Play). | **Keep** unchanged. |
| Top | `Restart companion (load updates)` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| Top | `Quit companion (stops shortcut)` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| `Tools` | `Live gear comparison…` | **Keep** under **Actions → Gear compare…**. | **Keep** unchanged. |
| `Tools` | `Post-fight coaching…` | **Merge/Link** from **Fight question** (`Manual notes & screenshot…` cross-link already exists in `fight_question.py:67`); full standalone entry **Dev only**. | **Keep** unchanged. |
| `Tools` | `Goals and wishlist…` | **Merge** inside **Actions → Journal…** (`Goals` button). | **Keep** unchanged. |
| `Tools` | `Edit reviewed image…` | **Merge** inside **Actions → Screen adviser…**. | **Keep** unchanged. |
| `Tools` | `Session economy analysis…` | **Dev only.** | **Keep** unchanged. |
| `Tools` | `Addon troubleshooting…` | **Dev only.** | **Keep** unchanged. |
| `Tools` | `Build tutor and experiments…` | **Dev only.** | **Keep** unchanged. |
| `Tools` | `Dungeon route walkthrough…` | **Dev only.** | **Keep** unchanged. |
| `Tools` | `Research selected quest chain…` | **Dev only.** | **Keep** unchanged. |
| `Tools` | `Command library…` | **Dev only** (per Target spec; player can still ask in chat or switch to Dev mode). | **Keep** unchanged. |
| `Conversation` | `Activity history…` | **Dev only.** | **Keep** unchanged. |
| `Conversation` | `Connect selected Claude session…` | **Dev only.** | **Keep** unchanged. |
| `Conversation` | `Refresh open sessions` | **Dev only.** | **Keep** unchanged. |
| `Conversation` | `Model & usage…` | **Dev only.** | **Keep** unchanged. |
| `Conversation` | `Save selected reply to Journal…` | **Keep** via inline `Save` button and transcript right-click menu. | **Keep** unchanged. |
| `Conversation` | `Pin selected reply to Play…` / `Pin selected quest step to Play…` | **Dev only** (**Rename** to `Pin selected reply as card…` / `Pin selected quest step as card…`). | **Keep** with reconciled label. |
| `Conversation` | `Stop browser openings for this chat` | **Keep** on `browser_bar` when enabled (and in Play `⚙` only if enabled). | **Keep** unchanged. |
| `Conversation` | `Prepare opening request…` | **Dev only.** | **Keep** unchanged. |
| `Conversation` | `Copy latest agent reply into note` | **Merge** into Play Journal dialog. | **Keep** unchanged. |
| `Windows` | `Open windows ▸`, `New window`, `Bring all windows to this screen`, `Close this window`, `Activity layouts…`, `Window setup…`, `Save/Load window preset…` | **Dev only.** | **Keep** unchanged. |
| `Windows` | `Hide all windows (Ctrl+Alt+H reopens)` | **Keep** in Play `⚙` as `Hide helper (Ctrl+Alt+H reopens)`. | **Keep** unchanged. |
| `Preferences` (1) | `Keep above other windows` | **Keep** at top of Play `⚙` menu. | **Keep** unchanged. |
| `Preferences` (2) | `Remember draft and recent chat` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| `Preferences` (3) | `Interface & transparency…` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| `Preferences` (4) | `Chat appearance…` | **Keep** in Play `⚙` menu (text size & colors). | **Keep** unchanged. |
| `Preferences` (5) | `Voice input…  Keypad -` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| `Preferences` (6) | `Hands-free voice (Lugos Voice)…` | **Keep** in Play `⚙` menu. | **Keep** unchanged. |
| `Preferences` (7) | `WoW companion displays…` | **Dev only.** | **Keep** unchanged. |
| `Preferences` (8) | `WoW setup & addon health…` | **Promote** to top-level Play `⚙` menu (plus inline First-run flow). | **Keep** unchanged (also accessible directly). |
| `Preferences` (9) | `Usage study…` | **Dev only.** | **Keep** unchanged. |
| *(New)* | **Game edition** (`Classic Forever` / `Classic` / `Classic Era` / `Retail`) | **Add** as simple submenu/choice in Play `⚙` (defaults to detected edition / Classic Forever). | Stays per-window in `Window setup…`. |
| *(New)* | **Start fresh conversation** | **Add** to Play `⚙` (clears Play thread link cleanly; old thread remains on disk). | Handled by `+ Chat` / `Chats…`. |
| *(New)* | **Switch to Dev mode** / **Switch to Play mode** | **Add** to Play `⚙` menu. | **Add** to Dev `⚙ → Preferences` (and top-level `⚙`). |

**Resulting Play mode `⚙` menu (flat, scannable, no 4-deep cascades):**
1. `Keep above other windows` *(checkbox)*
2. `Remember draft and recent chat` *(checkbox)*
3. `Game edition ▸` *(4 editions)*
4. *(separator)*
5. `WoW setup & addon health…`
6. `Voice input…  Keypad -`
7. `Hands-free voice (Lugos Voice)…`
8. `Interface & transparency…`
9. `Chat appearance…`
10. `Start fresh conversation`
11. *(separator)*
12. `Switch to Dev mode`
13. `Hide helper (Ctrl+Alt+H reopens)`
14. `Restart companion (load updates)`
15. `Quit companion (stops shortcut)`

### 2.4 All dialogs (37 current dialogs)

| Dialog(s) | Code location | Play mode mapping | Dev mode mapping |
| --- | --- | --- | --- |
| `SetupHealthDialog` | `setup_health_ui.py` | **Keep** (also reused by inline First-run flow). | **Keep**. |
| `GearDialog` | `gear_ui.py` | **Keep** (via **Actions → Gear compare…**). | **Keep**. |
| `FightQuestion` | `fight_question.py` | **Keep** (via **Actions → Fight question…**). | **Keep**. |
| `CombatNotebook` | `combat_coach.py` | **Keep reachable** via `FightQuestion`'s `Manual notes & screenshot…` link; no separate top-level entry. | **Keep**. |
| `ImageMarkupDialog` | `image_markup.py` | **Keep** inside Play's **Screen adviser** dialog. | **Keep**. |
| *(New)* `ScreenAdviserDialog` | *(proposed)* | **Add** compact dialog wrapping `screen_capture`, `ImageMarkupDialog`, question box, and reviewed Send into Play chat. | Dev keeps `TaskWindow(kind="screen")`. |
| *(New)* `JournalSheetDialog` | *(proposed)* | **Add** compact dialog wrapping note entry, note list, `OpenJournalDialog`, `BookmarkDialog`, and `ResumeDialog`. | Dev keeps `TaskWindow(kind="journal")`. |
| `BookmarkDialog`, `SaveAdviceDialog`, `OpenJournalDialog`, `ResumeDialog`, `FollowupDialog`, `GoalDialog`, `ChecklistDialog` | `journal_ui.py`, `goal_ui.py`, `checklist_ui.py` | **Keep** reachable from Journal dialog & inline reply `Save` (hide `Tool access…` button in Play mode). | **Keep** all. |
| `InterfaceDialog`, `AppearanceDialog` | `interface.py`, `appearance.py` | **Keep** from Play `⚙`. | **Keep**. |
| `VoiceDialog`, `HandsFreeDialog` | `voice_ui.py` | **Keep** from Play `⚙` and active-mode badges. | **Keep**. |
| `UsageDialog` (provider billing/rate-limit gate) | `usage_dialog.py` | **Keep** (safety gate when Codex pauses on limits; hide "Choose another chat" in Play mode or route safely). | **Keep**. |
| `SavedDraftDialog` | `conversation_picker.py` | **Keep** if a failed send needs draft recovery. | **Keep**. |
| `ConversationPicker`, `ModelSettingsDialog` + `ActiveSessions`, `SetupDialog`, `RequestDialog`, `CommandLibraryDialog`, `CommandResearchDialog`, `SearchDialog`, `ActivityDialog` + `ActivityReview`, `LayoutDialog`, `UsageDialog` (usage study), `ToolAccessDialog`, `PinAdviceDialog`, `ChainDialog`, `DiscussionNotebook`, `RouteNotebook`, `AddonNotebook`, `EconomyNotebook`, `show_display_setup`, `claude_setup` | Various (audited above) | **Dev only.** | **Keep** all unchanged. |

### 2.5 Display views

| Display view | Code location | Play mode mapping | Dev mode mapping |
| --- | --- | --- | --- |
| `QuestLogDisplay` | `wow_displays.py:204` | **Dev only.** | **Keep** unchanged. |
| `ActivityDeck` | `wow_displays.py:66` | **Dev only.** | **Keep** unchanged. |

### 2.6 Naming reconciliation: Play mode vs. Pinned advice ("Play/Desk")

Today, `pinned_advice.py` and `workspace.py` use the word **Play** for floating pinned advice cards:
- Persisted JSON: `kind: "play"`, `mode: "play" | "desk"`, `mode_bounds: {"play": ..., "desk": ...}`.
- UI copy: `"Pin selected reply to Play…"`, `"Pin selected quest step to Play…"`, `"Pin to Play"`, `"Pinned advice · Play"`, `"Pinned advice · Desk"`, `"Back to Play"`.

**Proposed reconciliation:**
- Reserve **Play mode** / **Dev mode** exclusively for the top-level companion workspace mode toggle.
- Rename Pinned advice UI copy (used in Dev mode) to **Pinned card** with **Compact / Expanded** sizing:
  - Menu items: `"Pin selected reply as card…"` / `"Pin selected quest step as card…"`
  - Dialog title & button: `"Pin advice card"` / `"Pin card"`
  - Card captions: `"Pinned card · Compact"` / `"Pinned card · Expanded"`
  - Toggle button: `"Expand"` / `"Compact"`
- **Zero persisted schema break:** Keep `kind: "play"` and `mode: "play" | "desk"` unchanged in `windows.json` and `activity-layouts.json` so every existing pinned card and saved layout loads cleanly.
- **Voice compatibility:** Accept both `"pin reply"` / `"pin card"` and legacy `"pin to play"` aliases in `voice_commands.py` / `search.py` so existing spoken phrases keep working.

---

## 3. ASCII wireframes (Play mode)

All quest titles, zones, and values below are synthetic examples.

### 3.1 Play window — Quests docked (default compact single window)

Target default size: ~`460 × 700` (minimum `400 × 540`), always-on-top enabled by default.

```text
+--------------------------------------------------+
| WoW Forever Helper                  [ - ][ □ ][×]|
+--------------------------------------------------+
| [Quests (4) ▾] [Actions ▾]   [↻ Refresh]    [⚙]  |
| ● Hands-free  ● Live gear (Ctrl+Alt+F9)          |  <- shown only when armed
+--------------------------------------------------+
| NEXT UP                             4m ago · /r  |
| Turn in: Synthetic Pelts · Example Zone          |
| Objectives done — ready to hand in               |
| [Ask how]  [Ask why]    (/reload, then Refresh)  |
+--------------------------------------------------+
| 13s 79c · Bags 14/20 · Rested 45% · Gear OK [▾]  |  <- expands aligned gear table
+--------------------------------------------------+
| QUESTS (docked)                 [Pop out ↗] [×]  |  <- collapsible docked drawer
|  Ready to turn in (1)                            |
|   > [12] Synthetic Pelts       Example Zone      |
|  Current zone (2)                                |
|     [11] Test Tower Signal     Example Zone  2/4 |
|     [12] Example Mine Ore      Example Zone  5/8 |
|  In progress (1)                                 |
|     [14] Harbor Delivery       North Coast   0/1 |
+--------------------------------------------------+
| ASK                                              |
|  You: Where is the flight master near here?      |
|  ----------------------------------------------  |
|  Helper: Head north from Example Town along the  |
|  main road. Look for the gryphon icon on the     |
|  minimap.                                        |
|  [Copy reply] [Save]                             |
|                                                  |
|                  [Jump to latest ↓]              |  <- only when scrolled up
+--------------------------------------------------+
| [About: Test Tower Signal  ×]                    |  <- removable quest chip
| [How do I finish this?] [Where do I go?] [Tips]  |  <- 2-3 quest quick questions
| +--------------------------------------+ +-----+ |
| | Ask anything about WoW or this quest | |Send↵| |
| +--------------------------------------+ +-----+ |
| Ready · Enter sends · Shift+Enter new line       |
+--------------------------------------------------+
```

- Clicking **`[▾]`** on the Character strip toggles an inline panel with an aligned `ttk.Treeview` equipment table (`Slot | iLvl | Durability`, highlighting `<35%` low durability and `<=25%` repair warnings; raw item IDs omitted or tucked in a tooltip/Dev view) plus an explicit **`Ask about my gear`** button.
- Clicking **`Actions ▾`** opens a crisp 4-item popup menu:
  - `Gear compare… (Ctrl+Alt+F9)`
  - `Screen adviser…`
  - `Fight question… (combat log)`
  - `Journal & bookmarks…`

### 3.2 Play window + Quests popped out (side-by-side, never stacked)

When the player clicks **`Pop out ↗`** (or says `"pop out quests"`), the docked Quests drawer collapses out of the main window and opens as a dedicated companion tool window placed adjacent to the Play window on the same monitor (never offset `+32/+32` over the text).

```text
+----------------------------------------+  +----------------------------------+
| WoW Forever Helper        [ - ][ □ ][×]|  | Quests · Classic Forever [Dock][×]|
+----------------------------------------+  +----------------------------------+
| [Quests ↗] [Actions ▾] [↻ Refresh] [⚙] |  | 4 quests · 4m ago    [↻ Refresh] |
+----------------------------------------+  +----------------------------------+
| NEXT UP                   4m ago       |  | READY TO TURN IN (1)             |
| Turn in: Synthetic Pelts · Example Zone|  |  [12] Synthetic Pelts            |
| Objectives done — ready to hand in     |  |       Example Zone · Complete    |
| [Ask how]  [Ask why]                   |  |                                  |
+----------------------------------------+  | CURRENT ZONE (2)                 |
| 13s 79c · Bags 14/20 · Rested 45%  [▾] |  | >[11] Test Tower Signal   [Ask]  |
+----------------------------------------+  |       Example Zone · 2/4 beacons |
| ASK                                    |  |  [12] Example Mine Ore           |
|  You: Where do I go for Test Tower     |  |       Example Zone · 5/8 ore     |
|  Signal?                               |  |                                  |
|  ------------------------------------  |  | IN PROGRESS (1)                  |
|  Helper: ...                           |  |  [14] Harbor Delivery            |
|  [Copy reply] [Save]                   |  |       North Coast · 0/1 crate    |
|                                        |  |                                  |
|                                        |  | NEARBY PICKUPS (2)  [▸ expand]   |
+----------------------------------------+  +----------------------------------+
| [About: Test Tower Signal  ×]          |  | SELECTED QUEST                   |
| [How do I finish?] [Where do I go?]    |  | Test Tower Signal · Example Zone |
| +----------------------------+ +-----+ |  | • Signal beacons lit (2/4)       |
| | Ask a follow-up...         | |Send↵| |  | • Next: finish                   |
| +----------------------------+ +-----+ |  | [Target in Ask]  [Open Wowhead]  |
| Waiting for reply · 4s  [====    ]     |  +----------------------------------+
+----------------------------------------+
```

**Anti-overlap placement rules for the Quests pop-out:**
- Compute adjacent bounds on the Play window's monitor: place to the right (`play.x + play.width + 8`) if room exists, else to the left (`play.x - popout.width - 8`), clamped to the monitor work area.
- Remember the pop-out's user-dragged bounds separately.
- Clicking **Dock** (or closing the pop-out with `×` / `<Escape>`) returns Quests to the Play window without losing the active quest target chip or composer draft.
- The Quests pop-out has **no** chat tab, session dropdown, `+ New`, or `⚙` menu—clicking a quest targets it directly in the Play window's Ask composer.

### 3.3 First-run setup card (shown inside Play window when no snapshot exists)

```text
+--------------------------------------------------+
| WoW Forever Helper                  [ - ][ □ ][×]|
+--------------------------------------------------+
| [Actions ▾]                                 [⚙]  |
+--------------------------------------------------+
| WELCOME · CONNECT YOUR WOW SNAPSHOT              |
|                                                  |
|  1. WoW folder         ✓ Detected (Classic       |
|                          Forever ready)          |
|                        [Choose folder…]          |
|                                                  |
|  2. Companion addon    ○ Not installed           |
|                        [Install addon]           |
|                                                  |
|  3. In World of Warcraft:                        |
|     Enable "WoW Companion" at character select   |
|     (tick Load out of date AddOns if asked),     |
|     log in, and type /reload.                    |
|                                                  |
|  4. Confirm snapshot   [Check snapshot]          |
|     Status: Waiting for first /reload snapshot.  |
|                                                  |
|  [Skip for now — just ask questions]             |
+--------------------------------------------------+
| ASK (ready now — no snapshot required)           |
| +--------------------------------------+ +-----+ |
| | Ask any WoW question...              | |Send↵| |
| +--------------------------------------+ +-----+ |
+--------------------------------------------------+
```

---

## 4. The five core flows

### Flow 1: First run (zero-config onboarding)
1. Player launches `python -m wow_helper chat` on a clean install (no `windows.json` or no snapshot for the selected edition).
2. Play window opens at a comfortable default size, always on top. Off the Tk thread, it calls `wtf.roots(...)` and `inspect_editions(...)` (reusing `setup_health_ui.py`; never prints paths).
3. **If WoW is found and addon is missing/outdated:** Step 1 shows `✓ Detected (<Edition>)`; Step 2 highlights **`Install addon`**. Clicking it runs `wtf.install_addon(...)` for the selected edition and shows human-readable confirmation (`"Installed WoW Companion v0.4.1 for Classic Forever. Enable it at character select and /reload in game."`).
4. **If WoW is not found:** Step 1 prompts **`Choose folder…`** (`filedialog.askdirectory`, saved via `wtf.save_settings`), then re-runs detection.
5. **Confirm snapshot:** After the player enables the addon and runs `/reload` in WoW, they click **`Check snapshot`**. It runs `check.report(...)` off the Tk thread.
   - On success (`confirmed` checks, quest/character data readable): shows a brief confirmation (`"Snapshot ready — 14 of 14 checks confirmed"`), dismisses the first-run card, and immediately populates **Next up**, **Quests**, and the **Character strip**.
   - On missing/incomplete snapshot: displays the plain-language recovery step (never raw `_forever_` or stack traces) and offers a link to full **WoW setup & addon health…**.
6. **Escape hatch:** Clicking **`Skip for now`** collapses the setup card so the player can use **Ask** immediately; a subtle `Set up WoW snapshot…` link stays in the Next up slot and in `⚙ → WoW setup & addon health…`.

### Flow 2: Ask (one composer, one managed conversation)
1. Player types a question (or uses Push-to-talk `Keypad -` / Hands-free voice) and presses `Enter` or clicks **`Send ↵`**.
2. If Play mode does not yet have an active managed session:
   - The app picks the provider (see Open Question #1), creates one companion-managed session via `ChatService.create(provider, manifest=...)` with `web_research=True` and Play-mode standing instructions (concise, practical advice for the selected edition; advice-only), and sends the player's question once.
   - If neither Codex nor Claude CLI is installed, the composer keeps the draft intact and displays a clear notice explaining how to install/sign in to a supported CLI (no silent failure or blank picker).
3. While waiting, `BusyBar` + elapsed timer (`Waiting for reply · 6s`) appear above the composer. No session IDs or model plumbing strings appear.
4. When the reply arrives:
   - Rendered with existing U06 Markdown, clickable `http`/`https` links, smart content-anchored scrolling (`Jump to latest ↓`), `Copy reply`, `Save` (to Journal), and 1-click `/cmd` copy buttons.
   - If Codex pauses for provider usage limits, `UsageDialog` (`usage_dialog.py`) still appears so extra billing always requires explicit consent.
   - Drafts are preserved across failures and restarts; pending requests are never replayed automatically on restart.

### Flow 3: Next up (local suggestion + one-click ask)
1. Whenever a snapshot is loaded (initial load or Refresh), **Next up** reads `quests.plan(snapshot, flavor)` locally (zero network or agent calls):
   - Picks step 1 (priority: `turn in` → `restart` → current-zone `finish` with highest progress → other `finish` → `later`).
   - Displays action verb, quest title, zone, and concise remaining objective or reason (plus count of other turn-ins/zone quests if any).
   - Displays a single freshness caption: e.g., `Snapshot 3m ago · /reload in game to refresh` (tinted warning when `> 15m`, never duplicated).
2. If no quests are in the log (or no snapshot exists yet), shows a calm empty state (`No quests in snapshot` or `Connect WoW snapshot…`).
3. Clicking **`Ask how`** (or **`Ask why`**) targets that top quest, builds its `quest_context` bundle, and explicitly sends a single concise prompt (e.g., `"How should I complete <quest> next?"` / `"Why do this quest next, and what else in <zone> pairs with it?"`) to the running conversation—without overwriting any unsent text currently typed in the composer.

### Flow 4: Target a quest (chip + context + quick questions)
1. Player opens the docked **Quests** drawer or clicks **`Pop out ↗`** to keep Quests alongside the Play window.
2. Player clicks any quest in the priority-grouped list (`Ready to turn in`, `Current zone`, `In progress`).
   - **No automatic AI request runs on click or expand** (Play mode does not run `guide_auto` background research).
3. Selecting a quest immediately:
   - Shows a removable target chip above the composer: **`About: <Quest Title> [×]`**.
   - Reveals 2–3 compact quick-question buttons tailored to the quest's state:
     - For `turn in`: **`Where do I turn this in?`**, **`Follow-up quests?`**
     - For `finish` / `restart` / `later`: **`How do I finish this?`**, **`Where do I go?`**, **`Watch-outs?`**
4. When the player clicks a quick question OR types their own question and presses `Send`:
   - The app builds `quest_chat.quest_context(quest, report, {}, edition, snapshot_at)` (objectives, progress counts, zone, player level/class, snapshot age, warnings) and attaches it via `ActivityService.request_message(...)` as read-only evidence for that turn.
   - The transcript displays the clean player question (with a subtle quest badge) rather than raw JSON boilerplate.
   - The `About: <quest>` chip stays selected for natural follow-up questions until the player clicks **`[×]`**, selects another quest, or says `"clear quest"`.

### Flow 5: Refresh after `/reload`
1. Player runs `/reload` in WoW (the companion never triggers `/reload` or sends game input).
2. Player clicks **`↻ Refresh`** in the Play window or Quests pop-out (or says `"refresh quests"` / `"refresh snapshot"`). *(If Open Question #5 approves automatic local file-change re-reads, Play mode also checks the snapshot file's `mtime`/size on a 2–3s background stat timer and runs the same read-only local refresh automatically once `read_stable` confirms the write finished.)*
3. Off the Tk thread, `ActivityService.reports(["quests", "character"], flavor)` parses `WoWCompanion.lua` using the restricted parser (`savedvars.py`) with 1-second stability confirmation.
4. On completion:
   - **Next up**, **Quests**, and **Character strip** update together from the same snapshot, showing one unified age (`Just now`).
   - If a targeted quest is still in the log, its `About: <quest>` chip stays active and silently refreshes its underlying objectives/progress for the next question.
   - If a targeted quest was turned in or abandoned, the chip clears with a quiet notice (`"Synthetic Pelts is no longer in your quest log — quest target cleared."`).
   - No agent request is sent on Refresh.

---

## 5. What moves to Dev mode & state/layout migration

### 5.1 Dev mode scope
Switching **⚙ → Switch to Dev mode** opens today's full multi-window workspace with **every** existing feature intact:
- All 9 window kinds (`Agent chat`, `Quest guide`, `Character status`, `Screen adviser`, `Journal`, `Chooser`, `Pinned card`, `Quest log display`, `Activity cards display`).
- Multi-window management (`+ New`, up to 8 windows, `Activity layouts…`, saved window presets, `Bring all windows to this screen`).
- Session & model controls (`session_picker`, `+ Chat` / `Chats…`, `ConversationPicker`, `Model & usage…`, `ActiveSessions`, external Codex/Claude session attachment, `Connect selected Claude session…`).
- Specialized tools & notebooks (`Command library…`, `Search online…`, `Build tutor`, `Dungeon route walkthrough`, `Addon troubleshooting`, `Session economy analysis`, `Quest chains`, `Post-fight coaching`, `Tool access…` MCP publications, `Activity history…`, `Usage study…`, `Window setup…`, `Prepare opening request…`).
- Dual-display touch setup (`WoW companion displays…`).
- One-click **`Switch to Play mode`** in Dev mode's `⚙` menu to return to Play mode.

### 5.2 Lossless state & layout migration

**Current persisted files (verified in codebase):**
- `.runtime/companion.json`: `wow_root` (`wtf.py`).
- `.runtime/chat/windows.json`: `version: 1`, `interface`, `handsfree`, `windows: [...]` (`workspace.py`).
- `.runtime/chat/activity-layouts.json`: named Dev arrangements (`activity_layouts.py`).
- `.runtime/chat/agents/<uuid>/...`: companion-managed conversations (`agent_sessions.py`).
- `.runtime/chat/journals/<uuid>.json`: journals, bookmarks, goals, checklists (`journal.py`).
- `.runtime/chat/quest-chats/<uuid>.json`, `presets/`, `capabilities.json`, `model-preferences/`, `live-gear-regions.json`, `activity-history.json`, `usage-study.json`, `publications/`.

**Proposed migration and storage design (subject to operator approval before implementation):**
1. **Keep `windows.json` Dev-compatible and untouched in structure:**
   - Dev mode continues reading and writing `windows.json` (`version: 1`, `interface`, `handsfree`, `windows`). Existing `SavedLayouts`, pinned cards (`kind: "play"`), displays (`questlog`, `activities`), drafts, and quest tabs load with **zero data loss**.
2. **Store Play mode state in a dedicated bounded file `.runtime/chat/play.json`** (atomic `write_json`, `version: 1`, fail-closed on corruption without touching `windows.json`):
   - `bounds`, `topmost`, `remember`, `edition`, `provider`
   - `session` (`{"provider": ..., "id": ...}`), `draft`, `messages`, `pending`, `response_waits` (reusing `window_state.py` bounded helpers)
   - `quests_docked`, `quests_popout_open`, `quests_popout_bounds`, `onboarding_dismissed`
   - Never persists in-flight send actions or auto-replay triggers.
3. **Store active UI mode (`"ui_mode": "play" | "dev"`) in `.runtime/companion.json`** (or as an optional additive key in `windows.json`; see Open Question #3 & §8):
   - Shared preferences (`interface` theme/opacity, `handsfree` auto-connect & commands-only, `wow_root`, `journals/`, `agents/`, `live-gear-regions.json`) stay in their existing locations and apply identically across both modes.
4. **Mode switching guarantees:**
   - **Dev → Play:** Saves `windows.json` first; if saving fails, refuses to switch so no Dev drafts/windows are lost. Disposes Dev windows, opens Play window (and Quests pop-out if previously open).
   - **Play → Dev:** Saves `play.json` first; if saving fails, refuses to switch. Disposes Play window(s), restores the full Dev workspace from `windows.json` (or opens a default Dev chat window if `windows.json` had no windows yet).
   - **Hands-free voice across mode switch:** If connected, rebinds cleanly to the new active window (or notifies and disconnects if no chat-capable window is open in Dev).
   - **Active dialogs/hotkeys across mode switch:** Closing windows during a mode switch runs `dispose()`, cleanly releasing `VoiceDialog` mic streams and `GearDialog` `Ctrl+Alt+F9` hotkeys (per U01 hygiene).

---

## 6. Test plan

All automated tests run via `python -m pytest -q -p no:cacheprovider` using synthetic fixtures and the shared Windows-isolated `desktop` fixture (`tests/conftest.py`). No real WoW files, real provider accounts, or live game input are used in automated tests.

1. **Copy & formatting unit + UI tests (PR 1):**
   - `character.as_text()` formats `0c`, `13s 79c`, `1g 2s 3c` without spurious `"gold"` suffix.
   - `character.as_text()` does not print `"most worn item 100%"` when all items are at 100% durability; warns clearly when `<= 25%`.
   - `quests.as_text()`, `character.as_text()`, and `TaskWindow._report_result()` state snapshot age at most once.
   - `setup_health_ui.py` notices display `Classic Forever` (never `_forever_`).
   - Character equipment renders in an aligned table without drifting columns, in both Classic and Modern Synth themes.
   - Pinned card label reconciliation preserves loading of legacy `kind: "play"` / `mode: "play" | "desk"` records and voice aliases.
2. **Mode switch & persistence tests (PR 2):**
   - Clean start opens Play mode (single window, topmost, no chooser, no session/model pickers).
   - Existing `windows.json` migration honors the operator's approved default and preserves 100% of Dev windows, drafts, sessions, pinned cards, and displays across `Dev → Play → Dev` round trips.
   - Save-failure during mode switch refuses the switch and keeps all open windows and drafts intact.
   - Corrupt `play.json` fails closed without overwriting `windows.json`.
   - Next up card matches `quests.plan` ordering across turn-in, restart, current-zone, progress, and empty states.
   - Character strip renders gold, bags, rested XP, durability warnings, and expands/collapses cleanly at minimum size (`400 × 540`) in both Classic and Modern Synth.
3. **Play Ask & provider auto-selection tests (PR 3):**
   - Auto-selects the available CLI when one provider is installed, honors configured default when both are installed, and shows clear recovery notice when neither is installed (draft preserved).
   - First Send creates one managed session and dispatches once; restart restores transcript/draft without replaying pending sends.
   - `UsageDialog` still intercepts Codex usage pauses and requires explicit billing consent.
   - Next up `Ask how` / `Ask why` sends explicitly without clobbering an existing typed draft.
   - `Start fresh conversation` detaches cleanly without deleting prior local files or sending automatically.
4. **Quests docked/pop-out & quest targeting tests (PR 4):**
   - Clicking a quest adds `About: <quest>` chip and updates quick-question buttons; **zero** background research or sends occur on click/expand.
   - Sending while targeted bundles `quest_chat.quest_context` with objectives, progress, zone, and snapshot warnings; clearing `[×]` stops attaching it.
   - Pop-out places Quests adjacent to the Play window on the same monitor (non-overlapping bounds), survives resize, and Docks back without losing chip or draft.
   - Refresh updates targeted quest context when progress changes and clears the chip gracefully if the quest disappears.
5. **Play Actions & First-run onboarding tests (PR 5):**
   - First-run flow steps through fake WoW folder detection, explicit `Install addon`, `/reload` guidance, and `Check snapshot` confirmation (plus `Skip for now` and missing-folder recovery).
   - `Gear compare…`, `Fight question…`, `Screen adviser…`, and `Journal…` open as dialogs from the Play window without adding new workspace windows, inherit `-topmost` and parent monitor, close cleanly on `<Escape>` / `WM_DELETE_WINDOW`, and require explicit Send on all outbound requests.
6. **Hands-free voice & safety boundary tests (PR 6):**
   - Every existing command in `tests/test_handsfree.py` passes in Dev mode.
   - Play-mode voice tests cover: direct chat, `"what's next"`, `"refresh snapshot"`, `"pop out quests"` / `"dock quests"`, `"target quest <name>"` / `"clear quest"`, `"open gear compare"`, `"ask about the last fight"`, `"open journal"`, `"open screen adviser"`, `"switch to dev mode"`, `"switch to play mode"`, `"compare"`, voice browser commands, and teleport command refusal/forwarding.
   - `tests/test_no_input.py` and `scripts/leakcheck.sh` pass clean on every PR.
7. **Live verification (separate, manual, unverified until run):**
   - Live walkthrough on a clean Windows test machine with WoW Classic Forever (routed through the operator): first-run addon check, `/reload` refresh, Next up, Quests pop-out & targeting, Ask reply, Gear compare, and Dev mode round trip in both Classic and Modern Synth themes.

---

## 7. PR slice plan (small, independently shippable PRs)

| PR | Scope | Independently shippable value |
| --- | --- | --- |
| **PR 1** | **Copy, freshness, gear table & Pinned-card label cleanup** | **Implemented (synthetic verified; live unverified).** Fixes all 5 clean-machine copy/table bugs (`_forever_`, `"13s 79c gold"`, `"most worn item 100%"`, duplicate age, drifting gear table) and reconciles Pinned advice's `"Play/Desk"` UI labels to `"Compact/Expanded"` with zero disk-format change. |
| **PR 2** | **Play/Dev mode toggle, lossless state split & Play window shell** | **Implemented (synthetic verified; live unverified).** Adds Play/Dev mode switching without touching Dev `windows.json`, plus the single always-on-top Play window with **Next up** (`quests.plan`), compact **Character strip** + aligned gear table, and simplified `⚙` menu. |
| **PR 3** | **Play mode Ask (single managed chat & auto-picked provider)** | **Implemented (synthetic verified; live unverified).** Adds the single running conversation inside Play mode with auto-picked provider icon (click toggles when both CLIs installed), no session/model/ID plumbing, Next up one-click Ask, preserved drafts, and `UsageDialog` safety parity. |
| **PR 4** | **Quests drawer / non-overlapping pop-out + quest targeting chip** | **Implemented (synthetic verified; live unverified).** Adds docked/pop-out Quests list, removable `About: <quest>` composer chip, 2–3 quick questions per quest, `quest_chat.quest_context` injection on Send, and Refresh chip reconciliation. |
| **PR 5** | **Play Actions dialogs, First-run onboarding & auto-refresh** | **Implemented (synthetic verified; live unverified).** Opens Gear compare, Fight question, Screen adviser, and Journal as dialogs from the Play window; adds inline First-run setup reusing `setup_health_ui` and automatic read-only local snapshot re-reads when `WoWCompanion.lua` changes. |
| **PR 6** | **Hands-free voice parity, theme/size polish & docs sync** | **Implemented (synthetic verified; live unverified).** Ensures `voice_commands.py` / `handsfree.py` work seamlessly across Play and Dev modes (including Play commands), polishes Classic/Modern themes at minimum sizes, and updates `README.md`, `CHAT.md`, and `HANDSFREE.md`. |

---

## 8. Risks and mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| **Persisted-state collision with `kind: "play"`** | Existing `windows.json` and `activity-layouts.json` already use `kind: "play"` for Pinned advice cards. | Never overload `kind: "play"`. Keep Play mode state in separate `play.json` (and mode flag in `companion.json` or separate top-level key), leaving Dev `windows.json` records untouched. |
| **Existing test suite breakage if default launch flips to Play mode** | `tests/test_workspace.py`, `tests/test_handsfree.py`, and `tests/test_ux_batch*.py` assume `WindowManager()` opens a Dev `chat` window by default. | Explicitly pass `mode="dev"` in existing Dev-mode test fixtures (or infer per Open Question #3) and add dedicated Play-mode test suites so both modes are tested thoroughly. |
| **Hands-free voice regressions when menus/controls change** | `voice_commands.py` walks `window.options_menu` and references `view.new_chat_button` / `view.model_button`. | Guard optional Dev controls in `voice_commands.py`, add Play-mode command dispatch (`open journal` → Play dialog, not a new Dev window), and run `test_handsfree.py` against both modes. |
| **Provider unavailable or rate-limited when session picker is hidden** | Player can't switch providers if the auto-picked CLI is missing or rate-limited. | Probe installed CLIs cleanly; show an actionable notice when neither is installed; keep `UsageDialog` active on limits; offer a clean fallback/Dev-mode hint if one provider is down. |
| **Stale or bloated rolling conversation context** | Long Play sessions or switching between many quests could accumulate stale quest context. | Attach fresh `quest_context` with snapshot age on each targeted turn, label older context clearly as historical, and expose `Start fresh conversation` in Play `⚙`. |
| **Translucent pop-out overlapping Play window** | Reintroduces clean-machine friction #1 if pop-out spawns on top of Play window. | Always compute adjacent non-overlapping monitor bounds for the Quests pop-out; keep default opacity 100% solid. |
| **Addon gear items lack item names** | `WoWCompanion.lua:56` exports `slot`, `id`, `ilvl`, `durability`, `durabilityMax` (no item names). | Do not invent or bundle Blizzard item databases (forbidden by `AGENTS.md`). Display clean `Slot · iLvl · Durability` columns in Play mode; changing the addon to export item names is a separate decision. |

---

## 9. Approved decisions (2026-11-24)

All six open questions were decided by the operator before implementation:

1. **Default provider & auto-pick:** Auto-pick an installed provider CLI and show a compact provider icon in the Play window (no verbose model/effort plumbing bar).
2. **One rolling conversation vs. per-quest threads:** Keep **one rolling conversation** in Play mode, attaching fresh `quest_context` on targeted turns, with `Start fresh conversation` in `⚙`.
3. **Default mode & settings persistence:** Fresh installs start in Play mode; keep existing installs' settings and mode choices persisted across sessions without data loss.
4. **Quests placement:** Support **both** a docked collapsible drawer (default) and a non-overlapping **Pop out ↗** companion window.
5. **Snapshot refresh after `/reload`:** Support automatic read-only local re-reading when `WoWCompanion.lua` changes (via `savedvars.read_stable`, zero agent sends / zero web research / zero game input), alongside the manual `Refresh` button.
6. **Storage format & naming:** Confirmed storing Play state in `.runtime/chat/play.json` + `"ui_mode"` in `.runtime/companion.json` (leaving Dev `windows.json` and `activity-layouts.json` unchanged), and renaming Pinned advice UI copy from `"Play / Desk"` (`Pin to Play…`) to `"Compact / Expanded"` (`Pin card…`) while keeping `kind: "play"` and `mode: "play" | "desk"` on disk.
