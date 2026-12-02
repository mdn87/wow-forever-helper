"""Launch the packaged WoWCompanion.exe in clean-room tester parity mode on Windows.

Hides developer Python installations and local CLIs (`claude`, `codex`, `agy`) by
passing a system-only PATH, blanks WFH_API_KEY, and points WFH_DATA_DIR to an
isolated temp directory so you see the exact first-run tester experience without
touching `<repo>/.runtime` or `%LOCALAPPDATA%\\WoWForeverHelper`.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
DIST_EXE = REPO_ROOT / "dist" / "WoWCompanion" / "WoWCompanion.exe"


def installed_exe() -> Path:
    base = os.environ.get("LOCALAPPDATA") or ""
    return Path(base) / "Programs" / "WoWCompanion" / "WoWCompanion.exe"


def resolve_target_exe(*, use_dist: bool = False) -> Path | None:
    candidates = [DIST_EXE] if use_dist else [installed_exe(), DIST_EXE]
    for path in candidates:
        if path.is_file():
            return path
    return None


def build_parity_env(data_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    src = dict(os.environ if base_env is None else base_env)
    sys_root = src.get("SystemRoot") or src.get("SYSTEMROOT") or r"C:\Windows"
    minimal_path = f"{sys_root}\\System32;{sys_root}"

    keep_keys = (
        "APPDATA",
        "COMSPEC",
        "HOMEDRIVE",
        "HOMEPATH",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERDOMAIN",
        "USERNAME",
        "USERPROFILE",
        "WINDIR",
    )
    out: dict[str, str] = {}
    for key in keep_keys:
        val = src.get(key)
        if val is not None:
            out[key] = val
    out["PATH"] = minimal_path
    out["WFH_DATA_DIR"] = str(data_dir)
    out["WFH_API_KEY"] = ""
    return out


def build_parity_command(exe: Path, *, simple: bool = False) -> list[str]:
    if simple:
        return [str(exe), "chat", "--simple"]
    return [str(exe)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch packaged WoWCompanion.exe in clean-room tester parity mode.")
    parser.add_argument("--simple", action="store_true", help="Launch Simple Chat mode (`chat --simple`).")
    parser.add_argument("--use-dist", action="store_true", help="Use dist/WoWCompanion/WoWCompanion.exe instead of installed copy.")
    parser.add_argument("--keep-data", action="store_true", help="Keep existing parity temp profile instead of starting blank.")
    parser.add_argument("--dry-run", action="store_true", help="Validate target binary and print sanitized mode summary without launching.")
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("Windows parity launcher requires Windows.", file=sys.stderr)
        return 2

    exe = resolve_target_exe(use_dist=args.use_dist)
    if exe is None:
        print("WoWCompanion.exe not found. Run scripts/build_windows.py or install WoWCompanion-Setup first.", file=sys.stderr)
        return 1

    data_dir = Path(tempfile.gettempdir()) / "wfh-tester-parity"
    if not args.keep_data and not args.dry_run and data_dir.exists():
        shutil.rmtree(data_dir, ignore_errors=True)
    if not args.dry_run:
        data_dir.mkdir(parents=True, exist_ok=True)

    cmd = build_parity_command(exe, simple=args.simple)
    env = build_parity_env(data_dir)
    source_label = "dist bundle" if exe == DIST_EXE else "installed copy"
    mode_label = "Simple Chat" if args.simple else "Beginner / default"

    if args.dry_run:
        print(f"Parity ready ({source_label}, {mode_label}): isolated PATH and temp WFH_DATA_DIR.")
        return 0

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(cmd, cwd=str(exe.parent), env=env, creationflags=creationflags)
    print(f"Launched {source_label} in clean-room parity mode ({mode_label}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
