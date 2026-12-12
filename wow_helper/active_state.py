"""Active Agentic Companion state, config presets, NarrativeState, DiscoveryStore, and calibration telemetry.

All runtime artifacts live under ignored `.runtime/active-sessions/`. No real character names,
paths, or credentials are emitted by summaries or telemetry review reports.
"""

from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
import uuid

from . import wtf
from .activities import FLAVORS, current_flavor
from .api_client import ACCESS_MODES, default_api_config, normalize_api_config
from .chat import CHAT_STATE, ChatError, ROOT, identifier, read_json, write_json
from .markdown_text import valid_http_url
from .quests import _age as snapshot_age, gray_level
from .runtime_paths import runtime_root

ACTIVE_ROOT = runtime_root() / "active-sessions"
ACTIVE_CONFIG_PATH = runtime_root() / "active-companion.json"

ACTIVE_MIN_WIDTH, ACTIVE_MIN_HEIGHT = 420, 620
ACTIVE_MINIMUM = (ACTIVE_MIN_WIDTH, ACTIVE_MIN_HEIGHT)
ACTIVE_DEFAULT_BOUNDS = {"x": 48, "y": 40, "width": 600, "height": 840}
SCOUTS_MIN_WIDTH, SCOUTS_MIN_HEIGHT = 300, 260
SCOUTS_MINIMUM = (SCOUTS_MIN_WIDTH, SCOUTS_MIN_HEIGHT)
SCOUTS_DEFAULT_SIZE = (400, 560)
SCOUT_MAX_LEVEL_ABOVE = 5
BEGINNER_SCOUT_SOFT_CAP = 10

# Authentic WoW quest-difficulty palette tuned for legibility on Classic obsidian and Modern Synth surfaces.
DIFFICULTY_COLORS = {
    "classic": {
        "gray": "#9a958b",
        "green": "#4cd964",
        "yellow": "#ffd100",
        "orange": "#ff8b38",
        "red": "#ff4d4d",
    },
    "modern": {
        "gray": "#8b95a5",
        "green": "#5ce07a",
        "yellow": "#ffe066",
        "orange": "#ffa057",
        "red": "#ff6b6b",
    },
}
COACH_MILESTONES = ("connect_wow", "start_observing", "ask_first_question", "use_smart_focus")
ADVANCED_MODE_REFUSAL = "That requires Advanced mode. Say 'turn on advanced mode' or enable it in Settings."
SIMPLE_THINKING_LEVELS = ("quick", "medium", "thinking")
SIMPLE_THINKING_LABELS = {
    "quick": "Quick",
    "medium": "Medium",
    "thinking": "Thinking",
}
SIMPLE_MODE_REFUSAL = "Simple chat mode is chat-only. Turn off Simple chat mode in Settings to use observing or scouts."

MAX_CONFIG_BYTES = 256_000
MAX_SESSION_BYTES = 4_000_000
MAX_TRACE_BYTES = 16_000_000
MAX_SESSION_FRAME_BYTES = 256_000_000  # 256 MB safety cap for full-session frame retention
MAX_RECENT_EVENTS = 20
MAX_DISCOVERIES = 100
MAX_DISMISSED_KEYS = 2000
MAX_PRIVACY_MASKS = 8
DEFAULT_CHAT_MASK = (0.0, 0.68, 0.36, 1.0)

ZONE_CATEGORIES = ("rares", "class_loot", "prep_keep", "quest_synergy", "dungeon_prep", "professions")
ALL_CATEGORIES = ZONE_CATEGORIES + ("local_nearby",)
NEARBY_RADIUS = 12.0
SCOUT_LOCAL_FALLOFF_RADIUS = 32.0
SCOUT_LOCAL_REVIVE_RADIUS = 22.0
SCOUT_FAR_FALLOFF_RADIUS = 45.0
SCOUT_FAR_REVIVE_RADIUS = 32.0
SCOUT_REVIVE_MAX_AGE_SEC = 3600.0
LOCAL_SCOUT_GRID = 20
WAYPOINT_MODES = ("wpin", "tomtom")
WAYPOINT_MODE_LABELS = {
    "wpin": "WoW Companion (/wpin)",
    "tomtom": "TomTom (/way)",
}

PRESETS = {
    "go_crazy": {
        "label": "Go Crazy (discovery)",
        "capture_interval_sec": 30,
        "diff_threshold": 0.015,
        "proactive_cooldown_sec": 60,
        "nearby_poll_interval_sec": 120,
        "max_concurrent_subagents": 3,
        "hourly_subagent_cap": 30,
        "ask_when_uncertain_cooldown_sec": 300,
        "auto_research_categories": list(ZONE_CATEGORIES),
        "local_micro_scout": True,
    },
    "balanced": {
        "label": "Balanced",
        "capture_interval_sec": 30,
        "diff_threshold": 0.03,
        "proactive_cooldown_sec": 180,
        "nearby_poll_interval_sec": 300,
        "max_concurrent_subagents": 1,
        "hourly_subagent_cap": 10,
        "ask_when_uncertain_cooldown_sec": 600,
        "auto_research_categories": ["rares", "class_loot", "prep_keep", "quest_synergy"],
        "local_micro_scout": False,
    },
    "quiet": {
        "label": "Quiet (ask-only)",
        "capture_interval_sec": 0,
        "diff_threshold": 0.05,
        "proactive_cooldown_sec": 0,
        "nearby_poll_interval_sec": 0,
        "max_concurrent_subagents": 1,
        "hourly_subagent_cap": 10,
        "ask_when_uncertain_cooldown_sec": 0,
        "auto_research_categories": [],
        "local_micro_scout": False,
    },
}


def default_active_config():
    return {
        "version": 1,
        "access_mode": "byos",
        "provider": "claude",
        "model": "sonnet",
        "kickoff_model": "sonnet",
        "kickoff_effort": "low",
        "vision_model": "sonnet",
        "vision_effort": "low",
        "main_effort": "medium",
        "subagent_model": "sonnet",
        "subagent_effort": "low",
        "api": default_api_config("gateway"),
        "simple_mode": False,
        "simple_thinking": "medium",
        "advanced_mode": False,
        "show_tooltips": True,
        "coach_completed": [],
        "preset": "balanced",
        "edition": "_forever_",
        "waypoint_mode": "wpin",
        "frame_retention": "full_session",
        "max_session_frame_bytes": MAX_SESSION_FRAME_BYTES,
        "combat_log_enabled": False,
        "topmost": True,
        "bounds": dict(ACTIVE_DEFAULT_BOUNDS),
        "scouts_detached": False,
        "scouts_bounds": None,
        "scouts_hide_red": True,
        "agent_workspace_dir": "",
        "scout_memory_auto_save": True,
        "snap_on_send": False,
        "live_voice_mic_device": None,
        "live_voice_bleed_guard": False,
        "live_voice_model": "base.en",
        "privacy_masks": [list(DEFAULT_CHAT_MASK)],
        "active_session_id": None,
        "last_kickoff_at": 0.0,
        "overrides": {},
    }


def _valid_mask(raw):
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    x1, x2 = max(0.0, min(1.0, x1)), max(0.0, min(1.0, x2))
    y1, y2 = max(0.0, min(1.0, y1)), max(0.0, min(1.0, y2))
    if x2 - x1 < 0.01 or y2 - y1 < 0.01:
        return None
    return [round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)]


def normalize_active_config(raw):
    if raw is None:
        return default_active_config()
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ChatError("Active companion config is damaged or unsupported. Existing files are kept.")
    cfg = default_active_config()
    # Legacy v1 configs predating Beginner Mode migrate directly to Advanced Mode
    # so existing users preserve their saved preset, overrides, masks, and bounds.
    legacy_v1 = "advanced_mode" not in raw
    if legacy_v1:
        cfg["advanced_mode"] = True
        cfg["preset"] = "go_crazy"
    elif type(raw.get("advanced_mode")) is bool:
        cfg["advanced_mode"] = raw["advanced_mode"]
    if type(raw.get("simple_mode")) is bool:
        cfg["simple_mode"] = raw["simple_mode"]
    if raw.get("simple_thinking") in SIMPLE_THINKING_LEVELS:
        cfg["simple_thinking"] = raw["simple_thinking"]
    if type(raw.get("show_tooltips")) is bool:
        cfg["show_tooltips"] = raw["show_tooltips"]
    completed = raw.get("coach_completed")
    if isinstance(completed, list):
        seen = []
        for item in completed:
            if isinstance(item, str) and item in COACH_MILESTONES and item not in seen:
                seen.append(item)
        cfg["coach_completed"] = seen
    if raw.get("access_mode") in ACCESS_MODES:
        cfg["access_mode"] = raw["access_mode"]
    if raw.get("provider") in ("claude", "codex", "agy", "api"):
        cfg["provider"] = raw["provider"]
    cfg["api"] = normalize_api_config(raw.get("api"))
    for key in ("model", "kickoff_model", "vision_model", "subagent_model"):
        if isinstance(raw.get(key), str) and len(raw[key]) <= 80:
            cfg[key] = raw[key]
    for key in ("kickoff_effort", "vision_effort", "main_effort", "subagent_effort"):
        if raw.get(key) in ("", "low", "medium", "high"):
            cfg[key] = raw[key]
    if raw.get("preset") in PRESETS:
        cfg["preset"] = raw["preset"]
    flavor = current_flavor(raw.get("edition"))
    if flavor in FLAVORS.values():
        cfg["edition"] = flavor
    if raw.get("waypoint_mode") in WAYPOINT_MODES:
        cfg["waypoint_mode"] = raw["waypoint_mode"]
    if raw.get("frame_retention") in ("full_session", "ring_5", "ephemeral"):
        cfg["frame_retention"] = raw["frame_retention"]
    if type(raw.get("max_session_frame_bytes")) is int and 1_000_000 <= raw["max_session_frame_bytes"] <= 2_000_000_000:
        cfg["max_session_frame_bytes"] = raw["max_session_frame_bytes"]
    for key in ("combat_log_enabled", "topmost", "scouts_detached", "scouts_hide_red", "scout_memory_auto_save", "snap_on_send", "live_voice_bleed_guard"):
        if type(raw.get(key)) is bool:
            cfg[key] = raw[key]
    mic_dev = raw.get("live_voice_mic_device")
    if mic_dev is None or (type(mic_dev) is int and 0 <= mic_dev <= 256):
        cfg["live_voice_mic_device"] = mic_dev
    elif isinstance(mic_dev, str) and 0 < len(mic_dev.strip()) <= 160:
        cfg["live_voice_mic_device"] = mic_dev.strip()
    # Spike S2 Go/No-Go: live voice offers base.en only.
    cfg["live_voice_model"] = "base.en"
    ws_dir = raw.get("agent_workspace_dir")
    if isinstance(ws_dir, str) and len(ws_dir.strip()) <= 400:
        cfg["agent_workspace_dir"] = ws_dir.strip()
    bounds = raw.get("bounds")
    if isinstance(bounds, dict) and all(type(bounds.get(k)) is int for k in ("x", "y", "width", "height")):
        cfg["bounds"] = {k: bounds[k] for k in ("x", "y", "width", "height")}
    sbounds = raw.get("scouts_bounds")
    if isinstance(sbounds, dict) and all(type(sbounds.get(k)) is int for k in ("x", "y", "width", "height")):
        cfg["scouts_bounds"] = {k: sbounds[k] for k in ("x", "y", "width", "height")}
    masks = raw.get("privacy_masks")
    if isinstance(masks, list):
        valid = [_valid_mask(m) for m in masks[:MAX_PRIVACY_MASKS]]
        cfg["privacy_masks"] = [m for m in valid if m is not None] or [list(DEFAULT_CHAT_MASK)]
    sid = raw.get("active_session_id")
    if isinstance(sid, str):
        try:
            cfg["active_session_id"] = identifier(sid)
        except ChatError:
            pass
    ko_at = raw.get("last_kickoff_at")
    if isinstance(ko_at, (int, float)) and not isinstance(ko_at, bool) and 0.0 <= float(ko_at) <= 1e12:
        cfg["last_kickoff_at"] = float(ko_at)
    if isinstance(raw.get("overrides"), dict):
        cfg["overrides"] = deepcopy(raw["overrides"])
    return cfg


def effective_preset_key(config):
    """Return the active preset key, enforcing Balanced non-destructively in Beginner Mode."""
    if not isinstance(config, dict) or not config.get("advanced_mode", False):
        return "balanced"
    key = config.get("preset", "go_crazy")
    return key if key in PRESETS else "go_crazy"


def effective_preset(config):
    """Return merged tuning parameters for the active preset plus validated overrides.

    In Beginner Mode (`advanced_mode=False`), always runs Balanced without mutating
    the player's saved Advanced preset or custom overrides.
    """
    if not isinstance(config, dict) or not config.get("advanced_mode", False):
        return deepcopy(PRESETS["balanced"])
    base = deepcopy(PRESETS.get(config.get("preset", "go_crazy"), PRESETS["go_crazy"]))
    overrides = config.get("overrides") if isinstance(config.get("overrides"), dict) else {}
    for key in ("capture_interval_sec", "proactive_cooldown_sec", "nearby_poll_interval_sec",
                "max_concurrent_subagents", "hourly_subagent_cap", "ask_when_uncertain_cooldown_sec"):
        val = overrides.get(key)
        if type(val) is int and 0 <= val <= 86_400:
            base[key] = val
    if type(overrides.get("diff_threshold")) in (int, float) and 0.0 <= overrides["diff_threshold"] <= 1.0:
        base["diff_threshold"] = float(overrides["diff_threshold"])
    cats = overrides.get("auto_research_categories")
    if isinstance(cats, list):
        base["auto_research_categories"] = [c for c in cats if c in ALL_CATEGORIES]
    # Enforce hard safety bounds even in Go Crazy mode.
    if base["capture_interval_sec"] > 0:
        base["capture_interval_sec"] = max(15, base["capture_interval_sec"])
    base["max_concurrent_subagents"] = max(1, min(5, base["max_concurrent_subagents"]))
    base["hourly_subagent_cap"] = max(0, min(60, base["hourly_subagent_cap"]))
    return base


def load_active_config(path=ACTIVE_CONFIG_PATH):
    path = Path(path)
    if not path.exists():
        return default_active_config()
    try:
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise ChatError("Active companion config exceeds size limit.")
        data = json.loads(path.read_text(encoding="utf-8"))
    except ChatError:
        raise
    except (OSError, ValueError):
        raise ChatError("Active companion config could not be read. Existing files are kept.") from None
    return normalize_active_config(data)


def save_active_config(config, path=ACTIVE_CONFIG_PATH):
    clean = normalize_active_config(config)
    write_json(Path(path), clean)
    return clean


def default_narrative_state(edition="_forever_"):
    return {
        "edition": edition,
        "edition_label": wtf.edition_label(edition),
        "character": {
            "level": None,
            "player_class": None,
            "role": None,
            "zone": None,
            "subzone": None,
            "coords": None,
            "source": "unknown",
            "updated_at": None,
        },
        "snapshot": {
            "available": False,
            "snapshot_at": None,
            "age_seconds": None,
            "quest_count": 0,
            "top_quest": None,
            "gold": None,
            "bags_free": None,
            "bags_total": None,
            "rested_percent": None,
            "durability_warning": None,
        },
        "activity": {
            "screen_type": "unknown",
            "summary": "Waiting to observe your game session.",
            "visible_quests": [],
            "confidence": "low",
            "low_confidence_streak": 0,
            "updated_at": None,
        },
        "recent_events": [],
        "open_question": None,
        "last_question_at": 0.0,
        "last_proactive_at": 0.0,
    }


class NarrativeState:
    """Provenance-aware rolling model of what the player is doing right now."""

    def __init__(self, data=None, *, edition="_forever_"):
        self.data = deepcopy(default_narrative_state(edition))
        if isinstance(data, dict):
            for section in ("edition", "edition_label", "last_question_at", "last_proactive_at", "open_question"):
                if section in data:
                    self.data[section] = deepcopy(data[section])
            for section in ("character", "snapshot", "activity"):
                if isinstance(data.get(section), dict):
                    self.data[section].update(deepcopy(data[section]))
            if isinstance(data.get("recent_events"), list):
                self.data["recent_events"] = deepcopy(data["recent_events"][-MAX_RECENT_EVENTS:])

    def to_dict(self):
        return deepcopy(self.data)

    def _record_event(self, kind, detail, *, now=None):
        entry = {"at": time.time() if now is None else now, "kind": kind, "detail": str(detail)[:240]}
        events = self.data["recent_events"]
        events.append(entry)
        if len(events) > MAX_RECENT_EVENTS:
            del events[:-MAX_RECENT_EVENTS]
        return entry

    def set_edition(self, flavor):
        if flavor in FLAVORS.values():
            self.data["edition"] = flavor
            self.data["edition_label"] = wtf.edition_label(flavor)

    def merge_snapshot(self, quest_report, char_report, *, player_coords=None, now=None):
        """Merge verified SavedVariables facts without letting vision guesses overwrite them."""
        now = time.time() if now is None else now
        transitions = []
        char = self.data["character"]
        snap = self.data["snapshot"]

        qdata = quest_report.get("data") if isinstance(quest_report, dict) else None
        cdata = char_report.get("data") if isinstance(char_report, dict) else None
        if not isinstance(qdata, dict) and not isinstance(cdata, dict):
            return transitions

        snap["available"] = True
        snap["snapshot_at"] = (
            (quest_report or {}).get("snapshot_at")
            or (char_report or {}).get("snapshot_at")
            or now
        )
        zone_changed = False
        if isinstance(qdata, dict):
            snap["age_seconds"] = qdata.get("age_seconds", 0)
            plan = qdata.get("plan") or []
            snap["quest_count"] = len(plan)
            snap["top_quest"] = plan[0]["title"] if plan else None
            player = qdata.get("player") or {}
            old_level = char.get("level")
            old_zone = char.get("zone")
            if player.get("level") is not None:
                char["level"] = player["level"]
                if old_level is not None and player["level"] > old_level:
                    transitions.append(self._record_event("level_up", f"Reached level {player['level']}", now=now))
            if player.get("class"):
                char["player_class"] = str(player["class"]).title()
            if player.get("zone"):
                char["zone"] = player["zone"]
                if old_zone and old_zone.casefold() != player["zone"].casefold():
                    zone_changed = True
                    transitions.append(self._record_event("zone_changed", f"Entered {player['zone']}", now=now))
            if player.get("subzone"):
                char["subzone"] = player["subzone"]
            char["source"] = "snapshot"
            char["updated_at"] = now

        clean_coords = sanitize_coords({"coords": player_coords}) if isinstance(player_coords, dict) else None
        if clean_coords:
            char["coords"] = {**clean_coords, "updated_at": now}
        elif zone_changed:
            char["coords"] = None

        if isinstance(cdata, dict):
            if snap["age_seconds"] is None:
                snap["age_seconds"] = cdata.get("age_seconds", 0)
            snap["gold"] = cdata.get("gold")
            bags = cdata.get("bags") if isinstance(cdata.get("bags"), dict) else {}
            snap["bags_free"] = bags.get("free")
            snap["bags_total"] = bags.get("total")
            snap["rested_percent"] = cdata.get("rested_percent_of_level")
            lowest = cdata.get("lowest_durability") if isinstance(cdata.get("lowest_durability"), dict) else {}
            pct = lowest.get("percent")
            slot = str(lowest.get("slot") or "").title()
            if pct == 0:
                snap["durability_warning"] = f"Broken {slot}"
            elif pct is not None and pct < 35:
                snap["durability_warning"] = f"Low durability: {slot} {pct}%"
            else:
                snap["durability_warning"] = None
        return transitions

    def merge_vision(self, delta, *, now=None):
        """Merge a 30s visual observation while preserving higher-provenance snapshot/player facts."""
        now = time.time() if now is None else now
        transitions = []
        if not isinstance(delta, dict):
            return transitions

        char = self.data["character"]
        snap = self.data["snapshot"]
        act = self.data["activity"]

        screen_type = str(delta.get("screen_type") or "unknown").strip().lower()
        prev_screen = act.get("screen_type")
        summary = str(delta.get("activity_summary") or "").strip()[:300]
        confidence = str(delta.get("confidence") or "low").strip().lower()
        if confidence not in ("high", "medium", "low"):
            confidence = "low"

        act["screen_type"] = screen_type
        if summary:
            act["summary"] = summary
        if isinstance(delta.get("visible_quests_or_targets"), list):
            act["visible_quests"] = [str(x)[:120] for x in delta["visible_quests_or_targets"][:8] if str(x).strip()]
        act["confidence"] = confidence
        act["low_confidence_streak"] = (act.get("low_confidence_streak", 0) + 1) if confidence == "low" else 0
        act["updated_at"] = now

        if screen_type == "dungeon" and prev_screen != "dungeon":
            transitions.append(self._record_event("dungeon_entered", summary or "Entered a dungeon", now=now))
        elif screen_type == "dead" and prev_screen != "dead":
            transitions.append(self._record_event("death_detected", summary or "Character died / corpse run", now=now))

        # Track subzone silently without triggering parent-zone transitions or scout storms.
        subzone_hint = str(delta.get("subzone_hint") or "").strip()[:80]
        if subzone_hint and confidence in ("high", "medium"):
            char["subzone"] = subzone_hint

        # Vision may update parent zone whenever legible with medium/high confidence,
        # but must not ping-pong a verified parent zone against a subzone name.
        zone_changed = False
        zone_hint = str(delta.get("zone_hint") or "").strip()[:80]
        if zone_hint and confidence in ("high", "medium"):
            old_zone = char.get("zone")
            cur_subzone = (char.get("subzone") or "").strip()
            is_known_subzone = bool(old_zone and cur_subzone and zone_hint.casefold() == cur_subzone.casefold() and old_zone.casefold() != cur_subzone.casefold())
            if not is_known_subzone and (not old_zone or old_zone.casefold() != zone_hint.casefold()):
                char["zone"] = zone_hint
                if char.get("source") == "unknown":
                    char["source"] = "vision"
                char["updated_at"] = now
                zone_changed = True
                transitions.append(self._record_event("zone_changed", f"Moved to {zone_hint}", now=now))

        # Live player coordinates read from on-screen coordinate display (e.g. TomTom / minimap).
        vis_coords = sanitize_coords({
            "coord_x": delta.get("player_coord_x"),
            "coord_y": delta.get("player_coord_y"),
        })
        if vis_coords and confidence in ("high", "medium"):
            char["coords"] = {**vis_coords, "updated_at": now}
        elif zone_changed or screen_type == "dungeon":
            char["coords"] = None

        # Only fill level/class from vision when verified snapshot/player facts are missing or stale (>15 min).
        snap_fresh = bool(snap.get("available") and snap.get("snapshot_at") and (now - snap["snapshot_at"]) < 900)
        hints = delta.get("character_hints") if isinstance(delta.get("character_hints"), dict) else {}
        if not snap_fresh or char.get("level") is None:
            lvl = hints.get("level")
            if type(lvl) is int and 1 <= lvl <= 100:
                old_level = char.get("level")
                char["level"] = lvl
                if char.get("source") == "unknown":
                    char["source"] = "vision"
                char["updated_at"] = now
                if old_level is not None and lvl > old_level:
                    transitions.append(self._record_event("level_up", f"Reached level {lvl} (observed)", now=now))
        if not char.get("player_class") and isinstance(hints.get("player_class"), str) and hints["player_class"].strip():
            char["player_class"] = hints["player_class"].strip().title()[:40]
            if char.get("source") == "unknown":
                char["source"] = "vision"
        if not char.get("role") and isinstance(hints.get("role"), str) and hints["role"].strip():
            char["role"] = hints["role"].strip().lower()[:30]

        if act["low_confidence_streak"] >= 2 and delta.get("needs_clarification"):
            transitions.append(self._record_event("low_confidence", str(delta["needs_clarification"])[:200], now=now))
        return transitions

    def merge_player_note(self, text, *, role=None, zone=None, now=None):
        now = time.time() if now is None else now
        char = self.data["character"]
        if role:
            char["role"] = str(role).strip().lower()[:30]
        if zone:
            char["zone"] = str(zone).strip()[:80]
        if text:
            self.data["activity"]["low_confidence_streak"] = 0
            self.data["open_question"] = None
            return self._record_event("player_context", str(text).strip()[:200], now=now)
        return None

    def context_ribbon_text(self, *, now=None):
        now = time.time() if now is None else now
        parts = [self.data["edition_label"]]
        char = self.data["character"]
        who_bits = []
        if char.get("level") is not None:
            who_bits.append(f"Lvl {char['level']}")
        if char.get("player_class"):
            who_bits.append(char["player_class"])
        if char.get("role"):
            who_bits.append(f"({char['role']})")
        if who_bits:
            parts.append(" ".join(who_bits))
        if char.get("zone"):
            c = char.get("coords")
            if isinstance(c, dict) and c.get("x") is not None and c.get("y") is not None:
                parts.append(f"{char['zone']} ({c['x']:.1f}, {c['y']:.1f})")
            else:
                parts.append(char["zone"])
        snap = self.data["snapshot"]
        if snap.get("available") and snap.get("snapshot_at"):
            age = max(0, int(now - snap["snapshot_at"]))
            parts.append(f"Snapshot {snapshot_age(age)}")
        elif not who_bits and not char.get("zone"):
            parts.append("No snapshot yet")
        if snap.get("bags_free") is not None and snap.get("bags_total"):
            warn = "⚠ " if snap["bags_free"] <= 2 else ""
            parts.append(f"{warn}Bags {snap['bags_free']}/{snap['bags_total']}")
        if snap.get("durability_warning"):
            parts.append(f"⚠ {snap['durability_warning']}")
        return " · ".join(parts)

    def prompt_summary(self):
        """Compact JSON-safe summary passed to vision, kickoff, and main turns."""
        return {
            "edition": self.data["edition_label"],
            "character": deepcopy(self.data["character"]),
            "snapshot": deepcopy(self.data["snapshot"]),
            "activity": deepcopy(self.data["activity"]),
            "recent_events": deepcopy(self.data["recent_events"][-6:]),
        }


_URL_ENTITY_RE = re.compile(r"(?:^|[/?&])(npc|quest|item|object|spell)[=/](\d+)(?:[^0-9]|$)", re.IGNORECASE)
_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "from", "your", "you", "level", "lvl", "rare", "drop", "drops",
    "possible", "chance", "quest", "chain", "start", "starts", "watch", "check", "near", "before",
    "into", "classic", "forever", "can", "that", "this", "about", "while", "one", "part", "more",
    "now", "when", "ends", "leads", "which", "only", "also", "then", "out", "area", "spawn", "note",
    "consider", "plan", "keep", "eye", "finish", "learn", "teach", "teaches", "save", "bring",
    "make", "makes", "small", "bag", "bags", "slot", "class", "paladin", "warrior", "mage", "priest",
    "rogue", "hunter", "warlock", "druid", "shaman", "new", "around", "toward", "there", "here",
    "where", "standing", "next", "door", "unlocks", "opens", "listed", "plus", "very", "good",
})


def _normalize_slug(text):
    tokens = re.findall(r"[a-z0-9]+", str(text or "").casefold())
    return " ".join(tokens)[:80]


def extract_entity_keys(sources, subject=""):
    """Extract canonical Wowhead/Wiki entity IDs and normalized subject keys for semantic dedupe."""
    keys = set()
    for url in sources or ():
        match = _URL_ENTITY_RE.search(str(url))
        if match:
            keys.add(f"entity:{match.group(1).lower()}={match.group(2)}")
    slug = _normalize_slug(subject)
    if len(slug) >= 3:
        keys.add(f"subj:{slug}")
    return sorted(keys)


def _title_tokens(text):
    tokens = set()
    for raw in re.findall(r"[a-z0-9]+", str(text or "").casefold()):
        if raw.isdigit():
            tokens.add(raw)
        elif len(raw) >= 3 and raw not in _STOP_WORDS:
            tokens.add(raw)
    return tokens


def _titles_overlap(title_a, title_b):
    """Detect near-duplicate scout paraphrases of the same find within a category."""
    a, b = _title_tokens(title_a), _title_tokens(title_b)
    if len(a) < 2 or len(b) < 2:
        return False
    shared = a & b
    if len(shared) < 2:
        return False
    union_len = len(a | b)
    if union_len and (len(shared) / union_len) >= 0.55:
        return True
    min_len = min(len(a), len(b))
    return len(shared) >= 3 and min_len > 0 and (len(shared) / min_len) >= 0.60


_TEXT_COORD_RE = re.compile(r"(?:^|[\s(@~])(\d{1,2}(?:\.\d)?)\s*,\s*(\d{1,2}(?:\.\d)?)(?=$|[\s).,;:])")


def _extract_coords_from_text(*texts):
    for text in texts:
        if not text:
            continue
        match = _TEXT_COORD_RE.search(str(text))
        if not match:
            continue
        x, y = float(match.group(1)), float(match.group(2))
        if 1.0 <= x <= 99.0 and 1.0 <= y <= 99.0:
            return {"x": round(x, 1), "y": round(y, 1)}
    return None


def sanitize_coords(raw):
    """Validate optional 0..100 WoW map coordinates from structured coords dict, coord_x/coord_y, or clear text pairs."""
    if not isinstance(raw, dict):
        return None
    has_explicit = isinstance(raw.get("coords"), dict) or raw.get("coord_x") is not None or raw.get("coord_y") is not None
    if has_explicit:
        coords = raw.get("coords")
        if isinstance(coords, dict):
            rx, ry = coords.get("x"), coords.get("y")
        else:
            rx, ry = raw.get("coord_x"), raw.get("coord_y")
        if rx is None or ry is None or isinstance(rx, bool) or isinstance(ry, bool):
            return None
        try:
            x, y = float(rx), float(ry)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        if not (0.0 <= x <= 100.0 and 0.0 <= y <= 100.0):
            return None
        return {"x": round(x, 1), "y": round(y, 1)}
    return _extract_coords_from_text(raw.get("location_hint"), raw.get("why_for_you"))


_COMPASS_POINTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _zone_matches(item_zone, player_zone):
    iz = str(item_zone or "").strip().casefold()
    pz = str(player_zone or "").strip().casefold()
    if not iz or not pz:
        return False
    if iz == pz:
        return True
    # Match multi-zone annotations like "Zone A / Zone B" or "Zone A (Subarea)".
    segments = [seg.strip() for seg in re.split(r"[/→(,)]", iz) if seg.strip()]
    return pz in segments


def _signed_coord_delta(value):
    v = round(float(value), 1)
    if abs(v) < 0.05:
        return "0"
    return f"+{v:.1f}" if v > 0 else f"{v:.1f}"


def discovery_proximity(item, player_zone, player_coords, *, radius=NEARBY_RADIUS):
    """Return +/- x/y coordinate delta, compass bearing, and nearby flag for a same-zone mappable discovery."""
    if not isinstance(item, dict) or not isinstance(player_coords, dict):
        return None
    pcoords = sanitize_coords({"coords": player_coords})
    icoords = sanitize_coords(item)
    if not pcoords or not icoords:
        return None
    if not _zone_matches(item.get("zone"), player_zone):
        return None
    dx = round(icoords["x"] - pcoords["x"], 1)
    dy = round(icoords["y"] - pcoords["y"], 1)
    dist = math.hypot(dx, dy)
    delta_txt = f"x {_signed_coord_delta(dx)}, y {_signed_coord_delta(dy)}"
    if dist < 1.5:
        bearing = "here"
        badge = f"NEARBY · right here ({delta_txt})"
    else:
        # WoW map coordinates grow eastward (+x) and southward (+y).
        deg = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
        bearing = _COMPASS_POINTS[int((deg + 22.5) // 45.0) % 8]
        badge = f"NEARBY · {delta_txt} ({bearing})" if dist <= radius else f"{delta_txt} ({bearing})"
    return {
        "dx": dx,
        "dy": dy,
        "delta": delta_txt,
        "distance": round(dist, 1),
        "bearing": bearing,
        "nearby": dist <= radius,
        "badge": badge,
    }


def _clean_waypoint_text(text, *, max_len=48):
    cleaned = re.sub(r"[\r\n\t;|]+", " ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len].strip()


def _clean_single_zone(zone):
    text = _clean_waypoint_text(zone, max_len=40)
    if not text or any(ch in text for ch in ("/", "→", "(", ")", ",")):
        return ""
    return text


def format_waypoint_command(items, *, mode="wpin", current_zone=None):
    """Format one or more discoveries with verified coords into a pasteable /wpin or TomTom /way command."""
    mode = mode if mode in WAYPOINT_MODES else "wpin"
    if isinstance(items, dict):
        items = [items]
    cur_z = _clean_single_zone(current_zone)
    entries = []
    for item in items or ():
        if not isinstance(item, dict):
            continue
        coords = sanitize_coords(item)
        if not coords:
            continue
        x, y = coords["x"], coords["y"]
        label = _clean_waypoint_text(item.get("subject") or item.get("title") or "Companion Pin")
        zone = _clean_single_zone(item.get("zone"))
        entries.append((zone, x, y, label))
    if not entries:
        return None
    if mode == "tomtom":
        lines = []
        for zone, x, y, label in entries:
            prefix = f"{zone} " if zone else ""
            lines.append(f"/way {prefix}{x:.1f} {y:.1f} {label}".strip())
        return "\n".join(lines)
    # Default WoWCompanion /wpin mode: single chat-pasteable line (semicolon-separated for batches).
    segments = []
    for zone, x, y, label in entries:
        include_zone = bool(zone and (not cur_z or zone.casefold() != cur_z.casefold()))
        prefix = f"{zone} " if include_zone else ""
        segments.append(f"{prefix}{x:.1f} {y:.1f} {label}".strip())
    return "/wpin " + " ; ".join(segments)


_TITLE_LEVEL_RE = re.compile(
    r"(?<!\bfor\s)(?<!\bat\s)(?<!\byour\s)(?<!\bfrom\s)\b(?:levels?|lvl|lv)\.?\s*(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\b",
    re.IGNORECASE,
)
_BODY_TARGET_LEVEL_RE = re.compile(
    r"(?<!\bfor\s)(?<!\bat\s)(?<!\byour\s)(?<!\bfrom\s)\b(?:levels?|lvl|lv)\.?\s*(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\s+"
    r"(?:rare|elite|mob|boss|quest|chain|dungeon|spawn|npc|weapon|item|creature|enemy)\b",
    re.IGNORECASE,
)


def _valid_level(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        lvl = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return lvl if 1 <= lvl <= 100 else None


def _extract_target_level_from_text(title="", subject="", why=""):
    for text in (title, subject):
        if not text:
            continue
        match = _TITLE_LEVEL_RE.search(str(text))
        if match:
            lvl = _valid_level(match.group(1))
            if lvl is not None:
                return lvl
    if why:
        match = _BODY_TARGET_LEVEL_RE.search(str(why))
        if match:
            return _valid_level(match.group(1))
    return None


def sanitize_target_level(raw):
    """Return canonical integer target level (1..100) from structured target_level or safe title phrasing."""
    if not isinstance(raw, dict):
        return None
    if "target_level" in raw and raw.get("target_level") is not None:
        return _valid_level(raw.get("target_level"))
    if "level" in raw and raw.get("level") is not None:
        return _valid_level(raw.get("level"))
    return _extract_target_level_from_text(
        raw.get("title", ""), raw.get("subject", ""), raw.get("why_for_you", ""),
    )


def difficulty_color(tier, *, modern=False):
    """Return WoW quest-log difficulty hex color for a tier, or None for unknown."""
    table = DIFFICULTY_COLORS["modern" if modern else "classic"]
    return table.get(str(tier or "").lower())


def discovery_difficulty(item, player_level):
    """Classify a discovery using WoW's quest/target difficulty tiers relative to the player's level."""
    target = sanitize_target_level(item)
    plevel = _valid_level(player_level)
    if target is None or plevel is None:
        return {
            "level": target,
            "tier": "unknown",
            "delta": None,
            "badge": f"Lv {target}" if target is not None else "",
            "label": "Any level" if target is None else f"Level {target}",
            "tooltip": f"Level {target}" if target is not None else "",
            "out_of_range": False,
            "sort_rank": 3,
        }
    delta = target - plevel
    if target >= plevel + 5:
        tier, label, out_of_range, sort_rank = "red", "Too high", True, 5
    elif target >= plevel + 3:
        tier, label, out_of_range, sort_rank = "orange", "Tough", False, 2
    elif target >= plevel - 2:
        tier, label, out_of_range, sort_rank = "yellow", "On-level", False, 0
    elif target > gray_level(plevel):
        tier, label, out_of_range, sort_rank = "green", "Easy", False, 1
    else:
        tier, label, out_of_range, sort_rank = "gray", "Trivial", False, 4
    sign = f"+{delta}" if delta > 0 else str(delta)
    return {
        "level": target,
        "tier": tier,
        "delta": delta,
        "badge": f"Lv {target}",
        "label": label,
        "tooltip": f"Level {target} ({label}, {sign} vs your Lvl {plevel})",
        "out_of_range": out_of_range,
        "sort_rank": sort_rank,
    }


def is_discovery_in_level_range(item, player_level, *, max_above=SCOUT_MAX_LEVEL_ABOVE):
    """Reject wildly over-level incoming scouts (> max_above levels above player) before saving."""
    plevel = _valid_level(player_level)
    target = sanitize_target_level(item)
    if plevel is None or target is None:
        return True
    return (target - plevel) <= int(max_above)


def discovery_falloff_reason(
    item,
    *,
    player_zone=None,
    player_coords=None,
    player_level=None,
    local_radius=SCOUT_LOCAL_FALLOFF_RADIUS,
    far_radius=SCOUT_FAR_FALLOFF_RADIUS,
):
    """Return why an unpinned scout should automatically fall off, or None if still relevant.

    Pinned (starred) discoveries never fall off automatically.
    """
    if not isinstance(item, dict) or item.get("pinned"):
        return None
    pzone = str(player_zone or "").strip()
    izone = str(item.get("zone") or "").strip()
    if pzone and izone and not _zone_matches(izone, pzone):
        return "zone_changed"
    pcoords = sanitize_coords({"coords": player_coords}) if isinstance(player_coords, dict) else None
    icoords = sanitize_coords(item)
    if pcoords and icoords and (not izone or not pzone or _zone_matches(izone, pzone)):
        dist = math.hypot(icoords["x"] - pcoords["x"], icoords["y"] - pcoords["y"])
        limit = float(local_radius if item.get("category") == "local_nearby" else far_radius)
        if dist > limit:
            return "out_of_range"
    plevel = _valid_level(player_level)
    target = sanitize_target_level(item)
    if plevel is not None and target is not None and target <= gray_level(plevel):
        return "trivial_level"
    return None


def discovery_can_revive(
    item,
    *,
    player_zone=None,
    player_coords=None,
    player_level=None,
    now=None,
    local_radius=SCOUT_LOCAL_REVIVE_RADIUS,
    far_radius=SCOUT_FAR_REVIVE_RADIUS,
    max_age_sec=SCOUT_REVIVE_MAX_AGE_SEC,
):
    """Return True if a location-expired scout can quietly re-surface on return (with hysteresis)."""
    if not isinstance(item, dict) or item.get("status") != "expired":
        return False
    if item.get("expired_reason") not in ("zone_changed", "out_of_range"):
        return False
    ts_now = time.time() if now is None else float(now)
    created = float(item.get("created_at") or 0.0)
    if created > 0.0 and (ts_now - created) > float(max_age_sec):
        return False
    pzone = str(player_zone or "").strip()
    izone = str(item.get("zone") or "").strip()
    if izone and (not pzone or not _zone_matches(izone, pzone)):
        return False
    plevel = _valid_level(player_level)
    target = sanitize_target_level(item)
    if plevel is not None and target is not None:
        if target <= gray_level(plevel) or (target - plevel) > SCOUT_MAX_LEVEL_ABOVE:
            return False
    pcoords = sanitize_coords({"coords": player_coords}) if isinstance(player_coords, dict) else None
    icoords = sanitize_coords(item)
    if pcoords and icoords:
        dist = math.hypot(icoords["x"] - pcoords["x"], icoords["y"] - pcoords["y"])
        limit = float(local_radius if item.get("category") == "local_nearby" else far_radius)
        if dist > limit:
            return False
    return True


def sanitize_discovery(raw, *, default_zone="", default_category="rares"):
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:120]
    why = str(raw.get("why_for_you") or "").strip()[:320]
    if not title or not why:
        return None
    category = str(raw.get("category") or default_category).strip().lower()
    if category not in ALL_CATEGORIES:
        category = default_category if default_category in ALL_CATEGORIES else "rares"
    zone = str(raw.get("zone") or default_zone).strip()[:80]
    subject = str(raw.get("subject") or "").strip()[:80]
    location = str(raw.get("location_hint") or "").strip()[:160]
    coords = sanitize_coords(raw)
    target_level = sanitize_target_level(raw)
    confidence = str(raw.get("confidence") or "medium").strip().lower()
    if confidence not in ("high", "medium", "low"):
        confidence = "medium"
    sources = []
    for url in raw.get("sources") or []:
        safe = valid_http_url(str(url))
        if safe and safe not in sources:
            sources.append(safe)
        if len(sources) >= 3:
            break
    entity_keys = extract_entity_keys(sources, subject)
    dedupe_raw = str(raw.get("dedupe_key") or f"{category}:{zone.casefold()}:{title.casefold()}")
    dedupe_key = hashlib.sha256(dedupe_raw.encode("utf-8")).hexdigest()[:20]
    return {
        "id": str(uuid.uuid4()),
        "category": category,
        "zone": zone,
        "subject": subject,
        "title": title,
        "why_for_you": why,
        "location_hint": location,
        "coords": coords,
        "target_level": target_level,
        "confidence": confidence,
        "sources": sources,
        "entity_keys": entity_keys,
        "dedupe_key": dedupe_key,
        "status": "new",
        "pinned": False,
        "pinned_at": None,
        "created_at": time.time(),
    }


class DiscoveryStore:
    """Thread-safe session discoveries with semantic + cross-session dismissal deduplication."""

    def __init__(self, session_dir, shared_root=None):
        self.session_dir = Path(session_dir)
        self.path = self.session_dir / "discoveries.json"
        self.dismissed_path = (Path(shared_root) if shared_root else self.session_dir.parent) / "dismissed.json"
        self._lock = threading.RLock()
        self.items = self._load_items()
        self.dismissed = self._load_dismissed()

    def _item_entity_keys(self, item):
        existing = item.get("entity_keys")
        if isinstance(existing, list) and existing:
            return [k for k in existing if isinstance(k, str)]
        return extract_entity_keys(item.get("sources"), item.get("subject", ""))

    def _load_items(self):
        data = read_json(self.path)
        items = data.get("items") if isinstance(data, dict) else []
        if not isinstance(items, list):
            return []
        normalized = []
        for item in items:
            if isinstance(item, dict):
                entry = dict(item)
                entry["pinned"] = bool(entry.get("pinned", False))
                entry.setdefault("pinned_at", None)
                entry.setdefault("subject", "")
                entry["coords"] = sanitize_coords(entry)
                entry["target_level"] = sanitize_target_level(entry)
                if not isinstance(entry.get("entity_keys"), list):
                    entry["entity_keys"] = extract_entity_keys(entry.get("sources"), entry.get("subject", ""))
                normalized.append(entry)
        return normalized

    def _load_dismissed(self):
        data = read_json(self.dismissed_path)
        keys = (data.get("keys") or []) if isinstance(data, dict) else []
        return set(k for k in keys if isinstance(k, str))

    def _trim(self):
        while len(self.items) > MAX_DISCOVERIES:
            drop_idx = next(
                (i for i, item in enumerate(self.items) if item.get("status") == "expired" and not item.get("pinned")),
                None,
            )
            if drop_idx is None:
                drop_idx = next((i for i, item in enumerate(self.items) if not item.get("pinned")), 0)
            del self.items[drop_idx]

    def _save(self):
        self._trim()
        write_json(self.path, {"version": 1, "items": self.items})

    def _save_dismissed(self):
        write_json(self.dismissed_path, {"version": 1, "keys": sorted(self.dismissed)[-MAX_DISMISSED_KEYS:]})

    def _record_dismissal_keys(self, item):
        if item.get("dedupe_key"):
            self.dismissed.add(item["dedupe_key"])
        for ekey in self._item_entity_keys(item):
            self.dismissed.add(ekey)

    def add(self, candidate):
        if not candidate or not isinstance(candidate, dict):
            return None
        with self._lock:
            key = candidate.get("dedupe_key")
            cand_ekeys = set(self._item_entity_keys(candidate))
            if not key or key in self.dismissed or (cand_ekeys & self.dismissed):
                return None
            cand_cat = candidate.get("category")
            cand_title = candidate.get("title", "")
            for existing in self.items:
                is_dup = (
                    existing.get("dedupe_key") == key
                    or (cand_ekeys and bool(cand_ekeys & set(self._item_entity_keys(existing))))
                    or (existing.get("category") == cand_cat and _titles_overlap(cand_title, existing.get("title", "")))
                )
                if not is_dup:
                    continue
                if existing.get("status") == "expired":
                    existing["status"] = "new"
                    existing.pop("expired_reason", None)
                    existing.pop("expired_at", None)
                    existing["created_at"] = candidate.get("created_at") or time.time()
                    if candidate.get("coords"):
                        existing["coords"] = candidate["coords"]
                    if candidate.get("target_level") is not None:
                        existing["target_level"] = candidate["target_level"]
                    if candidate.get("why_for_you"):
                        existing["why_for_you"] = candidate["why_for_you"]
                    if candidate.get("sources"):
                        existing["sources"] = list(candidate["sources"])
                    self._save()
                    return deepcopy(existing)
                return None
            entry = deepcopy(candidate)
            entry["pinned"] = bool(entry.get("pinned", False))
            entry.setdefault("pinned_at", None)
            entry.setdefault("subject", "")
            entry["entity_keys"] = sorted(cand_ekeys)
            self.items.append(entry)
            self._save()
            return entry

    def active(self):
        with self._lock:
            return [deepcopy(item) for item in self.items if item.get("status") not in ("dismissed", "expired")]

    def reconcile_location(
        self,
        *,
        player_zone=None,
        player_coords=None,
        player_level=None,
        character_switched=False,
        now=None,
    ):
        """Auto-expire unpinned scouts that are out-of-zone, way out-of-range, or trivial; revive on return."""
        ts_now = time.time() if now is None else float(now)
        expired = []
        revived = []
        with self._lock:
            if character_switched:
                for item in self.items:
                    if item.get("status") not in ("dismissed", "expired") and not item.get("pinned"):
                        item["status"] = "expired"
                        item["expired_reason"] = "character_switched"
                        item["expired_at"] = ts_now
                        expired.append({"id": item.get("id"), "reason": "character_switched"})
            else:
                for item in self.items:
                    st = item.get("status")
                    if st == "dismissed":
                        continue
                    if st == "expired":
                        if discovery_can_revive(
                            item,
                            player_zone=player_zone,
                            player_coords=player_coords,
                            player_level=player_level,
                            now=ts_now,
                        ):
                            item["status"] = "new"
                            item.pop("expired_reason", None)
                            item.pop("expired_at", None)
                            revived.append({"id": item.get("id")})
                    else:
                        reason = discovery_falloff_reason(
                            item,
                            player_zone=player_zone,
                            player_coords=player_coords,
                            player_level=player_level,
                        )
                        if reason is not None:
                            item["status"] = "expired"
                            item["expired_reason"] = reason
                            item["expired_at"] = ts_now
                            expired.append({"id": item.get("id"), "reason": reason})
            if expired or revived:
                self._save()
        return {"expired": expired, "revived": revived}

    def known_titles(self, category=None, *, limit=25):
        """Return compact list of already-discovered/dismissed topics in this session so scouts avoid repeats."""
        with self._lock:
            seen = []
            buckets = (
                [item for item in reversed(self.items) if item.get("category") == category]
                + [item for item in reversed(self.items) if item.get("category") != category]
                if category else list(reversed(self.items))
            )
            for item in buckets:
                label = (item.get("subject") or item.get("title") or "").strip()
                if label and label not in seen:
                    seen.append(label[:90])
                if len(seen) >= limit:
                    break
            return seen

    def toggle_pin(self, discovery_id):
        with self._lock:
            for item in self.items:
                if item.get("id") == discovery_id:
                    new_state = not bool(item.get("pinned", False))
                    item["pinned"] = new_state
                    item["pinned_at"] = time.time() if new_state else None
                    self._save()
                    return deepcopy(item)
            return None

    def mark(self, discovery_id, status):
        with self._lock:
            for item in self.items:
                if item.get("id") == discovery_id:
                    item["status"] = status
                    if status == "dismissed":
                        item["pinned"] = False
                        item["pinned_at"] = None
                        self._record_dismissal_keys(item)
                        self._save_dismissed()
                    self._save()
                    return deepcopy(item)
            return None

    def clear_unpinned(self):
        """Dismiss all active unpinned discoveries while preserving pinned finds and suppressing repeats."""
        with self._lock:
            cleared = 0
            for item in self.items:
                if item.get("status") not in ("dismissed", "expired") and not item.get("pinned"):
                    item["status"] = "dismissed"
                    self._record_dismissal_keys(item)
                    cleared += 1
            if cleared:
                self._save_dismissed()
                self._save()
            return cleared


class ActiveSessionStore:
    """Durable local storage for named Active Companion sessions, full-session frames, and trace telemetry."""

    def __init__(self, root=ACTIVE_ROOT):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def session_dir(self, session_id):
        sid = identifier(session_id)
        folder = (self.root / sid).resolve()
        if folder.parent != self.root.resolve():
            raise ChatError("Invalid active session identifier.")
        return folder

    def default_session_name(self, edition, narrative_dict=None, *, now=None):
        stamp = datetime.fromtimestamp(time.time() if now is None else now).strftime("%b %d %H:%M")
        label = wtf.edition_label(edition)
        char = (narrative_dict or {}).get("character") or {}
        zone = char.get("zone")
        pclass = char.get("player_class")
        lvl = char.get("level")
        bits = [label]
        if lvl and pclass:
            bits.append(f"Lvl {lvl} {pclass}")
        elif pclass:
            bits.append(pclass)
        if zone:
            bits.append(zone)
        bits.append(stamp)
        return " · ".join(bits)[:80]

    def create(self, *, edition="_forever_", name=None, provider="claude", model="sonnet",
               preset="go_crazy", narrative=None):
        sid = str(uuid.uuid4())
        folder = self.session_dir(sid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "frames").mkdir(exist_ok=True)
        nar = narrative.to_dict() if isinstance(narrative, NarrativeState) else default_narrative_state(edition)
        now = time.time()
        meta = {
            "version": 1,
            "id": sid,
            "name": (name or self.default_session_name(edition, nar, now=now))[:80],
            "edition": edition,
            "provider": provider,
            "model": model,
            "preset": preset if preset in PRESETS else "go_crazy",
            "created_at": now,
            "updated_at": now,
            "agent_session_id": None,
            "frame_count": 0,
            "frame_bytes": 0,
            "narrative": nar,
            "transcript": [],
        }
        write_json(folder / "session.json", meta)
        return meta

    def load(self, session_id):
        folder = self.session_dir(session_id)
        path = folder / "session.json"
        if not path.is_file():
            raise ChatError("That companion session could not be found.")
        try:
            if path.stat().st_size > MAX_SESSION_BYTES:
                raise ChatError("That companion session file exceeds the size limit.")
            data = json.loads(path.read_text(encoding="utf-8"))
        except ChatError:
            raise
        except (OSError, ValueError):
            raise ChatError("That companion session could not be read.") from None
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ChatError("That companion session format is unsupported.")
        return data

    def save(self, meta):
        with self._lock:
            folder = self.session_dir(meta["id"])
            folder.mkdir(parents=True, exist_ok=True)
            clean = deepcopy(meta)
            clean["updated_at"] = time.time()
            clean["transcript"] = clean.get("transcript", [])[-120:]
            if isinstance(clean.get("researched_scopes"), list):
                clean["researched_scopes"] = clean["researched_scopes"][-200:]
            write_json(folder / "session.json", clean)
            return clean

    def _frame_files(self, frames_dir):
        found = []
        for pattern in ("*.jpg", "*.jpeg", "*.png"):
            found.extend(frames_dir.glob(pattern))
        return found

    def list_sessions(self):
        rows = []
        for path in self.root.glob("*/session.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("version") == 1 and data.get("id"):
                    char = (data.get("narrative") or {}).get("character") or {}
                    who_bits = []
                    if char.get("level") is not None:
                        who_bits.append(f"Lvl {char['level']}")
                    if char.get("player_class"):
                        who_bits.append(str(char["player_class"]))
                    seen_parts = []
                    if who_bits:
                        seen_parts.append(" ".join(who_bits))
                    if char.get("zone"):
                        seen_parts.append(str(char["zone"]))
                    rows.append({
                        "id": data["id"],
                        "name": str(data.get("name") or "Untitled session")[:80],
                        "last_seen": (" · ".join(seen_parts)[:60] if seen_parts else "—"),
                        "edition": data.get("edition", "_forever_"),
                        "preset": data.get("preset", "go_crazy"),
                        "updated_at": float(data.get("updated_at") or 0),
                        "frame_count": int(data.get("frame_count") or 0),
                    })
            except (OSError, ValueError, TypeError):
                continue
        rows.sort(key=lambda r: -r["updated_at"])
        return rows

    def find_by_name(self, query):
        needle = str(query or "").strip().casefold()
        if not needle:
            return None
        sessions = self.list_sessions()
        exact = next((s for s in sessions if s["name"].casefold() == needle), None)
        if exact:
            return exact
        return next((s for s in sessions if needle in s["name"].casefold()), None)

    def frame_budget_ok(self, session_id, max_bytes=MAX_SESSION_FRAME_BYTES):
        frames_dir = self.session_dir(session_id) / "frames"
        if not frames_dir.is_dir():
            return True, 0
        total = 0
        for p in self._frame_files(frames_dir):
            try:
                total += p.stat().st_size
            except OSError:
                continue
        return total < max_bytes, total

    def prune_frames_ring(self, session_id, keep=5):
        frames_dir = self.session_dir(session_id) / "frames"
        if not frames_dir.is_dir():
            return
        files = sorted(self._frame_files(frames_dir), key=lambda p: p.stat().st_mtime if p.exists() else 0)
        for old in files[:-keep]:
            try:
                old.unlink()
            except OSError:
                pass

    def append_trace(self, session_id, event_kind, **fields):
        """Append one bounded, path-free calibration record to trace.jsonl (thread-safe)."""
        folder = self.session_dir(session_id)
        trace_path = folder / "trace.jsonl"
        record = {"at": round(time.time(), 3), "kind": str(event_kind)[:60]}
        for key, val in fields.items():
            if isinstance(val, (str, int, float, bool)) or val is None:
                record[key] = val[:240] if isinstance(val, str) else val
            elif isinstance(val, list):
                record[key] = [str(v)[:80] for v in val[:10]]
            elif isinstance(val, dict):
                clean_dict = {}
                for dk, dv in list(val.items())[:10]:
                    if isinstance(dv, (str, int, float, bool)) or dv is None:
                        clean_dict[str(dk)[:40]] = dv[:80] if isinstance(dv, str) else dv
                if clean_dict:
                    record[key] = clean_dict
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                if trace_path.exists() and trace_path.stat().st_size > MAX_TRACE_BYTES:
                    return False
                with trace_path.open("a", encoding="utf-8") as stream:
                    stream.write(line)
                return True
            except OSError:
                return False


def session_review(root=None, session_id=None):
    """Aggregate path-free, character-name-free calibration stats across one or all sessions."""
    root = ACTIVE_ROOT if root is None else root
    store = ActiveSessionStore(root)
    if session_id is not None:
        targets = [store.session_dir(session_id)]
    else:
        targets = [p.parent for p in sorted(Path(root).glob("*/trace.jsonl"))]
    totals = {
        "sessions_reviewed": 0,
        "observer_ticks": 0,
        "frames_skipped_unchanged": 0,
        "vision_calls": 0,
        "vision_errors": 0,
        "clarifying_questions": 0,
        "subagents_dispatched": 0,
        "subagents_fuse_blocked": 0,
        "discoveries_surfaced": 0,
        "engagements": {},
        "by_category": {},
        "api_usage": {
            "turns": 0,
            "input_tokens": 0,
            "cached_tokens": 0,
            "output_tokens": 0,
            "web_searches": 0,
            "est_usd": 0.0,
            "by_tier": {},
        },
    }
    for folder in targets:
        trace_path = folder / "trace.jsonl"
        if not trace_path.is_file():
            continue
        totals["sessions_reviewed"] += 1
        try:
            lines = trace_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            kind = rec.get("kind")
            cat = rec.get("category")
            if kind == "observer_tick":
                totals["observer_ticks"] += 1
            elif kind == "diff_skipped":
                totals["frames_skipped_unchanged"] += 1
            elif kind == "vision_done":
                totals["vision_calls"] += 1
            elif kind == "vision_error":
                totals["vision_errors"] += 1
            elif kind == "clarifying_question":
                totals["clarifying_questions"] += 1
            elif kind == "subagent_dispatched":
                totals["subagents_dispatched"] += 1
                if cat:
                    bucket = totals["by_category"].setdefault(cat, {"dispatched": 0, "surfaced": 0, "engaged": 0, "dismissed": 0})
                    bucket["dispatched"] += 1
            elif kind == "subagent_fuse_blocked":
                totals["subagents_fuse_blocked"] += 1
            elif kind == "discovery_surfaced":
                totals["discoveries_surfaced"] += 1
                if cat:
                    bucket = totals["by_category"].setdefault(cat, {"dispatched": 0, "surfaced": 0, "engaged": 0, "dismissed": 0})
                    bucket["surfaced"] += 1
            elif kind == "api_turn_done":
                u = totals["api_usage"]
                u["turns"] += 1
                in_t = int(rec.get("input_tokens") or 0)
                ca_t = int(rec.get("cached_tokens") or 0)
                out_t = int(rec.get("output_tokens") or 0)
                ws = int(rec.get("web_searches") or 0)
                usd = float(rec.get("est_usd") or 0.0)
                u["input_tokens"] += in_t
                u["cached_tokens"] += ca_t
                u["output_tokens"] += out_t
                u["web_searches"] += ws
                u["est_usd"] = round(u["est_usd"] + usd, 6)
                tier = str(rec.get("tier") or "main")
                tb = u["by_tier"].setdefault(tier, {"turns": 0, "input_tokens": 0, "output_tokens": 0, "est_usd": 0.0})
                tb["turns"] += 1
                tb["input_tokens"] += in_t + ca_t
                tb["output_tokens"] += out_t
                tb["est_usd"] = round(tb["est_usd"] + usd, 6)
            elif kind in ("tell_me_more", "opened_link", "copied_pin", "saved_note", "pinned", "dismissed", "cleared_unpinned"):
                inc = int(rec.get("count", 1)) if kind == "cleared_unpinned" else 1
                totals["engagements"][kind] = totals["engagements"].get(kind, 0) + inc
                if cat:
                    bucket = totals["by_category"].setdefault(cat, {"dispatched": 0, "surfaced": 0, "engaged": 0, "dismissed": 0})
                    if kind == "dismissed":
                        bucket["dismissed"] += 1
                    else:
                        bucket["engaged"] += 1
    return totals
