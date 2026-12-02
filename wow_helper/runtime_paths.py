"""Portable runtime data, bundled resource, and frozen-safe subprocess helpers.

In a normal repository checkout, runtime files live under `<repo>/.runtime` (gitignored)
and helper subprocesses run `pythonw.exe -m wow_helper ...`.
In a packaged/frozen Windows bundle (or when `WFH_DATA_DIR` is set), writable state moves
to `%LOCALAPPDATA%\\WoWForeverHelper` so the app folder itself can stay read-only, and
self-invoked helpers call the frozen `WoWCompanion.exe` binary directly.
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
    """Directory holding bundled read-only assets (e.g. wow_addon/, wow_helper/assets/)."""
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


def process_cwd() -> Path:
    """Safe working directory for spawned companion subprocesses."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return REPO_ROOT


def addon_source(name: str = "WoWCompanion") -> Path:
    """Locate a shipped WoW addon folder in either source or frozen bundle layouts."""
    candidate = resource_root() / "wow_addon" / name
    if candidate.is_dir():
        return candidate
    return REPO_ROOT / "wow_addon" / name


def assets_dir() -> Path:
    """Locate bundled companion UI assets (textures, font) in source or frozen layouts."""
    candidate = resource_root() / "wow_helper" / "assets"
    if candidate.is_dir():
        return candidate
    return Path(__file__).with_name("assets")


def skills_dir() -> Path:
    """Locate bundled companion skills in source or frozen layouts."""
    candidate = resource_root() / "wow_helper" / "skills"
    if candidate.is_dir():
        return candidate
    return Path(__file__).with_name("skills")


def _python_executable(*, prefer_windowless: bool = True, require_windowless: bool = False) -> str | None:
    exe = Path(sys.executable)
    if os.name == "nt" and prefer_windowless:
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
        if require_windowless:
            return None
    return str(exe)


def self_command(*args: str, prefer_windowless: bool = True, require_windowless: bool = False) -> list[str]:
    """Build argv to invoke a `wow_helper` CLI subcommand in either source or frozen mode."""
    str_args = [str(a) for a in args]
    if is_frozen():
        return [str(Path(sys.executable)), *str_args]
    exe = _python_executable(prefer_windowless=prefer_windowless, require_windowless=require_windowless)
    if not exe:
        return []
    return [exe, "-m", "wow_helper", *str_args]


def self_module_command(
    module: str,
    *args: str,
    internal_flag: str,
    prefer_windowless: bool = True,
    require_windowless: bool = False,
) -> list[str]:
    """Build argv to invoke an internal Python module (`-m module` in source, `internal_flag` when frozen)."""
    str_args = [str(a) for a in args]
    if is_frozen():
        return [str(Path(sys.executable)), internal_flag, *str_args]
    exe = _python_executable(prefer_windowless=prefer_windowless, require_windowless=require_windowless)
    if not exe:
        return []
    return [exe, "-m", module, *str_args]
