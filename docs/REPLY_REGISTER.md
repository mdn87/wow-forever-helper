# WoW Play-Time Reply Register & Communication Qualifications

This document defines the communication register, two-tier WoW qualification system, and explicit-only `More`/`Less` fold contract implemented on branch `feat/reply-register` following the converged `three-amigos` roundtable plan.

The register borrows two concepts without importing Masq or Lugos Voice:

- **Point first, prose over structure** (inspired by Masq's Dean profile) — casual-but-competent, contractions where natural, line 1 gives the next action/verdict/blocker, bullets only for actual steps or distinct options, no windup/filler/recaps/bolted-on summaries/unsolicited menus, honest about certainty, and channel-calibrated across surfaces.
- **Start simple, go deeper on request** (inspired by Lugos VoiceFold) — keep the initial answer short at the agent prompt rather than chopping rendered text; keep optional detail behind a local `More` toggle with zero extra model calls and zero second summarizer.

## 1. Two-Tier WoW Communication Qualifications (`wow_helper/reply_register.py`)

The offline lint (`assess_reply_qualification`, `assess_scout_card`, `assess_structured_guide`) evaluates synthetic corpora only. It does not gate live replies and does not claim regex verifies game facts (`valid_http_url` verifies a URL is safe to open, not that a source is authoritative).

| Qualification | Contract | Tier A (blocks a change) | Tier B (warns) |
| --- | --- | --- | --- |
| `action_first` | Line 1 states the next action, verdict, or blocker; in combat/urgent states, blocker or safe move comes first. | Required hold-off or blocker missing from the lead | Filler opener, recap, decorative heading |
| `grounding_essentials` | Exact quest/item/NPC names, coordinates paired with their zone, and pasteable commands survive verbatim. | Missing/mangled required literal in the lead (set containment) or coordinates without a zone | — |
| `evidence_qualification` | Missing evidence stated plainly; decision-changing caveats stay in the lead. | Unsafe link accepted, edition-bleed literal present, missing source attribution on conflict, or required caveat buried below `---` | Hedging when certain |
| `glanceable_density` | 1–2 plain sentences by default with natural contractions; bullets only for ordered steps or distinct options. | — | Over-length lead, unsolicited menu, bolted-on summary |
| `progressive_depth` | Optional breakdown goes below one standalone `---`. | Delimiter grammar or byte-for-byte round-trip violated | Long unmarked multi-block reply (advisory; measured in live smoke) |

**Failure-mode corpus (synthetic paired good/bad fixtures, >= 2 each):**
1. Edition bleed (Retail-only mechanic in Classic Forever, or Forever vs Classic Era).
2. Stale snapshot vs live vision conflict (must name which source it relied on).
3. Ambiguous gear slot (Ring 1 vs Ring 2, trinket slots, or spec assumption).
4. Coordinates without a zone.
5. Combat urgency (blocker/safe move on line 1).

**Channel applicability:**
- **Main chat / Simple chat:** action-first.
- **Scout card:** `title` is identification-first; `why_for_you` and `location_hint` are 1 plain sentence each (`DISCOVERY_BATCH_SCHEMA` unchanged).
- **Vision observer:** `activity_summary` is observation-first; `needs_clarification` may lead with a question (`VISION_DELTA_SCHEMA` unchanged).
- **Kickoff:** concise 1–2 plain sentences without unsolicited command menus.
- **`tell_me_more`:** new model turn using the same register (distinct from zero-model-call `More`).
- **Structured guides (`guidance.py`, `live_gear.py`):** 1–2 plain point-first sentences in `summary`, action-first `steps`, explicit `caveats`, no `---` inside JSON strings.
- **Secondary interactive workflows & built-in skills (`wow_helper/skills/*/SKILL.md`):** same point-first lead, verbatim essentials, and standalone `---` progressive depth while preserving every workflow's existing evidence and safety boundaries.

## 2. Explicit-Only Fold Grammar (`split_reply_fold`)

- **Delimiter:** a line that is **exactly** `---` with optional trailing spaces or tabs (LF or CRLF), preceded and followed by blank lines.
- **Exclusions:** Setext H2 headings (`Heading\n---`), YAML front matter, empty lead/detail, `***`, `___`, `----`, `- - -`, table rows (`|---|`), and anything inside backtick or tilde fences of any length. Any unclosed fence disables folding.
- **Multiple delimiters:** splits on the first qualifying `---` only; later rules remain verbatim inside detail.
- **Decorative-`---` length guard:** folds only when the lead has <= 3 non-empty blocks and <= 600 characters; otherwise renders whole.
- **No heuristic fallback (Phase 1):** unmarked replies and legacy `session.json` transcripts render whole. Known interpretation risk: older prose with a decorative `---` passing the length guard may fold; no semantic check is claimed.
- **Lossless invariant:** returns raw offsets `(sep_start, sep_end)` such that `raw[:sep_start] + raw[sep_start:sep_end] + raw[sep_end:] == raw` byte for byte.

## 3. Current Behavior vs Unchanged vs Proposed Work

### Implemented now (Phase 1 — Active Companion)

- `wow_helper/markdown_text.py`: recognizes `/wpin` in `_SLASH_CMD_RE` (preserving `/wpinx` and URL-path boundaries) without granting input authority.
- `wow_helper/reply_register.py`: channel fragments, `ACTIVE_MAIN_SYSTEM_PROMPT`, `active_simple_system_prompt`, bounded `main_followup_reminder` (<= 340 chars), Phase 2 secondary workflow/structured-guide fragments (`COMPANION_REPLY_REGISTER`, `DEFAULT_STANDING_INSTRUCTIONS`, `STRUCTURED_GUIDE_REGISTER`, `STRUCTURED_CHAIN_REGISTER`, `COMMAND_RESEARCH_REGISTER`), explicit-only pure offset `split_reply_fold`, and two-tier qualification lint (`assess_reply_qualification`, `assess_scout_card`, `assess_structured_guide`).
- `wow_helper/active_engine.py`: CLI turn-1 full register + compact `--resume` reminder; Direct API forwards a byte-stable `system_prompt` from `ActiveCompanionEngine._run_turn` -> `ActiveTurnRunner` (for both main chat and Simple chat) while leaving `api_client.py` global defaults completely unchanged; scout/kickoff/vision/`tell_me_more` prompts and offline kickoff fallback aligned.
- `wow_helper/appearance.py` & `wow_helper/active_window.py`: opt-in inline `▸ More` / `▾ Less` controls with link/command hints, keyboard-operable `reply_bar` `More`/`Less` button (`Alt+M`) and in-transcript `<Return>`/`<space>` activation, no focus steal or scroll jump, `Ctrl+F` auto-expand on hidden detail matches (staying open on query clear), safe-link preservation in expanded detail, `Copy: /cmd` scanning full text, full-text `Copy reply` / `Save note`, and full lifecycle cleanup.

### Implemented now (Phase 2 — Secondary Workflows & Built-In Skills)

- Structured JSON research & explanation prompts: `wow_helper/guidance.py` (`quest`, `gear`, `chain`) and `wow_helper/live_gear.py` (gear delta explanation) carry `STRUCTURED_GUIDE_REGISTER` / `STRUCTURED_CHAIN_REGISTER` without emitting `---` inside JSON fields and without altering schemas or delta boundaries.
- Interactive secondary workflows: `wow_helper/activities.py` (default standing instructions), `wow_helper/quest_chat.py`, `wow_helper/play_window.py` (with duplicate-register stripping when combined), `wow_helper/combat_coach.py`, `wow_helper/fight_question.py`, `wow_helper/build_tutor.py`, `wow_helper/economy.py`, `wow_helper/route_notebook.py`, `wow_helper/addon_troubleshoot.py`, `wow_helper/goals.py`, `wow_helper/chain_ui.py`, `wow_helper/journal_ui.py`, and `wow_helper/model_settings.py` (`research_prompt`, keeping `[WoW search <uuid>]` strictly last).
- Built-in agent skills (`wow_helper/skills/*/SKILL.md`): `wow-quest-guide`, `wow-screen-adviser`, `wow-character-status`, `wow-journal`, and `wow-addon-troubleshooting` aligned with point-first leads, verbatim essentials, and standalone `---` progressive depth while preserving all existing safety/evidence rules.

### Explicitly unchanged

- `wow_addon/`, `session.json` schema (`{at, role, text}`) and verbatim text, `wow_helper/active_tools.py`, `CLAUDE_TOOLS`, `wow_helper/api_client.py`, `wow_helper/windows_input.py`, `wow_helper/assist.py`, `tests/test_no_input.py` denylist, and hands-free `read_reply`.

### Deferred pending operator review & live-smoke data

- Heuristic auto-fold fallback for unmarked replies (Phase 1+2 stay explicit-`---`-only unless live-smoke omission rates justify revisiting).
- Lead-only hands-free voice readback or spoken `More`/`Less`/`read more` commands (requires separate operator review under `AGENTS.md`).

## 4. Verification Status & Manual Live-Model Smoke Rubric

### Automated synthetic checks (offline)

Covered in `tests/test_reply_register.py`, `tests/test_ux_batch2.py`, `tests/test_active_companion_core.py`, `tests/test_active_companion_engine.py`, `tests/test_active_companion_ui.py`, `tests/test_simple_chat_mode.py`, `tests/test_api_pathway.py`, and `tests/test_no_input.py`. Scripted tests verify plumbing, delimiter grammar, literal/caveat preservation, UI folding, Find auto-expand, and safety invariants — they are **not** proof of live model prompt compliance.

### Manual live-model smoke rubric (opt-in, never in CI)

Run fresh and resumed turns on a real session across three prompts — (1) quest next step, (2) gear comparison, (3) missing-evidence/uncertain question — and score each on 5 binary checks:

1. Line 1 answers what to do next, the verdict, or the blocker.
2. Exact quest/item/NPC names, zone + coordinates, and slash commands survive verbatim in the lead.
3. Missing evidence or hold-off caveats are stated plainly in the lead instead of guessed or buried.
4. No filler opener, recap, decorative heading, or unsolicited menu.
5. Standalone `---` is emitted when supporting detail is included (track omission rate).

Record the model, date, commit SHA, and omission rate separately when run; never relabel synthetic runs as live results.
