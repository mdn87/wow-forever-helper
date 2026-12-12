"""Check for updates in the Active window. Synthetic only: every release, download and installer
launch here is a fake, and no test reaches the network or starts a process."""

import hashlib
import io
import json
from pathlib import Path
import threading
import time

import pytest

from wow_helper import updater
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.updates_ui import (
    CHECKING, MENU_LABEL, REPLY_PENDING, SAVE_FAILED, SOURCE_TEXT, StartupUpdateCheck, UpdateService, UpdatesDialog,
    installing_text, notice_text, progress_text,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGE = "https://github.com/mdn87/wow-forever-helper/releases/tag/v0.1.8"
DL = "https://github.com/mdn87/wow-forever-helper/releases/download/v0.1.8/"
SETUP = "WoWCompanion-Setup-v0.1.8.exe"
SUMS = DL + "SHA256SUMS.txt"
PAYLOAD = b"synthetic installer bytes " * 400
NOTES = "Synthetic release notes.\n\n- Fixed a synthetic thing.\n- Added another synthetic thing."
HOUR = 60 * 60


def release(tag="v0.1.8", body=NOTES):
    return {
        "tag_name": tag, "html_url": PAGE, "draft": False, "prerelease": False, "body": body,
        "assets": [
            {"name": SETUP, "size": len(PAYLOAD), "browser_download_url": DL + SETUP},
            {"name": "SHA256SUMS.txt", "size": 200, "browser_download_url": SUMS},
        ],
    }


def sums_for(data, name=SETUP):
    return f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()


class Fetch:
    """Answers URLs from a table, records each request, and can hold the setup download half way."""

    def __init__(self, table):
        self.table = table
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, url, timeout):
        with self.lock:
            self.calls.append(url)
        value = self.table[url]
        if isinstance(value, Exception):
            raise value
        if callable(value):
            return value()
        return io.BytesIO(value)

    def count(self, url):
        with self.lock:
            return self.calls.count(url)


class HeldResponse:
    """Gives the first half of the installer, then waits for the test before giving the rest."""

    def __init__(self, data):
        self.parts = [data[: len(data) // 2], data[len(data) // 2:]]
        self.gate = threading.Event()
        self.sent_first = threading.Event()

    def __call__(self):
        return self

    def read(self, _size=-1):
        if not self.parts:
            return b""
        if len(self.parts) == 1:
            self.gate.wait(5)
        chunk = self.parts.pop(0)
        if self.parts:
            self.sent_first.set()
        return chunk


class Popen:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if self.error:
            raise self.error


class Clock:
    def __init__(self, now=1_900_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class RecordingRunner:
    supports_extended_turn = True

    def __init__(self):
        self.calls = []

    def run_turn(self, **kwargs):
        self.calls.append(dict(kwargs))
        return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Synthetic reply.", "structured": None}


def table(payload=PAYLOAD, sums=None, latest=None):
    return {
        updater.LATEST_URL: json.dumps(latest or release()).encode(),
        SUMS: sums if sums is not None else sums_for(payload),
        DL + SETUP: payload,
    }


def service_for(tmp_path, fetch, *, frozen=True, popen=None, clock=None, version="0.1.7"):
    return UpdateService(fetch=fetch, popen=popen or Popen(), frozen=frozen, version=version,
                         prefs_path=tmp_path / "updates" / "updates.json", dest_dir=tmp_path / "updates",
                         clock=clock or Clock())


def _manager(tk, parent, tmp_path, *, runner=None, updates=None, startup=False, name="m"):
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / name / "sessions",
        config_path=tmp_path / name / "active-companion.json",
        settings_path=tmp_path / name / "companion.json",
        journal_storage=tmp_path / name / "chat",
        credential_path=tmp_path / name / "creds.json",
        runner=runner or RecordingRunner(),
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / name / "updates.lock",
        run_kickoff=False,
        updates=updates,
    )
    if not startup:
        manager._startup_updates.ran = True  # no passive check during this test unless it asks for one
    return manager


def _pump(win, *, steps=8, delay=0.015):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def _settle(dialog, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not dialog.closed and dialog.future is not None:
        assert time.monotonic() < deadline, "the update step never finished"
        dialog.root.update()
        time.sleep(0.01)
    if not dialog.closed:
        dialog.root.update()


def _settle_startup(check, root, timeout=5.0):
    deadline = time.monotonic() + timeout
    while check.future is not None:
        assert time.monotonic() < deadline, "the startup check never finished"
        root.update()
        time.sleep(0.01)
    root.update()


def _notes(dialog):
    return dialog.notes_text.get("1.0", "end-1c")


def _mapped(widget):
    return bool(widget.winfo_manager())


def _exes(folder):
    return sorted(path.name for path in Path(folder).glob("*.exe*")) if Path(folder).is_dir() else []


def _menu_labels(menu):
    end = menu.index("end")
    if end is None:
        return []
    return [str(menu.entrycget(i, "label")) for i in range(end + 1)
            if menu.type(i) in ("command", "cascade", "checkbutton")]


def _label_index(menu, label):
    for index in range(menu.index("end") + 1):
        if menu.type(index) == "command" and str(menu.entrycget(index, "label")) == label:
            return index
    raise AssertionError(f"{label} is not in the menu")


# -- Pure text -----------------------------------------------------------------------------------

def test_fixed_texts():
    assert notice_text("0.1.8") == "Update v0.1.8 is ready. ⚙ → Check for updates…"
    assert installing_text("0.1.8") == "Installing v0.1.8. The companion will close and reopen."
    assert progress_text(1024 * 1024, 4 * 1024 * 1024) == "Downloaded 1.0 MB of 4.0 MB"
    assert progress_text(512 * 1024, 0) == "Downloaded 0.5 MB"
    assert SOURCE_TEXT == "Updates come from git in a source checkout."


def test_frozen_build_carries_the_version_the_updater_compares():
    # Without the package metadata the frozen app would report a fixed fallback version and offer
    # the release it already runs; the build refuses metadata that differs from pyproject.toml.
    spec = (REPO_ROOT / "packaging" / "wow_companion.spec").read_text(encoding="utf-8")
    assert 'datas += copy_metadata("wow-forever-helper")' in spec
    assert 'metadata.version("wow-forever-helper") != PROJECT_VERSION' in spec
    build = (REPO_ROOT / "scripts" / "build_windows.py").read_text(encoding="utf-8")
    assert "version != read_project_version()" in build


# -- The dialog ----------------------------------------------------------------------------------

def test_each_state_renders(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        # Available: version, notes, and both install buttons.
        fetch = Fetch(table())
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch))
        assert dialog.notice.get() == CHECKING
        _settle(dialog)
        assert dialog.current_label.cget("text") == "This copy: v0.1.7"
        assert dialog.notice.get() == "Version v0.1.8 is available. You have v0.1.7."
        assert _notes(dialog) == NOTES
        assert str(dialog.notes_text.cget("state")) == "disabled"
        assert _mapped(dialog.install_button) and _mapped(dialog.skip_button)
        assert fetch.calls == [updater.LATEST_URL]
        dialog.close()

        # Up to date.
        fetch = Fetch(table(latest=release(tag="v0.1.7")))
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch))
        _settle(dialog)
        assert dialog.notice.get() == "This copy is up to date. The latest release is v0.1.7."
        assert _notes(dialog) == "" and not _mapped(dialog.install_button) and not _mapped(dialog.skip_button)
        dialog.close()

        # Unavailable: the updater's fixed text, nothing else.
        fetch = Fetch({updater.LATEST_URL: OSError(str(tmp_path / "secret-folder"))})
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch))
        _settle(dialog)
        assert dialog.notice.get() == updater.MSG_OFFLINE and str(tmp_path) not in dialog.notice.get()
        assert not _mapped(dialog.install_button)
        dialog.close()

        # Running from source: no request at all.
        fetch = Fetch({})
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path / "source", fetch, frozen=False))
        _settle(dialog)
        assert dialog.notice.get() == SOURCE_TEXT
        assert fetch.calls == [] and not _mapped(dialog.install_button)
        dialog.close()
        assert not (tmp_path / "source").exists()  # no settings written either
    finally:
        manager.close()


def test_check_again_is_one_request_per_press_and_never_retries(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        fetch = Fetch({updater.LATEST_URL: OSError("synthetic offline")})
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch))
        _settle(dialog)
        for _ in range(20):
            dialog.root.update()
            time.sleep(0.01)
        assert fetch.calls == [updater.LATEST_URL]
        dialog.check_button.invoke()
        dialog.check_button.invoke()  # pressed again while the first check runs: ignored
        _settle(dialog)
        assert fetch.calls == [updater.LATEST_URL] * 2
        assert dialog.notice.get() == updater.MSG_OFFLINE
        dialog.close()
    finally:
        manager.close()


def test_download_and_install_does_nothing_without_the_press(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        fetch, popen = Fetch(table()), Popen()
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch, popen=popen))
        _settle(dialog)
        for _ in range(30):
            _pump(win, steps=1)
        assert _mapped(dialog.install_button)
        assert fetch.calls == [updater.LATEST_URL]
        assert popen.calls == [] and _exes(tmp_path / "updates") == []
        assert not manager.closed
        # Check again, Skip, Release page and the startup box never download either.
        dialog.check_button.invoke()
        _settle(dialog)
        opened = []
        win._open_link = opened.append
        dialog.page_button.invoke()
        assert opened == [PAGE]
        dialog.startup_check.invoke()
        dialog.skip_button.invoke()
        assert fetch.count(DL + SETUP) == 0 and fetch.count(SUMS) == 0 and popen.calls == []
        dialog.close()
    finally:
        manager.close()


def test_checksum_mismatch_shows_the_fixed_text_and_launches_nothing(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        fetch = Fetch(table(sums=sums_for(b"a different synthetic file")))
        popen = Popen()
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch, popen=popen))
        _settle(dialog)
        dialog.install_button.invoke()
        _settle(dialog)
        assert dialog.notice.get() == updater.MSG_MISMATCH
        assert popen.calls == [] and _exes(tmp_path / "updates") == []
        assert not manager.closed and not dialog.closed
        assert dialog.progress.get() == ""
        # The button is back for one more explicit press; nothing was tried again on its own.
        assert str(dialog.install_button.cget("state")) == "normal"
        assert fetch.count(DL + SETUP) == 1
        dialog.close()
    finally:
        manager.close()


def test_a_verified_download_saves_then_launches_then_closes_once(desktop, tmp_path):
    tk, parent = desktop
    held = HeldResponse(PAYLOAD)
    data = table()
    data[DL + SETUP] = held
    fetch, popen = Fetch(data), Popen()
    service = service_for(tmp_path, fetch, popen=popen)
    manager = _manager(tk, parent, tmp_path, updates=service)
    win = manager.window
    events = []
    real_save, real_close, real_launch = manager.save_layout, manager.close, service.launch
    seen = {}

    def save_layout():
        # The window's own debounced layout saves may also land here; only the install's save matters.
        dialog = manager._updates_dialog
        notice = dialog.notice.get() if dialog is not None and not dialog.closed else ""
        if "close" in events:
            events.append("save in close")
        elif notice == installing_text("0.1.8"):
            events.append("save")
            seen.setdefault("save", (notice, win.editor.get("1.0", "end-1c")))
        else:
            events.append("layout save")
        return real_save()

    def launch(path):
        events.append("launch")
        return real_launch(path)

    def close():
        events.append("close")
        return real_close()

    manager.save_layout, manager.close, service.launch = save_layout, close, launch
    try:
        _pump(win)
        win.editor.insert("1.0", "Unsent synthetic draft")
        dialog = manager.show_updates(win)
        _settle(dialog)
        dialog.install_button.invoke()
        assert str(dialog.install_button.cget("state")) == "disabled"
        dialog.install_button.invoke()  # a second press while downloading does nothing

        # Progress reaches the dialog through its own poll while the worker holds the rest.
        assert held.sent_first.wait(5)
        deadline = time.monotonic() + 5
        half = len(PAYLOAD) // 2
        while dialog.progress.get() != progress_text(half, len(PAYLOAD)):
            assert time.monotonic() < deadline, dialog.progress.get()
            dialog.root.update()
            time.sleep(0.01)
        assert "save" not in events and "launch" not in events and popen.calls == []
        held.gate.set()
        _settle(dialog)

        assert [event for event in events if event != "layout save"] == ["save", "launch", "close", "save in close"]
        assert seen["save"] == (installing_text("0.1.8"), "Unsent synthetic draft")
        assert manager.closed and dialog.closed and manager.exit_after_close is True
        assert len(popen.calls) == 1
        args, kwargs = popen.calls[0]
        installer = tmp_path / "updates" / SETUP
        assert args == updater.installer_command(installer)
        assert installer.read_bytes() == PAYLOAD
        assert kwargs["close_fds"] is True and kwargs["cwd"] == str(installer.parent)
        assert fetch.count(DL + SETUP) == 1 and fetch.count(SUMS) == 1
        # The draft was saved by the normal save path before the installer started.
        assert "Unsent synthetic draft" in (tmp_path / "m" / "sessions" / "composer.json").read_text(encoding="utf-8")
    finally:
        held.gate.set()
        real_close()


def test_a_failed_save_prevents_the_launch(desktop, tmp_path):
    tk, parent = desktop
    fetch, popen = Fetch(table()), Popen()
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, popen=popen))
    win = manager.window
    try:
        _pump(win)
        manager.save_layout = lambda: False
        dialog = manager.show_updates(win)
        _settle(dialog)
        dialog.install_button.invoke()
        _settle(dialog)
        assert dialog.notice.get() == SAVE_FAILED
        assert popen.calls == [] and not manager.closed and not dialog.closed
        assert manager.exit_after_close is False
        assert str(dialog.install_button.cget("state")) == "normal"
    finally:
        del manager.save_layout
        manager.close()


def test_an_installer_that_cannot_start_keeps_the_app_open(desktop, tmp_path):
    tk, parent = desktop
    popen = Popen(error=OSError(str(tmp_path / "secret-folder")))
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, Fetch(table()), popen=popen))
    win = manager.window
    try:
        _pump(win)
        dialog = manager.show_updates(win)
        _settle(dialog)
        dialog.install_button.invoke()
        _settle(dialog)
        assert dialog.notice.get() == updater.MSG_LAUNCH_FAILED and len(popen.calls) == 1
        assert not manager.closed and manager.exit_after_close is False
    finally:
        manager.close()


def test_a_pending_reply_holds_the_download_and_the_launch(desktop, tmp_path):
    tk, parent = desktop
    held = HeldResponse(PAYLOAD)
    data = table()
    data[DL + SETUP] = held
    fetch, popen = Fetch(data), Popen()
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, popen=popen))
    win, engine = manager.window, manager.engine
    try:
        _pump(win)
        dialog = manager.show_updates(win)
        _settle(dialog)

        # A reply in flight: the press downloads nothing.
        engine._main_inflight = True
        dialog.install_button.invoke()
        assert dialog.notice.get() == REPLY_PENDING and dialog.future is None
        assert fetch.count(DL + SETUP) == 0 and fetch.count(SUMS) == 0

        # A reply that starts during the download: the verified file is kept, nothing is started.
        engine._main_inflight = False
        dialog.install_button.invoke()
        assert held.sent_first.wait(5)
        engine._kickoff_inflight = True
        held.gate.set()
        _settle(dialog)
        assert dialog.notice.get() == REPLY_PENDING and dialog.progress.get() == ""
        assert popen.calls == [] and not manager.closed and manager.exit_after_close is False
        assert _exes(tmp_path / "updates") == [SETUP]

        # Once the reply is in, the next press reuses the verified file, starts it and closes.
        engine._kickoff_inflight = False
        dialog.install_button.invoke()
        _settle(dialog)
        assert len(popen.calls) == 1 and manager.closed and manager.exit_after_close is True
        assert fetch.count(DL + SETUP) == 1 and fetch.count(SUMS) == 2
    finally:
        held.gate.set()
        engine._main_inflight = engine._kickoff_inflight = False
        manager.close()


def test_the_process_ends_after_an_update_install_only(monkeypatch):
    from wow_helper import active_window

    real_exit_for_update = active_window.exit_for_update
    exits = []

    class FakeRoot:
        def withdraw(self):
            pass

        def mainloop(self):
            pass

        def winfo_exists(self):
            return False

    class FakeAccess:
        closed = False

        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            FakeAccess.closed = True

    def run(flag):
        class FakeManager:
            def __init__(self, root, **_kwargs):
                self.exit_after_close = flag

            def enable_reopening(self, access):
                pass

        FakeAccess.closed = False
        exits.clear()
        monkeypatch.setattr(active_window, "ActiveCompanionManager", FakeManager)
        monkeypatch.setattr(active_window, "WindowAccess", FakeAccess)
        monkeypatch.setattr(active_window, "signal_existing", lambda _lock: False)
        monkeypatch.setattr(active_window, "declare_dpi_awareness", lambda: None)
        monkeypatch.setattr(active_window, "exit_for_update", lambda: exits.append("exit"))
        monkeypatch.setattr("tkinter.Tk", FakeRoot)
        active_window.launch_active()
        return list(exits), FakeAccess.closed

    assert run(False) == ([], True)
    # The hotkey and lock are released by the normal path before the process ends.
    assert run(True) == (["exit"], True)

    codes = []
    real_exit_for_update(exit_fn=codes.append)
    assert codes == [0]


def test_closing_during_a_download_stops_it_and_keeps_nothing(desktop, tmp_path):
    tk, parent = desktop
    held = HeldResponse(PAYLOAD)
    data = table()
    data[DL + SETUP] = held
    popen = Popen()
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, Fetch(data), popen=popen))
    win = manager.window
    try:
        _pump(win)
        dialog = manager.show_updates(win)
        _settle(dialog)
        dialog.install_button.invoke()
        assert held.sent_first.wait(5)
        future = dialog.future[0]
        dialog.close()
        held.gate.set()
        with pytest.raises(updater.UpdateError):
            future.result(timeout=5)
        assert popen.calls == [] and _exes(tmp_path / "updates") == [] and not manager.closed
        assert manager.exit_after_close is False
    finally:
        held.gate.set()
        manager.close()


def test_the_startup_box_follows_the_saved_setting(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    try:
        _pump(win)
        service = service_for(tmp_path, Fetch(table()))
        dialog = UpdatesDialog(manager, win, service=service)
        _settle(dialog)
        assert dialog.startup.get() is True
        dialog.startup_check.invoke()
        assert service.prefs()["check_at_startup"] is False
        dialog.close()
        dialog = UpdatesDialog(manager, win, service=service)
        _settle(dialog)
        assert dialog.startup.get() is False
        dialog.close()
    finally:
        manager.close()


# -- The passive startup check -------------------------------------------------------------------

def test_the_startup_check_sets_a_passive_notice_and_skip_hides_it(desktop, tmp_path):
    tk, parent = desktop
    clock = Clock()
    fetch = Fetch(table())
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, clock=clock), startup=True)
    win = manager.window
    try:
        assert isinstance(manager._startup_updates, StartupUpdateCheck)
        assert manager._startup_updates.run() is True
        _settle_startup(manager._startup_updates, win.root)
        assert fetch.calls == [updater.LATEST_URL]
        assert win.notice.get() == notice_text("0.1.8")
        assert manager._updates_dialog is None  # text only: no window opened for it
        assert manager.updates.prefs()["last_checked"] == clock.now

        dialog = manager.show_updates(win)
        _settle(dialog)
        dialog.skip_button.invoke()
        assert win.notice.get() == ""
        assert manager.updates.prefs()["skipped_version"] == "0.1.8"
        assert "skip" in dialog.notice.get().casefold()
        assert str(dialog.skip_button.cget("state")) == "disabled"
        assert str(dialog.install_button.cget("state")) == "normal"
    finally:
        manager.close()

    # The next run, 13 hours on, checks again but says nothing about the skipped version.
    clock.now += 13 * HOUR
    later = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, clock=clock), startup=True,
                     name="later")
    try:
        assert later._startup_updates.run() is True
        _settle_startup(later._startup_updates, later.window.root)
        assert fetch.calls == [updater.LATEST_URL] * 3
        assert later.window.notice.get() == ""
        assert later._startup_updates.info.latest == "0.1.8"
    finally:
        later.close()


def test_the_startup_check_runs_at_most_once_per_12_hours_and_never_from_source(desktop, tmp_path):
    tk, parent = desktop
    clock = Clock()
    fetch = Fetch(table())

    def run(name, *, frozen=True):
        manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, clock=clock, frozen=frozen),
                           startup=True, name=name)
        try:
            started = manager._startup_updates.run()
            _settle_startup(manager._startup_updates, manager.window.root)
            assert manager._startup_updates.run() is False  # once per run of the app
            _settle_startup(manager._startup_updates, manager.window.root)
            return started, manager.window.notice.get()
        finally:
            manager.close()

    assert run("first") == (True, notice_text("0.1.8"))
    assert fetch.calls == [updater.LATEST_URL]
    clock.now += 11 * HOUR
    assert run("second") == (True, "")
    assert fetch.calls == [updater.LATEST_URL]          # not due yet: no request
    clock.now += 2 * HOUR
    assert run("third") == (True, notice_text("0.1.8"))
    assert fetch.calls == [updater.LATEST_URL] * 2

    # A source checkout never checks, and never reads or writes the update settings.
    clock.now += 24 * HOUR
    before = (tmp_path / "updates" / "updates.json").read_bytes()
    assert run("source", frozen=False) == (False, "")
    assert fetch.calls == [updater.LATEST_URL] * 2
    assert (tmp_path / "updates" / "updates.json").read_bytes() == before

    # With the box off, nothing is asked either.
    updater.save_prefs(tmp_path / "updates" / "updates.json", check_at_startup=False)
    assert run("off") == (True, "")
    assert fetch.calls == [updater.LATEST_URL] * 2


def test_the_default_startup_check_is_scheduled_and_idle_in_a_source_checkout(desktop, tmp_path):
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path, startup=True)
    try:
        check = manager._startup_updates
        assert check.after is not None and not check.ran
        assert manager.updates.is_frozen() is False  # the test process is a source checkout
        assert check.run() is False and check.worker is None
    finally:
        manager.close()
    assert check.closed and check.after is None


# -- Wiring: menu, /update, voice help -----------------------------------------------------------

def test_the_menu_entry_is_in_beginner_and_simple_and_opens_one_dialog(desktop, tmp_path):
    tk, parent = desktop
    fetch = Fetch(table())
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch))
    win = manager.window
    try:
        _pump(win)
        menu = win._settings_groups["Modes & help"]
        labels = _menu_labels(menu)
        assert _menu_labels(win._settings_groups["Game & setup"])[:3] == [
            "WoW setup & addon health…", "AI access & API key…", "Addons…",
        ]
        assert MENU_LABEL in labels and labels.index(MENU_LABEL) == labels.index("Send feedback…") + 1
        assert not [row for row in win.advanced_only_voice_targets() if "update" in row[0].casefold()]
        menu.invoke(_label_index(menu, MENU_LABEL))
        dialog = manager._updates_dialog
        assert isinstance(dialog, UpdatesDialog) and not dialog.closed
        _settle(dialog)
        assert manager.show_updates(win) is dialog
        dialog.close()
        assert manager._updates_dialog is None

        win.set_simple_mode(True)
        _pump(win)
        assert win.engine.simple_mode is True
        labels = _menu_labels(win.options_menu)
        assert MENU_LABEL in labels and labels.index(MENU_LABEL) == labels.index("Send feedback…") + 1
    finally:
        manager.close()
    assert manager._updates_dialog is None


def test_slash_update_opens_the_dialog_with_no_ai_turn(desktop, tmp_path):
    tk, parent = desktop
    runner = RecordingRunner()
    fetch = Fetch(table())
    manager = _manager(tk, parent, tmp_path, runner=runner, updates=service_for(tmp_path, fetch))
    win = manager.window
    try:
        _pump(win)
        before = len(win.engine.meta["transcript"])
        assert win.send_text("/update") is True
        _pump(win)
        dialog = manager._updates_dialog
        assert isinstance(dialog, UpdatesDialog)
        _settle(dialog)
        added = [(entry["role"], entry["text"]) for entry in win.engine.meta["transcript"][before:]]
        assert added == [("user", "/update"), ("system", "Opened Check for updates.")]
        assert win.send_text("/Updates") is True
        _pump(win)
        assert manager._updates_dialog is dialog
        assert runner.calls == []
        # Opening the window checks once; it never downloads or installs.
        assert fetch.calls == [updater.LATEST_URL] and _exes(tmp_path / "updates") == []
    finally:
        manager.close()
    assert runner.calls == []


def test_voice_opens_the_dialog_by_its_menu_label_and_never_downloads(desktop, tmp_path):
    from wow_helper.voice_commands import Interpreter
    tk, parent = desktop
    fetch, popen = Fetch(table()), Popen()
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, popen=popen))
    win = manager.window
    try:
        _pump(win)
        said = Interpreter(manager, win).handle("open check for updates")
        assert said.kind == "done"
        _pump(win)
        dialog = manager._updates_dialog
        assert isinstance(dialog, UpdatesDialog)
        _settle(dialog)
        assert fetch.calls == [updater.LATEST_URL] and popen.calls == []
    finally:
        manager.close()


def test_voice_help_names_check_for_updates():
    from wow_helper.voice_commands import ACTIVE_ADVANCED_HELP, ACTIVE_BEGINNER_HELP
    for spoken in (ACTIVE_BEGINNER_HELP, ACTIVE_ADVANCED_HELP):
        assert "Check for updates" in spoken


@pytest.mark.parametrize("theme,scaling", [("classic", 1.33), ("modern", 1.67)])
def test_update_controls_stay_whole_at_minimum_size(desktop, tmp_path, theme, scaling):
    from test_minimum_size_fit import cut_on_every_tab, skip_unless_screen_holds, visible_lines
    tk, parent = desktop
    manager = _manager(tk, parent, tmp_path)
    win = manager.window
    original = parent.tk.call("tk", "scaling")
    try:
        _pump(win)
        manager.interface = {**manager.interface, "theme": theme}
        manager.preview_interface(None)
        parent.tk.call("tk", "scaling", scaling)
        long_notes = "\n".join(f"- Synthetic change number {n} with a fairly long description line." for n in range(40))
        fetch = Fetch(table(latest=release(body=long_notes)))
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch))
        _settle(dialog)
        top = dialog.root
        top.update()
        skip_unless_screen_holds(top)
        top.geometry("%dx%d" % top.minsize())
        dialog.progress.set(progress_text(123 * 1024 * 1024, 300 * 1024 * 1024))
        assert _mapped(dialog.install_button)
        cut = cut_on_every_tab(top)
        assert not cut, f"{top.minsize()} wants {top.winfo_reqwidth()}x{top.winfo_reqheight()}: " + "; ".join(cut)
        assert visible_lines(dialog.notes_text) >= 3, f"{visible_lines(dialog.notes_text)} lines of notes show"
        dialog.notice.set(updater.MSG_RATE_LIMITED)
        cut = cut_on_every_tab(top)
        assert not cut, "; ".join(cut)
        dialog.close()
    finally:
        parent.tk.call("tk", "scaling", original)
        manager.close()


def test_reply_pending_blocks_on_vision_voice_scout_and_active_subagents(desktop, tmp_path):
    """Medium #14 regression: UpdatesDialog refuses to download/install while Quick take,
    voice scouts, or research subagents are in flight."""
    tk, parent = desktop
    fetch, popen = Fetch(table()), Popen()
    manager = _manager(tk, parent, tmp_path, updates=service_for(tmp_path, fetch, popen=popen))
    win = manager.window
    try:
        _pump(win)
        dialog = UpdatesDialog(manager, win, service=service_for(tmp_path, fetch, popen=popen))
        _settle(dialog)
        assert dialog._reply_pending() is False

        win.engine._vision_inflight = True
        assert dialog._reply_pending() is True
        win.engine._vision_inflight = False

        win.engine._voice_scout_inflight = True
        assert dialog._reply_pending() is True
        win.engine._voice_scout_inflight = False

        win.engine._active_subagents = 1
        assert dialog._reply_pending() is True
        dialog.download_and_install()
        assert dialog.notice.get() == REPLY_PENDING
        assert popen.calls == []
        win.engine._active_subagents = 0
        assert dialog._reply_pending() is False
        dialog.close()
    finally:
        manager.close()
