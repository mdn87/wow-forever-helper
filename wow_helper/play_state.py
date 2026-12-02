"""Play mode persistence, provider detection, non-overlapping pop-out geometry, and local summaries."""

from copy import deepcopy
import json
from pathlib import Path

from . import wtf
from .activities import FLAVORS, current_flavor
from .chat import ChatError, write_json
from .quests import _age as snapshot_age
from .window_state import window_bounds

PLAY_MIN_WIDTH, PLAY_MIN_HEIGHT = 400, 540
PLAY_MINIMUM = (PLAY_MIN_WIDTH, PLAY_MIN_HEIGHT)
PLAY_DEFAULT_BOUNDS = {"x": 60, "y": 60, "width": 460, "height": 700}

POPOUT_MIN_WIDTH, POPOUT_MIN_HEIGHT = 320, 420
POPOUT_MINIMUM = (POPOUT_MIN_WIDTH, POPOUT_MIN_HEIGHT)
POPOUT_DEFAULT_SIZE = (360, 620)

MAX_PLAY_STATE_BYTES = 8_000_000
VALID_MODES = ("play", "dev")
VALID_PROVIDERS = ("codex", "claude", "agy")


def default_play_state():
    return {
        "version": 1,
        "bounds": dict(PLAY_DEFAULT_BOUNDS),
        "topmost": True,
        "remember": True,
        "edition": "_forever_",
        "provider": None,
        "auto_refresh": True,
        "quests_drawer_open": False,
        "quests_popout_open": False,
        "quests_popout_bounds": None,
        "character_expanded": False,
        "onboarding_dismissed": False,
        "journal_id": None,
        "chat": {},
    }


def _valid_bounds_dict(raw):
    if not isinstance(raw, dict):
        return None
    if not all(type(raw.get(k)) is int for k in ("x", "y", "width", "height")):
        return None
    return {k: raw[k] for k in ("x", "y", "width", "height")}


def normalize_play_state(raw):
    if raw is None:
        return default_play_state()
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] != 1:
        raise ChatError("Saved Play mode state is damaged or unsupported. Existing files are kept.")
    state = default_play_state()
    bounds = _valid_bounds_dict(raw.get("bounds"))
    if bounds is not None:
        state["bounds"] = bounds
    for key in ("topmost", "remember", "auto_refresh", "quests_drawer_open",
                "quests_popout_open", "character_expanded", "onboarding_dismissed"):
        if type(raw.get(key)) is bool:
            state[key] = raw[key]
    flavor = current_flavor(raw.get("edition"))
    if flavor in FLAVORS.values():
        state["edition"] = flavor
    provider = raw.get("provider")
    if provider in VALID_PROVIDERS:
        state["provider"] = provider
    pop_bounds = _valid_bounds_dict(raw.get("quests_popout_bounds"))
    if pop_bounds is not None:
        state["quests_popout_bounds"] = pop_bounds
    if isinstance(raw.get("journal_id"), str) and len(raw["journal_id"]) <= 64:
        state["journal_id"] = raw["journal_id"]
    chat = raw.get("chat")
    if isinstance(chat, dict):
        state["chat"] = deepcopy(chat)
    return state


def load_play_state(path):
    """Load bounded Play mode state; fail closed on unreadable or damaged files."""
    if path is None:
        return default_play_state()
    path = Path(path)
    if not path.exists():
        return default_play_state()
    try:
        if path.stat().st_size > MAX_PLAY_STATE_BYTES:
            raise ChatError("Saved Play mode state exceeds size limit. Existing files are kept.")
        data = json.loads(path.read_text(encoding="utf-8"))
    except ChatError:
        raise
    except (OSError, ValueError):
        raise ChatError("Saved Play mode state could not be read. Existing files are kept.") from None
    return normalize_play_state(data)


def save_play_state(path, state):
    if path is None:
        return
    clean = normalize_play_state(state)
    write_json(Path(path), clean)


def read_ui_mode(settings_path, layout_path):
    """Return 'play' or 'dev'. Fresh installs default to 'play'; existing Dev layouts stay intact."""
    if settings_path is not None:
        saved = wtf.load_settings(settings_path).get("ui_mode")
        if saved in VALID_MODES:
            return saved
    if layout_path is not None:
        path = Path(layout_path)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("windows"), list) and data["windows"]:
                    return "dev"
            except (OSError, ValueError):
                return "dev"
    return "play"


def save_ui_mode(settings_path, mode):
    if mode not in VALID_MODES:
        raise ValueError("Unsupported UI mode")
    if settings_path is None:
        return
    wtf.save_settings(settings_path, ui_mode=mode)


def detect_available_providers():
    """Check which supported agent CLIs are installed without spawning any subprocess."""
    from .agent_sessions import claude_command
    from .agy_chat import agy_command
    from .codex_chat import codex_executable

    available = []
    for name, check_fn in (("codex", codex_executable), ("claude", claude_command), ("agy", agy_command)):
        try:
            check_fn()
            available.append(name)
        except (ChatError, OSError):
            pass
    return available


def pick_provider(preferred=None, available=None):
    """Pick the active provider for Play mode: preferred if available, else first installed."""
    installed = list(detect_available_providers() if available is None else available)
    if preferred in installed:
        return preferred
    if installed:
        return installed[0]
    return preferred if preferred in VALID_PROVIDERS else None


def adjacent_bounds(play_bounds, areas, *, size=POPOUT_DEFAULT_SIZE, minimum=POPOUT_MINIMUM, saved=None):
    """Place the Quests pop-out beside the Play window on the same monitor without overlapping it."""
    if saved is not None:
        return window_bounds(saved, areas, minimum)
    if not areas:
        return {"x": play_bounds["x"] + play_bounds["width"] + 8, "y": play_bounds["y"],
                "width": size[0], "height": size[1]}
    cx = play_bounds["x"] + play_bounds["width"] // 2
    cy = play_bounds["y"] + play_bounds["height"] // 2
    area = next((a for a in areas if a[0] <= cx < a[2] and a[1] <= cy < a[3]), areas[0])
    left, top, right, bottom = area
    width = min(size[0], max(minimum[0], right - left - 24))
    height = min(size[1], max(minimum[1], bottom - top - 48))
    gap = 8
    right_x = play_bounds["x"] + play_bounds["width"] + gap
    left_x = play_bounds["x"] - width - gap
    if right_x + width <= right - 8:
        x = right_x
    elif left_x >= left + 8:
        x = left_x
    else:
        # Narrow monitor fallback: align to the opposite screen edge with minimal overlap.
        x = right - width - 12 if (cx - left) < (right - cx) else left + 12
    y = max(top, min(play_bounds["y"], bottom - height - 40))
    return window_bounds({"x": x, "y": y, "width": width, "height": height}, [area], minimum)


def next_up_summary(quest_data):
    """Extract the top local Next up suggestion reusing quests.plan ordering."""
    if not isinstance(quest_data, dict):
        return None
    plan = quest_data.get("plan") or []
    age_sec = quest_data.get("age_seconds", 0)
    age_text = snapshot_age(age_sec)
    stale = any(isinstance(w, str) and w.startswith("The snapshot is ") for w in quest_data.get("warnings", []))
    freshness = (f"Snapshot {age_text} · stale — /reload in game to refresh"
                 if stale else f"Snapshot {age_text} · /reload in game to refresh")
    if not plan:
        return {
            "quest": None,
            "action_label": "No active quests",
            "title": "No quests in the latest snapshot",
            "detail": "Pick up quests in game and /reload, then Refresh.",
            "freshness": freshness,
            "stale": stale,
            "quest_count": 0,
        }
    top = plan[0]
    action_map = {"turn in": "Turn in", "restart": "Restart", "finish": "Finish", "later": "Later"}
    action_label = action_map.get(top.get("action"), str(top.get("action") or "Next").title())
    zone = top.get("zone") or ""
    title_line = f"{action_label}: {top['title']}" + (f" · {zone}" if zone else "")
    remaining = top.get("remaining") or []
    notes = top.get("notes") or []
    if top.get("action") == "turn in":
        detail = "Objectives done — ready to hand in."
    elif remaining:
        detail = remaining[0] + (f" (+{len(remaining) - 1} more)" if len(remaining) > 1 else "")
    elif notes:
        detail = notes[0]
    else:
        detail = "Ready to continue."
    turn_ins = sum(1 for item in plan if item.get("action") == "turn in")
    if turn_ins > 1 and top.get("action") == "turn in":
        detail += f" ({turn_ins} quests ready to turn in)"
    return {
        "quest": top,
        "action_label": action_label,
        "title": title_line,
        "detail": detail,
        "freshness": freshness,
        "stale": stale,
        "quest_count": len(plan),
    }


def character_strip_summary(char_data):
    """Build a compact single-line Character strip (no redundant 'gold' or 'most worn 100%')."""
    if not isinstance(char_data, dict):
        return {"text": "Character: no snapshot yet", "warn": False}
    parts = []
    warn = False
    if char_data.get("gold"):
        parts.append(char_data["gold"])
    bags = char_data.get("bags")
    if isinstance(bags, dict) and bags.get("total"):
        free, total = bags.get("free"), bags.get("total")
        if free is not None and free <= 2:
            parts.append(f"⚠ Bags {free}/{total} free")
            warn = True
        else:
            parts.append(f"Bags {free}/{total} free")
    rested = char_data.get("rested_percent_of_level")
    if rested:
        parts.append(f"Rested {rested}%")
    lowest = char_data.get("lowest_durability")
    if isinstance(lowest, dict) and lowest.get("percent") is not None:
        pct = lowest["percent"]
        slot = str(lowest.get("slot") or "").title()
        if pct == 0:
            parts.append(f"⚠ Broken: {slot}")
            warn = True
        elif pct < 35:
            parts.append(f"⚠ Repair: {slot} {pct}%")
            warn = True
        elif pct < 100:
            parts.append(f"Gear {pct}%")
        else:
            parts.append("Gear OK")
    return {"text": " · ".join(parts) or "Character: no details saved", "warn": warn}
