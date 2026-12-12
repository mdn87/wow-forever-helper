"""Read the Dungeon Journal the companion addon saved on /wdj, and answer lookups from it.

Pure and read-only, like quests.py: no Tk and no game access, and journal data never chooses or
triggers an action. The text is the game's own and is treated as untrusted data: it is cleaned,
capped, and only shown or handed to the player's agent on request. Messages never contain paths
or account and character names.
"""

from dataclasses import dataclass
from functools import lru_cache
import os
import re
import threading
import time
import unicodedata

from . import savedvars
from .quests import VARIABLE as MAIN_VARIABLE, _int
from .savedvars import as_list

VARIABLE = "WoWCompanionJournalDB"
SCHEMA = 1
MIN_ADDON = "0.5.0"
MAX_TIERS, MAX_INSTANCES, MAX_ENCOUNTERS, MAX_SECTIONS, MAX_LOOT = 40, 400, 30, 40, 40
NAME_MAX, SHORT_MAX, TEXT_MAX = 80, 40, 300
CHAT_MAX, AGENT_MAX, MAX_PAGES = 3500, 12000, 20
MAX_DEPTH = 6
MIN_LIMIT = 200

STATUSES = ("ok", "partial", "empty", "no_api", "disabled")
STOPPED = ("combat", "time", "budget", "error", "journal_open")
PHASES = ("tiers", "instances", "encounters", "sections", "loot", "build")
SOURCE_KEYS = ("instances", "tiers", "sections", "loot", "difficulty", "rules", "lootFilter")
KINDS = ("dungeon", "raid")
SHOWS = ("abilities", "loot", "both")
SCOPES = ("both", "instance", "boss")

MSG_ADDON = ("Dungeon Journal needs WoW Companion addon 0.5.0 or newer. Install it from "
             "⚙ → WoW setup & addon health…, then type /reload in game.")
MSG_NOT_EXPORTED = ('No Dungeon Journal saved yet. In game, out of combat, type /wdj, wait for the '
                    '"Dungeon Journal saved" line, then type /reload.')
MSG_FAILED = ("The last Dungeon Journal export stopped before it read anything. In game, out of combat, "
              "type /wdj again, then /reload.")
MSG_SCHEMA = "This Dungeon Journal was saved by a newer addon than this app understands. Update the app."
MSG_NO_API = ("This client did not provide Dungeon Journal data: it has no Encounter Journal functions "
              "for addons.")
MSG_DISABLED = "This client did not provide Dungeon Journal data: the game has its Dungeon Journal turned off."
MSG_EMPTY = ("This client did not provide Dungeon Journal data: the Encounter Journal returned no dungeons "
             "or raids. Try /wdj once more in game, then /reload; if it says the same, this client has none.")
MESSAGES = {"addon": MSG_ADDON, "not_exported": MSG_NOT_EXPORTED, "failed": MSG_FAILED, "schema": MSG_SCHEMA,
            "no_api": MSG_NO_API, "disabled": MSG_DISABLED, "empty": MSG_EMPTY}

WARN_STALE = "The game was updated since this Dungeon Journal was saved. In game, type /wdj, then /reload."
WARN_PARTIAL = {
    "combat": ("The export stopped when combat started; some dungeons have no boss details. "
               "Run /wdj again out of combat, then /reload."),
    "time": "The export ran out of time; some dungeons have no boss details.",
    "budget": ("Boss details were saved for {detailed} of {total} dungeons and raids (size limit). "
               "For one that is missing, type /wdj and its name in game, then /reload."),
    "error": "The export skipped {failed} dungeons or raids after an error; they have no boss details.",
    "journal_open": ("The export stopped because the Adventure Guide was opened; some dungeons have no "
                     "boss details."),
}
# A stop this app has no words for, or an error stop that marked no dungeon as failed.
WARN_PARTIAL_OTHER = ("The export stopped early; some dungeons have no boss details. "
                      "Run /wdj again out of combat, then /reload.")
WARN_FILTER = "Loot was read with your class filter on, so some items may be missing."
WARN_SKIPPED = "The game has its {kind} journal turned off, so none are listed."
WARN_RESTORE = "The addon could not put back every journal setting after the export."
WARN_CUT = "The saved Dungeon Journal does not list every dungeon and raid (size limit)."
NO_DETAIL = "Boss abilities and loot were not saved for this one. In game, type /wdj and its name, then /reload."
NO_MATCH = 'Nothing in the saved Dungeon Journal matches "{query}".'
CHOICES = "Several match; type more of the name:"
NO_ABILITIES = "No abilities are listed for this boss."
NO_LOOT = "No loot is listed for this boss."
NO_BOSSES = "No bosses are listed for this one."
MORE_BOSSES = "More bosses were not saved (limit)."
MORE_ABILITIES = "More abilities were not saved (limit)."
MORE_LOOT = "More loot was not saved (limit)."
HINT_DUNGEON = "For one dungeon or raid, type /dungeon and its name."
HINT_BOSS = "For one boss, type /boss and its name."
MORE_LINES = "… ({count} more {lines}; open ⚙ → Dungeon journal… to read all)"
MORE_PAGES = "… (page {page} of {pages}; call again with page {next})"
PAGES_CUT = "… (the rest is too long to show)"
CHOICES_SHOWN = 20

# The game's difficulty IDs that the export can record, in the words the game uses for them.
DIFFICULTIES = {1: "Normal", 2: "Heroic", 3: "10-player", 4: "25-player", 5: "10-player Heroic",
                6: "25-player Heroic", 7: "Raid Finder", 9: "40-player", 14: "Normal", 15: "Heroic",
                16: "Mythic", 17: "Raid Finder", 23: "Mythic", 148: "20-player", 173: "Normal",
                174: "Heroic", 175: "10-player", 176: "25-player"}


@dataclass(frozen=True)
class Section:
    depth: int
    title: str | None
    text: str | None


@dataclass(frozen=True)
class Loot:
    id: int | None
    name: str | None
    slot: str | None
    armor: str | None


@dataclass(frozen=True)
class Encounter:
    id: int | None
    name: str
    text: str | None
    sections: tuple
    loot: tuple
    sections_cut: bool
    loot_cut: bool


@dataclass(frozen=True)
class Instance:
    id: int | None
    name: str
    raid: bool
    tier: int | None
    tier_name: str | None
    difficulty: int | None
    text: str | None
    detail: bool
    failed: bool
    encounters: tuple
    encounters_cut: bool


@dataclass(frozen=True)
class Journal:
    schema: int | None
    addon: str | None
    saved_at: float | None
    build: str | None
    status: str | None          # one of STATUSES, or None for a value this app does not know
    stopped: str | None         # one of STOPPED, "unknown", or None
    error_phase: str | None     # one of PHASES, "unknown", or None
    restore_failed: bool
    sources: dict               # every key in SOURCE_KEYS; "none" when the file names no source
    skipped: dict               # {"dungeons": bool, "raids": bool}
    instances: tuple
    instances_cut: bool
    counts: dict                # counted from the rows kept here, plus the addon's size estimate


@dataclass(frozen=True)
class Snapshot:
    """What one file read yields for this feature. Shared by the cache: treat it as read-only."""
    journal: Journal | None
    main_build: str | None      # WoWCompanionDB.client.build
    main_source: str | None     # WoWCompanionDB.sources.journal; None when the key is absent
    main_present: bool          # whether the file holds a WoWCompanionDB table at all


@dataclass(frozen=True)
class Match:
    kind: str                   # "instance" or "boss"
    instance: Instance
    encounter: Encounter | None
    rank: int                   # 0 exact, 1 prefix, 2 whole word, 3 substring, 4 every word present


_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# One left-to-right pass: an escaped pipe, colour starts, colour ends, links, textures, atlases, line breaks.
_ESCAPES = re.compile(r"\|\||\|c[0-9A-Fa-f]{8}|\|cn[^:|]*:|\|r|\|H.*?\|h|\|h|\|T.*?\|t|\|A.*?\|a|\|n")
_SPACES = re.compile(r"\s+")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,39}")
_APOSTROPHES = re.compile("['\u2019\u02bc`]")
_NOT_WORD = re.compile(r"[\W_]+")


def _escape(match):
    found = match.group(0)
    return "|" if found == "||" else " " if found == "|n" else ""


def clean(value, limit):
    """Game text without the client's inline markup or control characters, at most `limit` characters.

    The addon strips the same forms before saving; this is the second pass, for a file that did not
    come from the current addon. Returns None for anything that is not text or cleans to nothing.
    """
    if not isinstance(value, str) or isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return None
    text = _ESCAPES.sub(_escape, _CONTROL.sub(" ", value)).replace("$bullet;", "- ")
    text = _SPACES.sub(" ", text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text or None


def _table(value):
    return value if isinstance(value, dict) else {}


def _id(value):
    number = _int(value)
    return number if number is not None and number > 0 else None


def _word(value):
    """A short API or state name such as "EJ" or "C_EncounterJournal"; anything else is None."""
    return value if isinstance(value, str) and _WORD.fullmatch(value) else None


def _build(value):
    number = _int(value)
    return str(number) if number is not None else clean(value, SHORT_MAX)


def _one_of(value, allowed, other=None):
    if not isinstance(value, str) or not value:
        return None
    return value if value in allowed else other


def _take(table, cap, build):
    """Up to `cap` rows that `build` accepts, and whether a further accepted row was left out."""
    kept = []
    for row in as_list(table):
        item = build(row) if isinstance(row, dict) else None
        if item is None:
            continue
        if len(kept) >= cap:
            return tuple(kept), True
        kept.append(item)
    return tuple(kept), False


def _section(row):
    title, text = clean(row.get("title"), NAME_MAX), clean(row.get("text"), TEXT_MAX)
    if not title and not text:
        return None
    return Section(max(0, min(MAX_DEPTH, _int(row.get("depth")) or 0)), title, text)


def _loot(row):
    item_id, name = _id(row.get("id")), clean(row.get("name"), NAME_MAX)
    if item_id is None and not name:
        return None
    return Loot(item_id, name, clean(row.get("slot"), SHORT_MAX), clean(row.get("armor"), SHORT_MAX))


def _encounter(row, detail):
    name = clean(row.get("name"), NAME_MAX)
    if not name:
        return None
    if not detail:
        return Encounter(_id(row.get("id")), name, None, (), (), False, False)
    sections, sections_cut = _take(row.get("sections"), MAX_SECTIONS, _section)
    loot, loot_cut = _take(row.get("loot"), MAX_LOOT, _loot)
    return Encounter(_id(row.get("id")), name, clean(row.get("text"), TEXT_MAX), sections, loot,
                     sections_cut or row.get("sectionsCut") is True, loot_cut or row.get("lootCut") is True)


def _instance(row, tiers):
    name = clean(row.get("name"), NAME_MAX)
    if not name:
        return None
    # An instance is fully detailed or index-only: without the flag, nothing below the boss names is read.
    detail = row.get("detail") is True
    encounters, cut = _take(row.get("encounters"), MAX_ENCOUNTERS, lambda item: _encounter(item, detail))
    tier = _int(row.get("tier"))
    return Instance(_id(row.get("id")), name, row.get("raid") is True, tier, tiers.get(tier),
                    _id(row.get("difficulty")) if detail else None,
                    clean(row.get("text"), TEXT_MAX) if detail else None,
                    detail, row.get("failed") is True, encounters, cut or row.get("encountersCut") is True)


def _counts(instances, size):
    encounters = [e for i in instances for e in i.encounters]
    loot = [item for e in encounters for item in e.loot]
    return {"dungeons": sum(1 for i in instances if not i.raid), "raids": sum(1 for i in instances if i.raid),
            "encounters": len(encounters), "sections": sum(len(e.sections) for e in encounters),
            "loot": len(loot), "loot_unnamed": sum(1 for item in loot if not item.name),
            "detailed": sum(1 for i in instances if i.detail), "failed": sum(1 for i in instances if i.failed),
            "bytes": size}


def _journal(raw):
    schema = _int(raw.get("schema"))
    saved_at = raw.get("savedAt")
    if isinstance(saved_at, bool) or not isinstance(saved_at, (int, float)) or saved_at != saved_at:
        saved_at = None
    raw_sources, raw_skipped = _table(raw.get("sources")), _table(raw.get("skipped"))
    instances, cut = (), False
    if schema == SCHEMA:        # another layout is not read; the status says to update the app
        tiers = {}
        for row in _take(raw.get("tiers"), MAX_TIERS, lambda item: item)[0]:
            index, name = _int(row.get("index")), clean(row.get("name"), NAME_MAX)
            if index is not None and name:
                tiers.setdefault(index, name)
        instances, cut = _take(raw.get("instances"), MAX_INSTANCES, lambda item: _instance(item, tiers))
    return Journal(schema, clean(raw.get("addon"), SHORT_MAX), saved_at,
                   _build(_table(raw.get("client")).get("build")),
                   _one_of(raw.get("status"), STATUSES), _one_of(raw.get("stopped"), STOPPED, "unknown"),
                   _one_of(raw.get("errorPhase"), PHASES, "unknown"), raw.get("restoreFailed") is True,
                   {key: _word(raw_sources.get(key)) or "none" for key in SOURCE_KEYS},
                   {key: raw_skipped.get(key) is True for key in ("dungeons", "raids")},
                   instances, cut or raw.get("instancesCut") is True,
                   _counts(instances, max(0, _int(raw.get("bytes")) or 0)))


def snapshot_of(parsed):
    """Build a Snapshot from parse() output. Never raises: odd shapes are dropped, and every cap applies."""
    parsed = _table(parsed)
    main, raw = parsed.get(MAIN_VARIABLE), parsed.get(VARIABLE)
    main_build = main_source = None
    if isinstance(main, dict):
        main_build = _build(_table(main.get("client")).get("build"))
        main_source = _word(_table(main.get("sources")).get("journal"))
    return Snapshot(_journal(raw) if isinstance(raw, dict) else None, main_build, main_source,
                    isinstance(main, dict))


_CACHE_LOCK = threading.Lock()
_CACHE = {}


def _signature(path):
    try:
        found = os.stat(path)
    except OSError:
        return None
    return str(path), found.st_mtime_ns, found.st_size


def clear_cache():
    with _CACHE_LOCK:
        _CACHE.clear()


def read_cached(path, *, wait=0.3, sleep=None):
    """(Snapshot, mtime) for a SavedVariables file, parsed once per saved version of the file.

    An unchanged file costs one stat. A changed or unseen one goes through savedvars.read_stable,
    whose SavedVariablesError is raised unchanged. The lock is not held while reading, so a slow
    read on a worker never blocks a caller on another thread.
    """
    before = _signature(path)
    with _CACHE_LOCK:
        if before is not None and _CACHE.get("key") == before:
            return _CACHE["value"]
    parsed, mtime = savedvars.read_stable(path, wait=wait, sleep=sleep)
    value = (snapshot_of(parsed), mtime)
    if before is not None and _signature(path) == before:   # only a file that stayed the same is remembered
        with _CACHE_LOCK:
            _CACHE["key"], _CACHE["value"] = before, value
    return value


def _state(snap):
    journal, main_build, main_source = snap.journal, snap.main_build, snap.main_source
    if journal is None:
        if main_source is None:
            return "missing", "addon"
        return ("unsupported", "no_api") if main_source == "none" else ("missing", "not_exported")
    if journal.schema != SCHEMA:
        return "missing", "schema"
    other_build = bool(journal.build and main_build and journal.build != main_build)
    if journal.instances:
        return ("stale" if other_build else "ok"), None
    if journal.status in ("no_api", "disabled", "empty"):
        # A no-data result is believed only for the client build that gave it.
        if other_build or (journal.status == "no_api" and main_source not in (None, "none")):
            return "missing", "not_exported"
        return "unsupported", journal.status
    return "missing", "failed"


def _age(now, then):
    if isinstance(then, bool) or not isinstance(then, (int, float)) or then != then:
        return None
    try:
        return max(0, int(now - then))
    except (OverflowError, ValueError):
        return None


def _warning_rows(journal, status, counts):
    """(about the whole list, text) for each warning; the first value is False for one about any saved row."""
    rows = []
    if journal is None:
        return rows
    if status == "stale":
        rows.append((False, WARN_STALE))
    if status in ("ok", "stale"):
        total = counts["dungeons"] + counts["raids"]
        if journal.status != "ok" or counts["detailed"] < total:
            template = WARN_PARTIAL.get(journal.stopped, WARN_PARTIAL_OTHER)
            if journal.stopped == "error" and not counts["failed"]:
                template = WARN_PARTIAL_OTHER
            rows.append((True, template.format(detailed=counts["detailed"], total=total, failed=counts["failed"])))
        if journal.instances_cut:
            rows.append((True, WARN_CUT))
        if journal.sources["lootFilter"] == "player":
            rows.append((False, WARN_FILTER))
        rows += [(True, WARN_SKIPPED.format(kind=kind)) for kind, key in (("dungeon", "dungeons"), ("raid", "raids"))
                 if journal.skipped[key]]
    if journal.restore_failed:
        rows.append((False, WARN_RESTORE))
    return rows


def _readable(snap):
    """The journal when this app understands its layout, else None."""
    return snap.journal if snap.journal is not None and snap.journal.schema == SCHEMA else None


def report(snap, mtime, *, flavor=None, now=None):
    """The journal's state as a JSON-safe dict of counts and source names; no dungeon or boss text.

    `status` is "ok", "stale" (saved for another client build; the data is still usable), "missing"
    or "unsupported". `reason` and `message` are set for the last two. `flavor` is accepted for the
    same call shape as quests.report and is not used.
    """
    now = time.time() if now is None else now
    status, reason = _state(snap)
    journal = _readable(snap)
    counts = dict(journal.counts) if journal else _counts((), 0)
    warnings = [text for _, text in _warning_rows(journal, status, counts)]
    partial = status in ("ok", "stale") and (journal.status != "ok"
                                             or counts["detailed"] < counts["dungeons"] + counts["raids"])
    return {"status": status, "reason": reason, "message": MESSAGES.get(reason),
            "age_seconds": _age(now, mtime), "saved_age_seconds": _age(now, journal.saved_at) if journal else None,
            "build": journal.build if journal else None,
            "partial": partial, "stopped": journal.stopped if journal else None,
            "error_phase": journal.error_phase if journal else None,
            "restore_failed": bool(journal and journal.restore_failed),
            "counts": counts,
            "sources": dict(journal.sources) if journal else {key: "none" for key in SOURCE_KEYS},
            "skipped": dict(journal.skipped) if journal else {"dungeons": False, "raids": False},
            "warnings": warnings}


@lru_cache(maxsize=32768)
def _fold(text):
    """Text for comparing names: case, accents, punctuation and repeated spaces do not count."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(_NOT_WORD.sub(" ", _APOSTROPHES.sub("", text)).split())


def _rank(name, query, tokens, context):
    if not name:
        return None
    if name == query:
        return 0
    if name.startswith(query):
        return 1
    if f" {query} " in f" {name} ":
        return 2
    if query in name:
        return 3
    # Every word of the query, in any order. Words may also come from the context (a boss's dungeon,
    # a dungeon's tier), which tells two equal names apart, but at least one must be in the name.
    whole = f"{name} {context}"
    if all(token in whole for token in tokens) and any(token in name for token in tokens):
        return 4
    return None


def _is_kind(instance, kind):
    return kind not in KINDS or instance.raid == (kind == "raid")


def _matches(instances, query, scope):
    folded = _fold(query) if isinstance(query, str) else ""
    if not folded:
        return []
    tokens, found = folded.split(), []
    for instance in instances:
        name = _fold(instance.name)
        if scope != "boss":
            rank = _rank(name, folded, tokens, _fold(instance.tier_name or ""))
            if rank is not None:
                found.append(Match("instance", instance, None, rank))
        if scope != "instance":
            for encounter in instance.encounters:
                rank = _rank(_fold(encounter.name), folded, tokens, name)
                if rank is not None:
                    found.append(Match("boss", instance, encounter, rank))
    found.sort(key=lambda match: match.rank)    # stable, so equal ranks keep file order
    return found


def search(journal, query, *, kind=None, scope="both", limit=20):
    """Dungeons, raids and bosses whose name matches `query`, best rank first, then file order.

    `kind` ("dungeon" or "raid") keeps one type of instance and its bosses. `scope` ("instance" or
    "boss") keeps one type of match. `limit=None` returns every match.
    """
    if journal is None:
        return []
    found = _matches([i for i in journal.instances if _is_kind(i, kind)], query,
                     scope if scope in SCOPES else "both")
    return found if limit is None else found[:max(0, limit)]


def _count(number, word, plural=None):
    return f"{number} {word if number == 1 else plural or word + 's'}"


def kind_label(instance):
    return "raid" if instance.raid else "dungeon"


def difficulty_label(difficulty):
    """The difficulty an instance was read at, in words, or None when the export did not record one."""
    if not difficulty:
        return None
    return DIFFICULTIES.get(difficulty) or f"difficulty {difficulty}"


def _read_at(instance):
    label = difficulty_label(instance.difficulty) if instance.detail else None
    if not label:
        return []
    return [f"Read at {label}." if label.startswith("difficulty ") else f"Read at {label} difficulty."]


def index_lines(journal, *, kind=None):
    """One line per saved dungeon or raid, under its tier name when the game has tiers."""
    shown = [i for i in journal.instances if _is_kind(i, kind)]
    if not shown:
        return [f"The saved Dungeon Journal lists no {kind + 's' if kind in KINDS else 'dungeons or raids'}."]
    raids = sum(1 for i in shown if i.raid)
    parts = [_count(n, word) for n, word in ((len(shown) - raids, "dungeon"), (raids, "raid")) if n]
    lines = [f"Saved Dungeon Journal: {' and '.join(parts)}."]
    tier, headed = object(), False
    for instance in shown:
        if instance.tier != tier:
            tier = instance.tier
            if instance.tier_name:
                lines.append(f"{instance.tier_name}:")
                headed = True
            elif headed:
                lines.append("Other:")
        bosses = _count(len(instance.encounters), "boss", "bosses") if instance.encounters else "no bosses listed"
        note = "" if instance.detail else ", no boss details saved"
        lines.append(f"- {instance.name} ({kind_label(instance)}, {bosses}{note})")
    return lines


def instance_lines(instance):
    """A dungeon or raid: its name, the game's description and its boss list."""
    where = f", {instance.tier_name}" if instance.tier_name else ""
    lines = [f"{instance.name} ({kind_label(instance)}{where})"]
    if instance.text:
        lines.append(instance.text)
    if instance.encounters:
        lines.append(f"Bosses ({len(instance.encounters)}):")
        lines += [f"{number}. {encounter.name}" for number, encounter in enumerate(instance.encounters, 1)]
    else:
        lines.append(NO_BOSSES)
    if instance.encounters_cut:
        lines.append(MORE_BOSSES)
    lines += _read_at(instance)
    if not instance.detail:
        lines.append(NO_DETAIL)
    return lines


def boss_lines(instance, encounter, *, show="both"):
    """(head, abilities, loot) for one boss, each a list of lines; a part `show` leaves out is empty.

    For an instance saved without details, each requested part is the single NO_DETAIL line.
    """
    show = show if show in SHOWS else "both"
    head = [f"{encounter.name} ({instance.name}, {kind_label(instance)})"]
    if encounter.text:
        head.append(encounter.text)
    head += _read_at(instance)
    if not instance.detail:
        return head, [NO_DETAIL] if show != "loot" else [], [NO_DETAIL] if show != "abilities" else []
    abilities, loot = [], []
    if show != "loot":
        for section in encounter.sections:
            body = ": ".join(part for part in (section.title, section.text) if part)
            abilities.append(f"{'  ' * section.depth}- {body}")
        if not abilities:
            abilities.append(NO_ABILITIES)
        if encounter.sections_cut:
            abilities.append(MORE_ABILITIES)
    if show != "abilities":
        for item in encounter.loot:
            notes = ", ".join(part for part in (item.slot, item.armor) if part)
            loot.append(f"- {item.name}{f' ({notes})' if notes else ''}" if item.name else f"- item {item.id}")
        if not loot:
            loot.append(NO_LOOT)
        if encounter.loot_cut:
            loot.append(MORE_LOOT)
    return head, abilities, loot


def pages(lines, limit):
    """Join lines into pages of at most `limit` characters, breaking only between lines.

    At most MAX_PAGES pages; when more would follow, the last page ends with PAGES_CUT. A line
    longer than a page is clipped with an ellipsis.
    """
    limit = max(1, int(limit))
    done, current, size = [], [], 0

    def close():
        while current and not current[-1]:
            current.pop()
        if current:
            done.append(list(current))
        current.clear()

    for line in lines:
        line = str(line)
        if len(line) > limit:
            line = line[:limit - 1] + "…"
        if current and size + 1 + len(line) > limit:
            close()
        if not current:
            if not line:        # a page never starts with a blank line
                continue
            size = len(line)
        else:
            size += 1 + len(line)
        current.append(line)
    close()
    if len(done) > MAX_PAGES:
        done = done[:MAX_PAGES]
        last = done[-1]
        while last and len("\n".join(last + [PAGES_CUT])) > limit:
            last.pop()
        last.append(PAGES_CUT[:limit])
    return ["\n".join(page) for page in done]


def _cost(lines):
    """Characters the lines take when joined, counting one separator per line."""
    return sum(len(line) + 1 for line in lines)


def _fit(lines, room):
    """The leading lines that fit in `room` (see _cost), and how many were left out."""
    kept, used = [], 0
    for line in lines:
        used += len(line) + 1
        if used > room:
            break
        kept.append(line)
    return kept, len(lines) - len(kept)


def _more(count):
    return MORE_LINES.format(count=count, lines="line" if count == 1 else "lines")


_MORE_ROOM = len(_more(99999)) + 1


def _cut(lines, room):
    if _cost(lines) <= room:
        return list(lines)
    kept, lost = _fit(lines, room - _MORE_ROOM)
    return kept + [_more(lost)]


def _block(title, rows, room):
    """A titled block cut to `room`: (lines, rows left out). A title with no row under it is dropped."""
    if not rows:
        return [], 0
    kept, _ = _fit(["", title] + rows, room)
    if len(kept) < 3:
        return [], len(rows)
    return kept, len(rows) - (len(kept) - 2)


def _boss_view(head, abilities, loot, room):
    """Chat text for one boss. Over the limit, loot keeps up to 30% of it and abilities get the rest."""
    full = head + (["", "Abilities:"] + abilities if abilities else []) + (["", "Loot:"] + loot if loot else [])
    if _cost(full) <= room:
        return full
    room -= _MORE_ROOM + _cost(head)
    ability_cost = _cost(["", "Abilities:"] + abilities) if abilities else 0
    loot_part, loot_lost = _block("Loot:", loot, max(int(room * 0.3), room - ability_cost))
    ability_part, ability_lost = _block("Abilities:", abilities, room - _cost(loot_part))
    return head + ability_part + loot_part + [_more(ability_lost + loot_lost)]


def _best(found):
    return [match for match in found if match.rank == found[0].rank]


def _choice_lines(found):
    lines = [CHOICES]
    for match in found[:CHOICES_SHOWN]:
        instance = match.instance
        if match.kind == "boss":
            lines.append(f"- {match.encounter.name} ({instance.name})")
        else:
            where = f", {instance.tier_name}" if instance.tier_name else ""
            lines.append(f"- {instance.name} ({kind_label(instance)}{where})")
    if len(found) > CHOICES_SHOWN:
        lines.append(f"… and {len(found) - CHOICES_SHOWN} more.")
    return lines


def _resolve(journal, instance_query, boss_query, kind):
    """(found, instance, encounter, lines); `lines` is None for an instance or boss to render."""
    instances = [i for i in journal.instances if _is_kind(i, kind)]
    if not instance_query and not boss_query:
        return "index", None, None, index_lines(journal, kind=kind)
    if boss_query:
        named = _best(_matches(instances, instance_query, "instance")) if instance_query else []
        # An instance name that matches nothing does not hide the boss: every instance is searched.
        pool = [match.instance for match in named] or instances
        found = _matches(pool, boss_query, "boss")
        if not found and len(named) == 1:
            instance = named[0].instance
            lines = [NO_MATCH.format(query=boss_query)]
            if instance.encounters:
                lines.append(f"Bosses in {instance.name}: " + ", ".join(e.name for e in instance.encounters) + ".")
            return "none", instance, None, lines
    else:
        found = _matches(instances, instance_query, "instance")
    if not found:
        return "none", None, None, [NO_MATCH.format(query=boss_query or instance_query)]
    best = _best(found)
    if len(best) > 1:
        return "choices", None, None, _choice_lines(best)
    return best[0].kind, best[0].instance, best[0].encounter, None


def _page_number(page, total):
    number = _int(page)
    return max(1, min(total, number if number is not None else 1))


def lookup(snap, mtime, *, instance="", boss="", kind=None, show="both", page=1, paged=False,
           flavor=None, now=None, limit=CHAT_MAX):
    """Answer one lookup as a JSON-safe dict whose last key, `text`, is the readable answer.

    No names lists what is saved; `instance` alone resolves a dungeon or raid; `boss` alone searches
    every boss; both resolve the instance first. One match at the best rank wins and several give
    choices. `paged=True` is the agent form: `text` is page `page` of `pages`, and warnings stay in
    their own key. `paged=False` is the chat form: one text of at most `limit` characters, cut at a
    line end, with the warnings that apply to it at its end. A missing or unsupported journal
    returns its message.
    """
    info = report(snap, mtime, flavor=flavor, now=now)
    limit = _int(limit)
    limit = max(MIN_LIMIT, limit if limit is not None else CHAT_MAX)
    show = show if show in SHOWS else "both"
    found, chosen, encounter, hint = "none", None, None, None
    lines, parts = [info["message"]], None
    if info["status"] in ("ok", "stale"):
        found, chosen, encounter, lines = _resolve(snap.journal, clean(instance, NAME_MAX) or "",
                                                   clean(boss, NAME_MAX) or "", kind if kind in KINDS else None)
        if found == "index":
            hint = HINT_DUNGEON
        elif found == "instance":
            lines = instance_lines(chosen)
            hint = HINT_BOSS if chosen.detail and chosen.encounters else None
        elif found == "boss":
            head, abilities, loot = boss_lines(chosen, encounter, show=show)
            if chosen.detail:
                parts = (head, abilities, loot)
                lines = head + (["", "Abilities:"] + abilities if abilities else []) \
                    + (["", "Loot:"] + loot if loot else [])
            else:
                lines = head + [NO_DETAIL]
    number = total = 1
    if paged:
        chunks = pages(lines, limit - len(MORE_PAGES.format(page=MAX_PAGES, pages=MAX_PAGES, next=MAX_PAGES)) - 1)
        total = max(1, len(chunks))
        number = _page_number(page, total)
        text = chunks[number - 1] if chunks else ""
        if number < total:
            text += "\n" + MORE_PAGES.format(page=number, pages=total, next=number + 1)
    else:
        # One dungeon or boss does not repeat the warnings about the list as a whole.
        one = found in ("instance", "boss")
        tail = ([hint] if hint else []) + [text for whole_list, text in _warning_rows(
            _readable(snap), info["status"], info["counts"]) if not (one and whole_list)]
        room = limit + 1 - _cost(tail)
        text = "\n".join((_boss_view(*parts, room) if parts else _cut(lines, room)) + tail)
        if len(text) > limit:       # only a limit too small for the first lines and the warnings gets here
            text = text[:limit - 1] + "…"
    return {"status": info["status"], "reason": info["reason"], "found": found,
            "match": {"instance": chosen.name if chosen else None, "boss": encounter.name if encounter else None},
            "page": number, "pages": total, "counts": info["counts"], "warnings": info["warnings"], "text": text}
