"""The game-running gate. Process rows are invented; the folder names are synthetic."""

import os
from pathlib import Path, PureWindowsPath
import sys

import pytest

from wow_helper import game_process
from wow_helper.game_process import CLOSED, RUNNING, UNKNOWN, game_status

INSTALL = "X:" + "\\Games\\Example Game\\"


def rows(*items):
    return lambda: list(items)


def exe(flavor, name="Wow.exe"):
    return (name, INSTALL + flavor + "\\" + name)


def test_no_game_process_is_closed():
    assert game_status("_forever_", images_fn=rows()) == CLOSED


def test_a_game_in_the_same_edition_folder_is_running():
    assert game_status("_forever_", images_fn=rows(exe("_forever_"))) == RUNNING


def test_a_game_in_another_edition_folder_does_not_block():
    assert game_status("_forever_", images_fn=rows(exe("_retail_"), exe("_classic_", "WowClassic.exe"))) == CLOSED


def test_an_unnamed_game_process_is_unknown():
    assert game_status("_forever_", images_fn=rows(("Wow.exe", None))) == UNKNOWN
    assert game_status("_forever_", images_fn=rows(("Wow.exe", ""))) == UNKNOWN
    assert game_status("_forever_", images_fn=rows(exe("_retail_"), ("WowClassic.exe", None))) == UNKNOWN


def test_a_failed_process_list_is_unknown():
    assert game_status("_forever_", images_fn=lambda: None) == UNKNOWN


def test_a_raising_or_malformed_process_list_is_unknown():
    def broken():
        raise OSError("no list")

    assert game_status("_forever_", images_fn=broken) == UNKNOWN
    assert game_status("_forever_", images_fn=lambda: [("Wow.exe",)]) == UNKNOWN
    assert game_status("_forever_", images_fn=lambda: 7) == UNKNOWN
    assert game_status("_forever_", images_fn=lambda: [None]) == UNKNOWN


def test_flavor_and_executable_names_match_without_case():
    assert game_status("_FOREVER_", images_fn=rows(exe("_forever_", "WOW.EXE"))) == RUNNING
    assert game_status("_forever_", images_fn=rows(exe("_Forever_", "wowclassict.exe"))) == RUNNING
    assert game_status(" _forever_ ", images_fn=rows(exe("_forever_"))) == RUNNING


def test_forward_slashes_in_a_path_are_understood():
    row = ("Wow.exe", "X:/Games/Example Game/_forever_/Wow.exe")
    assert game_status("_forever_", images_fn=rows(row)) == RUNNING


def test_a_positive_match_wins_over_an_unnamed_process():
    assert game_status("_forever_", images_fn=rows(("WowB.exe", None), exe("_forever_"))) == RUNNING


def test_other_programs_are_ignored_even_when_unnamed():
    other = [("notepad.exe", None), ("example.exe", INSTALL + "_forever_\\example.exe"), (None, None)]
    assert game_status("_forever_", images_fn=rows(*other)) == CLOSED


def test_every_listed_executable_counts():
    assert len(game_process.GAME_EXECUTABLES) == 6
    for name in game_process.GAME_EXECUTABLES:
        assert name == name.casefold()
        assert game_status("_forever_", images_fn=rows(exe("_forever_", name))) == RUNNING


@pytest.mark.parametrize("flavor", ["", "   ", None, 5])
def test_a_missing_flavor_is_unknown_not_closed(flavor):
    assert game_status(flavor, images_fn=rows()) == UNKNOWN


def test_the_default_source_is_the_process_list(monkeypatch):
    monkeypatch.setattr(game_process, "process_images", lambda: [exe("_forever_")])
    assert game_status("_forever_") == RUNNING
    monkeypatch.setattr(game_process, "process_images", lambda: None)
    assert game_status("_forever_") == UNKNOWN


def test_the_process_list_is_unavailable_off_windows(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(game_process.os, "name", "posix")
        found, status = game_process.process_images(), game_status("_forever_")
    assert found is None and status == UNKNOWN


@pytest.mark.skipif(os.name != "nt", reason="the process snapshot is a Windows API")
def test_windows_process_list_smoke():
    found = game_process.process_images()
    assert isinstance(found, list)
    shapes_ok = all(isinstance(name, str) and name.casefold() in game_process.GAME_EXECUTABLES
                    and (path is None or isinstance(path, str)) for name, path in found)
    assert shapes_ok
    # This test process is not a game executable, so no row may name it.
    own = Path(sys.executable).name.casefold()
    assert not any(name.casefold() == own for name, _path in found)
    assert game_status("_no_such_edition_folder_") in {CLOSED, UNKNOWN}


@pytest.mark.skipif(os.name != "nt", reason="the process snapshot is a Windows API")
def test_windows_names_a_running_executable(monkeypatch):
    """Treat this interpreter's own executable name as a game name to exercise the naming calls."""
    own = Path(sys.executable).name
    monkeypatch.setattr(game_process, "GAME_EXECUTABLES", frozenset({own.casefold()}))
    found = game_process.process_images()
    assert isinstance(found, list) and found
    named = [path for name, path in found if name.casefold() == own.casefold() and path]
    # Booleans only: a failing assert must not print a local path.
    assert bool(named)
    names_agree = all(PureWindowsPath(path).name.casefold() == own.casefold() for path in named)
    assert names_agree
    folder = PureWindowsPath(named[0]).parent.name
    status = game_status(folder, images_fn=lambda: found)
    assert status == RUNNING


SHORT = "X:" + "\\Games\\_FOREV~1\\Wow.exe"


def test_a_game_started_through_a_short_path_is_running():
    expand = {SHORT: INSTALL + "_forever_\\Wow.exe"}.get
    assert game_status("_forever_", images_fn=rows(("Wow.exe", SHORT)), long_path_fn=expand) == RUNNING


def test_a_short_path_that_cannot_be_expanded_is_unknown():
    def broken(_path):
        raise OSError("no long name")

    assert game_status("_forever_", images_fn=rows(("Wow.exe", SHORT)), long_path_fn=lambda _path: None) == UNKNOWN
    assert game_status("_forever_", images_fn=rows(("Wow.exe", SHORT)), long_path_fn=broken) == UNKNOWN
    # An expansion that still ends in a short folder name is not trusted either.
    assert game_status("_forever_", images_fn=rows(("Wow.exe", SHORT)), long_path_fn=lambda path: path) == UNKNOWN


def test_a_short_path_to_another_edition_does_not_block():
    other = "X:" + "\\Games\\_RETAI~1\\Wow.exe"
    expand = {other: INSTALL + "_retail_\\Wow.exe"}.get
    assert game_status("_forever_", images_fn=rows(("Wow.exe", other)), long_path_fn=expand) == CLOSED


def test_long_paths_are_not_expanded():
    def refuse(_path):
        raise AssertionError("expanded a long path")

    assert game_status("_forever_", images_fn=rows(exe("_forever_")), long_path_fn=refuse) == RUNNING


@pytest.mark.skipif(os.name != "nt", reason="short names are a Windows file system feature")
def test_windows_expands_a_real_short_name(tmp_path):
    folder = tmp_path / "_forever_"
    folder.mkdir()
    target = folder / "Wow.exe"
    target.write_bytes(b"synthetic")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetShortPathNameW.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(1024)
    if not kernel.GetShortPathNameW(str(target), buffer, 1024) or "~" not in buffer.value:
        pytest.skip("this volume does not create short names")
    short = buffer.value
    status = game_status("_forever_", images_fn=rows(("Wow.exe", short)))
    expanded = game_process.long_path(short)
    # Booleans only: a failing assert must not print a local path.
    assert status == RUNNING
    named = bool(expanded) and PureWindowsPath(expanded).parent.name == "_forever_"
    assert named
