"""Build, smoke-test, and package WoW Companion for Windows testers.

Produces:
- dist/WoWCompanion/WoWCompanion.exe         (--onedir windowless PyInstaller bundle)
- dist/WoWCompanion-win64-v<ver>.zip         (portable archive)
- dist/WoWCompanion-Setup-v<ver>.exe         (per-user Inno Setup installer, if ISCC.exe is installed)
- dist/SHA256SUMS.txt                        (SHA-256 digests for release artifacts)
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / "packaging" / "wow_companion.spec"
ISS_PATH = REPO_ROOT / "packaging" / "installer.iss"
QUICKSTART_PATH = REPO_ROOT / "packaging" / "TESTER_QUICKSTART.txt"
LICENSE_PATH = REPO_ROOT / "LICENSE"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build" / "pyinstaller"

REQUIRED_BUNDLE_FILES = (
    "wow_addon/WoWCompanion/WoWCompanion.toc",
    "wow_addon/WoWCompanion/WoWCompanion.lua",
    "wow_helper/assets/dark-leather.png",
    "wow_helper/assets/Marcellus-Regular.ttf",
    "wow_helper/skills/wow-quest-guide/SKILL.md",
)


def _creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def read_project_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def find_iscc() -> Path | None:
    for name in ("ISCC", "iscc", "ISCC.exe"):
        found = shutil.which(name)
        if found:
            return Path(found)
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _bundle_file_exists(bundle_dir: Path, rel_posix: str) -> bool:
    return (bundle_dir / "_internal" / rel_posix).is_file() or (bundle_dir / rel_posix).is_file()


def _snapshot_tree(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file()
    }


def smoke_check_bundle(bundle_dir: Path) -> None:
    exe = bundle_dir / "WoWCompanion.exe"
    if not exe.is_file():
        raise RuntimeError("Missing built executable: dist/WoWCompanion/WoWCompanion.exe")

    missing = [rel for rel in REQUIRED_BUNDLE_FILES if not _bundle_file_exists(bundle_dir, rel)]
    if missing:
        raise RuntimeError(f"Missing required bundled files: {', '.join(missing)}")

    before_files = _snapshot_tree(bundle_dir)
    if any(name.endswith("/direct_url.json") or "/numpy/" in name and (
               "/tests/" in name or Path(name).name.split(".")[0].endswith("_tests"))
           for name in before_files):
        raise RuntimeError("The bundle includes pip installation paths or NumPy test data.")

    with tempfile.TemporaryDirectory(prefix="wfh-smoke-") as tmp_dir:
        env = {
            **os.environ,
            "WFH_DATA_DIR": tmp_dir,
            "WFH_API_KEY": "",
        }
        imports = subprocess.run(
            [str(exe), "--internal-smoke-imports", read_project_version()],
            cwd=str(tmp_dir), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=30, creationflags=_creationflags(),
        )
        if imports.returncode:
            raise RuntimeError(f"Frozen imports, version or optional dependency check failed ({imports.returncode})")

        # 1. CLI subcommand routing under isolated WFH_DATA_DIR
        res_api = subprocess.run(
            [str(exe), "api", "status"],
            cwd=str(tmp_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            creationflags=_creationflags(),
        )
        if res_api.returncode != 0:
            raise RuntimeError(f"Frozen 'api status' failed with exit code {res_api.returncode}")

        # 2. Internal frozen subprocess route: --internal-capture (arg validation returns 2)
        res_cap = subprocess.run(
            [str(exe), "--internal-capture"],
            cwd=str(tmp_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=_creationflags(),
        )
        if res_cap.returncode != 2:
            raise RuntimeError(f"Frozen '--internal-capture' expected exit code 2, got {res_cap.returncode}")

        # 2b. Verify frozen capture worker imports windows_capture/cv2/numpy and saves masked JPEG
        smoke_jpg = Path(tmp_dir) / "smoke-snap.jpg"
        res_cap_smoke = subprocess.run(
            [str(exe), "--internal-capture", "--smoke-capture", str(smoke_jpg)],
            cwd=str(tmp_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=_creationflags(),
        )
        if res_cap_smoke.returncode != 0 or not smoke_jpg.is_file():
            raise RuntimeError(
                f"Frozen '--internal-capture --smoke-capture' failed (exit code {res_cap_smoke.returncode})"
            )

        # 3. Internal frozen subprocess route: --internal-agent-turn (arg validation returns 2)
        res_turn = subprocess.run(
            [str(exe), "--internal-agent-turn"],
            cwd=str(tmp_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=_creationflags(),
        )
        if res_turn.returncode != 2:
            raise RuntimeError(f"Frozen '--internal-agent-turn' expected exit code 2, got {res_turn.returncode}")

    after_files = _snapshot_tree(bundle_dir)
    if after_files != before_files:
        added = sorted(after_files - before_files)
        raise RuntimeError(f"Frozen executable wrote inside app directory: {added[:5]}")


def build_zip(bundle_dir: Path, zip_path: Path) -> None:
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(bundle_dir.rglob("*")):
            if item.is_file():
                arcname = Path("WoWCompanion") / item.relative_to(bundle_dir)
                zf.write(item, arcname.as_posix())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_checksums(artifacts: list[Path], out_path: Path) -> None:
    lines = [f"{sha256_file(p)}  {p.name}" for p in artifacts if p.is_file()]
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Windows tester packages for WoW Companion.")
    parser.add_argument("--version", default="", help="Override release version (defaults to pyproject.toml).")
    parser.add_argument("--skip-installer", action="store_true", help="Build portable ZIP only; skip Inno Setup.")
    parser.add_argument("--require-installer", action="store_true", help="Fail if Inno Setup ISCC.exe is not found.")
    parser.add_argument("--smoke-only", action="store_true", help="Run smoke checks on an existing dist/WoWCompanion.")
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("Windows packaging must run on Windows.", file=sys.stderr)
        return 2

    version = args.version.strip().lstrip("v") or read_project_version()
    if not args.smoke_only and version != read_project_version():
        # The app reports the pyproject version, and the in-app updater compares it with the release
        # tag: a mismatch would make every installed copy offer this release again.
        print(f"Release version {version} does not match pyproject.toml ({read_project_version()}). "
              "Bump both together.", file=sys.stderr)
        return 2
    bundle_dir = DIST_DIR / "WoWCompanion"

    if not args.smoke_only:
        DIST_DIR.mkdir(parents=True, exist_ok=True)
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        if BUILD_DIR.exists():
            shutil.rmtree(BUILD_DIR)

        print(f"Building WoW Companion v{version} via PyInstaller (--onedir)...")
        pyi_cmd = [
            sys.executable, "-m", "PyInstaller",
            "--noconfirm", "--clean",
            "--distpath", str(DIST_DIR),
            "--workpath", str(BUILD_DIR),
            str(SPEC_PATH),
        ]
        res = subprocess.run(pyi_cmd, cwd=str(REPO_ROOT), creationflags=_creationflags())
        if res.returncode != 0:
            print(f"PyInstaller failed with exit code {res.returncode}.", file=sys.stderr)
            return res.returncode

        if QUICKSTART_PATH.is_file():
            shutil.copy2(QUICKSTART_PATH, bundle_dir / QUICKSTART_PATH.name)
        if LICENSE_PATH.is_file():
            shutil.copy2(LICENSE_PATH, bundle_dir / LICENSE_PATH.name)

    print("Running frozen bundle smoke checks...")
    smoke_check_bundle(bundle_dir)
    print("Smoke checks passed: bundled files present, CLI & internal routes verified, app dir stayed clean.")

    if args.smoke_only:
        return 0

    artifacts: list[Path] = []
    zip_path = DIST_DIR / f"WoWCompanion-win64-v{version}.zip"
    print(f"Creating portable archive: dist/{zip_path.name}...")
    build_zip(bundle_dir, zip_path)
    artifacts.append(zip_path)

    if not args.skip_installer:
        iscc = find_iscc()
        if iscc is None:
            if args.require_installer:
                print("Inno Setup compiler (ISCC.exe) was not found.", file=sys.stderr)
                return 1
            print("Inno Setup (ISCC.exe) not found; skipped Setup.exe (portable ZIP ready).")
        else:
            print(f"Compiling per-user Windows installer: dist/WoWCompanion-Setup-v{version}.exe...")
            iscc_cmd = [
                str(iscc),
                "/Q",
                f"/DAppVersion={version}",
                f"/DSourceDir={bundle_dir}",
                f"/DOutputDir={DIST_DIR}",
                str(ISS_PATH),
            ]
            res = subprocess.run(iscc_cmd, cwd=str(REPO_ROOT), creationflags=_creationflags())
            if res.returncode != 0:
                print(f"Inno Setup failed with exit code {res.returncode}.", file=sys.stderr)
                return res.returncode
            setup_path = DIST_DIR / f"WoWCompanion-Setup-v{version}.exe"
            if not setup_path.is_file():
                print("Expected Setup executable was not created.", file=sys.stderr)
                return 1
            artifacts.append(setup_path)

    sums_path = DIST_DIR / "SHA256SUMS.txt"
    write_checksums(artifacts, sums_path)
    for p in [*artifacts, sums_path]:
        size_mb = p.stat().st_size / (1024 * 1024)
        print(f"Artifact ready: dist/{p.name} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
