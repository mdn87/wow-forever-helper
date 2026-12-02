# Beginner Mode, Smart Focus Coach, and Unified Tooltips Plan

> **Status:** Implemented on branch `feat/play-mode` (verified with isolated-desktop `pytest`; ready for optional further refinement via `roundtable brainstorm --strategy-mode max`).  
> **Scope:** Active Companion (`wow_helper/active_state.py`, `wow_helper/active_engine.py`, `wow_helper/active_window.py`, `wow_helper/voice_commands.py`, `wow_helper/voice_ui.py`, `wow_helper/theme.py`, `wow_helper/interface.py`, and `wow_helper/appearance.py`).

---

## 1. Prior Baseline vs. Implemented Change

### Prior baseline (before this change)
- Fresh launches of the Active Companion default to `preset="go_crazy"`, `edition="_forever_"`, and `ACTIVE_DEFAULT_BOUNDS = (48, 48, 490, 740)` (`wow_helper/active_state.py`).
- The top toolbar always shows the status pill, `Mask`, `Start Observing`, and `⚙`; the composer always shows `Snap` under `Send`; the `⚙` Settings menu exposes 21 flat entries, with **WoW setup & addon health…** at item #13.
- Scout cards display `NEARBY · x +dx, y +dy (dir)` proximity badges computed from `discovery_proximity()` and sort `pinned` → `nearby` (closest-first) → newest `far`, with no Beginner card cap and identical `colors.ACCENT` styling across pinned, nearby, and expanded cards.
- Hover tooltips (`wow_helper/theme.py:attach_tooltip`) are wired only to six icon buttons in the Scouts drawer, have no global disable toggle or screen-edge clamping, and use an untagged `tk.Toplevel`.
- Hands-free voice (`wow_helper/voice_commands.py`) dynamically inspects the live `options_menu` and visible buttons, and reads raw `DiscoveryStore.active()` insertion order for `active_nearby` / `active_tell_more` / `active_dismiss`.

### Implemented behavior (verified in isolated-desktop unit & UI tests)
Introduces a **default Beginner Mode** with a focused interface, a **10-card soft cap** on Scouts under the `Balanced` preset (both display window protecting starred/`NEARBY`/expanded cards and pausing automatic background scouts at 10 active unpinned finds), a non-intrusive inline **Smart Focus Coach** with uncapped closest-distance focus highlighting (`NEARBY #1` badge on the closest target when 2+ targets are nearby), a live **Advanced mode** toggle that preserves power-user configuration across characters and session resets, and a **unified `Show tooltips & tips`** toggle controlling both hover tooltips and guided tips — all while preserving strict `AGENTS.md` safety, zero focus theft, and preprogrammed hands-free voice refusals for Advanced-only actions.

---

## 2. Locked Operator Decisions

All design and engineering slices must satisfy these six operator-confirmed decisions:

1. **Beginner preset & Scout cap:** Default to the `Balanced` preset with a **soft cap of 10** active Scout cards in Beginner Mode.
2. **Existing-user migration & persistence:** Existing users keep their current settings across characters and session resets. Existing `active-companion.json` files without `advanced_mode` migrate to `advanced_mode=True`; fresh installs start in Beginner Mode (`advanced_mode=False`). Mode, tooltip preference, and coach progress live in `active-companion.json` (not per-session `session.json`).
3. **Window size / layout budget:** Make the default Active Companion window **bigger** (`ACTIVE_DEFAULT_BOUNDS`) so the Coach strip, Scouts drawer, and chat pane each have comfortable space, while keeping `ACTIVE_MINIMUM = (420, 560)` intact so small, 150%-DPI, and CI displays clamp cleanly via `window_bounds()`.
4. **Beginner vs. Advanced `⚙` cutline & voice refusal:** **Voice input**, **Hands-free voice (Lugos Voice)**, and **Live gear compare** **stay reachable in Beginner Mode**. Any hands-free voice command targeting an **Advanced-only** action while in Beginner Mode must return a preprogrammed spoken refusal instead of falling through to AI chat:
   > `"That requires Advanced mode. Say 'turn on advanced mode' or enable it in Settings."`
5. **Tooltips vs. Guided Tips:** **Unified** single toggle (**`Show tooltips & tips`**, default ON) controlling both hover tooltips and guided/coach tips.
6. **Smart Focus highlighting:** **No cap** on simultaneous Smart Focus highlights for now; **closer coordinate distance wins priority**.

---

## 3. Consolidated Findings from 4-Perspective Strategy Review

Before writing code, the proposal was stress-tested from four independent angles (*New-Player Skeptic*, *Voice & Accessibility Lead*, *Power User & Migration Reviewer*, and *Safety & Architecture Reviewer*). The highest-impact findings are captured below and baked directly into the architecture in Sections 4–8:

### Critical correctness & regression traps caught
1. **Silent AI-chat leak on hidden buttons & removed Tk menu items (`wow_helper/voice_commands.py:224-235, 520-527, 822-897`):**
   - `press()` inspects only mapped buttons (`winfo_ismapped()`), and `_menu_rows()` walks only entries currently inside `options_menu`.
   - Simply hiding `mask_button`/`snap_button` and omitting Advanced entries from Beginner's `options_menu` causes spoken commands (`"press mask"`, `"open privacy mask regions"`, `"open session calibration review"`, `"turn on combat log"`) to return `None` and fall through to `Outcome("chat")` — sending UI commands to the chat agent instead of speaking the Decision #4 refusal.
   - Meanwhile, `active_preset` (`voice_commands.py:272, 404-409`) and typed chat meta-commands (`active_engine.py:713-746`) currently bypass Beginner Mode completely, and `menu_entries()` skips cascade headers (`"Research mode"`, `"Map pins"`) while `menu_command()` rejects `toggle is not None` on radiobuttons (`"turn on tomtom"`).
2. **Pre-existing `AttributeError` crashes in Active Companion voice grammar (`wow_helper/voice_commands.py:474-479, 610, 784-819`):**
   - `ActiveCompanionManager` has no `ui_mode`/`switch_mode`, and `ActiveCompanionView` has no `_picker`, `start_session`, or `attachable_sessions`.
   - Phrases matching `"switch to ..."`, `"go to ..."`, `"talk to ..."`, `"choose ..."`, or `"new claude/codex chat"` (including `"switch to advanced mode"` and everyday questions like `"go to the trainer"`) currently raise `AttributeError` and fail instead of routing or falling through to chat.
3. **Stale cached `self.hide_menu_index` (`wow_helper/active_window.py:591-593, 811-821`):**
   - `self.hide_menu_index` is captured once via `options_menu.index("end")` at `__init__` (unlike `restart_menu_index`, which looks up `RESTART_LABEL` dynamically). Rebuilding `options_menu` live when toggling Beginner ↔ Advanced will corrupt menu entries or raise `TclError` unless `hide_menu_index` is resolved dynamically and `refresh_menu()` runs after every rebuild.
4. **Legacy v1 config downgrade & first-save flip (`wow_helper/active_state.py:130-173`, `active_engine.py:450`):**
   - `normalize_active_config(raw)` copies present keys onto `default_active_config()`. If `default_active_config()` sets `advanced_mode=False` and `preset="balanced"`, any existing pre-upgrade `active-companion.json` (which lacks `"advanced_mode"`) will silently downgrade to Beginner Mode unless `normalize_active_config()` distinguishes `raw is None` (fresh install → `advanced_mode=False`, `preset="balanced"`) from an existing dict missing `"advanced_mode"` (migrate → `advanced_mode=True`, defaulting missing legacy preset to `"go_crazy"`).
   - Because `_bind_session()` saves `active-companion.json` immediately on first launch, fresh installs **must** write explicit `"advanced_mode": false` so launch #2 does not mistake a fresh file for a legacy v1 file.
5. **Non-destructive preset & override preservation (`wow_helper/active_state.py:176-195`, `active_engine.py:155, 612, 712`):**
   - Toggling Advanced → Beginner must **never** overwrite `config["preset"]` or `config["overrides"]`. Instead, `effective_preset(config)` returns `deepcopy(PRESETS["balanced"])` when `not config.get("advanced_mode", False)`.
   - `build_kickoff_prompt()` and `"resume observing"` status replies must read `effective_preset(config)` rather than raw `config["preset"]`, and switching Beginner → Advanced when the saved preset is `quiet` (`capture_interval_sec == 0`) must cleanly disarm the observer instead of showing `"Observing (0s)"`.
   - `config["privacy_masks"]` must still be enforced during `trigger_visual_tick()` even while in Beginner Mode so saved redactions are never dropped.
6. **Naive `[:10]` Scout cap breaks starred cards, Smart Focus, mid-read stability, and Clear counts:**
   - Truncating `_ordered_discoveries()` directly would hide starred (`★`) cards, hide `NEARBY` cards when `pinned + nearby > 10`, yank an expanded card out from under a reading player when a new card arrives, and cause `clear_unpinned_discoveries()` to quote a lower count in the confirmation dialog than `engine.clear_unpinned_discoveries()` actually dismisses permanently into `dismissed.json`.
7. **Tooltip dialog-hijack, multi-monitor overflow, and pytest fixture leakage (`wow_helper/theme.py:182-242`, `voice_commands.py:171-213`, `tests/conftest.py:31`):**
   - `attach_tooltip()` spawns an untagged `tk.Toplevel` with no `wraplength` and no monitor-workarea clamping. `Interpreter.dialog()` can mistake a live tooltip `Toplevel` for the frontmost companion dialog, hijacking `"send"`, `"press ..."`, `"read"`, and `"close"`.
   - Storing tooltip toggle state solely on `widget._root()` leaks state across tests because pytest's `desktop` fixture shares one session-scoped `tk.Tk()`. Scoping enablement to `winfo_toplevel()` / `_companion_manager` (with `_root()` fallback) plus a weakref active-tooltip registry avoids both leakage and dangling `after(350)` popups.
8. **First-run blank window, missing addon UX, and focus-steal edge cases:**
   - `run_kickoff()` (`active_engine.py:601-641`) never toggles `busy_bar`, leaving a blank transcript for 3–10 seconds on fresh launch.
   - Players on unmodded WoW (before `install-addon` + `/reload`) have no SavedVariables snapshot, no on-screen coordinates for `discovery_proximity()`, and WoW rejects `/wpin` until the addon is loaded.
   - `InterfaceDialog` (`wow_helper/interface.py:170`) and `AppearanceDialog` (`wow_helper/appearance.py:237`) call `root.deiconify()` directly instead of `show_noactivate(root, allow_activate=True)`.
   - Card-starring (`★` "Pin to top") and map markers (`📍` "Copy /wpin") both use the word "pin", and `is_pinned`, `is_nearby`, and `is_expanded` share identical `colors.ACCENT` styling.

---

## 4. Proposed Architecture

### 4.1 Config Schema & Migration (`wow_helper/active_state.py`)
Keep `version = 1` in `.runtime/active-companion.json` (already gitignored) so existing tooling stays compatible.

| Key | Fresh install (`raw is None`) | Migrated legacy v1 (dict missing `advanced_mode`) | Persisted across character & session resets? |
| --- | --- | --- | --- |
| `advanced_mode` | `False` | `True` | Yes |
| `preset` | `"balanced"` | Saved value (fallback `"go_crazy"`) | Yes (never overwritten by Beginner toggle) |
| `show_tooltips` | `True` | `True` (keeps hover tooltips on icon buttons) | Yes |
| `coach_completed` | `[]` (list of milestone IDs) | `[]` (Coach onboarding hidden while `advanced_mode=True`) | Yes |
| `bounds` | `(48, 40, 600, 840)` | Preserved saved bounds | Yes |

Constants:
- `ACTIVE_DEFAULT_BOUNDS = (48, 40, 600, 840)` (up from `490×740`)
- `ACTIVE_MINIMUM = (420, 560)` (unchanged — safe for 1366×768, 150% DPI, and `1024×728` CI runners)
- `BEGINNER_SCOUT_SOFT_CAP = 10`

Engine helpers (`wow_helper/active_engine.py`):
- `effective_preset(config)` returns `deepcopy(PRESETS["balanced"])` when `not config.get("advanced_mode", False)`, without mutating `config["preset"]` or `config["overrides"]`.
- `set_advanced_mode(enabled: bool)`: persists via `_save_config()`, pauses `_armed` cleanly if returning to a saved `quiet` (`capture_interval_sec == 0`) preset, emits `mode_changed`, and never alters `meta`, `agent_session_id`, `discoveries`, `privacy_masks`, `waypoint_mode`, `combat_log_enabled`, or `_researched_scopes`.
- `set_show_tooltips(enabled: bool)`: persists via `_save_config()` and emits `tooltips_changed`.
- `mark_coach_milestone(milestone_id: str)`: appends to `coach_completed` idempotently and persists via `_save_config()`.
- `run_kickoff()`: activates `busy_bar` while kickoff runs, uses `effective_preset()` and plain Beginner phrasing when `advanced_mode=False`, and surfaces missing-login status cleanly.

### 4.2 Window Layout & Surface Budget (`wow_helper/active_window.py`)
At the new `600×840` default size (with `_max_cards_viewport_height()` scaled to `max(96, min(260, int(body_h * 0.34)))` and dynamic `wraplength` updates in `_configure`):
- **Chrome + toolbar + ribbon:** ~112 px
- **Inline Smart Focus Coach strip (when `show_tooltips=True`, `advanced_mode=False`, milestones remaining):** ~54 px (collapses completely via `pack_forget()` when done/hidden)
- **Scouts drawer:** up to ~260 px (cleanly fits 3–4 collapsed cards or 1–2 expanded cards without clipping `[NEARBY · x +5.5, y -4.7 (NE)]` titles)
- **Chat transcript:** ~300+ px (14+ lines visible)
- **Reply bar + composer + status:** ~110 px

#### Toolbar & Composer Cutline
- **Beginner Mode:**
  - Top toolbar: Status pill (plain copy: `Paused · Ready to watch`, `Waiting for WoW…`, `Watching WoW`), `Start Observing` / `Pause`, and `⚙` Settings button.
  - Hidden in Beginner: `Mask` toolbar button and `Snap` composer button (`pack_forget()`).
  - Status footer: `Ready · Ask anything (Enter sends, Shift+Enter new line)`.
  - Hover tooltips attached to every top-bar, composer, ribbon, and Scouts control.
- **Advanced Mode:**
  - Restores `Mask` (packed with `before=self.observe_button` so toolbar order never drifts) and `Snap`, plus preset name in status pill (`Watching · Go Crazy (30s)`).

#### Single-Source `⚙` Settings Catalog (drives BOTH Tk `options_menu` AND voice gating)
Every Settings entry is declared once with `(id, label, section, kind, advanced_only, voice_aliases)`:

| Section | Beginner Mode (`advanced_only=False`) | Advanced-only (`advanced_only=True`) |
| --- | --- | --- |
| **Game & Setup** | **WoW setup & addon health…** *(promoted to #1)*, **Game edition ▸**, **Refresh WoW snapshot now** | *(none)* |
| **Voice & Live Tools** | **Live gear compare… (`Ctrl+Alt+F9`)**, **Voice input… (`Keypad -`)**, **Hands-free voice (Lugos Voice)…** | **Allow post-fight combat log tool** |
| **Scouting & Sessions** | **Start / Pause observer** | **Research mode ▸** (`Go Crazy`, `Balanced`, `Quiet`), **Scout nearby now**, **Map pins ▸** (`/wpin`, `/way`), **Privacy mask regions…**, **Switch / resume session…**, **New Play session**, **Session calibration review…** |
| **Appearance & Guidance** | **Show tooltips & tips** *(checkbutton, default ON)*, **Interface & transparency…**, **Chat appearance…**, **Keep above other windows** | *(none)* |
| **Mode & App** | **Advanced mode** *(checkbutton, default OFF)*, **Hide helper**, **Restart companion** *(when enabled)*, **Quit companion** | *(none)* |

Tk menu hygiene:
- Reuse child `tk.Menu` instances (`edition_menu`, `preset_menu`, `waypoint_menu`) across `_rebuild_options_menu()` calls so submenus never leak.
- Replace cached `self.hide_menu_index` with dynamic label lookup (matching `restart_menu_index`) and invoke `self.refresh_menu()` immediately after every rebuild.

### 4.3 Non-Destructive 10-Card Soft Cap & Uncapped Smart Focus Highlighting
- **Never hard-evict `DiscoveryStore` below `MAX_DISCOVERIES = 100`.** Toggling Advanced → Beginner → Advanced loses zero cards.
- **Proximity evaluated across ALL active discoveries first:** `discovery_proximity()` runs on the full `DiscoveryStore.active()` list so any tucked-away card immediately promotes to `NEARBY` when the player walks near it.
- **Sort priority (`_ordered_discoveries()`):**
  1. Starred (`★`) + `NEARBY` — sorted by ascending Euclidean distance (tie-break: `created_at` descending).
  2. Starred (`★`) far — newest first.
  3. Unstarred `NEARBY` — sorted by ascending Euclidean distance (**no cap** on simultaneous Smart Focus highlights; closer always wins priority).
  4. Unstarred far — same-zone with coords by ascending distance → same-zone without coords newest-first → other-zone newest-first.
- **Beginner 10-card soft cap (two coordinated layers):**
  1. **Display window (`_visible_discoveries(ordered)`):** In Beginner Mode, always include **all starred (`★`) cards**, **all `NEARBY` Smart Focus cards**, and **any currently expanded card** (preventing mid-read disappearance), then fill remaining slots up to `10` from the ordered list. When `hidden_count > 0`, show `Scouts (10 of 14 · …)` in the header and a subtle footer row (`4 older finds hidden · Clear unpinned`).
  2. **Background auto-scout pause:** When `not advanced_mode` and active unpinned discoveries reach `>= 10`, pause automatic `poll_nearby` background triggers (logging a path-free trace event and noting in the drawer footer that scouting resumes after dismissing or clearing cards), while keeping live proximity updates and manual chat asks active.
- **Truthful Clear count:** `clear_unpinned_discoveries()` counts and confirms against **all** active unpinned cards (not just the visible slice), noting hidden unpinned cards when present so the confirmation dialog always matches `DiscoveryStore.clear_unpinned()`.
- **Clear visual & verbal hierarchy (strictly using `theme.Palette` tokens so Classic ↔ Modern Synth recolors cleanly):**
  - Rename card starring from `"Pin to top"` to **`"Star to top"` / `"Unstar"`** (`★`/`☆`), reserving **`"Copy /wpin map pin"`** (`📍`) exclusively for map markers.
  - **Smart Focus (`NEARBY`) cards:** `colors.TITLE` surface + `colors.ACCENT` border + `[NEARBY · x +dx, y +dy (dir)]` badge (highlighting closest `#1` distinctly).
  - **Starred (`★`) far cards:** `colors.SECONDARY` border + `★` icon (distinct from `NEARBY`).
  - **Expanded cards:** distinct expanded treatment without mimicking `NEARBY`, and `_expanded_discoveries` intersects against full active IDs rather than the capped visible slice.
  - Zero `focus_set()`, `lift()`, or `deiconify()` on background 30s vision or 3s snapshot ticks; scroll anchor stays preserved on updates.

### 4.4 Inline Smart Focus Coach (4 Auto-Completing Milestones)
- Rendered as a single compact **inline `tk.Frame`** between `ribbon_frame` and `cards_frame` (no modal popup, no `Toplevel`, no game overlay, zero focus steal).
- Shown only when `show_tooltips=True`, `not advanced_mode`, and at least one milestone remains uncompleted/unskipped. Collapses via `pack_forget()` once finished or when `Show tooltips & tips` is toggled OFF.
- Each step offers one direct action button + `Skip` + `Hide tips` (which flips the unified `Show tooltips & tips` toggle OFF):
  1. **`connect_wow`** — Auto-completes if a snapshot is already available. If the addon is missing, opens **WoW setup & addon health…**; if installed with no snapshot yet, tells the player to run `/reload` in WoW. Ribbon also shows a friendly `"No snapshot yet"` hint instead of a bare edition name.
  2. **`start_observing`** — Prompts the player to start the observer (`Start Observing` button). Auto-completes on `armed=True`.
  3. **`ask_first_question`** — Offers a one-click draft-only sample question (never auto-sent). Auto-completes on the first user-sent chat message.
  4. **`use_smart_focus`** — Appears only after the first Scout card arrives. Briefly explains `NEARBY · x +dx, y +dy` (`+x` East, `+y` South) and clicking `📍` to copy `/wpin` (with a note if addon isn't loaded yet). Auto-completes on first card expand, star, copy `/wpin`, or `"Tell me more"`.

### 4.5 Unified Tooltips & Focus-Safe Popups (`wow_helper/theme.py`, `interface.py`, `appearance.py`)
- **Scoped enablement:** Track tooltip enablement on the window/toplevel (`_companion_tooltips_enabled` via `winfo_toplevel()` / manager, falling back to `_root()`) rather than globally on pytest's session-scoped `desktop` root.
- **Immediate dismissal on toggle-off:** Maintain a weakref registry of active tooltip `hide()` callbacks per toplevel so turning **Show tooltips & tips** OFF cancels pending `after(350)` timers and immediately destroys any open tooltip popup without deleting `widget._tooltip_text`.
- **Safe placement & wrapping:** Set `wraplength=280`, tag `tip._companion_tooltip = True`, measure withdrawn `winfo_reqwidth()/winfo_reqheight()`, and clamp `(x, y)` inside `monitor_for(widget, display_workareas(widget))` (flipping above the widget near the bottom edge) before `show_noactivate(tip, allow_activate=False)` (`WS_EX_NOACTIVATE`).
- **Voice dialog exclusion:** Update `voice_commands.py:Interpreter.dialog()` to ignore `_companion_tooltip` and `overrideredirect()` toplevels so an open hover tooltip can never hijack hands-free `"send"`, `"close"`, `"press"`, or `"read"`.
- **No-focus-steal dialogs:** Switch `InterfaceDialog` (`wow_helper/interface.py:170`) and `AppearanceDialog` (`wow_helper/appearance.py:237`) from `root.deiconify()` to `show_noactivate(root, allow_activate=True)` so hands-free voice openings never yank keyboard focus from WoW.

### 4.6 Hands-Free Voice Matrix & Refusal Parity (`wow_helper/voice_commands.py`, `active_engine.py`)
Constant spoken refusal string (returned as `Outcome("refused", ...)` → bridge `status="rejected"`):
```text
That requires Advanced mode. Say 'turn on advanced mode' or enable it in Settings.
```

#### Beginner-Mode Allowed Commands
- **Core & Voice Browser:** `help`, `stop hands free`, explicit `tell/ask the agent ...`, ordinary unmatched chat, assistive teleport (gated by `assist.sqlite`), and all 14 Voice Browser rules.
- **Observer & Scouts:** `start observing` / `pause observing`, `refresh snapshot` (fix Active Companion routing), `what's nearby` / `tell me more` / `dismiss discovery` (updated to follow `_ordered_discoveries()` + proximity deltas and never dismiss starred cards), `clear scouts`, `what am i doing`, `show/hide scouts`, `read coach tip`.
- **Mode & Tooltips (NEW — synchronous, idempotent, placed before legacy `switch_ui_mode`/`check_on`/`switch`/`open`):**
  - Advanced mode ON: `"turn on / enable / switch to / enter advanced mode"`, `"advanced mode on"`, `"exit / turn off beginner mode"`
  - Beginner mode ON: `"turn off / disable / exit advanced mode"`, `"advanced mode off"`, `"turn on / switch to / enter beginner mode"`
  - Tooltips & tips ON/OFF: `"turn on / show / enable tooltips [and tips]"`, `"turn off / hide / disable tooltips / tips / guided tips"`
- **Beginner Dialogs & Controls (Decision #4):** `open voice input`, `open hands free voice`, `open live gear compare`, `compare`, `open wow setup`, `open interface and transparency`, `open chat appearance`, `turn on/off keep above`, `game edition`, `press send`, `press start observing/pause`, `read the reply`, `clear draft`, `send`, `close`, plus all open-dialog controls (`press`, `check`, `choose`, `tab`, `set_field`, `type`).

#### Advanced-Only Commands (MUST return exact refusal in Beginner Mode — NEVER leak to chat)
Driven from the same single-source Settings/toolbar catalog, checked across `active_preset`, `press`, `menu_command` (`open`/`check_on`/`check_off`/exact-match `bare`), dedicated shortcuts, AND `active_engine._handle_meta_command` (for typed chat parity), even when `HandsFree.commands_only=True`:
- `active_preset`: `"go crazy"`, `"balanced mode"`, `"quiet mode"` (and `"switch to / set ... mode"`)
- Hidden buttons & shortcuts: `"press mask"`, `"press snap"`, `"snap once"`, `"capture frame"`, `"scout nearby now"`
- Hidden Settings entries & cascades (including cascade headers and radiobuttons even with `"turn on/off ..."`):
  - `Research mode` (and leaves `Go Crazy`, `Balanced`, `Quiet`)
  - `Map pins` (and leaves `WoW Companion /wpin`, `TomTom /way`)
  - `Privacy mask regions`
  - `Switch / resume session`
  - `New Play session`
  - `Session calibration review`
  - `Scout nearby now`
  - `Allow post-fight combat log tool` (`"turn on/off combat log"`, `"open combat log"`)

#### Pre-Existing Active Companion Voice Bugs Fixed Alongside
1. Guard `switch_ui_mode`, `new_session`, `switch`, and `choose` fallback against `ActiveCompanionManager`/`ActiveCompanionView` so normal phrases like `"go to the trainer"` or `"choose healing or dps"` never crash with `AttributeError`.
2. Route `active_resume` through `window.set_observing(True)` so `_last_visual_tick_at = 0.0` triggers an immediate frame check instead of waiting 30s.
3. Fix `read_reply` for `_is_active()` to read `window._reply_messages[-1]` directly (eliminating the `GearDialog` `selection_key` cache miss).
4. Make `HELP` and `HandsFreeDialog` `"What you can say"` mode-aware for Active Companion (Beginner vs. Advanced).

---

## 5. Implementation Slices

| Slice | Target Files | Scope |
| --- | --- | --- |
| **Slice 1 — Config, Migration & Bounds** | `wow_helper/active_state.py`, `wow_helper/active_engine.py`, `tests/test_active_companion_core.py`, `tests/test_window_state.py` | Add `advanced_mode`, `show_tooltips`, `coach_completed`, `BEGINNER_SCOUT_SOFT_CAP=10`, `ACTIVE_DEFAULT_BOUNDS=(48, 40, 600, 840)` (keeping `ACTIVE_MINIMUM=(420, 560)`). Implement legacy v1 migration, non-destructive `effective_preset()`, `set_advanced_mode()`, `set_show_tooltips()`, Beginner auto-scout pause at 10 unpinned, and `run_kickoff()` `busy_bar` + Beginner copy. |
| **Slice 2 — Tooltip Hardening & Dialog Safety** | `wow_helper/theme.py`, `wow_helper/interface.py`, `wow_helper/appearance.py`, `wow_helper/voice_commands.py`, `tests/test_theme.py` | Scoped tooltip enablement + weakref dismissal registry, `wraplength=280`, `monitor_for` workarea clamping, `_companion_tooltip=True`, `Interpreter.dialog()` exclusion, and `show_noactivate` in `InterfaceDialog`/`AppearanceDialog`. |
| **Slice 3 — Cutline UI, Dynamic Menu & Voice Matrix** | `wow_helper/active_window.py`, `wow_helper/voice_commands.py`, `wow_helper/voice_ui.py`, `wow_helper/active_engine.py`, `tests/test_active_companion_ui.py` | Single-source Settings/toolbar catalog, live `_rebuild_options_menu()` + dynamic `hide_menu_index` lookup + `refresh_menu()`, `before=observe_button` toolbar repack, Beginner vs. Advanced voice refusal parity, new voice commands, Active Companion `AttributeError`/`read_reply`/`active_resume`/`refresh snapshot` fixes, and mode-aware `HELP`. |
| **Slice 4 — Soft Cap, Smart Focus Hierarchy & Inline Coach** | `wow_helper/active_window.py`, `wow_helper/active_engine.py`, `wow_helper/voice_commands.py`, `tests/test_active_companion_ui.py` | `_visible_discoveries()` 10-card soft cap protecting starred/nearby/expanded cards, truthful `clear_unpinned_discoveries()` counts, `"Star to top"` vs. `"/wpin map pin"` vocabulary + distinct `Palette` styling, uncapped closest-distance Smart Focus ordering synced to voice `active_nearby`/`active_dismiss`, and the 4-milestone inline Coach strip wired to the unified `Show tooltips & tips` toggle. |
| **Slice 5 — Regression, Existing-Test Split & Gates** | `tests/test_active_companion_core.py`, `tests/test_active_companion_engine.py`, `tests/test_active_companion_ui.py`, `tests/test_no_input.py` | Split existing fresh-install tests that assumed `go_crazy`/uncapped cards into explicit Beginner + Advanced coverage; run full `python -m pytest -q -p no:cacheprovider` (isolated `desktop` fixture, no `--visible-ui`) and `scripts/leakcheck.sh`. |

---

## 6. Verification & Edge-Case Test Plan

All UI tests must use the shared isolated `desktop` fixture (`python -m pytest -q -p no:cacheprovider`) with synthetic identifiers (`Testchar`, `ExampleRealm`, `Testvale`, `000000000`, `str(uuid.UUID(int=N))`).

1. **Migration & persistence:**
   - Missing `active-companion.json` → `advanced_mode=False`, `preset="balanced"`, `show_tooltips=True`, `(48, 40, 600, 840)`, persists explicit `"advanced_mode": false` so second launch stays Beginner.
   - Legacy v1 JSON without `"advanced_mode"` (`preset="go_crazy"`, custom bounds, overrides, privacy masks, `waypoint_mode="tomtom"`, `combat_log_enabled=True`) → migrates to `advanced_mode=True` with every field intact; survives `start_new_session()`, `switch_session()`, character/zone snapshot changes, and deleting `.runtime/active-sessions/`.
   - Live round-trip `Advanced → Beginner → Advanced` preserves saved preset/overrides/masks/discoveries/transcript/HandsFree; returning to saved `quiet` preset disarms observing cleanly.
2. **10-card soft cap & Smart Focus invariants:**
   - 14 unpinned far cards in Beginner → displays 10 + `"4 older finds hidden"` footer; walking near card #13 promotes it into `NEARBY` inside the visible list without deleting displaced card #10.
   - 7 starred + 6 `NEARBY` in Beginner → all 13 render (zero starred or `NEARBY` cards hidden); `NEARBY` sorted strictly closest-first with accurate signed `+/- x, y` deltas; out-of-zone card with matching coordinates is never highlighted.
   - Expanding card #10 then adding 2 new cards keeps card #10 visible and expanded; `clear_unpinned_discoveries()` confirmation count matches actual dismissed count including hidden unpinned cards.
   - Background `narrative_updated` coord ticks never call `focus_set()`, `lift()`, or `deiconify()`, preserve scroll anchor, and recolor cleanly across Classic ↔ Modern Synth theme switches.
3. **Hands-free voice & typed chat parity (real `VoiceBridge` + `HandsFree.poll()`):**
   - Beginner mode allows `open voice input`, `open hands free voice`, `open live gear compare`, `compare`, `open wow setup`, `refresh snapshot`, `what's nearby`, `tell me more`, `dismiss discovery` (skips starred cards), `clear scouts`, `read the reply` (before and after opening `GearDialog`), `read coach tip`, `turn off/on tooltips`, and `turn on advanced mode`.
   - Beginner mode rejects `go crazy`, `quiet mode`, `balanced mode`, `press mask`, `press snap`, `open privacy mask regions`, `open session calibration review`, `open switch session`, `new play session`, `open scout nearby now`, `turn on combat log`, `open combat log`, `turn on tomtom`, `open map pins`, `open research mode`, and bare `session calibration review` with `status="rejected"` and exact detail `"That requires Advanced mode. Say 'turn on advanced mode' or enable it in Settings."`, zero chat calls, even when `commands_only=True`.
   - Synchronous follow-through: `"go crazy"` (refused) → `"turn on advanced mode"` (`done`) → `"go crazy"` (`done`, no extra idle wait) → `"switch to beginner mode"` (`done`, refused again).
   - Closing an already-open Advanced dialog (`PrivacyMaskDialog` / `SessionReviewDialog`) still works cleanly after toggling back to Beginner Mode.
   - Ordinary chat sentences (`"go to the trainer"`, `"choose healing or dps"`, `"should I go crazy on pull"`, `"show tips for Testvale"`, `"talk to the flight master"`) route cleanly to `status="sent"` with zero crashes or false refusals.
4. **Tooltips, multi-monitor bounds & compliance:**
   - `window_bounds(ACTIVE_DEFAULT_BOUNDS, areas, ACTIVE_MINIMUM)` clamps cleanly on 1080p, 1366×768 / 150%-DPI, `1024×728`, and negative-x secondary monitors; `Send` and `Start Observing` remain mapped at `ACTIVE_MINIMUM`.
   - Tooltips carry `WS_EX_NOACTIVATE` (`0x08000000`) and `_companion_tooltip=True`, wrap and clamp inside `monitor_for`, never hijack `Interpreter.dialog()`, dismiss immediately when `Show tooltips & tips` turns OFF, and never leak toggle state across tests on the shared `desktop` fixture.
   - `tests/test_no_input.py`, `tests/test_desktop_isolation.py`, and `scripts/leakcheck.sh` pass cleanly; `AGENTS.md` remains untouched.

---

## 7. Open Strategic Tradeoffs for `autowork strategy-max`

When feeding this brief into `autowork strategy-max`, pressure-test these four high-leverage decisions:

1. **10-card soft cap — UI window only vs. UI window + pausing background scouts:**  
   Pausing background `poll_nearby` at `>= 10` active **unpinned** cards avoids silently spending API calls on cards hidden below the Beginner fold (while not penalizing starred reminders). Confirm whether pausing at 10 unpinned active cards is preferred over pure display-only folding, or whether a subtle `"Resume scouting"` / `"Clear unpinned"` affordance in the drawer footer is enough to prevent stall frustration.
2. **`New Play session` placement (Beginner vs. Advanced):**  
   Placing `New Play session` in Advanced keeps the Beginner `⚙` menu minimal (snapshot refresh already detects alt switches automatically). Confirm whether Beginner players who want a clean chat wipe on a new character should instead keep `New Play session` in Beginner (trivial 1-flag flip in the single-source Settings catalog).
3. **Default `ACTIVE_DEFAULT_BOUNDS` dimensions (`600×840` vs. `560×820` vs. `620×860`):**  
   `600×840` fits comfortably alongside WoW on 1440p/dual-monitor setups and clamps cleanly on 1080p/768p via `ACTIVE_MINIMUM=(420, 560)`. Stress-test whether a slightly narrower width (e.g. `560`) leaves more game canvas on single-monitor 1080p setups while still keeping `[NEARBY · x +5.5, y -4.7 (NE)]` single-line legible.
4. **Smart Focus visual urgency under uncapped highlights:**  
   With no cap on simultaneous `NEARBY` highlights (Decision #6), a dense town hub could show 5–8 `NEARBY` cards at once. Stress-test whether giving the **single closest `#1` card** a stronger accent badge (e.g. `CLOSEST · x +1.2, y -0.8 (NE)`) while remaining `NEARBY` cards use standard `NEARBY` highlighting preserves scannability without capping highlights.
