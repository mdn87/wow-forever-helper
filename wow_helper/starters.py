"""Starter prompts for an empty chat, built from the snapshot facts the companion already holds.

Suggestions use only the SavedVariables-backed fields of the narrative state: the top
quest, level, zone and bag space. A zone or level guessed from a screenshot is not used,
and nothing here reads chat, screenshots or addon text. Each starter is a button the
player may press; pressing is the explicit request, nothing is sent on its own.
"""

from dataclasses import dataclass

from .character import BAGS_LOW_AT

MAX_STARTERS = 3
LABEL_LIMIT = 28
NAME_LIMIT = 80
ASK, SETUP, AI = "ask", "setup", "ai"


@dataclass(frozen=True)
class Starter:
    """One chip. `action` is ASK (send `prompt`), SETUP (open setup health) or AI (open AI access)."""
    label: str
    prompt: str
    action: str = ASK


CONNECT_AI = Starter("Connect AI", "", AI)
CONNECT_ADDON = Starter("Connect the addon", "", SETUP)
ABOUT = Starter("What can you do?", "What can you help me with while I play?")
GEAR = Starter("Check my gear", "Check my gear. What should I repair or upgrade first?")


def _name(value):
    """A quest or zone name as one short line, or '' when it is not usable text."""
    if not isinstance(value, str):
        return ""
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    return text if len(text) <= NAME_LIMIT else text[:NAME_LIMIT - 1].rstrip() + "…"


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _section(narrative, key):
    section = narrative.get(key) if isinstance(narrative, dict) else None
    return section if isinstance(section, dict) else {}


def suggest(narrative, *, has_snapshot, ai_ready, include_next=True):
    """Up to MAX_STARTERS starters for `NarrativeState.data`, most useful first.

    Without AI access the only offers are the setup steps, since a question could not be
    answered. Without a snapshot the addon step comes first and nothing claims to know
    the character.
    """
    if not ai_ready:
        return [CONNECT_AI] if has_snapshot else [CONNECT_AI, CONNECT_ADDON]
    if not has_snapshot:
        return [CONNECT_ADDON, ABOUT]
    character, snapshot = _section(narrative, "character"), _section(narrative, "snapshot")
    found = []
    quest = _name(snapshot.get("top_quest"))
    if quest:
        found.append(Starter("Help with my quest", f"Help me finish {quest}" + ("" if quest[-1] in ".!?…" else ".")))
    free, total = _count(snapshot.get("bags_free")), _count(snapshot.get("bags_total"))
    if free is not None and total and 0 <= free <= BAGS_LOW_AT:
        found.append(Starter("Bags are full", "My bags are full. What should I sell or bank?") if free == 0 else
                     Starter("Bags nearly full", "My bags are nearly full. What should I sell or bank?"))
    level, zone = _count(character.get("level")), _name(character.get("zone"))
    if include_next and character.get("source") == "snapshot" and level and level > 0 and zone:
        found.append(Starter("What next here?", f"What should I do next at level {level} in {zone}?"))
    found.append(GEAR)
    return found[:MAX_STARTERS]
