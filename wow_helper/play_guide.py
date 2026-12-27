"""A small, local view of the last addon read. Never built from vision or chat history."""

from dataclasses import dataclass
import re

from . import quests, wtf


_CLASSES = frozenset((
    "warrior", "paladin", "hunter", "rogue", "priest", "shaman", "mage",
    "warlock", "druid", "monk", "death knight", "demon hunter", "evoker",
))
_LOCAL = re.compile(r"\b(here|nearby|near me|this (?:zone|area|map)|around me|where i am)\b", re.I)
_PERSONAL = re.compile(
    r"\b(my (?:level|class|spec|build|gear)|for me|should i|can i|what next|what do i do|where (?:to|do i|can i) level)\b",
    re.I,
)
_QUEST = re.compile(r"\b(?:my|this|that|the current) quest\b", re.I)

# Search vocabulary for Classic's outdoor zones and capitals. These constants, never
# the addon's zone string, are eligible to leave the companion. ID reference:
# https://warcraft.wiki.gg/wiki/UiMapID
_CLASSIC_ZONES = {
    1411: "Durotar", 1412: "Mulgore", 1413: "The Barrens",
    1416: "Alterac Mountains", 1417: "Arathi Highlands", 1418: "Badlands", 1419: "Blasted Lands",
    1420: "Tirisfal Glades", 1421: "Silverpine Forest", 1422: "Western Plaguelands",
    1423: "Eastern Plaguelands", 1424: "Hillsbrad Foothills", 1425: "The Hinterlands",
    1426: "Dun Morogh", 1427: "Searing Gorge", 1428: "Burning Steppes", 1429: "Elwynn Forest",
    1430: "Deadwind Pass", 1431: "Duskwood", 1432: "Loch Modan", 1433: "Redridge Mountains",
    1434: "Stranglethorn Vale", 1435: "Swamp of Sorrows", 1436: "Westfall", 1437: "Wetlands",
    1438: "Teldrassil", 1439: "Darkshore", 1440: "Ashenvale", 1441: "Thousand Needles",
    1442: "Stonetalon Mountains", 1443: "Desolace", 1444: "Feralas", 1445: "Dustwallow Marsh",
    1446: "Tanaris", 1447: "Azshara", 1448: "Felwood", 1449: "Un'Goro Crater", 1450: "Moonglade",
    1451: "Silithus", 1452: "Winterspring", 1453: "Stormwind City", 1454: "Orgrimmar",
    1455: "Ironforge", 1456: "Thunder Bluff", 1457: "Darnassus", 1458: "Undercity",
}


def _game_id(value):
    return value if type(value) is int and 0 < value < 10_000_000 else None


@dataclass(frozen=True)
class Suggestion:
    title: str
    detail: str
    question: str
    key: str = ""
    action: str = ""
    name: str = ""
    zone: str = ""
    local: bool = False
    progress: str = ""
    distance: int | None = None


@dataclass(frozen=True)
class PlayGuide:
    edition: str
    saved_at: float
    snapshot: quests.Snapshot
    map_id: int | None

    @classmethod
    def from_read(cls, edition, parsed, snapshot, mtime):
        # Touching/copying an old SavedVariables file doesn't make the old log current.
        stamp = snapshot.saved_at
        return cls(edition, min(stamp, mtime) if stamp else mtime, snapshot,
                   _game_id(parsed[quests.VARIABLE].get("mapID")))

    def current(self, edition, now):
        return (edition == self.edition and self.snapshot.schema == quests.SCHEMA
                and 0 <= now - self.saved_at <= quests.STALE_AFTER)

    def choices(self):
        """Favour a short solo task here before a trip. Never recommend abandoning a quest."""
        snap = self.snapshot
        here = (snap.zone or "").casefold()
        ranked = []
        for quest in snap.quests:
            difficulty = quests.difficulty(quest, snap.level)
            if quest.failed or (not quest.complete and (
                    quest.group > 1 or difficulty in ("red", "orange"))):
                continue
            local = bool(here and (quest.zone or "").casefold() == here)
            rank = (not local, not quest.complete, difficulty == "gray",
                    -quest.progress, quest.distance if quest.distance is not None else 10**9)
            ranked.append((rank, quest))
        choices = []
        for _, quest in sorted(ranked, key=lambda pair: pair[0]):
            name = " ".join(quest.title.split())[:90]
            area = " ".join((quest.zone or "").split())[:50]
            local = bool(here and (quest.zone or "").casefold() == here)
            action = "Turn in" if quest.complete else "Continue"
            left = quests.remaining(quest)
            why = ("Objectives done" if quest.complete else
                   " ".join(left[0].split())[:90] if left else "Check the objective in your quest log")
            if len(left) > 1 and not quest.complete:
                why += f" (+{len(left) - 1} more)"
            qid = _game_id(quest.id)
            subject = f"{name} (quest {qid})" if qid else name
            question = (f"Where do I turn in {subject}?" if quest.complete else
                        f"What's my next step for {subject}?")
            key = f"id:{qid}" if qid else f"title:{name.casefold()}:{area.casefold()}"
            if quest.complete:
                progress = "Turn in"
            elif quest.progress > 0:
                progress = f"{round(quest.progress * 100)}%"
            else:
                progress = "Next"
            choices.append(Suggestion(
                f"{action} {name}", f"{area} · {why}" if area else why,
                question + " Give one landmark and one short step. Verify the location for this edition.",
                key=key,
                action="turn_in" if quest.complete else "continue",
                name=name,
                zone=area,
                local=local,
                progress=progress,
                distance=quest.distance,
            ))
        return choices


@dataclass(frozen=True)
class SearchContext:
    """Only fixed labels, class names and bounded game IDs cross the search boundary."""
    edition: str
    map_id: int | None = None
    quest_id: int | None = None
    level: int | None = None
    player_class: str = ""

    @classmethod
    def for_question(cls, question, edition, guide, now):
        if not guide or not guide.current(edition, now):
            return cls(edition)
        snap = guide.snapshot
        named = [q for q in snap.quests if len(q.title) >= 4 and q.title.casefold() in question.casefold()]
        if not named and _QUEST.search(question) and not snap.collapsed and len(snap.quests) == 1:
            named = snap.quests
        personal = bool(_PERSONAL.search(question))
        return cls(edition, guide.map_id if _LOCAL.search(question) else None,
                   named[0].id if len(named) == 1 else None,
                   snap.level if personal else None, (snap.player_class or "").casefold() if personal else "")

    def query(self, question):
        text = " ".join((question or "").split())
        if not text:
            return ""
        terms = ["WoW", wtf.EDITION_LABELS.get(self.edition, "")]
        if _game_id(self.map_id):
            zone = _CLASSIC_ZONES.get(self.map_id) if self.edition in (
                "_forever_", "_classic_beta_", "_classic_era_", "_classic_"
            ) else None
            terms.append(zone or f"map ID {self.map_id}")
        if _game_id(self.quest_id):
            terms.append(f"quest ID {self.quest_id}")
        if type(self.level) is int and 1 <= self.level <= 100:
            terms.append(f"level {self.level}")
        if self.player_class in _CLASSES:
            terms.append(self.player_class)
        return " ".join(filter(None, terms)) + " — " + text


ROLES = {
    "Damage": "Before the pull, agree on a first target and who will interrupt first.",
    "Healer": "Tell the tank how to spot your mana breaks and agree on a pause signal.",
    "Tank": "Check that the healer is ready and agree on a comfortable first pull.",
}


def dungeon_question(name, role, edition):
    subject = " ".join(name.split())
    if not subject or len(subject) > 90 or role not in ROLES:
        raise ValueError("Enter a dungeon or boss name (up to 90 characters) and pick your role.")
    return f"Dungeon prep for {subject} in WoW {wtf.edition_label(edition)} as {role}. What should I watch for?"


def play_guidance(question):
    """Answer style only. This never grants capabilities or changes the turn's origin."""
    if re.search(r"\b(?:dungeon prep|boss prep|prep for (?:a |the )?dungeon)\b", question, re.I):
        return (
            "Lead with the player's job (tank: pull size and positioning, healer: damage spikes and dispels, "
            "damage: target priority and interrupts). Give up to two dangerous moments, each as a recognizable "
            "cue and one response. End with one thing to tell the group. Keep it under 90 words. "
            "Check the saved Dungeon Journal if available and verify gaps with current sources for this edition. "
            "Name the source. Flag uncertainty and ask if the encounter is ambiguous. Don't guess mechanics.\n"
        )
    if re.search(r"\b(?:what(?:'s| is)? next|what (?:do|should|can) i do (?:now|next)|short outing)\b",
                 question, re.I):
        return (
            "Recommend one relaxed, manageable next step. Prefer a nearby solo quest already in progress "
            "or a nearby hand-in. Give one reason, a first action and a good stopping point. "
            "Avoid menus of choices. If location or level is missing or stale, ask one short question.\n"
        )
    return ""
