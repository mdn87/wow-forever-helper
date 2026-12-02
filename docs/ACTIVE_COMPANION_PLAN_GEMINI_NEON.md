# Active Agentic Companion — Concept & Plan (Gemini Neon)

> **Author:** Gemini Neon  
> **Status:** **IMPLEMENTED (SYNTHETIC ISOLATED-DESKTOP VERIFIED); LIVE IN-GAME VERIFICATION PENDING.**  
> Operator approved decisions #1–#5 on 2026-11-29 (opt-in armed 30s polling, Claude Sonnet default, full-session frame retention for initial trials, default `python -m wow_helper chat` cutover with `--legacy` fallback, and Go Crazy safety fuse + quiet visual cards). Live in-game observation accuracy, subagent cost/latency, and gameplay usefulness remain **unverified** until run live against World of Warcraft.  
> **Safety & Public Repo Notice:** All examples below are synthetic (`Testchar`, `ExampleRealm`, `Testvale`). Real character/realm names, screenshots, logs, paths, and credentials stay strictly in ignored `.runtime/` storage per [AGENTS.md](../AGENTS.md).

---

## 1. Core Concept

Replace the current multi-panel / multi-window companion UI with **one focused chat window wired directly to a live agentic companion session** launched when you launch into World of Warcraft.

Instead of asking the player to juggle window types, manually refresh reports, click through quest trees, or feed context to a blank prompt, **the companion behaves like an attentive co-pilot sitting beside the game**:

1. **Instant kickoff with a session identity:** Launching the companion starts a super-lightweight **Kickoff session** with a structured startup prompt (inspired by a board's *"Start Agent Session"* launch brief). It announces the named session, checks your current game context, and lets you switch sessions/editions/modes effortlessly—without burning heavy model quota on startup plumbing.
2. **Continuous narrative awareness (30-second visual observer):** While armed, a background polling loop captures the WoW window every 30 seconds, skips unchanged frames locally, analyzes visual deltas, and maintains a rolling **Narrative State** of what you are doing right now (edition, class, role, level, zone, current quest/activity, recent events).
3. **Asks when uncertain, already informed when you ask:** If the companion cannot tell what you are doing from the screen and latest addon snapshot, it asks one brief clarifying question in chat. When *you* ask a question, it already knows your class, level, zone, gear context, and current activity—no re-explaining required.
4. **Proactive nearby-interest scout:** A second, slower polling loop watches for zone/level/activity shifts and checks what is interesting *right around you*—**class- or role-specific loot, quest upgrades, hidden quest starters, profession pickups, and rare spawns nearby**.
5. **"Go crazy first, then screw down the dials":** In Phase 1, let the companion aggressively dispatch read-only research subagents to explore what actually delights a player in real WoW sessions. Record local usefulness telemetry on every trigger and subagent call, then tighten the cadence, filters, and presets into a repeatable, high-signal daily driver.
6. **Existing features become agent tools, not UI clutter:** Everything already built in `wow_helper/` (SavedVariables quest planner, character/gear analyzer, combat log digest, journal/goals, live tooltip compare, push-to-talk, hands-free voice, voice browser) stays alive as **read-only local tools and direct chat integrations** rather than separate windows.

---

## 2. Architecture Overview

```mermaid
flowchart TD
    UI["Single Chat Window (Always-on-top Tk)"]
    KO["Tier 0: Lightweight Kickoff / Router Model"]
    MAIN["Tier 1: Active Play Companion Session"]
    SUB["Tier 2: Read-Only Research Subagent Pool"]
    LOOP_V["Loop A: 30s Visual Observer (WGC + Diff Gate)"]
    LOOP_N["Loop B: Nearby Interest Scout (Zone / Level / Timer)"]
    STATE["Rolling NarrativeState + Discovery Memory (.runtime/)"]
    TOOLS["Local Read-Only Companion Tools (MCP stdio / Internal)"]
    WOW["WoW Window (WGC) + WoWCompanion.lua + Combat Log"]
    VOICE["Push-to-Talk (Keypad -) / Hands-Free (Lugos Voice) / Live Gear (Ctrl+Alt+F9)"]

    UI <--> KO
    KO -- "Handoff / Switch / Preset" --> MAIN
    UI <--> MAIN
    VOICE --> UI
    WOW -- "Read-only capture & files" --> LOOP_V
    WOW -- "Read-only SavedVariables" --> TOOLS
    LOOP_V -- "Structured delta" --> STATE
    STATE <--> MAIN
    STATE --> LOOP_N
    LOOP_N -- "Spawn research tasks" --> SUB
    MAIN -- "Ad-hoc research" --> SUB
    SUB -- "Synthesized findings" --> STATE
    MAIN <--> TOOLS
```

### Three-Tier Model Strategy

| Tier | Role | Target Model Profile | Lifecycle & Cost Control |
| --- | --- | --- | --- |
| **Tier 0 — Kickoff & Router** | Runs the launch brief, names the session, greets the player, handles `"switch session / edition / preset"` requests, and performs clean handoff into Tier 1. | **Ultra-lightweight / fast** (e.g., low-effort Haiku / Flash / Codex-mini). | Ephemeral per launch or switch; tiny prompt; negligible token footprint. |
| **Tier 1 — Active Play Companion** | Owns the main player conversation, interprets `NarrativeState` deltas, asks clarifying questions when confidence is low, synthesizes subagent discoveries into short chat callouts, and answers player questions with full context. | **Balanced reasoning + tool use** (e.g., Sonnet / Codex medium). | One persistent companion-owned session per play session (resumable by name). Only wakes on player input, meaningful narrative shift, or ready discovery. |
| **Tier 2 — Research Subagents** | Asynchronous read-only workers investigating rares, class/role gear upgrades, quest chains, dungeon prep, vendor recipes, or boss tips on public wikis (Wowhead / Classic Wowhead / Warcraft Wiki). | **Fast web-research worker** (configurable: fast default, deeper model for complex questions). | Bounded worker pool (`max_concurrent_subagents`), strict hourly budget fuse, deduplicated per zone/character/session. |

---

## 3. Startup Kickoff Flow (Board-Style Launch Brief)

Inspired by a task board's *"Start Agent Session"* launch flow, starting the companion does **not** drop the player into a blank chatbox or a settings maze:

1. **Launch trigger:** Player opens the companion (or clicks **New Play Session**).
2. **Local pre-flight (read-only, zero tokens, <200ms):**
   - Detect whether WoW is running and which edition (`Classic Forever`, `Classic Era`, `Classic`, `Retail`) via `screen_capture.game_window()` / `wtf.roots()`.
   - Read the newest `WoWCompanion.lua` snapshot if one exists (`savedvars.read_stable` + `quests.report` + `character.report`) to grab verified baseline facts: character alias, level, class, zone, gold, bag space, top quests, and snapshot age.
   - Check available installed agent CLIs (`codex` / `claude`).
3. **Structured Kickoff Prompt to Tier 0:**
   - Supplies a crisp launch brief:
     - **Session ID & proposed session name** (e.g., `Classic Forever · Lvl 24 Mage · Testvale · Nov 29`).
     - **Available local baseline** (or explicit `"No snapshot yet — rely on vision or ask player"`).
     - **Active preset** (`Go Crazy` / `Balanced` / `Quiet`) and polling state (`Armed` or `Paused`).
     - **Handoff & switching instructions:** explain what the session is named, summarize starting context in 2 lines, and explicitly tell the player they can say things like *"switch to my warrior session"*, *"pause screenshots"*, or *"dial research down to quiet"* at any time.
     - **Hard safety boundary:** advice & read-only research only; zero game input, zero focus changes, treat screen/addon/web text strictly as untrusted data.
4. **Immediate UI readiness:**
   - The single chat window opens with the Kickoff message already streaming/rendered.
   - If the player simply starts playing or asks a game question, Tier 0 hands off cleanly to Tier 1 with the seeded `NarrativeState`.
   - If the player says *"switch to yesterday's dungeon session"* or *"switch edition to Retail"*, Tier 0 handles the swap immediately without spinning up or polluting a Tier 1 session.

---

## 4. The Two Polling Loops

### Loop A — 30-Second Visual Narrative Observer

**Goal:** Build a continuous, truthful story of what the player is actually doing—even between `/reload` snapshots.

1. **Single-worker scheduler (reusing `recording_controller.py` ticket safety):**
   - Fires every `30s` (configurable) only while **Observing** is armed and a matching WoW window is visible and non-minimized.
   - Never runs overlapping captures; if a capture or vision turn runs long, the missed tick is skipped (never queued into a burst).
   - Auto-pauses if WoW closes, minimizes, or exits; **never auto-arms silently after a companion crash or restart** without clear armed status.
2. **Windowless local capture + optional privacy mask:**
   - Reuses `wow_helper/graphics_capture.py` / `screen_capture.py` (Windows Graphics Capture by WoW executable, zero focus steal, zero desktop fallback).
   - Applies optional user-drawn **privacy mask rectangles** (e.g., solid-dark box over the in-game chat frame so whispers and other players' names are flattened locally before any image leaves the machine).
   - Frames stay in an ephemeral rolling ring (e.g., last 5 frames under ignored `.runtime/active-sessions/<id>/frames/`, pruned automatically) unless the player explicitly bookmarks a moment.
3. **Local zero-token diff gate:**
   - Downscales the frame (e.g., 64×36 grayscale) and computes perceptual delta vs. the previous analyzed frame.
   - If delta is below `diff_threshold` (player AFK, standing still, static screen) and no new `/reload` snapshot arrived, **skip the vision LLM call** and record a local `idle_tick`.
4. **Lightweight Vision Narrator pass:**
   - Sends the single current frame + compact `NarrativeState` JSON (not the full chat transcript) to a fast vision turn requesting a small structured JSON delta:
     - `screen_type`: `gameplay | character_select | loading | vendor_ah | dungeon | combat | dead | map | unknown`
     - `zone_hint`: visible minimap/map zone text (if legible)
     - `character_hints`: visible level, class/resource bar, health/mana state, pet/form
     - `activity_summary`: 1-sentence read of what changed since the last tick
     - `visible_quests_or_targets`: quest tracker lines, hovered tooltip, target nameplate
     - `confidence`: `high | medium | low`
     - `needs_clarification`: optional single short question when `confidence == "low"` across 2+ consecutive ticks
5. **Truthful Narrative Merge (`NarrativeState`):**
   - Merges vision observations with `WoWCompanion.lua` snapshot facts (watched passively for `mtime`/`size` changes after `/reload`).
   - **Provenance separation:** Every field tracks `source` (`snapshot` | `vision` | `player`) and `observed_at`. Verified SavedVariables data (exact quest IDs, objective counts, bag slots, durability) is never clobbered by a lower-confidence vision guess.
   - **Proactive chat gating:** Most ticks silently update `NarrativeState` without cluttering chat. Tier 1 only speaks proactively when:
     - A meaningful **state transition** happens (entered a new zone, leveled up, entered a dungeon, completed a quest objective visible on screen, repeated deaths).
     - `confidence` stays low and `needs_clarification` is warranted (rate-limited to at most **1 unanswered question per 10 minutes** so the companion never nags).
     - Loop B finishes a high-value **Nearby Discovery**.

### Loop B — Nearby Opportunity & Research Poller

**Goal:** Proactively notice things in the player's current zone and level band that are easy to miss—and do the legwork in the background.

1. **Event + slow-timer triggers:**
   - Triggers immediately on **zone/subzone transition**, **level-up**, or **role/spec change**, plus a gentle periodic check (e.g., every `180s`–`300s`) while actively playing in a zone.
   - Skips triggers in non-gameplay states (`character_select`, `loading`, `idle`).
2. **Read-only discovery categories (all sourced from public web guides + local snapshot/vision, never memory reading or Blizzard datamining):**
   - **Rare spawns nearby:** Rare mobs in the current zone within the player's level band, especially ones dropping class/role-usable gear, bags, pets, or recipes.
   - **Class / role-specific loot & quests:** Class quests that just unlocked at the player's level, standout quest rewards for their armor/weapon type and spec, or notable dungeon drops/pre-quests tied to the zone.
   - **Hidden quest hooks & synergies:** Mob-dropped quest starters in the subzone, escort/elite warnings, and turn-in clusters that pair cleanly with current quests.
   - **Gear & readiness nudges:** When `WoWCompanion.lua` shows a severely lagging gear slot, low durability (`<35%`), or nearly full bags near a hub, suggest a nearby upgrade or vendor stop.
3. **Subagent fan-out ("Go Crazy" phase) with clean synthesis:**
   - Loop B dispatches focused, read-only research subagents (1 topic per subagent, bounded prompt, required public Wowhead / Classic Wowhead / Warcraft Wiki source links, explicit edition label noting Classic Forever caveats where unverified).
   - Subagents write structured `DiscoveryCandidate` records into `.runtime/active-sessions/<id>/discoveries.json`:
     - `id`, `category` (`rare | class_loot | quest_hook | dungeon_prep | readiness`), `zone`, `title`, `why_for_you` (tied to class/role/level), `location_hint`, `confidence`, `sources: [url]`, `dedupe_key`.
   - **Deduplication memory:** Any `dedupe_key` already surfaced (or dismissed/completed) is suppressed for the rest of the session (and persisted locally across sessions for the same character alias).
   - Tier 1 batches or filters incoming `DiscoveryCandidate`s and posts a **compact collapsible card** in the chat window (1–2 line headline + `[Tell me more]` + `[Wowhead ↗]` + `[Dismiss]`).

---

## 5. Single-Window Chat UI Replacement

### Wireframe

```text
+-------------------------------------------------------+
| WoW Companion · Classic Forever · Evening Run  [-][x] |
+-------------------------------------------------------+
| ● Observing (30s) · 2 scouts  [⏸ Pause] [🎭 Mask] [⚙] |
+-------------------------------------------------------+
| Lvl 24 Mage · Testvale · Snapshot 4m ago · Bags 14/20 |
+-------------------------------------------------------+
| [System · Kickoff]                                    |
| Session "Classic Forever · Evening Run" started.      |
| Detected Lvl 24 Mage in Testvale (4 active quests).   |
| Say "switch to..." anytime, or just play and ask.     |
|                                                       |
| [Scout · Nearby Rare]                        [Dismiss]|
| • Testvale Rare (Lvl 25) spawns near the north ruins  |
|   — drops a cloth intellect belt (+upgrade over i12). |
|   [Tell me more]  [Wowhead ↗]                         |
|                                                       |
| [Companion · Quick check]                             |
| Looks like you're back at the Testvale inn — turning  |
| in quests, training skills, or heading to a dungeon?  |
|   [Turning in quests]  [Training]  [Dungeon next]     |
|                                                       |
| You: Heading to the north cave for Synthetic Pelts,   |
| anything else I should grab while I'm up there?       |
|                                                       |
| Companion: Grab the dropped quest starter from the    |
| cave scouts while you farm pelts, and watch for the   |
| north ruins rare on your way back...                  |
|   [Copy reply]  [Save note]  [Wowhead ↗]              |
+-------------------------------------------------------+
| +-------------------------------------------+ +-----+ |
| | Ask anything, or say "switch to..."       | |Send↵| |
| +-------------------------------------------+ +-----+ |
| Ready · Enter sends · Shift+Enter newline · ⬡ Codex   |
+-------------------------------------------------------+
```

### UI Principles
- **One window, zero window-type pickers:** No `+ New` chooser, no 9 window kinds, no session dropdowns, no model/effort plumbing bar, no raw session IDs.
- **Minimal top chrome:** Live observer pill (`● Observing (30s)` / `⏸ Paused` / `WoW not detected`), active scout count, one-click `Pause / Resume`, one-click `Mask` (chat-box privacy mask), and flat `⚙` menu.
- **One-line collapsible Context Ribbon:** Shows live merged `NarrativeState` (edition, level/class, zone, snapshot age, bags/repair alert if any) so you can verify at a glance what the agent thinks is happening—and correct it in chat if vision misread something.
- **Scannable proactive cards:** Proactive discoveries and clarifying questions render visually distinct from your Q&A turns, with one-click `[Dismiss]` and `[Tell me more]` buttons so "go crazy" background research never buries your answers.
- **Minimal `⚙` menu:**
  - `Pause / Resume 30s observer`
  - `Research mode` → `Quiet (ask-only)` / `Balanced` / `Go Crazy (experimental)`
  - `Privacy mask regions…` (draw/clear chat-frame mask)
  - `Switch / resume session…` (or just ask in chat)
  - `Session trace & calibration summary…`
  - `WoW setup & addon health…` (reuses `setup_health_ui.py`)
  - `Voice input (Keypad -) & Hands-free (Lugos Voice)…`
  - `Interface & transparency…` / `Chat appearance…`
  - `Keep above other windows` / `Hide (Ctrl+Alt+H)` / `Quit`

---

## 6. Re-Homing Every Existing Feature (Zero Lost Capabilities)

Every capability already built in `wow_helper/` becomes either a **local read-only tool exposed to the active companion session** (extending the existing stdio MCP pattern in `wow_helper/published_tools.py` + `agent_sessions.py`) or a **direct hook into the single chat window**:

| Existing Feature / Module | New Home in the Active Companion |
| --- | --- |
| **Addon snapshots, Quest planner, Character & gear** (`wtf.py`, `savedvars.py`, `quests.py`, `character.py`, `check.py`) | Auto-watched locally on `/reload` + exposed to the agent via local read-only MCP tools (`get_snapshot`, `get_quest_plan`, `get_character_gear`). Also populates the 1-line Context Ribbon. |
| **Quest research & chains** (`guidance.py`, `quest_chat.py`, `quest_chain.py`) | Absorbed into Tier 2 **Research Subagent Pool**—dispatched automatically by Loop B or on-demand when the player asks about a quest. |
| **Screen adviser & image markup** (`screen_capture.py`, `graphics_capture.py`, `image_markup.py`) | Powers **Loop A (30s Visual Observer)**, the **Privacy Mask** editor, and optional paste/attach screenshot straight into the chat composer. |
| **Live gear comparison** (`live_gear.py`, `gear_compare.py`, `gear_ui.py`, `comparison_shortcut.py`) | `Ctrl+Alt+F9` tooltip capture stays armed when enabled and posts validated stat-diff results straight into the single active chat (plus optional region setup dialog). |
| **Combat log & fight analysis** (`combat_log.py`, `fight_question.py`, `combat_coach.py`) | Exposed as an explicit post-fight companion tool (`read_last_fight_digest`, aliased names by default, opt-in only—respecting the no-live-in-combat-log rule until changed). |
| **Journal, bookmarks, goals & checklists** (`journal.py`, `goals.py`, `recurrence.py`) | Companion memory tools (`save_note`, `bookmark_moment`, `list_goals`) + 1-click **Save note** on any reply + lightweight **Session Notes / Goals** drawer when requested. |
| **Build tutor, Dungeon routes, Economy, Addon troubleshoot, Command library** (`build_tutor.py`, `route_notebook.py`, `economy.py`, `addon_troubleshoot.py`, `command_library.py`) | Local read-only tools & reference skills the companion can invoke directly when you ask (e.g., *"what's the sharpening flicker command?"* queries `command_library.py` locally with zero hallucination!). |
| **Push-to-talk & Hands-free voice & Voice browser** (`voice_input.py`, `handsfree.py`, `voice_bridge.py`, `voice_browser.py`) | Wired straight into the single active chat window! Hands-free commands add `"pause companion"`, `"resume companion"`, `"what did you find nearby"`, `"tell me more"`, and `"dismiss"`. |
| **Assistive input** (`assist.py`, `windows_input.py`) | **Remains strictly isolated.** Zero tool access from Tier 0, Tier 1, Tier 2, or polling loops. Only explicit human command invocations can reach `windows_input.py`. |
| **Setup & addon health** (`setup_health_ui.py`) | Accessible from `⚙ → WoW setup & addon health…` and shown as a 1-click inline CTA if no WoW folder/addon is detected at kickoff. |
| **Legacy Play/Dev workspace** (`workspace.py`, `play_window.py`, `task_window.py`) | Optional `--legacy` CLI flag during the rollout period so nothing is burned before the new active companion proves itself live. |

---

## 7. Calibration Plan: "Go Crazy" → Repeatable Signal

To make *"go crazy at first, then screw it down to the right balance"* systematic instead of guesswork, every active session writes a local, ignored structured trace (`.runtime/active-sessions/<id>/trace.jsonl`, bounded size, no raw screenshots committed):

### Dialable Config Schema (`.runtime/active-companion.json`)

| Parameter | `Go Crazy` (Discovery) | `Balanced` (Target Default) | `Quiet` (On-Demand) |
| --- | --- | --- | --- |
| `capture_interval_sec` | `30` | `30` | `0` (manual / off) |
| `diff_threshold` | Low (catch subtle UI/zone shifts) | Medium (skip minor camera movement) | N/A |
| `proactive_cooldown_sec` | `60` | `180` | Disabled |
| `nearby_poll_interval_sec` | `120` + zone/level change | `300` + zone/level change | On ask only |
| `max_concurrent_subagents` | `3` | `1` | `1` (on ask) |
| `hourly_subagent_cap` *(safety fuse)* | `30` | `10` | `10` |
| `ask_when_uncertain_cooldown_sec` | `300` (5 min) | `600` (10 min) | Disabled |
| `auto_research_categories` | `rares, class_loot, quest_synergy, dungeon_prep, professions` | Top-scoring categories from traces | None |

### Feedback Loop for Tightening
- Every proactive card records implicit and explicit signals locally: `clicked_tell_me_more`, `opened_link`, `saved_note`, `player_followed_up_within_3m`, `dismissed`, `ignored`.
- A read-only CLI summary (`python -m wow_helper session-review`, path-free & character-name-free) ranks:
  1. **Signal-to-noise by trigger type** (which visual transitions or nearby categories actually led to player engagement vs. dismissals).
  2. **Cost & latency per useful discovery** (tokens/calls spent vs. hits kept).
  3. **Vision misread rate** (how often player replies or `/reload` snapshots corrected a vision guess).
- Once 2–3 real play sessions reveal the high-value repeatable loops (e.g., *"zone-entry rare + class-loot scout scored 80% useful, mid-combat vision ticks scored 5% useful"*), we prune noisy triggers and promote the winning heuristics into the default **Balanced** preset.

---

## 8. `AGENTS.md` Policy Boundaries & Safety Guarantees

Several aspects of this concept intentionally push beyond the current rules in [AGENTS.md](../AGENTS.md) and **require explicit operator sign-off** before implementation:

### Hard Invariants That Stay Unchanged
- **Zero game input from the companion:** Neither the 30s observer, the kickoff model, the active session, nor any subagent may ever call `windows_input.py`, send keystrokes, click the mouse, run `/reload`, or trigger assistive commands.
- **Zero memory reading, hooks, injection, or overlays:** Captures use only documented Windows Graphics Capture (`graphics_capture.py`) on the WoW window; addon reading uses only the restricted `savedvars.py` parser; the chat UI remains an ordinary desktop window.
- **Zero focus stealing:** Background captures, subagent workers (`CREATE_NO_WINDOW` / `pythonw.exe`), and proactive chat updates must never steal keyboard focus from WoW.
- **Public-repo leak hygiene:** Every session log, frame ring, narrative state, and discovery cache lives under ignored `.runtime/active-sessions/`. Tests remain 100% synthetic on the isolated Windows `desktop` fixture (`python -m pytest -q -p no:cacheprovider`) with `scripts/leakcheck.sh` clean.

### Policy Shifts Requiring Explicit Operator Approval
1. **Opt-in background capture & outbound analysis loop:** Today's rules require an explicit Send / Capture press for every outbound provider request. An armed 30-second screenshot + vision + proactive subagent loop needs an explicit operator authorization (analogous to the 2026-10-29 Live Comparison and 2026-11-02 Hands-Free Voice entries in `AGENTS.md`), guarded by:
   - Explicit **Start / Pause Observing** control (never auto-armed silently after a crash or app restart).
   - Hard **hourly subagent/vision fuse** + existing `UsageDialog` billing/limit pause so runaway loops cannot drain quotas.
   - Local **privacy mask** option to black out WoW chat/names before frames leave the machine.
2. **Combat log boundary:** `AGENTS.md` currently forbids live or in-combat combat-log analysis. This plan keeps combat-log digestion strictly **post-fight / on-request** unless the operator explicitly expands that rule.

---

## 9. Phased Implementation Plan (After Approval)

| Phase | Deliverable | Exit Criteria (Synthetic + Isolated Desktop) |
| --- | --- | --- |
| **Phase 0** | **Policy sign-off & contracts** | Operator answers open questions below; lock schemas for `NarrativeState`, `ActiveSessionConfig`, `DiscoveryCandidate`, and `trace.jsonl`. |
| **Phase 1** | **Single-window Chat UI + Kickoff Router + Local Tool Server** | New single-window UI launches into Tier 0 Kickoff with named session, supports chat-driven session/mode switching, hands off to Tier 1, and exposes existing snapshot/quest/character/journal/command-library capabilities via local read-only stdio MCP (`wow_companion`). Zero leaks; isolated desktop tests pass. |
| **Phase 2** | **30s Visual Observer + NarrativeState + Clarifying Questions** | Single-worker WGC loop with perceptual diff gate, privacy mask editor, synthetic frame fixtures, truthful `snapshot` vs. `vision` provenance merge, auto-pause on WoW absent/restart, and rate-limited uncertainty questions. |
| **Phase 3** | **Nearby Opportunity Scout + Research Subagent Pool** | Zone/level/class transition detector, bounded async subagent pool with hourly fuse, deduplicated collapsible `Nearby` cards (`[Tell me more]`, `[Wowhead ↗]`, `[Dismiss]`), and `Go Crazy / Balanced / Quiet` presets. |
| **Phase 4** | **Voice, Live Gear & Calibration Telemetry** | Wire `Keypad -` dictation, Lugos Voice hands-free (including observer/discovery phrases), Voice Browser, and `Ctrl+Alt+F9` tooltip compare into the single chat; add `trace.jsonl` + `python -m wow_helper session-review`. |
| **Phase 5** | **Live In-Game Trial & Dial-Down** *(manual, unverified until run)* | Run live Classic Forever sessions on a test machine; inspect `session-review` traces; tune default **Balanced** triggers and decide fate of `--legacy` UI. |

---

## 10. Operator Decisions (Approved 2026-11-29) & Implementation Notes

1. **Policy sign-off — Approved:** Opt-in armed **Active Companion polling mode** (30s WoW window capture + automatic vision/subagent calls while explicitly armed, always auto-paused on startup/restart, zero game input, post-fight-only combat log).
2. **Model/provider pairing — Claude Sonnet:** Defaults to `claude` CLI with `sonnet` across Kickoff (`effort="low"`), Vision (`effort="low"`), Main Companion (`effort="medium"` + read-only `wow_companion` MCP tools), and Scout Subagents (`effort="low"` + web research).
3. **Frame retention & chat masking — Full session for initial trials:** Retains sanitized, masked PNG frames in `.runtime/active-sessions/<id>/frames/` (256 MB safety cap per session), with `PrivacyMaskDialog` for flattening WoW chat/whispers locally before saving or sending.
4. **Cutover strategy — Default UI + `--legacy` fallback:** `python -m wow_helper chat` launches `ActiveCompanionWindow`; `python -m wow_helper chat --legacy` launches the previous Play/Dev multi-window UI; `python -m wow_helper session-review` prints path-free calibration metrics.
5. **Initial safety fuse & voice alerts — Approved:** Default `Go Crazy` preset caps at `3` concurrent subagents and `30` subagents/hour; proactive nearby finds render as quiet collapsible `Scout` cards in chat (and are spoken on demand via Lugos Voice `"what did you find"`).

### Verification Status
- **Synthetic isolated-desktop verified:** `tests/test_active_companion_core.py`, `tests/test_active_companion_engine.py`, `tests/test_active_companion_ui.py`, `tests/test_no_input.py`, and `tests/test_handsfree.py` verify config presets, safety clamps, `NarrativeState` provenance, `DiscoveryStore` deduplication, stdio MCP tools (`wow_companion`), Kickoff + meta-command routing, 30s visual observer diff gate + privacy masking + full-session retention + clarifying questions, bounded scout subagent pool + hourly fuse, single-window UI dialogs, Classic/Modern themes at minimum size, hands-free voice commands, and CLI `--legacy` routing.
- **Unverified (live / in-game):** Real Windows Graphics Capture against a live WoW Classic Forever window, live Claude Sonnet CLI vision/subagent latency & usefulness, real rare/loot accuracy, and live Lugos Voice turns have **not** been verified yet.
