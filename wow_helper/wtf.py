"""Find WoW installs and the companion addon's SavedVariables. Paths are never printed.

An install root holds one folder per game flavour (`_retail_`, `_classic_`, `_forever_`,
...). Each flavour keeps account-wide SavedVariables under `WTF/Account/<ID>/SavedVariables/`.
The numeric account folder name is only used to open the file; it is never reported.
"""

import json
import re
import shutil
import sys
from pathlib import Path

from .runtime_paths import addon_source

ADDON = "WoWCompanion"
ADDON_SOURCE = addon_source(ADDON)
PROBE_ADDON = "WoWCompanionProbe"
PROBE_SOURCE = addon_source(PROBE_ADDON)
DEFAULT_ROOTS = (r"C:\Program Files (x86)\World of Warcraft", r"C:\Program Files\World of Warcraft")
UNINSTALL = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
EDITION_LABELS = {
    "_forever_": "Classic Forever",
    "_classic_beta_": "Classic Forever",
    "_classic_": "Classic",
    "_classic_era_": "Classic Era",
    "_retail_": "Retail",
}


def edition_label(flavor):
    """Human-readable game edition name for a WoW flavor folder (e.g. _forever_ -> Classic Forever)."""
    if not isinstance(flavor, str) or not flavor:
        return "Unknown"
    return EDITION_LABELS.get(flavor, flavor)


def registry_roots():
    """Install folders that Battle.net registered for uninstall (Windows only)."""
    if sys.platform != "win32":
        return []
    import winreg
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL) as key:
            for index in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, index)
                if "Warcraft" not in name:
                    continue
                with winreg.OpenKey(key, name) as sub:
                    try:
                        found.append(winreg.QueryValueEx(sub, "InstallLocation")[0])
                    except OSError:
                        pass
    except OSError:
        pass
    return found


def roots(configured=None):
    seen, result = set(), []
    for raw in ([configured] if configured else []) + registry_roots() + list(DEFAULT_ROOTS):
        path = Path(raw)
        key = str(path).casefold()
        if key not in seen and path.is_dir():
            seen.add(key)
            result.append(path)
    return result


def flavors(root):
    return sorted(p for p in Path(root).iterdir() if p.is_dir() and p.name.startswith("_") and p.name.endswith("_"))


def snapshots(install_roots):
    """(flavour name, file) for every companion SavedVariables file found."""
    for root in install_roots:
        for flavor in flavors(root):
            for path in flavor.glob(f"WTF/Account/*/SavedVariables/{ADDON}.lua"):
                yield flavor.name, path


def newest(install_roots, *, only=None):
    """The newest snapshot, optionally restricted to one flavour, or None."""
    found = []
    for flavor, path in snapshots(install_roots):
        if only is not None and flavor != only:
            continue
        try:
            found.append((path.stat().st_mtime, flavor, path))
        except OSError:
            continue
    if not found:
        return None
    _, flavor, path = max(found)
    return flavor, path


def flavor_of(path):
    """The flavour folder a file sits in, e.g. `_retail_`, or None."""
    for part in reversed(Path(path).parts):
        if len(part) > 2 and part.startswith("_") and part.endswith("_"):
            return part
    return None


def version_key(text):
    """The numbers of a version such as ``0.5.0``, ``v0.5.0`` or ``addon-v0.5.0`` as a tuple, or None.

    The addon packager replaces ``@project-version@`` with the tag name, so a site-built toc may say
    ``addon-v0.5.1``: https://github.com/BigWigsMods/packager/wiki/Repository-Keyword-Substitutions
    A suffix such as ``-beta`` is ignored. The value must start with the dotted numbers (after an
    optional ``v`` or ``word-v`` prefix) and have at least two parts, so junk such as a commit hash
    (``8f3c2a1``), a revision (``r42``) or a date (``2024-12-10``) reads as None and never counts as newer.
    """
    if not isinstance(text, str):
        return None
    match = re.match(r"\s*(?:[A-Za-z]+-)*[vV]?(\d{1,9}(?:\.\d{1,9})+)(?![\d.]*\d)(?:$|[^\d.])", text)
    return tuple(int(n) for n in match.group(1).split(".")) if match else None


def is_newer(installed, bundled):
    """True only when both versions read as numbers and ``installed`` is the higher one."""
    have, ship = version_key(installed), version_key(bundled)
    if have is None or ship is None:
        return False
    width = max(len(have), len(ship))
    return have + (0,) * (width - len(have)) > ship + (0,) * (width - len(ship))


def toc_version(path):
    """The ``## Version:`` value of one .toc file, or None when it is missing or unreadable."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("## Version:"):
            return line.split(":", 1)[1].strip() or None
    return None


def installed_version(folder, name=ADDON):
    """The highest version among an addon folder's ``<name>.toc`` and ``<name>_<client>.toc`` files.

    Addon sites may ship client-specific .toc files next to (or instead of) the plain one, and the
    game prefers those, so all of them count when deciding whether the copy there is newer.
    Suffixes such as _Forever, _Vanilla, _Classic: https://warcraft.wiki.gg/wiki/TOC_format
    """
    folder = Path(folder)
    found = []
    try:
        tocs = [p for p in folder.iterdir()
                if p.is_file() and p.suffix.casefold() == ".toc"
                and (p.stem == name or p.stem.startswith(f"{name}_"))]
    except OSError:
        return None
    for toc in sorted(tocs):
        version = toc_version(toc)
        if version is not None:
            found.append(version)
    if not found:
        return None
    return max(found, key=lambda v: version_key(v) or ())


class InstallResult(list):
    """The flavour names that were installed; ``skipped`` holds (flavour, installed version) pairs
    for flavours that already had a newer copy of the addon, which was left as it was."""

    def __init__(self, installed=(), skipped=()):
        super().__init__(installed)
        self.skipped = list(skipped)


def install_addon(install_roots, only=None, *, probe=False):
    """Copy the addon into each flavour's Interface/AddOns. Returns an ``InstallResult`` of flavour names.

    ``probe`` installs the separate, opt-in context-channel probe addon instead of the companion.
    A flavour whose installed copy is newer than the bundled one (for example an update from an
    addon site) is never downgraded: it is left untouched and listed in ``result.skipped``.
    An equal, older or unversioned copy is replaced.
    """
    name, source = (PROBE_ADDON, PROBE_SOURCE) if probe else (ADDON, ADDON_SOURCE)
    bundled = toc_version(source / f"{name}.toc")
    result = InstallResult()
    for root in install_roots:
        for flavor in flavors(root):
            # Only flavours the game has already run, so a stray folder is never populated.
            if (only and flavor.name != only) or not (flavor / "WTF").is_dir():
                continue
            target = flavor / "Interface" / "AddOns" / name
            have = installed_version(target, name) if target.is_dir() else None
            if is_newer(have, bundled):
                result.skipped.append((flavor.name, have))
                continue
            target.mkdir(parents=True, exist_ok=True)
            for entry in source.iterdir():
                if entry.suffix in {".toc", ".lua"}:
                    shutil.copyfile(entry, target / entry.name)
            result.append(flavor.name)
    return result


def load_settings(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(path, **values):
    data = {**load_settings(path), **values}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
