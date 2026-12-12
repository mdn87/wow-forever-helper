"""Static checks for publishing the in-game addon (.pkgmeta and .github/workflows/addon-release.yml).

Only wow_addon/WoWCompanion is published, only on addon-v tags (or a manual test build), with only
the two named upload secrets, through a pinned packager. Nothing here touches the network.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PKGMETA = REPO_ROOT / ".pkgmeta"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "addon-release.yml"
APP_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
ADDON = REPO_ROOT / "wow_addon" / "WoWCompanion"
TOC = ADDON / "WoWCompanion.toc"
ADDON_TESTS = (
    "tests/test_dungeon_journal_addon.py",
    "tests/test_display_addon.py",
    "tests/test_wpin_addon.py",
    "tests/test_quests.py",
    "tests/test_check.py",
    "tests/test_no_input.py",
)
PACKAGER = "BigWigsMods/packager"
SHA = re.compile(r"^[0-9a-f]{40}$")

try:
    import yaml
except ImportError:  # PyYAML is optional; the line checks below cover the same ground.
    yaml = None


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _pkgmeta() -> dict:
    """Read .pkgmeta the way the packager's own small YAML reader does: top-level keys, then
    indented `- item` lists or indented `key: value` maps. Comment lines are skipped."""
    data: dict = {}
    key = None
    for raw in _text(PKGMETA).splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith(" "):
            key, _, value = raw.partition(":")
            key, value = key.strip(), value.strip()
            data[key] = value if value else None
            continue
        line = raw.strip()
        if line.startswith("- "):
            if not isinstance(data.get(key), list):
                data[key] = []
            data[key].append(line[2:].strip().strip('"'))
        else:
            sub, _, value = line.partition(":")
            if not isinstance(data.get(key), dict):
                data[key] = {}
            data[key][sub.strip()] = value.strip()
    return data


def _steps() -> list[str]:
    """The workflow's job steps as raw text blocks, in order (steps are `      - ` items)."""
    text = _text(WORKFLOW)
    body = text.split("\n    steps:\n", 1)[1]
    blocks = re.split(r"\n(?=      - )", "\n" + body)
    return [b.strip("\n") for b in blocks if b.strip()]


def _step(name: str) -> str:
    found = [s for s in _steps() if f"name: {name}" in s]
    assert len(found) == 1, name
    return found[0]


def _uses(block: str) -> str | None:
    match = re.search(r"^\s*(?:- )?uses:\s*(\S+)", block, re.M)
    return match.group(1) if match else None


def _tracked_top_level() -> set[str]:
    git = shutil.which("git")
    if not git:
        pytest.skip("git is not available")
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    result = subprocess.run([git, "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=False, **flags)
    if result.returncode != 0:
        pytest.skip("not a git checkout")
    names = [n for n in result.stdout.decode("utf-8", "replace").split("\0") if n]
    return {n.split("/", 1)[0] for n in names}


# .pkgmeta

def test_pkgmeta_has_no_tabs_and_parses():
    text = _text(PKGMETA)
    assert "\t" not in text  # the packager refuses a .pkgmeta with tab indentation
    if yaml is not None:
        assert yaml.safe_load(text) == _pkgmeta()


def test_pkgmeta_packages_only_the_companion_addon_folder():
    meta = _pkgmeta()
    assert meta["package-as"] == "WoWCompanion"
    assert meta["move-folders"] == {"WoWCompanion/wow_addon/WoWCompanion": "WoWCompanion"}
    assert "wow_addon/WoWCompanionProbe" in meta["ignore"]
    assert not any(item.startswith("wow_addon/WoWCompanion/") or item in ("wow_addon", "wow_addon/WoWCompanion")
                   for item in meta["ignore"])
    assert set(meta) <= {"package-as", "move-folders", "manual-changelog", "ignore"}  # no externals, no uploads


def test_pkgmeta_ignores_every_other_tracked_path():
    # The packager copies the whole checkout before move-folders runs. Paths starting with a period
    # are always skipped by the packager; every other tracked top-level path must be ignored.
    ignored = set(_pkgmeta()["ignore"])
    missing = sorted(p for p in _tracked_top_level() - {"wow_addon"} if not p.startswith(".") and p not in ignored)
    assert missing == [], f"add these to the .pkgmeta ignore list: {missing}"


def test_pkgmeta_changelog_is_a_dotfile_the_workflow_writes():
    changelog = _pkgmeta()["manual-changelog"]
    assert changelog == {"filename": ".addon-changelog.md", "markup-type": "markdown"}
    assert "> .addon-changelog.md" in _step("Write the addon changelog")
    assert "body_path: .addon-changelog.md" in _step("Attach the zip to a GitHub release for the tag")


# The addon folder and its toc

def test_addon_folder_matches_the_zip_check():
    files = sorted(p.name for p in ADDON.iterdir())
    assert files == ["WoWCompanion.lua", "WoWCompanion.toc"]
    check = _step("Check the zip holds only the addon")
    assert "WoWCompanion/WoWCompanion.lua WoWCompanion/WoWCompanion.toc" in check


def test_toc_declares_classic_forever_interface():
    # The packager maps 16xxx interface numbers to its "forever" game type (Classic Forever).
    line = next(l for l in _text(TOC).splitlines() if l.startswith("## Interface:"))
    values = [v.strip() for v in line.split(":", 1)[1].split(",")]
    assert any(re.fullmatch(r"16\d{3}", v) for v in values)


def test_toc_project_ids_are_real_when_present():
    # IDs come from the operator's CurseForge and Wago projects; placeholders must never ship.
    for line in _text(TOC).splitlines():
        if line.startswith("## X-Curse-Project-ID:"):
            assert re.fullmatch(r"\d+", line.split(":", 1)[1].strip())
        if line.startswith("## X-Wago-ID:"):
            assert re.fullmatch(r"[A-Za-z0-9]{6,12}", line.split(":", 1)[1].strip())


def test_addon_versions_agree():
    toc = re.search(r"^## Version:\s*(\S+)", _text(TOC), re.M).group(1)
    lua = re.search(r'^local ADDON_VERSION = "([^"]+)"', _text(ADDON / "WoWCompanion.lua"), re.M).group(1)
    helper = re.search(r'^ADDON_VERSION = "([^"]+)"', _text(REPO_ROOT / "wow_helper" / "check.py"), re.M).group(1)
    assert toc == lua == helper
    assert re.fullmatch(r"\d+\.\d+\.\d+", toc)


# Workflow

def test_workflow_triggers_only_on_addon_tags_and_dispatch():
    text = _text(WORKFLOW)
    on_block = text.split("\non:\n", 1)[1].split("\n\n", 1)[0]
    assert on_block.splitlines() == ["  push:", "    tags:", '      - "addon-v*"', "  workflow_dispatch:"]
    if yaml is not None:
        data = yaml.safe_load(text)
        on = data.get("on", data.get(True))  # PyYAML reads a bare `on` key as True
        assert on == {"push": {"tags": ["addon-v*"]}, "workflow_dispatch": None}


def test_app_release_tags_do_not_trigger_on_addon_tags():
    assert '      - "v*"' in _text(APP_WORKFLOW)
    assert not fnmatch.fnmatchcase("addon-v1.2.3", "v*")
    assert fnmatch.fnmatchcase("addon-v1.2.3", "addon-v*")


def test_workflow_uses_only_the_two_upload_secrets():
    text = _text(WORKFLOW)
    assert set(re.findall(r"secrets\.([A-Za-z0-9_]+)", text)) == {"CF_API_KEY", "WAGO_API_TOKEN"}
    # No GitHub token reaches the packager: it would create the release and mark it "latest".
    for name in ("GITHUB_TOKEN", "GH_API_TOKEN", "GITHUB_API_TOKEN", "GITHUB_OAUTH", "WOWI_API_TOKEN"):
        assert f"{name}:" not in text


def test_workflow_never_prints_the_environment_or_secrets():
    text = _text(WORKFLOW)
    assert "set -x" not in text and "printenv" not in text
    assert not re.search(r"^\s*(?:run:\s*)?env\s*$", text, re.M)
    for line in text.splitlines():
        if re.search(r"\b(echo|printf)\b", line):
            # Naming a secret is fine; expanding its value is not.
            assert not re.search(r"\$\{?(CF_API_TOKEN|WAGO_API_TOKEN)", line) and "secrets." not in line


def test_third_party_actions_are_pinned_to_commits():
    uses = [u for u in map(_uses, _steps()) if u]
    packager = [u for u in uses if u.startswith(PACKAGER + "@")]
    assert len(packager) == 2
    for ref in uses:
        name, _, version = ref.partition("@")
        if not name.startswith("actions/"):
            assert SHA.match(version), ref


def test_addon_tests_run_before_packaging():
    steps = _steps()
    test_index = next(i for i, s in enumerate(steps) if "python -m pytest" in s)
    first_pack = next(i for i, s in enumerate(steps) if (_uses(s) or "").startswith(PACKAGER))
    assert test_index < first_pack
    for path in ADDON_TESTS + ("tests/test_addon_release.py",):
        assert path in steps[test_index]
    install = _step("Install test dependencies")
    assert "lupa" in install


def test_uploads_happen_only_on_tag_pushes_after_the_zip_check():
    steps = _steps()
    names = [m.group(1) if (m := re.search(r"name: (.+)", s)) else "" for s in steps]
    build = _step("Build the addon zip without uploading")
    assert "args: -d" in build and "secrets." not in build and "if:" not in build
    upload = _step("Build again and upload to CurseForge and Wago")
    assert "if: github.event_name == 'push'" in upload
    assert "CF_API_TOKEN: ${{ secrets.CF_API_KEY }}" in upload
    assert "WAGO_API_TOKEN: ${{ secrets.WAGO_API_TOKEN }}" in upload
    assert "args:" not in upload  # project IDs come from the toc, never from the workflow
    assert names.index("Check the zip holds only the addon") < names.index("Build again and upload to CurseForge and Wago")
    for name in ("Check the tag matches the addon version", "Attach the zip to a GitHub release for the tag",
                 "Check the uploaded zip holds only the addon"):
        assert "if: github.event_name == 'push'" in _step(name)


def test_github_release_never_becomes_the_latest_release():
    # The desktop app's updater reads /releases/latest; an addon release must not take that place.
    release = _step("Attach the zip to a GitHub release for the tag")
    assert _uses(release).startswith("softprops/action-gh-release@")
    assert 'make_latest: "false"' in release
    assert "files: .release/WoWCompanion-*.zip" in release


def test_the_write_token_is_not_left_where_the_packager_can_read_it():
    # The job holds contents: write. The checkout must not persist that token in .git/config, and the
    # packager must get no GitHub token at all (it reads GH_API_TOKEN, GITHUB_API_TOKEN, GITHUB_OAUTH).
    checkout = next(s for s in _steps() if (_uses(s) or "").startswith("actions/checkout@"))
    assert re.search(r"^\s*persist-credentials:\s*false\s*$", checkout, re.M)
    text = _text(WORKFLOW)
    for name in ("GH_API_TOKEN", "GITHUB_API_TOKEN", "GITHUB_OAUTH", "GITHUB_TOKEN", "github.token"):
        assert name not in text, name


def test_workflow_runs_on_a_hosted_linux_runner():
    # The repository is public, so GitHub-hosted minutes are free; nothing here needs Windows.
    assert re.findall(r"runs-on:\s*(\S+)", _text(WORKFLOW)) == ["ubuntu-latest"]
