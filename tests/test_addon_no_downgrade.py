"""Install addon never replaces a newer companion addon (for example an addon-site update).

Synthetic data only: every game folder and .toc below is hand-written in a temporary directory with
fake values (account 000000000). No game client or real install is read.
"""
import json
import time

import pytest

from test_workspace import SESSIONS, SyntheticActivities, manager_factory, settle  # noqa: F401
from wow_helper import __main__ as cli
from wow_helper import check, wtf
from wow_helper.setup_health_ui import SetupHealthDialog, inspect_editions

BUNDLED = wtf.toc_version(wtf.ADDON_SOURCE / f"{wtf.ADDON}.toc")
NEWER = "99.0.0"
OLDER = "0.0.1"
SYNTHETIC_LUA = "-- synthetic newer addon body\n"


def game_root(tmp_path, *flavors):
    root = tmp_path / "SyntheticWoW"
    for flavor in flavors:
        (root / flavor / "WTF" / "Account" / "000000000").mkdir(parents=True)
    return root


def put_addon(root, flavor, version, toc_name=f"{wtf.ADDON}.toc"):
    folder = root / flavor / "Interface" / "AddOns" / wtf.ADDON
    folder.mkdir(parents=True, exist_ok=True)
    header = "## Interface: 11508\n" + (f"## Version: {version}\n" if version is not None else "")
    (folder / toc_name).write_text(f"## Title: WoW Companion\n{header}{wtf.ADDON}.lua\n", encoding="utf-8")
    (folder / f"{wtf.ADDON}.lua").write_text(SYNTHETIC_LUA, encoding="utf-8")
    return folder


def test_the_bundled_addon_and_the_checker_agree_on_the_version():
    assert BUNDLED == check.ADDON_VERSION


def test_versions_compare_as_numbers():
    assert wtf.version_key("0.10.0") == (0, 10, 0)
    assert wtf.version_key("v0.5.1") == (0, 5, 1)
    assert wtf.version_key("addon-v0.5.1") == (0, 5, 1)
    assert wtf.version_key("@project-version@") is None
    assert wtf.version_key(None) is None
    assert wtf.is_newer("0.10.0", "0.9.9")
    assert wtf.is_newer("0.5.0.1", "0.5.0")
    assert not wtf.is_newer("0.5", "0.5.0")
    assert not wtf.is_newer("0.5.0", "0.5.0")
    assert not wtf.is_newer("0.4.9", "0.5.0")
    assert not wtf.is_newer("unknown", "0.5.0")
    assert not wtf.is_newer(None, "0.5.0")


@pytest.mark.parametrize("text, key", [
    ("V0.5.0", (0, 5, 0)),
    ("0.5.0-beta", (0, 5, 0)),
    ("0.5.1-beta.2", (0, 5, 1)),
    ("addon-v0.5.0-3-gabc123", (0, 5, 0)),
    (" 0.10.0 ", (0, 10, 0)),
    ("8f3c2a1", None),  # a commit hash
    ("r42", None),
    ("2024-12-10", None),
    ("42", None),
    ("1.2.3.x", None),
    ("", None),
])
def test_version_suffixes_are_ignored_and_junk_reads_as_none(text, key):
    assert wtf.version_key(text) == key


@pytest.mark.parametrize("junk", ["8f3c2a1", "r42", "2024-12-10", "build 7"])
def test_a_junk_installed_version_never_blocks_the_install(tmp_path, junk):
    assert not wtf.is_newer(junk, BUNDLED)
    root = game_root(tmp_path, "_forever_")
    folder = put_addon(root, "_forever_", junk)
    result = wtf.install_addon([root], only="_forever_")
    assert result == ["_forever_"] and result.skipped == []
    assert (folder / f"{wtf.ADDON}.toc").read_bytes() == (wtf.ADDON_SOURCE / f"{wtf.ADDON}.toc").read_bytes()


def test_a_newer_beta_is_kept_but_a_beta_of_the_bundled_version_is_replaced(tmp_path):
    root = game_root(tmp_path, "_forever_", "_retail_")
    put_addon(root, "_forever_", "99.0.0-beta")
    put_addon(root, "_retail_", f"{BUNDLED}-beta")
    result = wtf.install_addon([root])
    assert result == ["_retail_"]
    assert result.skipped == [("_forever_", "99.0.0-beta")]


def test_a_newer_installed_addon_is_left_untouched_and_reported(tmp_path):
    root = game_root(tmp_path, "_forever_")
    folder = put_addon(root, "_forever_", NEWER)
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    result = wtf.install_addon([root], only="_forever_")
    assert result == [] and not result
    assert result.skipped == [("_forever_", NEWER)]
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


@pytest.mark.parametrize("version", [BUNDLED, OLDER, None])
def test_an_equal_older_or_unversioned_addon_is_replaced(tmp_path, version):
    root = game_root(tmp_path, "_forever_")
    folder = put_addon(root, "_forever_", version)
    result = wtf.install_addon([root], only="_forever_")
    assert result == ["_forever_"] and result.skipped == []
    assert (folder / f"{wtf.ADDON}.toc").read_bytes() == (wtf.ADDON_SOURCE / f"{wtf.ADDON}.toc").read_bytes()
    assert (folder / f"{wtf.ADDON}.lua").read_bytes() == (wtf.ADDON_SOURCE / f"{wtf.ADDON}.lua").read_bytes()


def test_a_newer_client_specific_toc_also_counts(tmp_path):
    root = game_root(tmp_path, "_forever_")
    folder = put_addon(root, "_forever_", NEWER, toc_name=f"{wtf.ADDON}_Vanilla.toc")
    result = wtf.install_addon([root])
    assert result == [] and result.skipped == [("_forever_", NEWER)]
    assert not (folder / f"{wtf.ADDON}.toc").exists()


def test_only_the_flavour_with_the_newer_copy_is_skipped(tmp_path):
    root = game_root(tmp_path, "_forever_", "_retail_")
    put_addon(root, "_forever_", NEWER)
    put_addon(root, "_retail_", OLDER)
    result = wtf.install_addon([root])
    assert result == ["_retail_"]
    assert result.skipped == [("_forever_", NEWER)]
    retail_toc = root / "_retail_" / "Interface" / "AddOns" / wtf.ADDON / f"{wtf.ADDON}.toc"
    assert wtf.toc_version(retail_toc) == BUNDLED


def test_setup_rows_show_a_newer_addon_as_up_to_date(tmp_path):
    root = game_root(tmp_path, "_forever_", "_classic_", "_retail_")
    put_addon(root, "_forever_", NEWER)
    put_addon(root, "_classic_", OLDER)
    put_addon(root, "_retail_", BUNDLED)
    states = {row["flavor"]: row["addon_state"] for row in inspect_editions([root])}
    assert states["_forever_"] == f"Up to date (newer than bundled: {NEWER})"
    assert states["_classic_"] == f"Outdated ({OLDER}, ships {check.ADDON_VERSION})"
    assert states["_retail_"] == f"Installed ({BUNDLED})"
    assert states["_classic_era_"] == "Not installed"


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wtf, "registry_roots", lambda: [])
    monkeypatch.setattr(wtf, "DEFAULT_ROOTS", ())
    monkeypatch.setattr(cli, "SETTINGS", tmp_path / "runtime" / "companion.json")

    def invoke(*args):
        code = cli.main(list(args))
        return code, capsys.readouterr().out
    return invoke


def test_the_command_reports_a_skip_without_failing(run, tmp_path):
    root = game_root(tmp_path, "_forever_")
    put_addon(root, "_forever_", NEWER)
    code, out = run("install-addon", "--wow-root", str(root))
    report = json.loads(out)
    assert code == 0
    assert report["status"] == "skipped" and report["flavors"] == []
    assert report["skipped"] == [{"flavor": "_forever_", "installed": NEWER, "reason": "newer than bundled"}]
    assert "kept" in report["next"]
    assert str(tmp_path) not in out


def test_the_command_reports_installs_and_skips_together(run, tmp_path):
    root = game_root(tmp_path, "_forever_", "_retail_")
    put_addon(root, "_forever_", NEWER)
    code, out = run("install-addon", "--wow-root", str(root))
    report = json.loads(out)
    assert code == 0 and report["status"] == "installed" and report["flavors"] == ["_retail_"]
    assert report["skipped"][0]["flavor"] == "_forever_"
    assert str(tmp_path) not in out


def test_the_command_output_is_unchanged_when_nothing_is_skipped(run, tmp_path):
    root = game_root(tmp_path, "_retail_")
    code, out = run("install-addon", "--wow-root", str(root))
    assert code == 0 and set(json.loads(out)) == {"status", "flavors", "next"}


def test_the_setup_dialog_says_the_newer_addon_was_kept(manager_factory, tmp_path):
    root = game_root(tmp_path, "_forever_")
    put_addon(root, "_forever_", NEWER)
    manager = manager_factory()
    window = manager.windows[0]
    settle(window.view)
    dialog = manager._setup_health_dialog = SetupHealthDialog(
        manager, window, settings_path=tmp_path / "companion.json", assist_path=tmp_path / "assist.sqlite",
        roots_fn=lambda _cfg=None: [root],
    )
    manager.root.update()
    assert dialog.tree.item("_forever_", "values")[1] == f"Up to date (newer than bundled: {NEWER})"
    dialog.edition.set("Classic Forever")
    dialog.install_button.invoke()
    deadline = time.monotonic() + 4
    while dialog.future is not None and time.monotonic() < deadline:
        manager.root.update()
        time.sleep(0.02)
    manager.root.update()
    notice = dialog.notice.get()
    assert f"Kept the newer WoW Companion v{NEWER}" in notice and "Classic Forever" in notice
    assert "No active" not in notice and "_forever_" not in notice and str(tmp_path) not in notice
    lua = root / "_forever_" / "Interface" / "AddOns" / wtf.ADDON / f"{wtf.ADDON}.lua"
    assert lua.read_text(encoding="utf-8") == SYNTHETIC_LUA
    dialog.close()
