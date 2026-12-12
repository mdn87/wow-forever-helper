"""Tester feedback submission, local persistence, strict privacy scrubbing, and feature-aware behavioral tracking.

Delivery model:
- Sponsored Tester Gateway (`access_mode == "sponsored"` or `preset == "gateway"` with valid endpoint + key):
  POSTs sanitized feedback to `<gateway>/v1/feedback` (zero AI spend, zero automatic retries) AND keeps a local copy.
- BYOK / BYOS / offline / gateway errors:
  Always saves locally under ignored runtime storage (`feedback/submissions.json`) and formats a clean, path-free
  Markdown report for 1-click Copy Report or later Retry Send.

Privacy invariants:
- Never attaches screenshots, local file paths, credentials, BattleTags, emails, UUIDs, or real character/realm names.
- All behavioral diagnostics are bounded, structured, and passed through recursive secret/path redaction.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from importlib import metadata as importlib_metadata
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import tomllib
import uuid

from . import wtf
from .active_state import (
    ACTIVE_CONFIG_PATH,
    ACTIVE_ROOT,
    BEGINNER_SCOUT_SOFT_CAP,
    ActiveSessionStore,
    DiscoveryStore,
    discovery_difficulty,
    discovery_proximity,
    effective_preset,
    effective_preset_key,
    load_active_config,
    session_review,
)
from .api_client import APIError, normalize_api_config, submit_gateway_feedback
from .api_keys import CredentialStore, redact_secrets
from .chat import ChatError, read_json, write_json
from .reply_register import split_reply_fold
from .runtime_paths import is_frozen, runtime_root

FEEDBACK_ROOT = runtime_root() / "feedback"
FEEDBACK_VERSION = 1
MAX_MESSAGE_CHARS = 4000
MAX_LOCAL_ENTRIES = 200
MAX_BEHAVIORAL_JSON_CHARS = 14_000
MAX_RECENT_TURNS = 4

FEEDBACK_CATEGORIES = ("bug", "wrong_info", "ux", "idea", "other")
FEEDBACK_CATEGORY_LABELS = {
    "bug": "Bug / Broken",
    "wrong_info": "Wrong WoW info",
    "ux": "UI / Readability",
    "idea": "Idea / Feature",
    "other": "General / Other",
}

FEATURE_AREAS = (
    "scouts",
    "chat",
    "observer",
    "ui",
    "addon",
    "commands",
    "memory",
    "setup",
    "general",
)
FEATURE_AREA_LABELS = {
    "auto": "Auto-detect from note",
    "scouts": "Scouts / Discoveries",
    "chat": "Chat & Replies",
    "observer": "30s Visual Observer",
    "ui": "UI & Readability",
    "addon": "Addon & Snapshot",
    "commands": "Command Library",
    "memory": "Instructions & Memory",
    "setup": "Setup & AI Access",
    "general": "General",
}

FEEDBACK_SOURCES = ("dialog", "chat_command", "chat_agent", "cli")

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Path scrubbing. A path runs until whitespace or punctuation, except that a "(x86)"-style folder
# and a space are kept inside it when at most three words lead straight to another separator, so
# a user folder whose name has a space, or "Program Files (x86)", is removed whole while "x.txt and /way"
# stops at the file name.
_PAREN_DIR = r"\([^\s()\\/]{1,12}\)"
_PATH_PART = (
    r"(?:" + _PAREN_DIR + r"|[^\s\"',;)\]}]"
    r"|[ \t](?=(?:[^\s\\/()]+(?:[ \t][^\s\\/()]+){0,2}[ \t]?(?:" + _PAREN_DIR + r")?|" + _PAREN_DIR + r")[\\/]))"
)
# Any drive-qualified Windows path (C:\..., D:/...), not only user folders.
_WIN_USER_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]" + _PATH_PART + r"*", re.IGNORECASE)
# UNC paths (\\machine\share\...), including the \\?\ and \\.\ device prefixes.
_UNC_PATH_RE = re.compile(r"\\\\" + _PATH_PART + r"+")
# Home folders, and Git Bash / MSYS drive paths such as /d/Games/...
_UNIX_USER_PATH_RE = re.compile(
    r"(?:(?:/c/Users|/home|/Users)/|(?<![\w:/.])/[A-Za-z]/)[^\s\"',;)\]}]+", re.IGNORECASE)
_WTF_ACCOUNT_RE = re.compile(r"WTF[\\/]+Account[\\/]+\d+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BATTLETAG_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]{2,11}#[0-9]{4,5}\b")
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")

_AREA_KEYWORDS = (
    ("scouts", re.compile(
        r"\b(?:scouts?|scouting|discover(?:y|ies)|rare\s+spawns?|rares?|nearby\s+cards?|"
        r"scout\s+cards?|pinned\s+cards?|starred\s+cards?|out[- ]of[- ]range|fall\s*off|"
        r"auto[- ]expire|pop[- ]?out\s+scouts?)\b",
        re.IGNORECASE,
    )),
    ("observer", re.compile(
        r"\b(?:observer|observing|30\s*s(?:ec)?\s*(?:observer|capture|loop)|screenshot|screenshots|"
        r"vision|capture|privacy\s+masks?|chat[- ]box\s+mask|frame\s+diff)\b",
        re.IGNORECASE,
    )),
    ("addon", re.compile(
        r"\b(?:addon|add[- ]on|savedvariables|snapshot|/reload|quest\s+log\s+sync|"
        r"sync\s+button|bag\s+space\s+count|durability\s+warning|addon\s+health)\b",
        re.IGNORECASE,
    )),
    ("memory", re.compile(
        r"\b(?:instructions\.md|companion\s+instructions?|memory\s+library|/instructions|/memory|"
        r"agents\.md|claude\.md|remember\s+preference)\b",
        re.IGNORECASE,
    )),
    ("commands", re.compile(
        r"\b(?:command\s+library|/commands|cvar|console\s+commands?|sharpening\s+flicker)\b",
        re.IGNORECASE,
    )),
    ("setup", re.compile(
        r"\b(?:installer|install|smartscreen|invite\s+token|wfh1|api\s+key|gateway|credit\s+balance|"
        r"budget|byok|byos|dpapi|ai\s+access|402|429|rate\s+limit)\b",
        re.IGNORECASE,
    )),
    ("ui", re.compile(
        r"\b(?:font|text\s+size|dpi|scal(?:e|ing)|theme|classic\s+theme|modern\s+synth|"
        r"clipped|clipping|cut\s+off|scroll(?:ing|bar)?|window\s+size|topmost|always\s+on\s+top|"
        r"tooltip|tooltips|layout|button|menu|more\s*/\s*less|more\s+button|collapse|"
        r"readability|hotkey|ctrl\+alt\+h|overlap)\b",
        re.IGNORECASE,
    )),
    ("chat", re.compile(
        r"\b(?:wrong\s+(?:answer|info|coords?|coordinates?|npc|trainer|location)|"
        r"hallucinat\w*|inaccurate|bad\s+answer|last\s+(?:answer|reply|turn)|"
        r"reply|replies|response|simple\s+chat|quick\s+mode|thinking\s+mode|"
        r"web\s+lookup|wowhead|slow\s+(?:reply|response|answer)|chat\s+transcript)\b",
        re.IGNORECASE,
    )),
)

_WRONG_INFO_RE = re.compile(
    r"\b(?:wrong\s+(?:answer|info|coords?|coordinates?|npc|trainer|location|quest|zone)|"
    r"hallucinat\w*|inaccurate|made\s+up|doesn'?t\s+exist|not\s+there|"
    r"gave\s+(?:me\s+)?(?:the\s+)?wrong|incorrect\s+(?:answer|info|coords?|npc|trainer))\b",
    re.IGNORECASE,
)
_BUG_RE = re.compile(
    r"\b(?:bug|broken|crash(?:ed|es|ing)?|error|fail(?:ed|s|ing)?|freeze|froze|stuck|"
    r"won'?t\s+(?:open|close|work|load|save|clear|expire|update|scroll|show|send)|"
    r"didn'?t\s+(?:work|clear|expire|update|save|show|find)|not\s+working|exception|glitch)\b",
    re.IGNORECASE,
)
_IDEA_RE = re.compile(
    r"\b(?:feature\s+request|suggestion|idea|would\s+be\s+(?:nice|great|cool|helpful)|"
    r"wish\s+(?:it|we|you)|could\s+(?:we|you)\s+add|please\s+add)\b",
    re.IGNORECASE,
)
_UX_RE = re.compile(
    r"\b(?:font|text\s+size|hard\s+to\s+(?:read|see|find|notice)|too\s+(?:small|big|bright|dark|noisy|long|wordy)|"
    r"clipped|cut\s+off|confus(?:ing|ed)|readability|layout|cluttered|theme|scroll)\b",
    re.IGNORECASE,
)

_SCOUT_TRACE_KINDS = frozenset({
    "subagent_dispatched",
    "subagent_fuse_blocked",
    "subagent_error",
    "discovery_surfaced",
    "discovery_filtered_level",
    "discovery_filtered_stale",
    "discoveries_auto_expired",
    "discoveries_revived",
    "beginner_soft_cap_paused",
    "relog_scout_deferred",
    "scout_web_research_unsupported",
    "pinned",
    "unpinned",
    "dismissed",
    "tell_me_more",
    "copied_pin",
    "opened_link",
    "cleared_unpinned",
    "scouts_detached_changed",
    "scouts_hide_red_changed",
})
_OBSERVER_TRACE_KINDS = frozenset({
    "observer_armed",
    "observer_paused",
    "observer_tick",
    "wow_unavailable",
    "diff_skipped",
    "vision_done",
    "vision_error",
    "clarifying_question",
    "missed_interval",
})
_CHAT_TRACE_KINDS = frozenset({
    "api_turn_done",
    "user_turn_done",
    "api_budget_exhausted",
    "kickoff_done",
    "kickoff_throttled",
    "kickoff_inflight_skipped",
    "simple_thinking_changed",
})
_UI_TRACE_KINDS = frozenset({
    "mode_changed",
    "simple_thinking_changed",
    "tooltips_changed",
    "scouts_detached_changed",
    "scouts_hide_red_changed",
    "preset_changed",
})
_ADDON_TRACE_KINDS = frozenset({
    "relog_empty_reused",
    "relog_scout_deferred",
    "kickoff_done",
    "kickoff_throttled",
})
_SETUP_TRACE_KINDS = frozenset({
    "access_mode_changed",
    "api_budget_exhausted",
    "api_turn_done",
    "scout_web_research_unsupported",
})


def app_version() -> str:
    """Return the package version string without exposing local paths."""
    if not is_frozen():
        try:
            pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
            if pyproject.is_file():
                data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
                ver = str((data.get("project") or {}).get("version") or "").strip()
                if ver:
                    return ver[:32]
        except Exception:
            pass
    try:
        ver = importlib_metadata.version("wow-forever-helper")
        if ver:
            return str(ver).strip()[:32]
    except Exception:
        pass
    return "0.1.7"


def platform_family() -> str:
    if os.name == "nt" or sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def normalize_category(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    return val if val in FEEDBACK_CATEGORIES else "other"


def normalize_feature_area(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    return val if val in FEATURE_AREAS else "general"


def normalize_source(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    return val if val in FEEDBACK_SOURCES else "dialog"


def infer_feature_area(message: str, *, requested: str | None = None) -> str:
    """Resolve an explicit feature area or infer the most relevant companion area from the message."""
    req = str(requested or "").strip().lower()
    if req in FEATURE_AREAS:
        return req
    text = str(message or "")
    for area, pattern in _AREA_KEYWORDS:
        if pattern.search(text):
            return area
    return "general"


def infer_category(message: str, *, requested: str | None = None) -> str:
    """Resolve an explicit category or infer one from plain-language feedback phrasing."""
    req = str(requested or "").strip().lower()
    if req in FEEDBACK_CATEGORIES:
        return req
    text = str(message or "")
    if _WRONG_INFO_RE.search(text):
        return "wrong_info"
    if _BUG_RE.search(text):
        return "bug"
    if _IDEA_RE.search(text):
        return "idea"
    if _UX_RE.search(text):
        return "ux"
    return "other"


def sanitize_feedback_text(
    text: str,
    *,
    max_len: int = MAX_MESSAGE_CHARS,
    extra_redact_terms: tuple[str, ...] | list[str] = (),
) -> str:
    """Scrub secrets, local paths, account numbers, emails, BattleTags, and UUIDs from feedback text."""
    out = _CONTROL_RE.sub("", str(text or "")).strip()
    if not out:
        return ""
    out = redact_secrets(out)
    out = _UNC_PATH_RE.sub("[path]", out)
    out = _WIN_USER_PATH_RE.sub("[path]", out)
    out = _UNIX_USER_PATH_RE.sub("[path]", out)
    out = _WTF_ACCOUNT_RE.sub("WTF/Account/[redacted]", out)
    out = _EMAIL_RE.sub("[email]", out)
    out = _BATTLETAG_RE.sub("[battletag]", out)
    out = _UUID_RE.sub("[id]", out)
    for term in extra_redact_terms:
        cleaned = str(term or "").strip()
        if len(cleaned) >= 3:
            out = re.sub(re.escape(cleaned), "[redacted]", out, flags=re.IGNORECASE)
        elif len(cleaned) >= 2:
            # Redact short 2-char character/realm names with word boundaries so ordinary words stay intact.
            out = re.sub(rf"\b{re.escape(cleaned)}\b", "[redacted]", out, flags=re.IGNORECASE)
    return out[:max_len].strip()


def sanitize_feedback_value(value, *, depth: int = 0, extra_redact_terms=()):
    """Recursively sanitize any JSON-like behavioral diagnostic structure."""
    if depth > 6:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 4) if value == value else None
    if isinstance(value, str):
        return sanitize_feedback_text(value, max_len=600, extra_redact_terms=extra_redact_terms)
    if isinstance(value, (list, tuple)):
        return [
            sanitize_feedback_value(item, depth=depth + 1, extra_redact_terms=extra_redact_terms)
            for item in list(value)[:30]
        ]
    if isinstance(value, dict):
        clean = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= 40:
                break
            key = str(k or "").strip()[:64]
            if not key:
                continue
            clean[key] = sanitize_feedback_value(v, depth=depth + 1, extra_redact_terms=extra_redact_terms)
        return clean
    return None


def _read_recent_traces(trace_path: Path, *, max_lines: int = 160) -> list[dict]:
    if not trace_path.is_file():
        return []
    try:
        lines = trace_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max_lines:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("kind"), str):
            out.append(rec)
    return out


def _compact_trace_event(rec: dict, now: float) -> dict:
    at = rec.get("at")
    age = max(0, int(round(now - float(at)))) if isinstance(at, (int, float)) else None
    entry = {"kind": str(rec.get("kind") or "")[:60]}
    if age is not None:
        entry["age_sec"] = age
    for key in (
        "category", "reason", "count", "reasons", "target_level", "player_level",
        "tier", "model", "input_tokens", "cached_tokens", "output_tokens",
        "web_searches", "est_usd", "diff", "screen_type", "confidence",
        "level", "preset", "mode", "simple_mode", "advanced_mode",
        "detached", "hide_red", "enabled", "cap", "rapid",
    ):
        if key in rec and rec[key] is not None:
            entry[key] = deepcopy(rec[key])
    return entry


_VOICE_PLACEHOLDER_MARKERS = (
    "[voice context used]",
    "[reply to voice-context turn — not saved]",
    "[Tell me more about a voice card]",
)


def _is_voice_transcript_entry(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    if item.get("voice_derived"):
        return True
    txt = str(item.get("text") or "")
    return any(marker in txt for marker in _VOICE_PLACEHOLDER_MARKERS)


def _extract_recent_turns(
    transcript: list[dict],
    *,
    now: float,
    turn_count: int = 2,
    exclude_last_user_text: str = "",
) -> tuple[list[dict], int]:
    """Return (scrubbed plain turns, omitted_voice_count), omitting all voice-derived turns (§2.7)."""
    cap = max(1, min(MAX_RECENT_TURNS, int(turn_count or 2)))
    omitted_voice = 0
    rows = []
    for item in (transcript or []):
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
            continue
        if _is_voice_transcript_entry(item):
            omitted_voice += 1
            continue
        rows.append(item)
    needle = str(exclude_last_user_text or "").strip()
    if rows and needle and rows[-1].get("role") == "user":
        last_txt = str(rows[-1].get("text") or "").strip()
        if last_txt == needle:
            rows = rows[:-1]
    # Keep up to cap * 2 messages (user + assistant pairs)
    selected = rows[-(cap * 2):]
    out = []
    for item in selected:
        raw_text = str(item.get("text") or "")
        at = item.get("at")
        age = max(0, int(round(now - float(at)))) if isinstance(at, (int, float)) else None
        entry = {
            "role": item.get("role"),
            "age_sec": age,
            "char_count": len(raw_text),
            "excerpt": sanitize_feedback_text(raw_text, max_len=550),
        }
        if item.get("role") == "assistant":
            fold = split_reply_fold(raw_text)
            entry["has_more_fold"] = bool(fold.has_detail)
        out.append(entry)
    return out, omitted_voice


def _collect_scouts_tracking(
    *,
    config: dict,
    narrative: dict,
    discoveries: DiscoveryStore | None,
    traces: list[dict],
    review: dict,
    now: float,
) -> dict:
    char = (narrative.get("character") or {}) if isinstance(narrative, dict) else {}
    p_level = char.get("level")
    p_zone = char.get("zone")
    p_coords = char.get("coords") if isinstance(char.get("coords"), dict) else None
    eff = effective_preset(config)
    adv = bool(config.get("advanced_mode", False))

    items = [i for i in (list(discoveries.items) if discoveries is not None else []) if i.get("origin") != "voice"]
    active_items = [i for i in items if i.get("status") not in ("dismissed", "expired")]
    expired_items = [i for i in items if i.get("status") == "expired"]
    dismissed_items = [i for i in items if i.get("status") == "dismissed"]
    pinned_count = sum(1 for i in active_items if i.get("pinned"))
    unpinned_count = len(active_items) - pinned_count

    by_cat: dict[str, int] = {}
    for item in active_items:
        cat = str(item.get("category") or "other")
        by_cat[cat] = by_cat.get(cat, 0) + 1

    active_cards = []
    for item in reversed(active_items):
        if len(active_cards) >= 12:
            break
        diff = discovery_difficulty(item, p_level)
        prox = discovery_proximity(item, p_zone, p_coords) if p_coords else None
        created = item.get("created_at")
        age = max(0, int(round(now - float(created)))) if isinstance(created, (int, float)) else None
        active_cards.append({
            "category": item.get("category"),
            "zone": item.get("zone"),
            "title": str(item.get("title") or "")[:90],
            "target_level": diff.get("level"),
            "difficulty": diff.get("tier"),
            "pinned": bool(item.get("pinned", False)),
            "has_coords": bool(item.get("coords")),
            "distance": prox.get("distance") if isinstance(prox, dict) else None,
            "confidence": item.get("confidence"),
            "age_sec": age,
        })

    recent_expired = []
    for item in sorted(
        expired_items,
        key=lambda x: float(x.get("expired_at") or x.get("created_at") or 0.0),
        reverse=True,
    )[:8]:
        exp_at = item.get("expired_at") or item.get("created_at")
        age = max(0, int(round(now - float(exp_at)))) if isinstance(exp_at, (int, float)) else None
        recent_expired.append({
            "category": item.get("category"),
            "zone": item.get("zone"),
            "title": str(item.get("title") or "")[:90],
            "target_level": item.get("target_level"),
            "expired_reason": item.get("expired_reason") or "expired",
            "age_sec": age,
        })

    scout_traces = [
        _compact_trace_event(rec, now)
        for rec in traces
        if rec.get("kind") in _SCOUT_TRACE_KINDS
    ][-20:]

    return {
        "settings": {
            "scouts_detached": bool(config.get("scouts_detached", False)),
            "scouts_hide_red": bool(config.get("scouts_hide_red", True)),
            "effective_preset": effective_preset_key(config),
            "beginner_soft_cap": BEGINNER_SCOUT_SOFT_CAP if not adv else None,
            "beginner_cap_reached": (not adv) and (unpinned_count >= BEGINNER_SCOUT_SOFT_CAP),
            "auto_categories": list(eff.get("auto_research_categories") or []),
            "nearby_poll_interval_sec": eff.get("nearby_poll_interval_sec"),
        },
        "player_context": {
            "level": p_level,
            "player_class": char.get("player_class"),
            "zone": p_zone,
            "subzone": char.get("subzone"),
            "has_coords": bool(p_coords and p_coords.get("x") is not None),
            "coords": (
                {"x": p_coords.get("x"), "y": p_coords.get("y")}
                if p_coords and p_coords.get("x") is not None and p_coords.get("y") is not None
                else None
            ),
            "source": char.get("source"),
        },
        "counts": {
            "total_stored": len(items),
            "active": len(active_items),
            "pinned": pinned_count,
            "expired": len(expired_items),
            "dismissed_in_session": len(dismissed_items),
            "dismissed_total_keys": len(discoveries.dismissed) if discoveries is not None else 0,
            "by_category": by_cat,
        },
        "active_cards": active_cards,
        "recent_expired": recent_expired,
        "recent_events": scout_traces,
        "category_stats": deepcopy((review or {}).get("by_category") or {}),
    }


IDENTITY_TERMS_MAX = 400
_ACCOUNT_SKIP = {"savedvariables"}


def local_identity_terms(install_roots=None, *, narrative: dict | None = None) -> tuple[str, ...] | None:
    """Character, realm and account folder names to remove from a feedback report, or None.

    Only folder names under each edition's `WTF/Account` are listed; no file is opened. The names
    stay in memory and are used only to redact report text. None means no WoW install was found,
    so the player's names are unknown and chat excerpts must not be attached.
    """
    if install_roots is None:
        try:
            settings = wtf.load_settings(runtime_root() / "companion.json")
            install_roots = wtf.roots(settings.get("wow_root"))
        except Exception:
            install_roots = []
    terms: set[str] = set()
    found = False
    incomplete = False
    for root in install_roots or ():
        try:
            flavors = wtf.flavors(root)
        except OSError:
            incomplete = True
            continue
        for flavor in flavors:
            accounts_dir = flavor / "WTF" / "Account"
            try:
                has_accounts = accounts_dir.is_dir()
            except OSError:
                incomplete = True
                continue
            if not has_accounts:
                continue
            try:
                accounts = [a for a in accounts_dir.iterdir() if a.is_dir()]
            except OSError:
                incomplete = True
                continue
            found = True
            for account in accounts:
                terms.add(account.name)
                try:
                    realms = [r for r in account.iterdir() if r.is_dir() and r.name.casefold() not in _ACCOUNT_SKIP]
                except OSError:
                    incomplete = True
                    continue
                for realm in realms:
                    terms.add(realm.name)
                    try:
                        terms.update(c.name for c in realm.iterdir() if c.is_dir())
                    except OSError:
                        incomplete = True
                        continue
                if len(terms) >= IDENTITY_TERMS_MAX:
                    break
    character = (narrative or {}).get("character") if isinstance(narrative, dict) else None
    if isinstance(character, dict):
        for key in ("name", "realm"):
            value = character.get(key)
            if isinstance(value, str) and value.strip():
                terms.add(value.strip())
                found = True
    # Fail closed: if discovery failed or any account/realm directory was unreadable, omit chat excerpts.
    if incomplete or not found:
        return None
    # Longest first, so a realm such as "Example Realm" is removed before a shorter name inside it.
    return tuple(sorted((term for term in terms if len(term.strip()) >= 2), key=len, reverse=True)[:IDENTITY_TERMS_MAX])


def collect_behavioral_context(
    *,
    feature_area: str = "general",
    category: str = "other",
    config: dict | None = None,
    session_meta: dict | None = None,
    narrative: dict | None = None,
    discoveries: DiscoveryStore | None = None,
    session_root: Path | str | None = None,
    config_path: Path | str | None = None,
    credential_store: CredentialStore | None = None,
    ui_prefs: dict | None = None,
    gateway_balance: dict | None = None,
    observer_armed: bool = False,
    include_recent_turns: bool | None = None,
    turn_count: int = 2,
    exclude_last_user_text: str = "",
    now: float | None = None,
    identity_terms: tuple[str, ...] | list[str] | None = None,
    install_roots=None,
    omitted_voice_cards: int = 0,
) -> dict:
    """Build a bounded, privacy-sanitized, feature-aware behavioral tracking payload.

    `identity_terms` are names removed from every string in the payload; when omitted they are
    gathered with `local_identity_terms`. If no WoW install can be found, chat excerpts are left out.
    """
    ts_now = time.time() if now is None else float(now)
    cfg = deepcopy(config) if isinstance(config, dict) else load_active_config(config_path or ACTIVE_CONFIG_PATH)
    area = normalize_feature_area(feature_area)
    cat = normalize_category(category)

    meta = deepcopy(session_meta) if isinstance(session_meta, dict) else {}
    nar = deepcopy(narrative) if isinstance(narrative, dict) else deepcopy(meta.get("narrative") or {})
    snap = (nar.get("snapshot") or {}) if isinstance(nar, dict) else {}
    char = (nar.get("character") or {}) if isinstance(nar, dict) else {}
    act = (nar.get("activity") or {}) if isinstance(nar, dict) else {}

    simple = bool(cfg.get("simple_mode", False))
    adv = bool(cfg.get("advanced_mode", False))
    ui_mode = "simple" if simple else ("advanced" if adv else "beginner")
    access_mode = str(cfg.get("access_mode") or "byos")
    api_cfg = normalize_api_config(cfg.get("api"))
    effective_model = api_cfg["main_model"] if access_mode in ("sponsored", "byok") else str(cfg.get("model") or "")
    edition_code = str(nar.get("edition") or cfg.get("edition") or "_forever_")
    edition_label = wtf.edition_label(edition_code)

    sroot = Path(session_root) if session_root is not None else ACTIVE_ROOT
    sid = meta.get("id")
    traces: list[dict] = []
    review: dict = {}
    if sid:
        try:
            store = ActiveSessionStore(sroot)
            sdir = store.session_dir(sid)
            traces = _read_recent_traces(sdir / "trace.jsonl")
            review = session_review(root=sroot, session_id=sid)
            if discoveries is None and (sdir / "discoveries.json").is_file():
                discoveries = DiscoveryStore(sdir, sroot)
        except (ChatError, OSError):
            traces = []
            review = {}

    if ui_prefs is None:
        try:
            raw_ui = read_json(sroot / "ui-prefs.json")
            ui_prefs = raw_ui if isinstance(raw_ui, dict) else {}
        except (ChatError, OSError):
            ui_prefs = {}
    iface = ui_prefs.get("interface") if isinstance(ui_prefs.get("interface"), dict) else {}

    transcript = meta.get("transcript") if isinstance(meta.get("transcript"), list) else []
    user_turns = sum(1 for m in transcript if isinstance(m, dict) and m.get("role") == "user")
    created_at = meta.get("created_at")
    uptime_sec = max(0, int(round(ts_now - float(created_at)))) if isinstance(created_at, (int, float)) else None
    snap_at = snap.get("snapshot_at")
    snap_age = max(0, int(round(ts_now - float(snap_at)))) if isinstance(snap_at, (int, float)) else snap.get("age_seconds")

    env_block = {
        "app_version": app_version(),
        "platform": platform_family(),
        "frozen": bool(is_frozen()),
        "ui_mode": ui_mode,
        "simple_thinking": cfg.get("simple_thinking") if simple else None,
        "preset": effective_preset_key(cfg),
        "access_mode": access_mode,
        "provider": "api" if access_mode in ("sponsored", "byok") else str(cfg.get("provider") or "claude"),
        "model": effective_model,
        "edition": edition_label,
        "observer_armed": bool(observer_armed),
        "privacy_mask_count": len(cfg.get("privacy_masks") or []),
        "waypoint_mode": cfg.get("waypoint_mode", "wpin"),
        "theme": iface.get("theme"),
        "text_size": iface.get("text_size"),
        "snapshot_available": bool(snap.get("available")),
        "snapshot_age_sec": int(snap_age) if isinstance(snap_age, (int, float)) else None,
        "session_turn_count": user_turns,
        "session_uptime_sec": uptime_sec,
    }

    payload: dict = {
        "feature_area": area,
        "environment": env_block,
    }

    if area == "scouts":
        payload["scouts"] = _collect_scouts_tracking(
            config=cfg, narrative=nar, discoveries=discoveries, traces=traces, review=review, now=ts_now,
        )
    elif area == "observer":
        eff = effective_preset(cfg)
        payload["observer"] = {
            "armed": bool(observer_armed),
            "capture_interval_sec": eff.get("capture_interval_sec"),
            "diff_threshold": eff.get("diff_threshold"),
            "privacy_mask_count": len(cfg.get("privacy_masks") or []),
            "frame_retention": cfg.get("frame_retention"),
            "frame_count": int(meta.get("frame_count") or 0),
            "activity": {
                "screen_type": act.get("screen_type"),
                "confidence": act.get("confidence"),
                "low_confidence_streak": act.get("low_confidence_streak"),
                "summary": sanitize_feedback_text(act.get("summary") or "", max_len=240),
            },
            "counts": {
                "observer_ticks": review.get("observer_ticks", 0),
                "frames_skipped_unchanged": review.get("frames_skipped_unchanged", 0),
                "vision_calls": review.get("vision_calls", 0),
                "vision_errors": review.get("vision_errors", 0),
                "clarifying_questions": review.get("clarifying_questions", 0),
            },
            "recent_events": [
                _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _OBSERVER_TRACE_KINDS
            ][-20:],
        }
    elif area == "ui":
        bounds = cfg.get("bounds") if isinstance(cfg.get("bounds"), dict) else {}
        payload["ui"] = {
            "ui_mode": ui_mode,
            "theme": iface.get("theme"),
            "text_size": iface.get("text_size"),
            "topmost": bool(cfg.get("topmost", True)),
            "show_tooltips": bool(cfg.get("show_tooltips", True)),
            "scouts_detached": bool(cfg.get("scouts_detached", False)),
            "scouts_hide_red": bool(cfg.get("scouts_hide_red", True)),
            "waypoint_mode": cfg.get("waypoint_mode", "wpin"),
            "window_size": {
                "width": bounds.get("width"),
                "height": bounds.get("height"),
            } if bounds else None,
            "recent_events": [
                _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _UI_TRACE_KINDS
            ][-15:],
        }
    elif area == "addon":
        payload["addon"] = {
            "edition": edition_label,
            "snapshot": {
                "available": bool(snap.get("available")),
                "age_seconds": int(snap_age) if isinstance(snap_age, (int, float)) else None,
                "quest_count": snap.get("quest_count", 0),
                "bags_free": snap.get("bags_free"),
                "bags_total": snap.get("bags_total"),
                "durability_warning": snap.get("durability_warning"),
            },
            "character_provenance": {
                "source": char.get("source"),
                "level": char.get("level"),
                "player_class": char.get("player_class"),
                "zone": char.get("zone"),
                "subzone": char.get("subzone"),
                "has_coords": bool(isinstance(char.get("coords"), dict) and char["coords"].get("x") is not None),
            },
            "recent_events": [
                _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _ADDON_TRACE_KINDS
            ][-12:],
        }
    elif area == "memory":
        mem_info: dict = {
            "custom_workspace": bool(str(cfg.get("agent_workspace_dir") or "").strip()),
            "scout_memory_auto_save": bool(cfg.get("scout_memory_auto_save", True)),
        }
        try:
            from .agent_memory import AgentMemoryWorkspace, resolve_workspace_dir
            ws_dir = resolve_workspace_dir(cfg, config_path=config_path or ACTIVE_CONFIG_PATH)
            ws = AgentMemoryWorkspace(ws_dir)
            if ws.root.is_dir():
                inst = ws.read_instructions()
                notes = ws.list_memories()
                revs = ws.list_instruction_revisions()
                pstat = ws.pointer_status()
                mem_info.update({
                    "instructions_char_count": len(inst),
                    "revision_count": len(revs),
                    "memory_count": len(notes),
                    "pointers_synced": all(bool(v.get("managed")) for v in pstat.values()) if isinstance(pstat, dict) else None,
                })
        except Exception:
            pass
        payload["memory"] = mem_info
    elif area == "commands":
        try:
            from . import command_library
            catalog_size = len(command_library.COMMANDS)
        except Exception:
            catalog_size = None
        payload["commands"] = {
            "catalog_size": catalog_size,
            "waypoint_mode": cfg.get("waypoint_mode", "wpin"),
            "recent_events": [_compact_trace_event(r, ts_now) for r in traces][-10:],
        }
    elif area == "setup":
        cred_status = {}
        try:
            cs = credential_store or CredentialStore()
            st = cs.status()
            cred_status = {
                "has_stored_key": bool(st.get("present")),
                "key_source": st.get("source"),
                "key_scheme": st.get("scheme"),
            }
        except Exception:
            cred_status = {}
        bal_summary = {}
        if isinstance(gateway_balance, dict):
            for bk in ("budget_usd", "spent_usd", "remaining_usd", "revoked"):
                if bk in gateway_balance and gateway_balance[bk] is not None:
                    bal_summary[bk] = gateway_balance[bk]
        payload["setup"] = {
            "access_mode": access_mode,
            "preset": api_cfg.get("preset"),
            "protocol": api_cfg.get("protocol"),
            "has_base_url": bool(api_cfg.get("base_url")),
            "models": {
                "main": api_cfg.get("main_model"),
                "kickoff": api_cfg.get("kickoff_model"),
                "vision": api_cfg.get("vision_model"),
                "scout": api_cfg.get("scout_model"),
            },
            "privacy_acknowledged": bool(api_cfg.get("privacy_acknowledged")),
            **cred_status,
            "gateway_balance": bal_summary or None,
            "recent_events": [
                _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _SETUP_TRACE_KINDS
            ][-12:],
        }
    elif area == "chat":
        payload["chat"] = {
            "api_usage": deepcopy((review or {}).get("api_usage") or {}),
            "recent_events": [
                _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _CHAT_TRACE_KINDS
            ][-15:],
        }
    else:
        payload["general"] = {
            "session_review": {
                "observer_ticks": review.get("observer_ticks", 0),
                "vision_calls": review.get("vision_calls", 0),
                "vision_errors": review.get("vision_errors", 0),
                "subagents_dispatched": review.get("subagents_dispatched", 0),
                "discoveries_surfaced": review.get("discoveries_surfaced", 0),
                "engagements": deepcopy(review.get("engagements") or {}),
                "api_turns": (review.get("api_usage") or {}).get("turns", 0),
            },
            "recent_events": [_compact_trace_event(r, ts_now) for r in traces][-15:],
        }

    # Attach scrubbed recent Q&A turns when explicitly requested, or by default for chat / wrong_info reports.
    want_turns = (
        bool(include_recent_turns)
        if include_recent_turns is not None
        else (area == "chat" or cat == "wrong_info")
    )
    terms = identity_terms
    if terms is None:
        terms = local_identity_terms(install_roots, narrative=nar)
    omitted_voice_total = max(0, int(omitted_voice_cards or 0))
    if want_turns:
        turns, omitted_voice_turns = _extract_recent_turns(
            transcript,
            now=ts_now,
            turn_count=turn_count,
            exclude_last_user_text=exclude_last_user_text,
        )
        omitted_voice_total += omitted_voice_turns
        if turns and terms is None:
            # The player's names are unknown, so their chat cannot be cleaned: keep only the shape.
            for turn in turns:
                turn.pop("excerpt", None)
                turn["excerpt_omitted"] = True
        if turns:
            payload["recent_turns"] = turns
            if "chat" not in payload:
                payload["chat_traces"] = [
                    _compact_trace_event(r, ts_now) for r in traces if r.get("kind") in _CHAT_TRACE_KINDS
                ][-8:]
    else:
        omitted_voice_total += sum(1 for item in transcript if _is_voice_transcript_entry(item))

    if omitted_voice_total > 0:
        payload["voice_omitted"] = f"{omitted_voice_total} voice-derived items omitted"

    clean = sanitize_feedback_value(payload, extra_redact_terms=tuple(terms or ()))
    encoded = json.dumps(clean, ensure_ascii=False)
    if len(encoded) > MAX_BEHAVIORAL_JSON_CHARS:
        # Trim large lists cleanly rather than failing submission.
        if isinstance(clean.get("scouts"), dict):
            clean["scouts"]["active_cards"] = (clean["scouts"].get("active_cards") or [])[:5]
            clean["scouts"]["recent_expired"] = (clean["scouts"].get("recent_expired") or [])[:4]
            clean["scouts"]["recent_events"] = (clean["scouts"].get("recent_events") or [])[-10:]
        if isinstance(clean.get("recent_turns"), list):
            clean["recent_turns"] = clean["recent_turns"][-2:]
        encoded = json.dumps(clean, ensure_ascii=False)
        if len(encoded) > MAX_BEHAVIORAL_JSON_CHARS:
            clean = {
                "feature_area": area,
                "environment": clean.get("environment") or env_block,
                "truncated": True,
            }
    return clean


def summarize_behavioral_context(behavioral: dict | None) -> str:
    """Return a concise human-readable 1-line summary of attached behavioral data."""
    if not isinstance(behavioral, dict) or not behavioral:
        return "none (note only)"
    parts = ["environment"]
    area = str(behavioral.get("feature_area") or "general")
    if area == "scouts" and isinstance(behavioral.get("scouts"), dict):
        sc = behavioral["scouts"]
        cnt = sc.get("counts") or {}
        ev = len(sc.get("recent_events") or [])
        parts.append(
            f"scouts ({cnt.get('active', 0)} active, {cnt.get('expired', 0)} expired, {ev} recent events)"
        )
    elif area == "observer" and isinstance(behavioral.get("observer"), dict):
        ob = behavioral["observer"]
        ev = len(ob.get("recent_events") or [])
        parts.append(f"observer (armed={ob.get('armed')}, {ev} recent events)")
    elif area == "ui" and isinstance(behavioral.get("ui"), dict):
        ui = behavioral["ui"]
        parts.append(f"ui ({ui.get('ui_mode')}, theme={ui.get('theme') or 'default'}, scale={ui.get('text_size') or 'default'})")
    elif area == "addon" and isinstance(behavioral.get("addon"), dict):
        sn = (behavioral["addon"].get("snapshot") or {})
        parts.append(f"addon (snapshot={'yes' if sn.get('available') else 'no'}, quests={sn.get('quest_count', 0)})")
    elif area == "memory" and isinstance(behavioral.get("memory"), dict):
        mem = behavioral["memory"]
        parts.append(f"memory ({mem.get('memory_count', 0)} notes, {mem.get('revision_count', 0)} revisions)")
    elif area == "setup" and isinstance(behavioral.get("setup"), dict):
        st = behavioral["setup"]
        parts.append(f"setup (mode={st.get('access_mode')}, preset={st.get('preset')})")
    elif area == "chat" and isinstance(behavioral.get("chat"), dict):
        ev = len(behavioral["chat"].get("recent_events") or [])
        parts.append(f"chat ({ev} recent turn traces)")
    elif area == "commands":
        parts.append("commands")
    elif isinstance(behavioral.get("general"), dict):
        ev = len(behavioral["general"].get("recent_events") or [])
        parts.append(f"recent activity ({ev} events)")
    turns = behavioral.get("recent_turns")
    if isinstance(turns, list) and turns:
        parts.append(f"{len(turns)} scrubbed chat message{'s' if len(turns) != 1 else ''}")
    return " + ".join(parts)


_ARCHIVE_LOCKS: dict[str, threading.RLock] = {}
_ARCHIVE_LOCKS_GUARD = threading.Lock()


def _archive_lock(path: Path) -> threading.RLock:
    """One lock per archive file, shared by every FeedbackStore that targets it.

    Each submission builds its own store, so an instance lock would not stop two overlapping
    submissions from both reading the archive and each saving a copy without the other's report.
    """
    try:
        key = str(path.resolve())
    except OSError:
        key = str(path.absolute())
    key = os.path.normcase(key)
    with _ARCHIVE_LOCKS_GUARD:
        lock = _ARCHIVE_LOCKS.get(key)
        if lock is None:
            lock = _ARCHIVE_LOCKS[key] = threading.RLock()
        return lock


class FeedbackStore:
    """Thread-safe local JSON archive of tester feedback reports under ignored runtime storage."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(FEEDBACK_ROOT if root is None else root)
        self.path = self.root / "submissions.json"
        self._lock = _archive_lock(self.path)

    def _load(self) -> list[dict]:
        data = read_json(self.path)
        items = (data.get("items") or []) if isinstance(data, dict) else []
        return [dict(item) for item in items if isinstance(item, dict)]

    def _save(self, items: list[dict]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        write_json(self.path, {"version": FEEDBACK_VERSION, "items": items[-MAX_LOCAL_ENTRIES:]})

    def list(self, *, limit: int = 50) -> list[dict]:
        with self._lock:
            items = self._load()
        items.sort(key=lambda r: float(r.get("created_at") or 0.0), reverse=True)
        return items[:max(1, int(limit or 50))]

    def get(self, local_id: str) -> dict | None:
        lid = str(local_id or "").strip()
        if not lid:
            return None
        with self._lock:
            for item in self._load():
                if item.get("local_id") == lid or item.get("remote_id") == lid:
                    return deepcopy(item)
        return None

    def add(self, record: dict) -> dict:
        with self._lock:
            items = self._load()
            clean = deepcopy(record)
            items.append(clean)
            self._save(items)
            return deepcopy(clean)

    def update_delivery(
        self,
        local_id: str,
        *,
        delivery_status: str,
        remote_id: str | None = None,
        delivery_error: str = "",
        delivered_at: float | None = None,
    ) -> dict | None:
        with self._lock:
            items = self._load()
            for item in items:
                if item.get("local_id") == local_id:
                    item["delivery_status"] = delivery_status
                    if remote_id:
                        item["remote_id"] = str(remote_id)
                    item["delivery_error"] = sanitize_feedback_text(delivery_error, max_len=300)
                    if delivered_at is not None:
                        item["delivered_at"] = round(float(delivered_at), 3)
                    self._save(items)
                    return deepcopy(item)
        return None


def can_upload_to_gateway(
    config: dict | None,
    credential_store: CredentialStore | None = None,
) -> tuple[bool, str]:
    """Return (ready, reason) indicating whether Sponsored Tester Gateway feedback upload is configured."""
    cfg = config if isinstance(config, dict) else {}
    access_mode = str(cfg.get("access_mode") or "byos")
    api_cfg = normalize_api_config(cfg.get("api"))
    if access_mode != "sponsored":
        return False, "Not connected to a Tester / Sponsored Gateway."
    if not api_cfg.get("base_url"):
        return False, "Tester Gateway URL is not configured."
    try:
        cs = credential_store or CredentialStore()
        key = cs.load()
    except ChatError as err:
        return False, str(err)
    if not key:
        return False, "Tester API key is not saved."
    return True, "Connected to Tester Gateway (0 AI credit used)."


def format_markdown_report(record: dict, *, identity_terms=None, install_roots=None) -> str:
    """Format one feedback record as a clean, leak-free Markdown block safe to paste into DM or Discord.

    The player's character, realm and account names (from `local_identity_terms` unless given) are
    removed from the message and the attached context, so a draft or an older stored report copies
    as cleanly as a new submission.
    """
    rec = record if isinstance(record, dict) else {}
    terms = identity_terms if identity_terms is not None else local_identity_terms(install_roots)
    terms = tuple(terms or ())
    ref = rec.get("remote_id") or rec.get("local_id") or "local"
    cat = FEEDBACK_CATEGORY_LABELS.get(rec.get("category"), str(rec.get("category") or "Other"))
    area = FEATURE_AREA_LABELS.get(rec.get("feature_area"), str(rec.get("feature_area") or "General"))
    created = rec.get("created_at")
    stamp = (
        datetime.fromtimestamp(float(created)).strftime("%Y-%m-%d %H:%M")
        if isinstance(created, (int, float))
        else ""
    )
    lines = [
        f"### WoW Companion Tester Feedback (`{ref}`)",
        f"- **Category:** {cat}",
        f"- **Feature area:** {area}",
        f"- **Build:** v{rec.get('app_version') or app_version()} · mode={rec.get('ui_mode') or 'unknown'} · edition={rec.get('edition') or 'unknown'}",
    ]
    if stamp:
        lines.append(f"- **Time:** {stamp}")
    lines.extend([
        "",
        "**Feedback:**",
        sanitize_feedback_text(rec.get("message") or "", max_len=MAX_MESSAGE_CHARS, extra_redact_terms=terms),
    ])
    behavioral = rec.get("behavioral")
    if isinstance(behavioral, dict) and behavioral and terms:
        behavioral = sanitize_feedback_value(behavioral, extra_redact_terms=terms)
    if isinstance(behavioral, dict) and behavioral:
        lines.extend([
            "",
            "**Behavioral context (sanitized):**",
            "```json",
            json.dumps(sanitize_feedback_value(behavioral), indent=2, ensure_ascii=False),
            "```",
        ])
    return "\n".join(lines) + "\n"


def format_chat_confirmation(record: dict) -> str:
    """Produce a concise, transparent system/chat confirmation string for a feedback submission."""
    rec = record if isinstance(record, dict) else {}
    cat_label = FEEDBACK_CATEGORY_LABELS.get(rec.get("category"), "Feedback")
    area_label = FEATURE_AREA_LABELS.get(rec.get("feature_area"), "General")
    ctx_summary = summarize_behavioral_context(rec.get("behavioral"))
    status = rec.get("delivery_status")
    if status == "sent":
        ref = rec.get("remote_id") or rec.get("local_id")
        return (
            f"Feedback sent to the tester host (ref `{ref}`, 0 AI credit used) · "
            f"{cat_label} · {area_label}.\n"
            f"Attached sanitized tracking: {ctx_summary} (your character, realm and account names, paths and screenshots removed)."
        )
    if status == "failed":
        ref = rec.get("local_id")
        err = rec.get("delivery_error") or "gateway unreachable"
        return (
            f"Saved feedback locally (ref `{ref}`), but gateway upload failed ({err}). "
            f"Open ⚙ → Send feedback… (Recent Submissions) to retry sending or copy a clean report.\n"
            f"Attached sanitized tracking: {ctx_summary}."
        )
    ref = rec.get("local_id")
    return (
        f"Saved feedback locally (ref `{ref}`) · {cat_label} · {area_label} "
        f"(no Tester Gateway connected — open ⚙ → Send feedback… to copy a clean report).\n"
        f"Attached sanitized tracking: {ctx_summary}."
    )


def submit_feedback(
    message: str,
    *,
    category: str | None = None,
    feature_area: str | None = None,
    source: str = "dialog",
    include_behavioral: bool = True,
    include_recent_turns: bool | None = None,
    turn_count: int = 2,
    exclude_last_user_text: str = "",
    config: dict | None = None,
    session_meta: dict | None = None,
    narrative: dict | None = None,
    discoveries: DiscoveryStore | None = None,
    session_root: Path | str | None = None,
    config_path: Path | str | None = None,
    feedback_root: Path | str | None = None,
    credential_store: CredentialStore | None = None,
    ui_prefs: dict | None = None,
    gateway_balance: dict | None = None,
    observer_armed: bool = False,
    transport=None,
    now: float | None = None,
    identity_terms: tuple[str, ...] | list[str] | None = None,
    install_roots=None,
    omitted_voice_cards: int = 0,
) -> dict:
    """Sanitize, attach feature-aware behavioral tracking, persist locally, and upload to Gateway when configured."""
    ts_now = time.time() if now is None else float(now)
    nar_for_terms = narrative if isinstance(narrative, dict) else (
        session_meta.get("narrative") if isinstance(session_meta, dict) else None)
    terms = identity_terms
    if terms is None:
        terms = local_identity_terms(install_roots, narrative=nar_for_terms)
    clean_msg = sanitize_feedback_text(message, max_len=MAX_MESSAGE_CHARS, extra_redact_terms=tuple(terms or ()))
    if not clean_msg:
        raise ChatError("Enter a feedback message before sending.")

    resolved_area = infer_feature_area(clean_msg, requested=feature_area)
    resolved_cat = infer_category(clean_msg, requested=category)
    resolved_source = normalize_source(source)

    cfg = deepcopy(config) if isinstance(config, dict) else load_active_config(config_path or ACTIVE_CONFIG_PATH)
    simple = bool(cfg.get("simple_mode", False))
    adv = bool(cfg.get("advanced_mode", False))
    ui_mode = "simple" if simple else ("advanced" if adv else "beginner")
    nar = narrative if isinstance(narrative, dict) else (session_meta.get("narrative") if isinstance(session_meta, dict) else {})
    edition_code = str((nar or {}).get("edition") or cfg.get("edition") or "_forever_")
    edition_label = wtf.edition_label(edition_code)

    behavioral = {}
    if include_behavioral:
        behavioral = collect_behavioral_context(
            feature_area=resolved_area,
            category=resolved_cat,
            config=cfg,
            session_meta=session_meta,
            narrative=nar,
            discoveries=discoveries,
            session_root=session_root,
            config_path=config_path,
            credential_store=credential_store,
            ui_prefs=ui_prefs,
            gateway_balance=gateway_balance,
            observer_armed=observer_armed,
            include_recent_turns=include_recent_turns,
            turn_count=turn_count,
            exclude_last_user_text=exclude_last_user_text,
            now=ts_now,
            identity_terms=terms,
            omitted_voice_cards=omitted_voice_cards,
        )

    local_id = "fb_local_" + uuid.uuid4().hex[:10]
    ver = app_version()
    record = {
        "local_id": local_id,
        "remote_id": None,
        "created_at": round(ts_now, 3),
        "source": resolved_source,
        "category": resolved_cat,
        "feature_area": resolved_area,
        "message": clean_msg,
        "app_version": ver,
        "ui_mode": ui_mode,
        "edition": edition_label,
        "behavioral": behavioral,
        "delivery_status": "local_only",
        "delivery_error": "",
        "delivered_at": None,
    }

    store = FeedbackStore(feedback_root)
    saved = store.add(record)

    ready, _ = can_upload_to_gateway(cfg, credential_store=credential_store)
    if ready:
        cs = credential_store or CredentialStore()
        api_cfg = normalize_api_config(cfg.get("api"))
        wire_payload = {
            "source": resolved_source,
            "category": resolved_cat,
            "feature_area": resolved_area,
            "message": clean_msg,
            "app_version": ver,
            "ui_mode": ui_mode,
            "edition": edition_label,
            "behavioral": behavioral,
        }
        try:
            api_key = cs.load()
            if not api_key:
                raise APIError("Tester API key is unavailable.")
            resp = submit_gateway_feedback(
                api_cfg,
                api_key,
                wire_payload,
                access_mode=str(cfg.get("access_mode") or "sponsored"),
                transport=transport,
            )
            updated = store.update_delivery(
                local_id,
                delivery_status="sent",
                remote_id=resp.get("id"),
                delivery_error="",
                delivered_at=time.time() if now is None else ts_now,
            )
            if updated is not None:
                saved = updated
        except (APIError, ChatError, OSError) as err:
            updated = store.update_delivery(
                local_id,
                delivery_status="failed",
                delivery_error=str(err),
            )
            if updated is not None:
                saved = updated

    saved["behavioral_summary"] = summarize_behavioral_context(saved.get("behavioral"))
    saved["confirmation"] = format_chat_confirmation(saved)
    return saved


def retry_feedback_delivery(
    local_id: str,
    *,
    config: dict | None = None,
    config_path: Path | str | None = None,
    feedback_root: Path | str | None = None,
    credential_store: CredentialStore | None = None,
    transport=None,
) -> dict:
    """Explicitly retry sending one locally stored feedback item to the Sponsored Tester Gateway."""
    store = FeedbackStore(feedback_root)
    existing = store.get(local_id)
    if existing is None:
        raise ChatError("That feedback submission could not be found locally.")
    if existing.get("delivery_status") == "sent":
        return existing
    cfg = deepcopy(config) if isinstance(config, dict) else load_active_config(config_path or ACTIVE_CONFIG_PATH)
    ready, reason = can_upload_to_gateway(cfg, credential_store=credential_store)
    if not ready:
        raise ChatError(reason)
    cs = credential_store or CredentialStore()
    api_key = cs.load()
    if not api_key:
        raise ChatError("Tester API key is unavailable.")
    api_cfg = normalize_api_config(cfg.get("api"))
    wire_payload = {
        "source": existing.get("source") or "dialog",
        "category": existing.get("category") or "other",
        "feature_area": existing.get("feature_area") or "general",
        "message": existing.get("message") or "",
        "app_version": existing.get("app_version") or app_version(),
        "ui_mode": existing.get("ui_mode") or "",
        "edition": existing.get("edition") or "",
        "behavioral": existing.get("behavioral") or {},
    }
    try:
        resp = submit_gateway_feedback(
            api_cfg,
            api_key,
            wire_payload,
            access_mode=str(cfg.get("access_mode") or "sponsored"),
            transport=transport,
        )
        updated = store.update_delivery(
            existing["local_id"],
            delivery_status="sent",
            remote_id=resp.get("id"),
            delivery_error="",
            delivered_at=time.time(),
        )
        assert updated is not None
        updated["behavioral_summary"] = summarize_behavioral_context(updated.get("behavioral"))
        updated["confirmation"] = format_chat_confirmation(updated)
        return updated
    except (APIError, ChatError, OSError) as err:
        updated = store.update_delivery(
            existing["local_id"],
            delivery_status="failed",
            delivery_error=str(err),
        )
        raise ChatError(f"Feedback upload failed: {sanitize_feedback_text(str(err), max_len=240)}") from None
