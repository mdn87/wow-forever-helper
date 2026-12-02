# WoW Forever Helper

**A Windows accessibility helper for explicit player commands, with floating agent chat windows and a read-only quest companion.**

## What works now

The first component maps a request such as **“cast teleport to Orgrimmar on my mage”** to one configured action-bar keybind. It supports `SHIFT+7`, `SHIFT+F4`, and other single key chords. You choose the spell and issue each command; the helper sends the mapped key once.

The CLI previews by default. Live delivery requires enabling input, explicitly executing a fresh request, and having WoW in the foreground. Request IDs prevent a repeated delivery from casting twice. `stop` disables further input. Delivery confirmation means the key was sent, not that the spell succeeded.

## Try it

**Command library:** open **Settings → Tools → Command library**, or find it with
**Ctrl+K** (or the toolbar **Search** button), for searchable graphics tweaks, the sharpening-flicker fix, and addon
commands. Individual library commands are also searchable directly in **Ctrl+K**. Each entry includes an explanation, evidence label, source and copy
controls; settings also include read-value and reset commands where applicable.
Typing filters saved commands; press **Up**/**Down** to browse and **Enter** (or double-click) to copy the selected command. Press **Ctrl+Enter** (or **Enter** when no local command matches, or **Search online…**) to review a web
search with your agent, then **Send one search**. Its reply appears in the search window
with **Copy answer**, **Copy command**, and **Save to Journal…** controls. **Search in browser** opens ordinary web results without using an
agent attempt. To start or attach an open Codex or Claude session, use **+ Chat** / **Chats…** to open the live-refreshing session picker (with **Active only** filter and **Refresh**), or open **Model & usage** / **Find active sessions** from the route bar. Provider account usage and the three
research attempts shared by your companion windows are shown separately.
See [the command library](docs/COMMAND_LIBRARY.md).

For **interactive chat and companion windows**, install the optional chat dependencies in a local environment and open the window:

```console
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[chat]"
.venv/Scripts/python -m wow_helper chat
```

By default, `python -m wow_helper chat` launches the **Active Agentic Companion** (one always-on-top chat window powered by Sponsored API gateway keys, BYOK, or local Claude/Codex/Agy subscription CLIs, with a lightweight named-session Kickoff, concise play-time replies with lossless **More / Less** (`Alt+M`) folding, a 1-line **Context Ribbon**, an opt-in armed **30-second visual narrative observer** with local diff gating and chat-box privacy masking, a bounded **nearby rare / class-loot / quest-hook scout subagent pool** with live `+/- x, y` proximity highlighting and `/wpin` or TomTom `/way` map pin commands, `Go Crazy / Balanced / Quiet` presets, local read-only `wow_companion` MCP tools exposing SavedVariables quests/character/command library/journal/post-fight combat log, and path-free calibration traces via `python -m wow_helper session-review`). Pass `--simple` (`python -m wow_helper chat --simple`) for **Simple chat mode** (chat-only with `Quick / Medium / Thinking`, `New chat`, and a fresh session on every launch or relog). Fresh installs start in **Beginner mode** (`Balanced`, 10-card Scout soft cap, inline **Smart Focus Coach**, unified **Show tooltips & tips** toggle, with **Live gear compare**, **Voice input**, and **Hands-free voice** reachable and **Advanced mode** available in Settings or by voice); existing configs migrate to **Advanced mode** automatically. Pass `--legacy` (`python -m wow_helper chat --legacy`, or use the developer-only gate in Advanced Settings) to open the previous Play/Dev multi-window workspace. See [First Tester Handoff Runbook](docs/TESTER_HANDOFF_RUNBOOK.md), [API Gateway, BYOK & BYOS](docs/API_GATEWAY_AND_BYOK.md), [Reply Register](docs/REPLY_REGISTER.md), [Active Companion plan & status](docs/ACTIVE_COMPANION_PLAN_GEMINI_NEON.md), and [Beginner mode plan](docs/BEGINNER_MODE_PLAN.md).

**Windows tester packages:** run `python scripts/build_windows.py --require-installer` on Windows (or push a `v*` tag to trigger `.github/workflows/release.yml`) to build `WoWCompanion-Setup-v<ver>.exe` (per-user installer, no admin rights), `WoWCompanion-win64-v<ver>.zip`, and `SHA256SUMS.txt`. Use `python scripts/parity_test_windows.py` on a dev PC to launch the packaged `.exe` in clean-room tester parity mode (isolated `WFH_DATA_DIR`, system-only `PATH`).

In `--legacy` mode, fresh installs open in **Play mode**: one compact always-on-top desktop window (never a game overlay) with **First-run setup** (detect WoW, explicit **Install addon**, `/reload` instructions, **Check snapshot**, or **Skip for now**), a local **Next up** suggestion from `quests.plan` with one-click **Ask how / Ask why / Target**, a compact **Character** strip with an expandable aligned gear table, a collapsible or adjacent non-overlapping **Quests** pop-out where clicking any quest adds a removable **`About: <quest> [×]`** composer chip with 2–3 quick questions and automatic `quest_context` bundling on Send, one rolling **Ask** conversation with an auto-picked provider icon (click toggles when both Codex and Claude Code are installed; no session/model/ID plumbing), automatic read-only local refresh when `WoWCompanion.lua` changes after `/reload` (plus manual **↻ Refresh**), and **Actions** dialogs (**Gear compare…**, **Screen adviser…**, **Fight question…**, **Journal & bookmarks…**, **Bookmark this moment…**, **Goals & wishlist…**).

Open **⚙ → Switch to Dev mode** anytime for the full multi-window workspace (and **⚙ → Preferences → Switch to Play mode** to return). Existing installs with saved `windows.json` layouts open in **Dev mode** until switched, preserving every saved window, layout, draft, session, pinned card, display, and journal without data loss. In Dev mode, choose **+ Chat** (or **Use an existing chat**) to start a new Codex or Claude session or attach an open one, check **Next message**, and press **Enter** or **Send ↵**. **Shift+Enter** adds a line, and the composer auto-grows from 2 to 6 lines. Chat transcripts render safe Markdown, clickable `http`/`https` links, **Ctrl+F** find, content-anchored smart scrolling with **Jump to latest**, and quick **Copy reply / Save / Pin** plus one-click command copy buttons. **⚙ → Chat appearance…** saves colors, font, and text size. **⚙ → WoW setup & addon health…** exposes WoW install detection, explicit companion addon installation, path-free snapshot health checks, and read-only assistive input status with a safety **Stop assistive input** button inside the GUI. Classic-inspired leather buttons, brass trim, and dark panels include a matching Windows title bar (drag from maximized restores cleanly). Windows, session choices, drafts, and recent conversations return on the next launch. Existing externally launched Claude sessions use **⚙ → Connect selected Claude session…**; companion-created sessions connect directly and support per-window **Capabilities** (built-in web research toggle and opt-in Windows normal-browser link opening with per-chat revocation). See [interactive chat](docs/CHAT.md) and [Play mode plan](docs/PLAY_MODE_PLAN.md).

The chat windows are a separate desktop application. The **WoW Companion** addon still only exports data; it does not display a chatbox inside WoW. Launch the desktop companion separately and use WoW in windowed or windowed fullscreen mode.

**Voice input (Windows):** install `.[chat,voice]` and run `python -m wow_helper.voice_transcription --download-model` once (about 500 MB), then open **Settings → Preferences → Voice input… Keypad -** from the chat window you want to dictate into. Enable it, hold **Keypad -**, wait for **Recording**, speak, and release. Local English Whisper dictation adds text to the draft for review and normal Send. While enabled, it keeps the default microphone connected and retains audio only during a hold. It never changes system mute or other apps' audio, saves no audio, sends no requests automatically, and produces no spoken replies. Closing the voice panel disables it. See [push-to-talk](docs/CHAT.md#push-to-talk-voice-input).

**⚙ → Interface & text size…** switches all companion windows between **Classic** and **Modern Synth** and sets one **Text size** for every window, from 80% to 200%. **Match my game** suggests the size that matches the game's own text from its UI scale and resolution: exact with addon 0.4.3 or newer, estimated otherwise. Classic uses near-black panels, bright parchment text, gold headings and trim, and red lacquer buttons. Modern Synth uses charcoal panels, flat controls, cyan and violet accents, and clean sans serif titles. Preview a 65–100% **Window opacity** setting, optionally make each window solid while you use it, then save. Tk fades the entire window, including text; this is translucency, not background-only blur. Settings stays solid, and Cancel restores the saved interface. Chat appearance can follow the interface colors or keep a custom palette.

The chooser also opens **Quest guide**, **Character status**, **Screen adviser**, and **Journal**. New report windows refresh automatically. **Quest guide** uses a master-detail layout grouped by priority (**Ready to turn in**, **Current zone**, **In progress**, **Nearby pickups**) with a selectable detail pane, clickable `https` sources, and an explicit **Research quest** button alongside **Guide on expand**. **Character status** formats an aligned equipment table with low-durability (`<35%`) callouts and places **Find better gear** results in a dedicated **Gear research** tab. Screen adviser supports manual capture, clipboard **Paste**, image import, and local crop, arrow, magnify, and mask editing. **Settings → Bookmark this moment…** saves a manual Journal note with optional selected evidence and a **Now (local)** timestamp helper. **Journal** includes a themed named journal picker (**Open journal**) and immediate **Rename**. **Post-fight coaching…** supports typed encounter notes, screenshots, and later-attempt comparison (with a direct link to **Ask about the last fight…** for `/combatlog` digests). **Setup** configures startup preparation, per-window **Capabilities** (built-in web research and opt-in browser link opening), skills, context files, standing instructions, and opening requests. Pre-send review dialogs present a scannable **Overview** tab alongside the verbatim **Full payload** tab. **Ask agent** prepares and sends, creating a session if necessary; use the cog menu to preview first. Restoring windows never replays requests. Named presets strip local browser approvals and remain local. See [window types and setup](docs/CHAT.md#reports-images-and-journals).

**Live gear comparison…** in the chat/activity menu lets you preview a tooltip region and approve a companion-created destination chat. In WoW, show the candidate and Equipped tooltips, then press **Ctrl+Alt+F9** (Shift may stay held). The companion captures fresh game pixels, validates extracted facts, calculates stat differences, explains tradeoffs, and offers reviewed Journal saving. No reload or game input is used. See [setup and verification limits](docs/LIVE_GEAR.md).

On Windows, **Ctrl+Alt+H** brings the companion windows back while you play. **Settings → Windows → Hide all windows** preserves the whole set; closing the last window also leaves the helper running for the shortcut. **Settings → Quit companion (stops shortcut)** fully exits. Run the launch command again to show an already-running companion or start it after a full quit. To load updated code, use **Settings → Restart companion (load updates)** or `python -m wow_helper chat --restart`. If the running version predates restart support, quit it from its menu once and launch again. If the shortcut is unavailable, the last window exits normally; `chat --hotkey F10` selects **Ctrl+Alt+F10** instead.

Use Python 3.11 or newer from the repository root. Commands other than chat need only the standard library. This example assumes you first assigned the actual spell to `Shift+F4` in WoW:

```console
python -m wow_helper bind teleport-orgrimmar --key SHIFT+F4
python -m wow_helper request "cast teleport to Orgrimmar on my mage"
python -m wow_helper status
```

No character yet? `python -m wow_helper stub on` runs every check and logs the key press instead of sending it.

A read-only **quest companion** lists the quests in your log and suggests an order: turn-ins first, then quests in your current zone, then quests you are close to finishing, plus the quests the game lists to pick up on your current map. A small addon copies the quest log into SavedVariables on `/reload`; `python -m wow_helper install-addon` installs it and `python -m wow_helper quests --text` reads it. `python -m wow_helper character --text` reports gold, rested XP, gear durability, and bag space from the same snapshot. After the first `/reload`, `python -m wow_helper check-snapshot --text` reports which of the helper's assumptions the game client confirmed, without printing names or paths. See [quest companion](docs/QUESTS.md). It is advice only and never sends input.

See [assistive input setup](docs/ASSISTIVE_INPUT.md) for execution, voice-adapter integration, and limitations. The helper does not set your in-game bindings or verify your character. The phrase “on my mage” identifies your intended action, not a character-selection feature.

Use `--flavor _forever_` with `quests` or `character` to read that edition's newest snapshot. If none exists, the report is refused. Without this option, the newest snapshot across editions is used.

## Status

The command parser, local binding store, replay protection, Windows keyboard boundary, and CLI are implemented. Automated tests use fake input delivery; the Windows native structure layout and API initialization are checked on Windows. Actual in-game casting and end-to-end speech delivery have **not** been verified. Optional companion push-to-talk only fills a chat draft; the separate voice-command adapter can call the CLI contract in [assistive input setup](docs/ASSISTIVE_INPUT.md).

All Play mode flows (single window, inline First-run setup, Next up, Character strip & aligned gear table, docked/pop-out Quests with targeting chip & quick questions, auto-picked provider icon, Actions dialogs, auto-refresh on SavedVariables changes, hands-free voice parity, and lossless Play ↔ Dev mode switching) and all Dev mode window types, saved layouts, new Codex/Claude conversations, existing-session connections, startup preparation, quest research and gear research are implemented. Synthetic isolated-desktop Windows checks cover Play mode, Dev mode, delivery, restoration, queue limits, failures, journals, images, hands-free voice, and minimum window sizes. Live in-game verification of Play mode on a clean Windows test machine with WoW Classic Forever has **not** been run yet. Live checks on 2026-10-11 verified new CLI conversations, resumed replies, preparation-bundle reading, synthetic image inspection and structured web-search output for both providers. Actual beta quest routes and upgrade recommendations still require validation against the game. Chat and report windows do not send game input. Recording has an [internal log and lifecycle foundation](docs/RECORDING_LOG.md) with synthetic stage-one tests; real recording measurements are pending, and continuous capture and video linking remain a [reviewed proposal](docs/CHAT.md#proposed-recording-backed-journal).

The quest companion's parser, advice order, and CLI are tested against synthetic data. On 2026-10-10, addon 0.4.0 produced a real Classic Forever beta snapshot on Windows: all 13 snapshot checks passed, and the quest and character reports returned successfully. Available-quest coverage and accuracy against the in-game display still need checking; see [verification details](docs/QUESTS.md#what-has-been-verified). Reports can now be prepared for an agent request; native game-window capture and continuous recording-backed journaling still need further work and verification as described in [Chat](docs/CHAT.md). The earlier [plan](docs/PLAN.md) and [M1 breakdown](docs/M1_TASKS.md) are retained as historical context; their blanket input-removal requirement was superseded by the operator's assistive-input request.

**Linked journal and Resume session** now saves reviewed chat replies with their original evidence and optional next steps. Use **Save selected reply to Journal…** in the chat menu, then **Resume session** in Journal to reopen the conversation without sending anything. Follow-ups require preview and explicit Send. See [saving and resuming advice](docs/CHAT.md#save-advice-and-resume-its-conversation).

**Compact pinned cards** keep a reviewed objective and next step in a small card. Pin a selected chat reply, saved Journal note, or quest step (**Pin selected reply as card…**); **Expand** shows the saved advice and evidence, **Compact** shrinks it back, and **Open source** returns to its conversation without sending. Cards keep their content and separate Compact/Expanded sizes after restart (preserving existing `kind: "play"` saved records). See [pinned advice](docs/CHAT.md#compact-pinned-advice).

**Quest chains and prerequisites** researches one selected chain, separates sourced claims from saved progress, and sends reviewed updates to its Quest chat. See [quest-chain discussion](docs/CHAT.md#quest-chains-and-prerequisites).

**Dungeon route walkthrough** reviews a chosen route image or readable notes, then keeps preparation and later run review in the same conversation. See [route discussion](docs/CHAT.md#dungeon-route-walkthrough); MDT string decoding remains unsupported.

**Build tutor and experiments** imports a bounded Retail SimulationCraft profile or manual build notes, previews a discussion, and saves comparison questions with evidence in Journal. See [build tutoring](docs/CHAT.md#build-tutor-and-experiment-notebook).

**Published evidence tools** provides **Journal → Resume session → Tool access…** and CLI management of frozen Journal publications, expiring conversation grants, access removal, private setup, and local MCP stdio list/read tools. Each turn of a companion-created Codex or Claude conversation with an active grant gets read-only access to that grant's records. Attached sessions are not supported. Authorization is covered by synthetic tests and a live synthetic check on both providers. The screen's visual layout is unverified. See [publication tooling and its limits](docs/PUBLISHED_TOOLS.md).

**Ask about the last fight** (**Settings → Ask about the last fight…**) sends a free-form question, such as why a pull wiped, to a chosen conversation. **Read combat log** reads the end of the newest combat log only when pressed and adds a digest of the last encounter: deaths with killing blows and last hits, and damage taken by spell. Player names become aliases unless you include them, and you review the exact text before one Send. Turn on `/combatlog` in game first. Verified on synthetic logs only. See [combat log analyzers](docs/COMBAT_LOG_ANALYZERS.md#first-slice-ask-about-the-last-fight).

**Session economy analysis** imports the pinned English Journalator 171 / Auctionator 341 By Type summary, calculates integer-copper cash totals, and prepares an explicit discussion with optional earlier-period comparison. Period/profile/filter declarations are reviewed; missing coverage remains unknown. Synthetic tests cover the parser and screen; actual exports remain unverified. See [economy imports](docs/ECONOMY_IMPORT.md).

**Search companion** opens with **Ctrl+K** inside a companion window. Find saved notes and next steps, known quests and conversations, layouts, and settings without sending requests.

**Saved activity layouts** let you name arrangements such as Leveling and Review from **Settings → Windows → Activity layouts…**. Preview a restore before applying it; matching windows keep their current conversations and drafts, and other open windows remain accessible. See [saved activity layouts](docs/CHAT.md#saved-activity-layouts).

**Two WoW displays** are available from **Settings → Preferences → WoW companion displays…**. Choose one screen for the saved quest log and another for large Quest help, Gear check, Screen adviser, and Journal / Resume cards. Tap a card to expand its workflow; **Activity cards** returns to the grid and **Resume** reopens the last activity. Each workflow keeps its own state across switching and restart. **Return to Dias** hides the pair while keeping their state. These are helper windows placed over the selected displays; DBM remains deferred. See [quest and activity displays](docs/CHAT.md#quest-and-activity-displays).

The [upgrade implementation plan](docs/UPGRADE_IMPLEMENTATION_PLAN.md) tracks delivered F01–F06, F08, F12, F13, F16, and F17. Personal goals and wishlist include reviewed research on how to accomplish a goal, saved suggestions, player decisions, and manual progress; repeatable Today / This week checklists add explicit reset rules, manual completion and undo, and reviewed planning requests. See [checklist setup](docs/CHAT.md#repeatable-activity-checklists). The [Dias integration proposal](docs/DIAS_INTEGRATION_PLAN.md) starts with a temporary quest-and-advice view on the companion touch display and separates healer preparation from live boss-timer research. The original addon research and interface ideas remain in [Future upgrades](docs/FUTURE_UPGRADES.md), with the checked [Fable review](docs/FUTURE_UPGRADES_REVIEW.md) alongside them. The remaining upgrades are planned.

Run tests with `python -m pytest -q -p no:cacheprovider`. CI runs on Windows and Linux; neither job sends live keys.

The context-channel probe addon (see [context channel](docs/CONTEXT_CHANNEL.md), unverified on a game client) is tested by running its Lua under Lua 5.1 against an invented game. That needs the optional `lupa` package (`python -m pip install -e ".[chat,addon-tests]"`); without it those tests skip and the rest of the suite is unaffected.

On Windows, UI tests use a separate, non-visible desktop by default, so test
windows cannot flash over your work or take its keyboard focus. Isolation failure
stops the UI tests instead of opening windows on your desktop. For deliberate
visual inspection, add `--visible-ui` to the pytest command; this opens and closes
real test windows on your current desktop. Linux UI tests still require a display
(for example, Xvfb), and skip when none is available.

## For contributors

Read [AGENTS.md](AGENTS.md) first. This repository is public and has strict rules about what must never be committed: account names, character names, screenshots, logs, and local paths.

## License

MIT. See [LICENSE](LICENSE).
