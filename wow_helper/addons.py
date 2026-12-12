"""Installed addons and one character's enabled list: read, plan, and one bounded write.

The game keeps a character's addon choices in `WTF/Account/<ID>/<Realm>/<Character>/AddOns.txt`,
one `Folder: enabled` or `Folder: disabled` line per addon, and rewrites that file when it
exits. This module reads addon `.toc` headers and that list, plans the lines a player asked
to change, and holds the only code in the companion that writes a game file: `apply` and
`undo`. Both refuse unless the game is positively closed, change only the planned lines,
keep every other byte, save a backup first, and try the replacement once.

No Tk and no printing. Every exception message is fixed text without paths, account
folders, realms or character names. An addon missing from the list is "unlisted": its
in-game default is not known, so it is never reported as enabled or disabled and never
written unless a plan names it.
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import cached_property
import hashlib
import os
from pathlib import Path
import re
import stat
import time
import uuid

from . import wtf
from .chat import read_json, write_json
from .runtime_paths import runtime_root

CLIENT_INTERFACE = {"_forever_": 16001, "_classic_beta_": 16001}
TOC_SUFFIX = {"_forever_": "_Forever", "_classic_beta_": "_Forever"}
TOC_MAX_BYTES = 65536
STATE_MAX_BYTES = 262144
BACKUP_KEEP = 10
OWN = frozenset({wtf.ADDON, wtf.PROBE_ADDON})
SET_NAME_MAX = 40
SETS_MAX = 30
TITLE_MAX = 80
ADDONS_MAX = 2000
CHARACTERS_MAX = 500
DEPTH_MAX = 16
NOTES_MAX = 50
STORE_VERSION = 1
STATE_NAME = "AddOns.txt"
ENABLED, DISABLED, UNLISTED = "enabled", "disabled", "unlisted"
STATE_LABELS = {ENABLED: "enabled", DISABLED: "disabled", UNLISTED: "not set"}

_NOT_REGULAR = "The addon list is not a regular file inside this game folder. Nothing was changed."
_TOO_LARGE = "The addon list is too large to read."
_STILL_WRITING = "The game is still writing the addon list. Try again in a moment."
_READ_ONLY = "The addon list is read-only, so nothing was changed."
_BACKUP_FAILED = "A backup could not be saved, so nothing was changed."
_BACKUP_MISSING = "The backup for the last apply is missing or damaged, so nothing was restored."
_UNVERIFIED = "The addon list was written but could not be confirmed. Refresh to see its current state."
_WRONG_CHARACTER = "That review was made for a different character. Review again."
_UNDO_STALE = "The addon list changed after the last apply, so it was not restored."
_NO_CHANGES = "There are no changes to apply."
_BAD_REQUEST = "That addon change is not valid."
_STORE_FAILED = "Addon settings could not be saved."
_SET_NAME = "Give the set a name."
_SET_EMPTY = "There is nothing to save in this set yet."
_SETS_FULL = "Too many sets. Delete one first."

_FLAVOR = re.compile(r"_[A-Za-z0-9_]{1,40}_")
_KEY = re.compile(r"[0-9a-f]{16}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_BACKUP_NAME = re.compile(r"\d{8}T\d{12}Z-([0-9a-f]{8})\.txt")
_STATE_LINE = re.compile(rb"([^:\r\n]+): (enabled|disabled)[ \t\x0b\x0c]*(\r\n|\n|\r)?")
_UTF8_BOM = b"\xef\xbb\xbf"
_HEADER = re.compile(r"##\s*([^:\s][^:]*?)\s*:(.*)")
_BAD_FOLDER = re.compile(r'[\x00-\x1f\x7f:<>"/\\|?*]')
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
_ESCAPES = re.compile(r"\|\||\|[cC][0-9a-fA-F]{8}|\|[cC][nN][^:|]*:|\|[rR]|\|T[^|]*\|t|\|A[^|]*\|a"
                      r"|\|H[^|]*\|h|\|h|\|[nN]")
_JUNCTION_TAG = 0xA0000003     # the reparse tag of a Windows directory junction
# Control, zero-width, direction and byte-order-mark characters, built from code points so
# none of them sits unseen in this file.
_BOM = chr(0xFEFF)
_INVISIBLE = ((0x00, 0x1F), (0x7F, 0x9F), (0x200B, 0x200F), (0x2028, 0x202E), (0x2066, 0x2069),
              (0xFEFF, 0xFEFF))
_CONTROL = re.compile("[" + "".join(re.escape(chr(first)) + "-" + re.escape(chr(last))
                                    for first, last in _INVISIBLE) + "]")


class AddonsError(Exception):
    """An addon request was refused. Messages are fixed text and never contain paths."""

    message = "The addon request could not be completed."
    # Set on a write that went through but could not be read back: the file did change,
    # so the caller still needs the receipt to offer Undo.
    receipt = None

    def __init__(self, message=None):
        super().__init__(message or self.message)


class GameRunning(AddonsError):
    message = "WoW is running. Close the game before changing addons."


class GameUnknown(AddonsError):
    message = "Could not confirm WoW is closed, so nothing was changed."


class StaleState(AddonsError):
    message = "The addon list changed since it was read. Refresh, then review again."


class NoStateFile(AddonsError):
    message = "This character has no addon list yet. Log in once and change any addon in game."


class ReadFailed(AddonsError):
    message = "The addon list could not be read."


class WriteFailed(AddonsError):
    message = "The addon list could not be written. Nothing was changed."


@dataclass(frozen=True)
class TocInfo:
    title: str = ""
    notes: str = ""
    version: str = ""
    author: str = ""
    interfaces: tuple = ()
    required: tuple = ()
    optional: tuple = ()
    load_on_demand: bool = False
    saved_variables: tuple = ()


@dataclass(frozen=True)
class Addon:
    folder: str
    toc: TocInfo | None = None
    kind: str = "addon"        # addon | companion | no_toc
    compat: str = "unknown"    # ok | older | newer | unknown

    @property
    def title(self):
        """The cleaned `.toc` title, or the folder name when there is none."""
        return (self.toc.title if self.toc else "") or clean_title(self.folder, self.folder)


@dataclass(frozen=True)
class Inventory:
    flavor: str
    addons: tuple = ()
    found: bool = True         # False when no install holds an addon folder for this edition

    @cached_property
    def _index(self):
        return {addon.folder.casefold(): addon for addon in reversed(self.addons)}

    def get(self, folder):
        """The installed addon with this folder name, ignoring case, or None."""
        return self._index.get(folder.casefold()) if isinstance(folder, str) else None


@dataclass(frozen=True)
class Character:
    key: str
    realm: str
    name: str
    account_index: int
    path: Path = field(repr=False)   # the character's addon list; never shown or logged
    has_state: bool = False


@dataclass(frozen=True)
class StateLine:
    raw: bytes
    folder: str | None = None
    value: str | None = None   # enabled | disabled | None


@dataclass(frozen=True)
class StateFile:
    lines: tuple = ()
    fingerprint: tuple = (0, 0, "")   # (mtime_ns, size, sha256 hex)

    @cached_property
    def _index(self):
        found = {}
        for line in self.lines:
            if line.folder is not None:
                found.setdefault(line.folder.casefold(), []).append(line)
        return found


@dataclass(frozen=True)
class Change:
    folder: str
    before: str                # enabled | disabled | unlisted
    after: str                 # enabled | disabled
    reason: str = "you"        # you | dependency
    needed_by: str = ""        # for a dependency: the folder of the addon that requires it


@dataclass(frozen=True)
class Plan:
    character_key: str
    fingerprint: tuple
    changes: tuple = ()
    notes: tuple = ()


@dataclass(frozen=True)
class Receipt:
    character_key: str
    backup_name: str
    written_sha256: str
    changed: int = 0


@dataclass(frozen=True)
class Problem:
    folder: str
    kind: str                  # missing_dep | disabled_dep | out_of_date | no_toc
    other: str = ""


# ---- names and text ----

def valid_folder(name):
    """True for a name that can be an addon folder and one line of the addon list."""
    return (isinstance(name, str) and 0 < len(name) <= 128 and name == name.strip()
            and not name.endswith(".") and not _BAD_FOLDER.search(name) and not _CONTROL.search(name))


def is_blizzard(folder):
    """Built-in game modules. They are never listed, planned, written or stored in a set."""
    return isinstance(folder, str) and folder.casefold().startswith("blizzard_")


def _plain(text, limit):
    def swap(match):
        token = match.group(0)
        return "|" if token == "||" else " " if token in ("|n", "|N") else ""

    text = _ESCAPES.sub(swap, text if isinstance(text, str) else "")
    return " ".join(_CONTROL.sub(" ", text).split())[:limit].rstrip()


def clean_title(text, fallback=""):
    """Display text without the game's colour, texture and line codes; `fallback` when empty."""
    return _plain(text, TITLE_MAX) or _plain(fallback, TITLE_MAX)


def clean_set_name(text):
    """A set name: one line, no control characters, at most SET_NAME_MAX characters."""
    text = " ".join(text.split()) if isinstance(text, str) else ""
    name = _CONTROL.sub("", text).strip()[:SET_NAME_MAX].rstrip()
    if not name:
        raise AddonsError(_SET_NAME)
    return name


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---- .toc headers ----

def _names(value):
    return [name for name in (part.strip() for part in value.split(",")) if valid_folder(name)]


def _variables(value):
    return [name for name in (part.strip() for part in value.split(",")) if _VARIABLE.fullmatch(name)]


def _numbers(value):
    return re.findall(r"\d{1,9}", value)


def parse_toc(data):
    """Read the `## Key: value` header lines of a `.toc` file. Nothing else in it is used."""
    data = bytes(data)[:TOC_MAX_BYTES]
    if data.startswith(_UTF8_BOM):
        data = data[len(_UTF8_BOM):]
    fields = []
    for line in data.decode("utf-8", errors="replace").lstrip(_BOM).splitlines():
        match = _HEADER.fullmatch(line.strip())
        if match:
            fields.append((match.group(1).casefold(), match.group(2).strip()))

    def first(*keys):
        for wanted in keys:
            for key, value in fields:
                if key == wanted and value:
                    return value
        return ""

    def listed(test, split=_names):
        found, seen = [], set()
        for key, value in fields:
            for name in split(value) if test(key) else ():
                if name.casefold() not in seen and len(found) < 64:
                    seen.add(name.casefold())
                    found.append(name)
        return tuple(found)

    return TocInfo(
        title=clean_title(first("title", "title-enus")),
        notes=_plain(first("notes", "notes-enus"), 400),
        version=_plain(first("version"), 40),
        author=_plain(first("author"), TITLE_MAX),
        interfaces=tuple(int(number) for number in listed(
            lambda key: key == "interface" or key.startswith("interface-"), _numbers)),
        required=listed(lambda key: key.startswith(("dep", "requireddep"))),
        optional=listed(lambda key: key.startswith("optionaldep")),
        load_on_demand=first("loadondemand") == "1",
        saved_variables=listed(lambda key: key in ("savedvariables", "savedvariablespercharacter"), _variables),
    )


def _read_capped(path, limit):
    """A regular file's bytes, or None for a link, an oversize file or a read error."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return None
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError:
        return None
    return data if len(data) <= limit else None


def _pick(folder, flavor):
    try:
        entries = sorted((entry for entry in folder.iterdir() if entry.suffix.casefold() == ".toc"),
                         key=lambda entry: (entry.name.casefold(), entry.name))
    except OSError:
        return None
    found = []
    for entry in entries[:32]:
        data = _read_capped(entry, TOC_MAX_BYTES)
        if data is not None:
            found.append((entry, parse_toc(data)))
    own = folder.name.casefold()
    plain = [item for item in found if item[0].stem.casefold() == own]
    suffix = TOC_SUFFIX.get(flavor)
    if suffix:
        wanted = {own + suffix.casefold(), own + "-" + suffix.lstrip("_-").casefold()}
        for item in found:
            if item[0].stem.casefold() in wanted:
                return item
    client = CLIENT_INTERFACE.get(flavor)
    if client is not None:
        holding = [item for item in found if client in item[1].interfaces]
        for item in holding:
            if item[0].stem.casefold() == own:
                return item
        if holding:
            return holding[0]
    return plain[0] if plain else None


def pick_toc(folder, flavor):
    """The `.toc` this edition would use in an addon folder, or None.

    Order: `<Folder><edition suffix>.toc`, then any `.toc` that lists the client's interface
    number, then `<Folder>.toc`. Names match without case; links and oversize files are skipped.
    """
    picked = _pick(Path(folder), flavor)
    return picked[0] if picked else None


def _compat(info, flavor):
    client = CLIENT_INTERFACE.get(flavor)
    if client is None or info is None or not info.interfaces:
        return "unknown"
    if client in info.interfaces:
        return "ok"
    return "newer" if min(info.interfaces) > client else "older"


# ---- install, inventory and characters ----

def _flavor_folder(install_roots, flavor):
    """The edition folder both `scan` and `characters` use, so they always agree."""
    if not isinstance(flavor, str) or not _FLAVOR.fullmatch(flavor):
        return None
    fallback = None
    for root in install_roots or ():
        try:
            folder = Path(root) / flavor
            if (folder / "Interface" / "AddOns").is_dir():
                return folder
            if fallback is None and (folder / "WTF" / "Account").is_dir():
                fallback = folder
        except (OSError, TypeError, ValueError):
            continue
    return fallback


def _is_link(path):
    """True for a symbolic link or a Windows junction. An unreadable entry counts as one."""
    try:
        if os.path.islink(path):
            return True
        return getattr(os.lstat(path), "st_reparse_tag", 0) == _JUNCTION_TAG
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _subfolders(path):
    try:
        found = [entry for entry in path.iterdir() if not _is_link(entry) and entry.is_dir()]
    except OSError:
        return []
    return sorted(found, key=lambda entry: (entry.name.casefold(), entry.name))


def scan(install_roots, flavor):
    """The addons installed for one edition, from the first install that has an addon folder."""
    label = flavor if isinstance(flavor, str) else ""
    folder = _flavor_folder(install_roots, flavor)
    try:
        entries = sorted((folder / "Interface" / "AddOns").iterdir(),
                         key=lambda entry: (entry.name.casefold(), entry.name)) if folder else None
    except OSError:
        entries = None
    if entries is None:
        return Inventory(label, (), False)
    own = {name.casefold() for name in OWN}
    addons = []
    for entry in entries:
        name = entry.name
        try:
            if (name.startswith(".") or is_blizzard(name) or not valid_folder(name)
                    or entry.is_symlink() or not entry.is_dir()):
                continue
        except OSError:
            continue
        if len(addons) >= ADDONS_MAX:
            break
        picked = _pick(entry, flavor)
        info = picked[1] if picked else None
        kind = "no_toc" if info is None else "companion" if name.casefold() in own else "addon"
        addons.append(Addon(name, info, kind, _compat(info, flavor)))
    return Inventory(label, tuple(addons), True)


def characters(install_roots, flavor):
    """Every character folder of one edition, as a tuple of Character.

    `account_index` counts account folders from 1 in sorted order; the folder name itself is
    only hashed into `key` and used to open the file. Realm and character names are for the
    local window only.
    """
    folder = _flavor_folder(install_roots, flavor)
    if folder is None:
        return ()
    found = []
    for index, account in enumerate(_subfolders(folder / "WTF" / "Account"), 1):
        for realm in _subfolders(account):
            if realm.name.casefold() == "savedvariables":
                continue
            for person in _subfolders(realm):
                if len(found) >= CHARACTERS_MAX:
                    return tuple(found)
                target = person / STATE_NAME
                try:
                    has_state = not target.is_symlink() and target.is_file()
                except OSError:
                    has_state = False
                identity = "/".join(part.casefold() for part in (flavor, account.name, realm.name, person.name))
                key = hashlib.sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]
                found.append(Character(key, realm.name, person.name, index, target, has_state))
    return tuple(found)


# ---- the addon list ----

def _decode_name(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _entry(raw, first):
    """(leading bytes to keep, match or None) for one line. A byte-order mark may lead the file."""
    lead = _UTF8_BOM if first and raw.startswith(_UTF8_BOM) else b""
    return lead, _STATE_LINE.fullmatch(raw[len(lead):])


def parse_state(data, fingerprint=None):
    """Split an addon list into lines without losing a byte: joining `raw` gives `data` back.

    A line shaped `Folder: enabled` or `Folder: disabled` gets its folder and value; anything
    else is kept as it is with folder None.
    """
    data = bytes(data)
    lines = []
    for index, raw in enumerate(data.splitlines(keepends=True)):
        folder = value = None
        match = _entry(raw, index == 0)[1]
        if match:
            name = _decode_name(match.group(1))
            if valid_folder(name):
                folder, value = name, match.group(2).decode("ascii")
        lines.append(StateLine(raw, folder, value))
    if b"".join(line.raw for line in lines) != data:
        raise ReadFailed()
    return StateFile(tuple(lines), tuple(fingerprint) if fingerprint else (0, len(data), _sha256(data)))


def _read(path):
    """(bytes, stat before, stat after) for a regular addon list within the size cap."""
    try:
        if os.path.islink(path):
            raise ReadFailed()
        before = os.stat(path)
        if not stat.S_ISREG(before.st_mode):
            raise ReadFailed()
        if before.st_size > STATE_MAX_BYTES:
            raise ReadFailed(_TOO_LARGE)
        with open(path, "rb") as stream:
            data = stream.read(STATE_MAX_BYTES + 1)
        after = os.stat(path)
    except FileNotFoundError:
        raise NoStateFile() from None
    except OSError:
        raise ReadFailed() from None
    if len(data) > STATE_MAX_BYTES:
        raise ReadFailed(_TOO_LARGE)
    return data, before, after


def _same(first, second, data):
    return ((first.st_mtime_ns, first.st_size) == (second.st_mtime_ns, second.st_size)
            and len(data) == second.st_size)


def _current(path):
    """(bytes, fingerprint) from one read between two matching stats, for the write path."""
    data, before, after = _read(path)
    if not _same(before, after, data):
        raise StaleState()
    return data, (after.st_mtime_ns, after.st_size, _sha256(data))


def read_state(character, *, wait=0.3, sleep=None):
    """Read a character's addon list once its size and mtime hold still for `wait` seconds."""
    path = Path(character.path)
    data, before, _ = _read(path)
    if wait and wait > 0:
        (sleep or time.sleep)(wait)
    try:
        after = os.stat(path)
    except FileNotFoundError:
        raise NoStateFile() from None
    except OSError:
        raise ReadFailed() from None
    if not _same(before, after, data):
        raise ReadFailed(_STILL_WRITING)
    return parse_state(data, (after.st_mtime_ns, after.st_size, _sha256(data)))


def _values(state, folder):
    if state is None or not isinstance(folder, str):
        return []
    return [line.value for line in state._index.get(folder.casefold(), ())]


def state_of(state, folder):
    """'enabled', 'disabled' or 'unlisted' for one folder, ignoring case. The last line wins."""
    values = _values(state, folder)
    return values[-1] if values else UNLISTED


def _folded(wanted):
    return {folder.casefold(): bool(value) for folder, value in (wanted or {}).items() if isinstance(folder, str)}


def _effective(state, folded, folder):
    choice = folded.get(folder.casefold())
    return state_of(state, folder) if choice is None else ENABLED if choice else DISABLED


def effective_state(state, folder, wanted=None):
    """`state_of` after overlaying pending toggles (`wanted`: folder -> bool)."""
    return _effective(state, _folded(wanted), folder)


def listed_not_installed(inventory, state):
    """Folder names the list holds that are not installed, built-in modules left out."""
    found, seen = [], set()
    for line in state.lines if state is not None else ():
        key = line.folder.casefold() if line.folder is not None else None
        if key and key not in seen and not is_blizzard(line.folder) and inventory.get(line.folder) is None:
            seen.add(key)
            found.append(line.folder)
    return tuple(found)


def problems(inventory, state, wanted=None):
    """What would stop addons loading, as a tuple of Problem. `state` may be None.

    A folder without a `.toc` is always reported. An addon that is not disabled is reported
    when it is out of date or a required addon is not installed. A disabled requirement is
    reported for an enabled addon; an unlisted one is not, because its in-game default is
    not known.
    """
    folded, found = _folded(wanted), []
    for addon in inventory.addons:
        if addon.toc is None:
            found.append(Problem(addon.folder, "no_toc"))
            continue
        current = _effective(state, folded, addon.folder)
        if current == DISABLED:
            continue
        if addon.compat == "older":
            found.append(Problem(addon.folder, "out_of_date"))
        for dep in addon.toc.required:
            if is_blizzard(dep) or dep.casefold() == addon.folder.casefold():
                continue
            target = inventory.get(dep)
            if target is None:
                found.append(Problem(addon.folder, "missing_dep", dep))
            elif current == ENABLED and _effective(state, folded, target.folder) == DISABLED:
                found.append(Problem(addon.folder, "disabled_dep", target.folder))
    return tuple(found)


# ---- planning ----

def plan(character, state, wanted, *, inventory=None, include_deps=True):
    """The line changes for one character. Nothing is read or written here.

    Only folders in `wanted` (folder -> bool) are considered, and a toggle that changes
    nothing is dropped. With an inventory and `include_deps`, installed required addons that
    are disabled or unlisted are added with reason 'dependency'. Optional addons are never
    planned. Notes are plain sentences that use addon titles only.
    """
    if not isinstance(state, StateFile):
        raise NoStateFile()
    notes = []

    def note(text):
        if text not in notes:
            notes.append(text)

    def title(folder):
        addon = inventory.get(folder) if inventory is not None else None
        return addon.title if addon is not None else clean_title(folder, "An addon")

    def spelling(folder):
        listed = state._index.get(folder.casefold())
        if listed:
            return listed[0].folder
        addon = inventory.get(folder) if inventory is not None else None
        return addon.folder if addon is not None else folder

    def change(folder, enable, reason, needed_by=""):
        after = ENABLED if enable else DISABLED
        values = _values(state, folder)
        if values and all(value == after for value in values):
            return None
        before = next((value for value in reversed(values) if value != after), UNLISTED)
        return Change(spelling(folder), before, after, reason, needed_by)

    chosen = {}
    for folder, value in dict(wanted or {}).items():
        if not valid_folder(folder) or not isinstance(value, bool):
            raise AddonsError(_BAD_REQUEST)
        if is_blizzard(folder):
            note("Blizzard addons are left as they are.")
            continue
        chosen[folder.casefold()] = (folder, value)

    changes, planned = [], {}
    for key in sorted(chosen):
        folder, value = chosen[key]
        if (inventory is not None and inventory.found and inventory.get(folder) is None
                and not _values(state, folder)):
            note(f"{title(folder)} is not installed and not in the list, so it was left out.")
            continue
        item = change(folder, value, "you")
        if item is not None:
            changes.append(item)
            planned[key] = item

    if inventory is not None:
        queue = deque((item.folder, 0) for item in changes if item.after == ENABLED)
        seen = {folder.casefold() for folder, _ in queue}
        while queue:
            folder, depth = queue.popleft()
            addon = inventory.get(folder)
            if addon is None or addon.toc is None:
                continue
            for dep in addon.toc.required:
                key = dep.casefold()
                if is_blizzard(dep) or key == addon.folder.casefold():
                    continue
                target = inventory.get(dep)
                if target is None:
                    note(f"{addon.title} needs {clean_title(dep, 'another addon')}, which is not installed.")
                    continue
                if key in chosen:
                    follow = chosen[key][1]
                    if not follow:
                        note(f"{addon.title} needs {target.title}, which you are turning off.")
                elif key in planned:
                    follow = True
                else:
                    item = change(target.folder, True, "dependency", addon.folder)
                    follow = item is None or include_deps
                    if item is not None and include_deps:
                        changes.append(item)
                        planned[key] = item
                    elif item is not None:
                        label = "disabled" if item.before == DISABLED else "not set"
                        note(f"{addon.title} needs {target.title}, which is {label}.")
                if follow and key not in seen:
                    if depth >= DEPTH_MAX:
                        note("Some required addons are nested too deeply to follow.")
                        continue
                    seen.add(key)
                    queue.append((target.folder, depth + 1))

        # Addons this plan leaves alone that are enabled and need something being turned off.
        # One this plan enables was already handled above.
        turning_off = [item for item in changes if item.after == DISABLED]
        for addon in inventory.addons if turning_off else ():
            if (addon.toc is None or addon.folder.casefold() in planned
                    or state_of(state, addon.folder) != ENABLED):
                continue
            needs = {dep.casefold() for dep in addon.toc.required}
            for item in turning_off:
                if item.folder.casefold() in needs:
                    note(f"{addon.title} needs {title(item.folder)} and stays enabled.")

    if len(notes) > NOTES_MAX:
        notes = notes[:NOTES_MAX] + [f"And {len(notes) - NOTES_MAX} more notes."]
    return Plan(character.key, tuple(state.fingerprint), tuple(changes), tuple(notes))


def _newline(state):
    for line in reversed(state.lines):
        for ending in (b"\r\n", b"\n", b"\r"):
            if line.raw.endswith(ending):
                return ending
    return b"\r\n"


def render(state, plan):
    """The new file bytes: planned lines rewritten in place, every other line untouched.

    A rewritten line keeps its original spelling and its own line ending. Lines for folders
    not yet listed are appended, using the file's line ending (CRLF when it has none). The
    result always ends with a line ending.
    """
    targets = {}
    for item in plan.changes:
        if not valid_folder(item.folder) or is_blizzard(item.folder) or item.after not in (ENABLED, DISABLED):
            raise AddonsError(_BAD_REQUEST)
        targets[item.folder.casefold()] = item
    newline, out, written = _newline(state), [], set()
    for index, line in enumerate(state.lines):
        item = targets.get(line.folder.casefold()) if line.folder is not None else None
        if item is None:
            out.append(line.raw)
            continue
        lead, match = _entry(line.raw, index == 0)
        if match is None:
            raise AddonsError(_BAD_REQUEST)
        out.append(lead + match.group(1) + b": " + item.after.encode("ascii") + (match.group(3) or b""))
        written.add(line.folder.casefold())
    if out and not out[-1].endswith((b"\n", b"\r")):
        out.append(newline)
    for key, item in targets.items():
        if key not in written:
            out.append(item.folder.encode("utf-8") + b": " + item.after.encode("ascii") + newline)
    return b"".join(out)


def _check_render(state, plan, new):
    """Refuse a rendering that touches anything but the planned lines."""
    targets = {item.folder.casefold(): item.after for item in plan.changes}

    def untouched(line):
        return line.folder is None or line.folder.casefold() not in targets

    result = parse_state(new)
    kept = [line.raw for line in state.lines if untouched(line)]
    last = state.lines[-1] if state.lines else None
    if last is not None and untouched(last) and not last.raw.endswith((b"\n", b"\r")):
        kept[-1] = kept[-1] + _newline(state)
    ok = (kept == [line.raw for line in result.lines if untouched(line)]
          and len(new) <= STATE_MAX_BYTES and new.endswith((b"\n", b"\r")))
    for key, after in targets.items():
        values = _values(result, key)
        ok = ok and bool(values) and all(value == after for value in values)
    if not ok:
        raise WriteFailed()


# ---- the write path ----

def _require_closed(status_fn):
    try:
        status = status_fn()
    except Exception:
        raise GameUnknown() from None
    if status == "running":
        raise GameRunning()
    if status != "closed":
        raise GameUnknown()


def _checked_target(character):
    """The character's addon list path, refused unless it is a plain file in the account tree."""
    path = Path(character.path)
    try:
        account_root = path.parents[3]
        shaped = (path.name.casefold() == STATE_NAME.casefold()
                  and account_root.name.casefold() == "account"
                  and account_root.parent.name.casefold() == "wtf"
                  and bool(_FLAVOR.fullmatch(account_root.parent.parent.name)))
    except IndexError:
        shaped = False
    if not shaped:
        raise WriteFailed(_NOT_REGULAR)
    try:
        if not os.path.lexists(path):
            raise NoStateFile()
        if any(_is_link(part) for part in (path, path.parent, path.parents[1], path.parents[2])):
            raise WriteFailed(_NOT_REGULAR)
        inside = path.resolve(strict=True).relative_to(account_root.resolve(strict=True))
        regular = stat.S_ISREG(os.lstat(path).st_mode)
    except FileNotFoundError:
        raise NoStateFile() from None
    except (OSError, ValueError, RuntimeError):
        raise WriteFailed(_NOT_REGULAR) from None
    if not regular or len(inside.parts) != 4 or inside.name.casefold() != STATE_NAME.casefold():
        raise WriteFailed(_NOT_REGULAR)
    return path


def _require_writable(path):
    """Refuse a list the player locked: the read-only attribute, or an access list that denies writing.

    The swap itself needs only permission to replace the file, so a deny-write access list
    would be overridden and lost. Opening the file for update, without writing or truncating,
    asks the same question the lock answers.
    """
    try:
        writable = bool(os.stat(path).st_mode & stat.S_IWRITE) and os.access(path, os.W_OK)
    except FileNotFoundError:
        raise NoStateFile() from None
    except OSError:
        raise WriteFailed() from None
    if not writable:
        raise WriteFailed(_READ_ONLY)
    try:
        with open(path, "r+b"):
            pass
    except FileNotFoundError:
        raise NoStateFile() from None
    except PermissionError:
        raise WriteFailed(_READ_ONLY) from None
    except OSError:
        raise WriteFailed() from None


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _save_backup(backup_root, key, data, now):
    """Write the original bytes under `<backup_root>/<key>/`.

    Returns (file name, created): created is False when an identical backup was already
    there, so a failed write must not remove it.
    """
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise WriteFailed(_BACKUP_FAILED)
    moment = now if isinstance(now, datetime) else datetime.now(timezone.utc)
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    name = f"{moment:%Y%m%dT%H%M%S%f}Z-{_sha256(data)[:8]}.txt"
    folder = Path(backup_root) / key
    target, created = folder / name, False
    try:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as stream:
                created = True
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
        saved = _read_capped(target, STATE_MAX_BYTES)
    except OSError:
        saved = None
    if saved != data:
        if created:
            _discard(target)
        raise WriteFailed(_BACKUP_FAILED)
    return name, created


def _prune_backups(backup_root, key, keep_name):
    """Keep the newest BACKUP_KEEP backups for one character, always including `keep_name`.

    Called only after a write replaced the file, so a failed attempt never pushes out the
    backup behind the last receipt.
    """
    folder = Path(backup_root) / key
    try:
        older = sorted(entry.name for entry in folder.iterdir()
                       if _BACKUP_NAME.fullmatch(entry.name) and entry.name != keep_name)
        for extra in older[:max(0, len(older) - (BACKUP_KEEP - 1))]:
            if not (folder / extra).is_symlink() and (folder / extra).is_file():
                _discard(folder / extra)
    except OSError:
        pass


def _load_backup(backup_root, receipt):
    key, name = receipt.character_key, receipt.backup_name
    match = _BACKUP_NAME.fullmatch(name) if isinstance(name, str) else None
    if not isinstance(key, str) or not _KEY.fullmatch(key) or match is None:
        raise ReadFailed(_BACKUP_MISSING)
    data = _read_capped(Path(backup_root) / key / name, STATE_MAX_BYTES)
    if data is None or _sha256(data)[:8] != match.group(1):
        raise ReadFailed(_BACKUP_MISSING)
    return data


def _replace(path, data, fingerprint):
    """Swap in `data` through a temporary file beside the target. One attempt, no retry."""
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    created = done = False
    try:
        with temporary.open("xb") as stream:
            created = True
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            check = os.lstat(path)
        except FileNotFoundError:
            raise NoStateFile() from None
        if (not stat.S_ISREG(check.st_mode)
                or (check.st_mtime_ns, check.st_size) != (fingerprint[0], fingerprint[1])):
            raise StaleState()
        os.replace(temporary, path)
        done = True
    except OSError:
        raise WriteFailed() from None
    finally:
        if created and not done:
            _discard(temporary)


def _verify(path, digest):
    try:
        data, _ = _current(path)
    except AddonsError:
        raise WriteFailed(_UNVERIFIED) from None
    if _sha256(data) != digest:
        raise WriteFailed(_UNVERIFIED)


def apply(character, plan, *, status_fn, backup_root, now=None):
    """Write one reviewed plan to one character's addon list and return a Receipt.

    Checks run in this order and the first failure stops everything: the game must be
    positively closed; the plan must belong to this character and hold a change; the file
    must be a plain file inside the account tree; its content must be exactly what the plan
    was made from; it must be writable. Then the original bytes are saved as a backup, the
    new bytes replace the file in a single attempt, and the result is read back. The file is
    never created and a read-only attribute is never cleared. A failed attempt removes its own
    backup; older backups are trimmed only after the file was replaced. When the read-back
    fails the WriteFailed carries the receipt, because the file did change.
    """
    _require_closed(status_fn)
    if not isinstance(plan, Plan) or plan.character_key != character.key:
        raise StaleState(_WRONG_CHARACTER)
    if not plan.changes:
        raise AddonsError(_NO_CHANGES)
    path = _checked_target(character)
    data, fingerprint = _current(path)
    if fingerprint != tuple(plan.fingerprint):
        raise StaleState()
    state = parse_state(data, fingerprint)
    new = render(state, plan)
    if new == data:
        raise AddonsError(_NO_CHANGES)
    _check_render(state, plan, new)
    _require_writable(path)
    backup_name, created = _save_backup(backup_root, character.key, data, now)
    try:
        _replace(path, new, fingerprint)
    except AddonsError:
        # The file was not replaced, so this attempt's backup is a copy of the current list.
        if created:
            _discard(Path(backup_root) / character.key / backup_name)
        raise
    receipt = Receipt(character.key, backup_name, _sha256(new), len(plan.changes))
    _prune_backups(backup_root, character.key, backup_name)
    try:
        _verify(path, receipt.written_sha256)
    except WriteFailed as error:
        error.receipt = receipt
        raise
    return receipt


def undo(character, receipt, *, status_fn, backup_root):
    """Put back the bytes saved by the apply that produced `receipt`.

    The same gate and file checks as `apply`. It restores only while the file still holds
    exactly what that apply wrote; otherwise StaleState. Returns the restored sha256.
    """
    _require_closed(status_fn)
    if not isinstance(receipt, Receipt) or receipt.character_key != character.key:
        raise StaleState(_WRONG_CHARACTER)
    path = _checked_target(character)
    original = _load_backup(backup_root, receipt)
    data, fingerprint = _current(path)
    if _sha256(data) != receipt.written_sha256:
        raise StaleState(_UNDO_STALE)
    _require_writable(path)
    _replace(path, original, fingerprint)
    _verify(path, _sha256(original))
    return _sha256(original)


# ---- report ----

def report_text(inventory, state=None, *, max_chars=None):
    """A plain list of installed addons: title, version, state, and an out-of-date mark.

    No character, realm, account or path. Without `state` the state column is left out.
    `max_chars` shortens the list and says how many addons were left off.
    """
    header = f"Addons ({wtf.edition_label(inventory.flavor)}): {len(inventory.addons)} installed"
    rows = []
    for addon in sorted(inventory.addons, key=lambda item: (item.title.casefold(), item.folder.casefold())):
        parts = [addon.title]
        if addon.toc is not None and addon.toc.version:
            parts.append(addon.toc.version)
        if state is not None:
            parts.append(STATE_LABELS[state_of(state, addon.folder)])
        if addon.toc is None:
            parts.append("[no toc file]")
        elif addon.compat == "older":
            parts.append("[out of date]")
        rows.append("  ".join(parts))
    lines = [header]
    for index, row in enumerate(rows):
        if max_chars is not None and sum(len(line) + 1 for line in lines) + len(row) + 24 > max_chars:
            lines.append(f"… and {len(rows) - index} more.")
            break
        lines.append(row)
    return "\n".join(lines)


# ---- sets ----

def _clean_set(addon_set):
    found = {}
    for folder, value in addon_set.items() if isinstance(addon_set, dict) else ():
        if valid_folder(folder) and not is_blizzard(folder) and isinstance(value, bool) and len(found) < ADDONS_MAX:
            for other in [name for name in found if name.casefold() == folder.casefold()]:
                del found[other]
            found[folder] = value
    return found


def set_from_state(inventory, state, wanted=None):
    """folder -> bool for every installed addon that is explicitly enabled or disabled.

    `wanted` overlays pending toggles. Unlisted addons are left out: a set does not guess.
    """
    folded, found = _folded(wanted), {}
    for addon in inventory.addons:
        current = _effective(state, folded, addon.folder)
        if current != UNLISTED and not is_blizzard(addon.folder):
            found[addon.folder] = current == ENABLED
    return found


def wanted_for_set(addon_set, inventory, state):
    """(toggles that make the character match the set, set entries that are not installed).

    Only installed addons are toggled and entries that already match are dropped. Addons the
    set does not name are left alone.
    """
    wanted, missing = {}, []
    for folder, value in _clean_set(addon_set).items():
        addon = inventory.get(folder)
        if addon is None:
            missing.append(folder)
            continue
        values = _values(state, addon.folder)
        after = ENABLED if value else DISABLED
        if not values or any(current != after for current in values):
            wanted[addon.folder] = value
    return wanted, missing


# ---- local store ----

def default_store_path():
    return runtime_root() / "addons" / "addons.json"


def default_backup_root():
    return runtime_root() / "addons" / "backups"


def _receipt_fields(key, value):
    if not (isinstance(key, str) and _KEY.fullmatch(key) and isinstance(value, dict)):
        return None
    name, digest, changed = value.get("backup_name"), value.get("written_sha256"), value.get("changed")
    if not (isinstance(name, str) and _BACKUP_NAME.fullmatch(name) and isinstance(digest, str)
            and _SHA256.fullmatch(digest)):
        return None
    changed = changed if isinstance(changed, int) and not isinstance(changed, bool) and changed >= 0 else 0
    return {"backup_name": name, "written_sha256": digest, "changed": changed}


def _clean_store(data):
    data = data if isinstance(data, dict) else {}
    last = data.get("last_character")
    receipts, sets = {}, {}
    stored = data.get("receipts")
    for key, value in stored.items() if isinstance(stored, dict) else ():
        fields = _receipt_fields(key, value)
        if fields is not None and len(receipts) < CHARACTERS_MAX:
            receipts[key] = fields
    stored = data.get("sets")
    for name, entries in stored.items() if isinstance(stored, dict) else ():
        try:
            name = clean_set_name(name)
        except AddonsError:
            continue
        entries = _clean_set(entries)
        if entries and len(sets) < SETS_MAX and name.casefold() not in {other.casefold() for other in sets}:
            sets[name] = entries
    return {"version": STORE_VERSION,
            "last_character": last if isinstance(last, str) and _KEY.fullmatch(last) else "",
            "receipts": receipts, "sets": sets}


def load_store(path=None):
    """The local addon settings: {version, last_character, receipts, sets}. Never raises."""
    return _clean_store(read_json(Path(path) if path is not None else default_store_path()))


def save_store(path, data):
    """Save the local addon settings. They hold keys, backup file names and addon folder names only."""
    try:
        write_json(Path(path) if path is not None else default_store_path(), _clean_store(data))
    except OSError:
        raise AddonsError(_STORE_FAILED) from None


def remember_receipt(store, receipt):
    """A new store that holds `receipt` as its character's last apply."""
    store = _clean_store(store)
    fields = _receipt_fields(receipt.character_key, {
        "backup_name": receipt.backup_name, "written_sha256": receipt.written_sha256, "changed": receipt.changed})
    if fields is None:
        raise AddonsError(_BAD_REQUEST)
    store["receipts"][receipt.character_key] = fields
    return store


def receipt_for(store, character_key):
    """The stored Receipt for one character key, or None."""
    fields = _clean_store(store)["receipts"].get(character_key) if isinstance(character_key, str) else None
    if fields is None:
        return None
    return Receipt(character_key, fields["backup_name"], fields["written_sha256"], fields["changed"])


def forget_receipt(store, character_key):
    """A new store without the receipt for one character key."""
    store = _clean_store(store)
    store["receipts"].pop(character_key, None)
    return store


def set_names(store):
    """Saved set names in display order."""
    return sorted(_clean_store(store)["sets"], key=lambda name: (name.casefold(), name))


def save_set(store, name, addon_set):
    """A new store with the set saved under `name`; a name that differs only by case replaces it."""
    name, entries, store = clean_set_name(name), _clean_set(addon_set), _clean_store(store)
    if not entries:
        raise AddonsError(_SET_EMPTY)
    same = [other for other in store["sets"] if other.casefold() == name.casefold()]
    if not same and len(store["sets"]) >= SETS_MAX:
        raise AddonsError(_SETS_FULL)
    for other in same:
        del store["sets"][other]
    store["sets"][name] = entries
    return store


def delete_set(store, name):
    """A new store without the named set (case ignored). An unknown name changes nothing."""
    store = _clean_store(store)
    wanted = " ".join(name.split()).casefold() if isinstance(name, str) else ""
    for other in [other for other in store["sets"] if other.casefold() == wanted]:
        del store["sets"][other]
    return store
