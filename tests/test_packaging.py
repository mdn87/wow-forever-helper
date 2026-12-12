"""Tests for Windows packaging: frozen runtime paths, launcher routing, build helpers, and first-run AI setup UX."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import uuid

import pytest

from wow_helper import runtime_paths
from wow_helper.active_engine import ActiveCompanionEngine
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.publications import PublicationService
from wow_helper.recording_log import LogStore, StoragePolicy

REPO_ROOT = Path(__file__).resolve().parents[1]
SYNTH_KEY = "wfh_live_" + "synthetic000000000000000000000000"
SYNTH_GATEWAY = "https://gateway.example.com"


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeRunner:
    def run_turn(self, **_kwargs):
        return {"native_id": "synth", "text": "Synthetic reply.", "structured": None}


def test_runtime_paths_source_defaults(monkeypatch):
    monkeypatch.delenv(runtime_paths.ENV_DATA_DIR, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert runtime_paths.is_frozen() is False
    assert runtime_paths.resource_root() == runtime_paths.REPO_ROOT
    assert runtime_paths.runtime_root() == runtime_paths.REPO_ROOT / ".runtime"
    assert runtime_paths.process_cwd() == runtime_paths.REPO_ROOT
    assert runtime_paths.addon_source().is_dir()
    assert runtime_paths.assets_dir().is_dir()
    assert runtime_paths.skills_dir().is_dir()

    cmd = runtime_paths.self_command("chat", "--simple", prefer_windowless=False)
    assert cmd == [str(Path(sys.executable)), "-m", "wow_helper", "chat", "--simple"]

    mod_cmd = runtime_paths.self_module_command(
        "wow_helper.screen_capture", "out.png", "_forever_",
        internal_flag="--internal-capture", prefer_windowless=False,
    )
    assert mod_cmd == [str(Path(sys.executable)), "-m", "wow_helper.screen_capture", "out.png", "_forever_"]


def test_runtime_paths_frozen_mode(tmp_path, monkeypatch):
    monkeypatch.delenv(runtime_paths.ENV_DATA_DIR, raising=False)
    meipass = tmp_path / "meipass"
    (meipass / "wow_addon" / "WoWCompanion").mkdir(parents=True)
    (meipass / "wow_helper" / "assets").mkdir(parents=True)
    (meipass / "wow_helper" / "skills").mkdir(parents=True)

    app_dir = tmp_path / "Programs" / "WoWCompanion"
    app_dir.mkdir(parents=True)
    fake_exe = app_dir / "WoWCompanion.exe"
    fake_exe.write_bytes(b"")

    local_app = tmp_path / "LocalAppData"
    local_app.mkdir()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))

    assert runtime_paths.is_frozen() is True
    assert runtime_paths.resource_root() == meipass
    assert runtime_paths.process_cwd() == app_dir.resolve()
    assert runtime_paths.addon_source() == meipass / "wow_addon" / "WoWCompanion"
    assert runtime_paths.assets_dir() == meipass / "wow_helper" / "assets"
    assert runtime_paths.skills_dir() == meipass / "wow_helper" / "skills"

    if os.name == "nt":
        assert runtime_paths.runtime_root() == local_app / runtime_paths.APP_DIR_NAME
    else:
        assert runtime_paths.runtime_root().name == "wow-forever-helper"

    assert runtime_paths.self_command("chat", "--simple") == [str(fake_exe), "chat", "--simple"]
    assert runtime_paths.self_module_command(
        "wow_helper.screen_capture", "out.png", "_forever_", internal_flag="--internal-capture",
    ) == [str(fake_exe), "--internal-capture", "out.png", "_forever_"]


def test_runtime_paths_env_override_and_storage_guards(tmp_path, monkeypatch):
    data_dir = tmp_path / "portable-data"
    data_dir.mkdir()
    monkeypatch.setenv(runtime_paths.ENV_DATA_DIR, str(data_dir))
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert runtime_paths.runtime_root() == data_dir

    pub_dir = data_dir / "chat"
    pub_dir.mkdir()
    pub = PublicationService(pub_dir)
    assert pub.storage == pub_dir.resolve()

    rec_dir = data_dir / "recording-logs"
    rec_dir.mkdir()
    log_id = str(uuid.UUID(int=1))
    store = LogStore(rec_dir, log_id, StoragePolicy(), create=True)
    try:
        assert store.path.is_dir()
    finally:
        store.close()


def test_launcher_dispatch_routes(monkeypatch):
    launcher = _load_module("wfh_packaging_launcher", "packaging/launcher.py")

    captured = {}

    def fake_cli_main(argv=None):
        captured["cli"] = list(argv or [])
        return 0

    def fake_capture_main():
        captured["capture_argv"] = list(sys.argv)
        return 3

    def fake_run_turn(storage, session_id, request_id):
        captured["turn"] = (storage, session_id, request_id)

    def fake_browser_main():
        captured["open_url"] = True
        return 0

    import wow_helper.__main__ as main_mod
    import wow_helper.agent_sessions as agent_mod
    import wow_helper.browser_links as links_mod
    import wow_helper.screen_capture as cap_mod

    monkeypatch.setattr(main_mod, "main", fake_cli_main)
    monkeypatch.setattr(cap_mod, "main", fake_capture_main)
    monkeypatch.setattr(agent_mod, "run_turn", fake_run_turn)
    monkeypatch.setattr(links_mod, "_helper_main", fake_browser_main)

    assert launcher.dispatch([]) == 0
    assert captured["cli"] == ["chat"]

    assert launcher.dispatch(["chat", "--simple"]) == 0
    assert captured["cli"] == ["chat", "--simple"]

    before_argv = list(sys.argv)
    assert launcher.dispatch(["--internal-capture", "frame.png", "_forever_"]) == 3
    assert captured["capture_argv"] == ["wow_helper.screen_capture", "frame.png", "_forever_"]
    assert sys.argv == before_argv

    assert launcher.dispatch(["--internal-agent-turn"]) == 2
    assert launcher.dispatch(["--internal-agent-turn", "store", "sess", "req"]) == 0
    assert captured["turn"] == ("store", "sess", "req")

    assert launcher.dispatch(["--internal-open-url"]) == 0
    assert captured["open_url"] is True


def test_packaging_artifacts_and_checksum_writer(tmp_path):
    assert (REPO_ROOT / "packaging" / "wow_companion.spec").is_file()
    iss_text = (REPO_ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss_text
    assert "{localappdata}\\Programs\\WoWCompanion" in iss_text
    assert "WoW Companion (Simple Chat)" in iss_text
    assert 'Parameters: "chat --simple"' in iss_text

    quickstart = (REPO_ROOT / "packaging" / "TESTER_QUICKSTART.txt").read_text(encoding="utf-8")
    assert "wfh1:" in quickstart
    assert "Simple Chat" in quickstart
    assert "Match my game" in quickstart
    assert "Alt+M" in quickstart

    builder = _load_module("wfh_build_windows", "scripts/build_windows.py")
    ver = builder.read_project_version()
    assert ver
    assert f'#define AppVersion "{ver}"' in iss_text
    assert f"WoWCompanion-Setup-v{ver}.exe" in quickstart

    runbook = (REPO_ROOT / "docs" / "TESTER_HANDOFF_RUNBOOK.md").read_text(encoding="utf-8")
    assert "wfh1:" in runbook
    assert "parity_test_windows.py" in runbook
    assert f"WoWCompanion-Setup-v{ver}.exe" in runbook

    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "build_windows.py" in workflow
    assert "set -x" not in workflow
    assert "printenv" not in workflow
    assert "test_snap_and_sensitive_turns.py" in workflow
    assert "test_phase2_live_voice.py" in workflow
    assert "test_play_guide.py" in workflow

    # Blocker #6 regression: frozen spec must bundle windows_capture/cv2/numpy (and fail build on error)
    # while keeping live-voice Whisper/sounddevice packages excluded, and build_windows smoke-checks capture.
    spec_text = (REPO_ROOT / "packaging" / "wow_companion.spec").read_text(encoding="utf-8")
    excludes_block = spec_text.split("excludes", 1)[1].split("]", 1)[0]
    assert '"numpy"' not in excludes_block
    for dep in ('"windows_capture"', '"cv2"', '"numpy"'):
        assert dep in spec_text
    assert "raise SystemExit(" in spec_text
    for excluded_dep in ('"faster_whisper"', '"ctranslate2"', '"sounddevice"'):
        assert excluded_dep in spec_text
    build_text = (REPO_ROOT / "scripts" / "build_windows.py").read_text(encoding="utf-8")
    assert "--smoke-capture" in build_text
    assert "--internal-smoke-imports" in build_text

    sample = tmp_path / f"WoWCompanion-win64-v{ver}.zip"
    sample.write_bytes(b"synthetic-zip-payload")
    sums = tmp_path / "SHA256SUMS.txt"
    builder.write_checksums([sample], sums)
    lines = sums.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    digest, filename = lines[0].split("  ")
    assert len(digest) == 64
    assert filename == f"WoWCompanion-win64-v{ver}.zip"

    parity = _load_module("wfh_parity_windows", "scripts/parity_test_windows.py")
    data_dir = tmp_path / "parity-data"
    env = parity.build_parity_env(
        data_dir,
        base_env={
            "PATH": r"C:\Python314;C:\DevTools\npm;C:\Windows\System32",
            "SYSTEMROOT": r"C:\Windows",
            "WFH_API_KEY": SYNTH_KEY,
            "LOCALAPPDATA": str(tmp_path / "LocalAppData"),
        },
    )
    assert env["PATH"] == r"C:\Windows\System32;C:\Windows"
    assert env["WFH_DATA_DIR"] == str(data_dir)
    assert env["WFH_API_KEY"] == ""
    fake_exe = tmp_path / "WoWCompanion.exe"
    assert parity.build_parity_command(fake_exe) == [str(fake_exe)]
    assert parity.build_parity_command(fake_exe, simple=True) == [str(fake_exe), "chat", "--simple"]


def test_needs_ai_setup_logic(tmp_path, monkeypatch):
    monkeypatch.setenv("WFH_API_KEY", "")

    # Synthetic injected runner -> never shows first-run setup banner (keeps test fixtures stable)
    fake_engine = ActiveCompanionEngine(
        session_root=tmp_path / "fake_sessions",
        config_path=tmp_path / "fake_config.json",
        credential_path=tmp_path / "fake_creds.json",
        runner=_FakeRunner(),
        roots_fn=lambda _root=None: [],
    )
    try:
        assert fake_engine.needs_ai_setup() is False
    finally:
        fake_engine.close()

    # Real ActiveTurnRunner with no local CLIs and no API key -> needs setup!
    real_engine = ActiveCompanionEngine(
        session_root=tmp_path / "real_sessions",
        config_path=tmp_path / "real_config.json",
        credential_path=tmp_path / "real_creds.json",
        roots_fn=lambda _root=None: [],
    )
    try:
        monkeypatch.setattr(
            real_engine, "check_cli_availability",
            lambda: {"claude": False, "codex": False, "agy": False},
        )
        assert real_engine.access_mode == "byos"
        assert real_engine.needs_ai_setup() is True

        # If a local CLI is available in BYOS mode -> ready!
        monkeypatch.setattr(
            real_engine, "check_cli_availability",
            lambda: {"claude": True, "codex": False, "agy": False},
        )
        assert real_engine.needs_ai_setup() is False

        # Switching to sponsored API with no saved key -> needs setup!
        real_engine.set_access_settings(
            access_mode="sponsored",
            api_config={"preset": "sponsored", "protocol": "anthropic", "base_url": SYNTH_GATEWAY},
        )
        assert real_engine.needs_ai_setup() is True

        # Saving a key -> ready!
        real_engine.set_access_settings(
            access_mode="sponsored",
            api_config={"preset": "sponsored", "protocol": "anthropic", "base_url": SYNTH_GATEWAY},
            api_key=SYNTH_KEY,
        )
        assert real_engine.needs_ai_setup() is False
    finally:
        real_engine.close()


def test_first_run_ai_setup_banner_beginner_and_simple_ui(desktop, tmp_path, monkeypatch):
    monkeypatch.setenv("WFH_API_KEY", "")
    monkeypatch.setattr(
        ActiveCompanionEngine,
        "check_cli_availability",
        lambda _self: {"claude": False, "codex": False, "agy": False},
    )

    tk, parent = desktop
    root = tk.Toplevel(parent)
    root.withdraw()
    mgr = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "config.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "journal",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _root=None: [],
        run_kickoff=False,
        lock_path=tmp_path / "window.lock",
    )
    try:
        win = mgr.window
        root.update()

        # First-run tester with no CLI and no key sees the Connect AI access banner immediately
        assert win._coach_step_id == "connect_ai"
        assert win._coach_frame.winfo_manager()
        assert "Connect AI access" in win._coach_title_var.get()
        assert win._coach_action_btn.cget("text") == "Connect AI access…"
        assert win._coach_skip_btn.cget("text") == "Later"
        assert not win._coach_hide_btn.winfo_manager()

        # Banner stays visible even in Simple Chat mode (since testers still need to paste a key!)
        win.set_simple_mode(True)
        root.update()
        assert win._coach_step_id == "connect_ai"
        assert win._coach_frame.winfo_manager()

        # Clicking the Coach action opens the AI Access dialog defaulted to Tester/Sponsored Key
        win._run_coach_action()
        root.update()
        assert win._api_access_dialog is not None and not win._api_access_dialog.closed
        dlg = win._api_access_dialog
        assert dlg.mode_var.get() == "sponsored"

        # Saving a sponsored key clears the setup banner immediately
        dlg.mode_var.set("sponsored")
        dlg.base_url_var.set(SYNTH_GATEWAY)
        dlg.protocol_var.set("anthropic")
        dlg.key_input_var.set(SYNTH_KEY)
        dlg.privacy_ack_var.set(True)
        monkeypatch.setattr(dlg, "test_connection", lambda *, auto=False: None)
        dlg.save_settings()
        root.update()

        assert win.engine.needs_ai_setup() is False
        assert win._coach_step_id != "connect_ai"
        assert not win._coach_frame.winfo_manager()  # Simple mode has no other coach steps

        # Clearing key brings the prompt back, and clicking Later dismisses it cleanly for this session
        dlg.close()
        win.engine.set_access_settings(
            access_mode="sponsored",
            api_config={"preset": "sponsored", "protocol": "anthropic", "base_url": SYNTH_GATEWAY},
            clear_key=True,
        )
        win._tick()
        root.update()
        assert win._coach_step_id == "connect_ai"
        assert win._coach_frame.winfo_manager()

        win._skip_coach_step()
        root.update()
        assert win._coach_step_id is None
        assert not win._coach_frame.winfo_manager()
        assert "connect_ai" not in (win.engine.config.get("coach_completed") or [])
        assert win.engine.show_tooltips is True
    finally:
        mgr.close()
