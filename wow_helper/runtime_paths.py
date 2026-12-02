"""Portable runtime data and bundled resource path resolution.

In a normal repository checkout, runtime files live under `<repo>/.runtime` (gitignored).
In a packaged/frozen Windows bundle (or when `WFH_DATA_DIR` is set), writable state moves
to `%LOCALAPPDATA%\\WoWForeverHelper` so the app folder itself can stay read-only.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

ENV_DATA_DIR = "WFH_DATA_DIR"
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR_NAME = "WoWForeverHelper"


def is_frozen() -> bool:
    """Return True when running from a frozen desktop bundle (e.g. PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory holding bundled read-only assets (e.g. wow_addon/)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and meipass:
        return Path(meipass)
    return REPO_ROOT


def runtime_root() -> Path:
    """Writable local runtime directory for companion state, sessions, and encrypted credentials."""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser()
    if is_frozen():
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            if base:
                return Path(base) / APP_DIR_NAME
        return Path.home() / ".local" / "share" / "wow-forever-helper"
    return REPO_ROOT / ".runtime"


def addon_source(name: str = "WoWCompanion") -> Path:
    """Locate a shipped WoW addon folder in either source or frozen bundle layouts."""
    candidate = resource_root() / "wow_addon" / name
    if candidate.is_dir():
        return candidate
    return REPO_ROOT / "wow_addon" / name
