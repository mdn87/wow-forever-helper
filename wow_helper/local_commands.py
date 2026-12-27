"""Slash commands the companion answers itself, from local data, with no AI turn.

`handle` owns only the names in NAMES, so the engine's existing commands keep precedence.
The snapshot commands read the companion addon's SavedVariables through the restricted
parser, read-only. Replies never contain paths or account folder names. Nothing here
touches Tk: opening a window or copying text is a request emitted to the window.
/dungeon and /boss answer from the Dungeon Journal the addon saved after /wdj in game.
"""

import difflib
import re
import time

from . import character, dungeon_journal, quests, savedvars, wtf

NAMES = ("quests", "char", "character", "status", "addons", "notes", "copy", "dungeon", "boss", "update", "updates", "snap", "voice")
# Commands the engine already answers; listed so a near miss can be pointed at them.
KNOWN_ELSEWHERE = ("help", "feedback", "bug", "commands", "instructions", "memory", "model", "wowcompanion")
# Real game and addon chat commands that sit within the cutoff of a name above. Typed
# alone they are a question about the game, so they go to the AI and are never "corrected".
GAME_COMMANDS = frozenset({"bg", "chat", "questie"})
QUERY_LIMIT = 200
READ_WAIT = 0.3
SUGGEST_CUTOFF = 0.75
NO_SNAPSHOT = "No WoW snapshot found for {edition}. Run /reload in game first."
READ_FAILED = "Snapshot could not be read."
# The addon's own game command: typed here it would reach the AI, so it gets this answer instead.
IN_GAME_ONLY = "Type /wdj in the game's chat, not here. Then /reload so the companion can read it."

_PLAIN = re.compile(r"/(quests|character|char|status|copy)", re.IGNORECASE)
_SNAP = re.compile(r"/snap", re.IGNORECASE)
_VOICE = re.compile(r"/voice", re.IGNORECASE)
_OPENER = re.compile(r"/(addons|notes)(?:[ \t]+(\S.*))?", re.IGNORECASE)
_UPDATES = re.compile(r"/updates?", re.IGNORECASE)
_LOOKUP = re.compile(r"/(dungeon|boss)(?:[ \t]+(\S.*))?", re.IGNORECASE)
_ONE_TOKEN = re.compile(r"/[a-z]+")
_GAME_ONLY = re.compile(r"/wdj(?:\s.*)?", re.IGNORECASE | re.DOTALL)


class _Unavailable(Exception):
    """A snapshot command cannot answer; the message is the fixed, path-free reply."""


def help_lines():
    """Lines for the /help list, in the same form as the engine's own entries."""
    return [
        "- `/quests` — show your quest plan from the last game snapshot",
        "- `/char` (or `/character`) — show gold, bags, durability and item level from the last game snapshot",
        "- `/status` — show the game edition, AI access, mode, observer and snapshot age",
        "- `/addons [filter]` — open the addon manager",
        "- `/notes [search]` — open your saved notes",
        "- `/dungeon [name]` — open the Dungeon journal, or show one dungeon or raid from the saved game journal",
        "- `/boss [name]` — open the Dungeon journal, or show one boss's abilities and loot",
        "- `/copy` — copy the last reply",
        "- `/snap` — stage one fresh, privacy-masked WoW screenshot for your next question",
        "- `/voice` — open Live voice settings and transcript (never starts listening automatically)",
        "- `/update` (or `/updates`) — open Check for updates",
    ]


def matches(text):
    """Pure predicate: True when `text` is handled locally by this module without an AI turn."""
    if not isinstance(text, str):
        return False
    message = text.strip()
    if not message:
        return False
    if (
        _GAME_ONLY.fullmatch(message)
        or _PLAIN.fullmatch(message)
        or _SNAP.fullmatch(message)
        or _VOICE.fullmatch(message)
        or _OPENER.fullmatch(message)
        or _UPDATES.fullmatch(message)
        or _LOOKUP.fullmatch(message)
    ):
        return True
    return unknown_slash(message) is not None


def handle(engine, text, *, now=None):
    """The reply for one of this module's commands, or None when the message is not one."""
    if not isinstance(text, str):
        return None
    message = text.strip()
    if _GAME_ONLY.fullmatch(message):
        return IN_GAME_ONLY
    match = _PLAIN.fullmatch(message)
    if match:
        name = match.group(1).casefold()
        if name == "quests":
            return _quests(engine, now)
        if name in ("char", "character"):
            return _character(engine, now)
        if name == "status":
            return _status(engine, now)
        return _copy(engine)
    match = _OPENER.fullmatch(message)
    if match:
        query = (match.group(2) or "").strip()[:QUERY_LIMIT].strip()
        if match.group(1).casefold() == "addons":
            engine._emit("open_addons", query=query)
            return f'Opened the addon manager filtered for "{query}".' if query else "Opened the addon manager."
        engine._emit("open_notes", query=query)
        return f'Opened saved notes filtered for "{query}".' if query else "Opened saved notes."
    if _UPDATES.fullmatch(message):
        # Opens the window only; checking, downloading and installing stay on its own buttons.
        engine._emit("open_updates")
        return "Opened Check for updates."
    if _SNAP.fullmatch(message):
        # Stages one masked frame locally; nothing leaves the machine.
        engine._emit("stage_snap")
        return "Capturing one privacy-masked WoW screenshot to stage locally…"
    if _VOICE.fullmatch(message):
        # Opens the Live voice dialog only; never starts listening or sharing automatically.
        engine._emit("open_live_voice")
        return "Opened Live voice settings and transcript."
    match = _LOOKUP.fullmatch(message)
    if match:
        query = (match.group(2) or "").strip()[:QUERY_LIMIT].strip()[:dungeon_journal.NAME_MAX].strip()
        if not query:
            # The bare word is also what the quick actions palette sends, so it opens the window.
            engine._emit("open_dungeon_journal", query="")
            return "Opened the Dungeon journal."
        if match.group(1).casefold() == "dungeon":
            return _journal(engine, now, instance=query)
        return _journal(engine, now, boss=query)
    return None


def unknown_slash(text):
    """A local hint for a one-word slash command that nearly matches a companion command.

    Anything with arguments, several lines, a real game command or no near match returns
    None, so it still reaches the AI as a question.
    """
    if not isinstance(text, str):
        return None
    token = text.strip().casefold()
    if not _ONE_TOKEN.fullmatch(token):
        return None
    name = token[1:]
    known = NAMES + KNOWN_ELSEWHERE
    if name in known or name in GAME_COMMANDS:
        return None
    close = difflib.get_close_matches(name, known, n=1, cutoff=SUGGEST_CUTOFF)
    if not close:
        return None
    return f"Not a companion command. Did you mean `/{close[0]}`? Type /help for the list."


def _flavor(engine):
    return engine.narrative.data["edition"]


def _newest(engine, flavor):
    """The newest snapshot file for the session's edition; raises _Unavailable with the reply text."""
    try:
        found = wtf.newest(engine._wow_roots(), only=flavor)
    except OSError:
        raise _Unavailable(READ_FAILED) from None
    if not found:
        raise _Unavailable(NO_SNAPSHOT.format(edition=wtf.edition_label(flavor)))
    return found[1]


def _read(engine, flavor):
    path = _newest(engine, flavor)
    try:
        return savedvars.read_stable(path, wait=READ_WAIT)
    except savedvars.SavedVariablesError as error:
        raise _Unavailable(str(error)) from None
    except OSError:
        raise _Unavailable(READ_FAILED) from None


def _report(engine, now, build):
    """Read the snapshot and build one report's text; a failure becomes its path-free message."""
    flavor = _flavor(engine)
    try:
        parsed, mtime = _read(engine, flavor)
        return build(parsed, mtime, flavor, time.time() if now is None else now)
    except (_Unavailable, savedvars.SavedVariablesError) as error:
        return str(error)


def _journal(engine, now, **names):
    """One dungeon, raid or boss from the saved Dungeon Journal, as chat text; failures are fixed text."""
    flavor = _flavor(engine)
    try:
        path = _newest(engine, flavor)
    except _Unavailable as error:
        return str(error)
    try:
        snap, mtime = dungeon_journal.read_cached(path, wait=READ_WAIT)
    except savedvars.SavedVariablesError as error:
        return str(error)
    except OSError:
        return READ_FAILED
    at = time.time() if now is None else now
    return dungeon_journal.lookup(snap, mtime, flavor=flavor, now=at, **names)["text"]


def _quests(engine, now):
    return _report(engine, now, lambda parsed, mtime, flavor, at: quests.as_text(
        quests.report(quests.load(parsed), mtime, flavor=flavor, now=at)))


def _character(engine, now):
    return _report(engine, now, lambda parsed, mtime, flavor, at: character.as_text(
        character.report(parsed, mtime, flavor=flavor, now=at)))


def _snapshot_age(engine, flavor, now):
    try:
        mtime = _newest(engine, flavor).stat().st_mtime
    except _Unavailable as error:
        return "none found. Run /reload in game first." if str(error) != READ_FAILED else "could not be read."
    except OSError:
        return "could not be read."
    return quests.age_text(max(0, int((time.time() if now is None else now) - mtime)))


def _status(engine, now):
    flavor = _flavor(engine)
    mode = "Simple" if engine.simple_mode else "Advanced" if engine.advanced_mode else "Beginner"
    if not engine.armed:
        observer = "paused"
    elif getattr(engine, "wow_status", None) == "waiting_for_wow":
        observer = "on, waiting for WoW"
    else:
        observer = "observing"
    return "\n".join([
        "Companion status:",
        f"- Game edition: {wtf.edition_label(flavor)}",
        f"- AI access: {engine.api_status_summary()}",
        f"- Mode: {mode}",
        f"- Observer: {observer}",
        f"- Snapshot: {_snapshot_age(engine, flavor, now)}",
    ])


def _copy(engine):
    meta = engine.meta if isinstance(engine.meta, dict) else {}
    transcript = meta.get("transcript")
    replies = [entry for entry in transcript if isinstance(entry, dict) and entry.get("role") == "assistant"
               and isinstance(entry.get("text"), str) and entry["text"].strip()] if isinstance(transcript, list) else []
    if not replies:
        return "There is no reply to copy yet."
    engine._emit("copy_last_reply")
    return "Copying the last reply to the clipboard."
