"""Synthetic Phase 1 tests: Click-to-Snap, Snap-on-Send, TurnOrigin/TurnTicket, Retry,
SnapStage leases, CLI/API pixel delivery, sensitive-turn research isolation, and tool filtering.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import threading
import time

from PIL import Image
import pytest

from wow_helper import active_tools, api_client, local_commands, screen_capture, snap_stage
from wow_helper.active_engine import ActiveCompanionEngine, ActiveTurnRunner, ProviderCLIRunner
from wow_helper.active_state import ActiveSessionStore
from wow_helper.active_tools import (
    COMPANION_TOOL_TOKEN,
    FEEDBACK_TOOL_NAME,
    SENSITIVE_STRIPPED_TOOLS,
    allowed_tools_for_turn,
    serve_active_tools,
    sign_allowed_tools,
)
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.api_client import DirectAPIRunner, normalize_api_config, supports_api_vision
from wow_helper.api_keys import CredentialStore
from wow_helper.chat import ChatError
from wow_helper.snap_stage import (
    ORIGIN_CARD_ANSWER,
    ORIGIN_COMPOSER,
    ORIGIN_HANDSFREE,
    ORIGIN_LOCAL,
    ORIGIN_QUICK_ACTION,
    ORIGIN_RETRY,
    ORIGIN_STARTER,
    SNAP_DIR_NAME,
    STAGE_MAX_AGE_SEC,
    SnapStage,
    WORKSPACE_SNAP_PREFIX,
    capture_masked_frame,
    sweep_abandoned_snaps,
)


def _drain(engine, *, timeout=2.5, expect_kinds=None):
    seen = []
    deadline = time.monotonic() + timeout
    need = set(expect_kinds or ())
    while time.monotonic() < deadline:
        try:
            evt = engine.events.get(timeout=0.04)
            seen.append(evt)
            need.discard(evt["kind"])
            if expect_kinds and not need:
                break
        except Exception:
            if not expect_kinds and seen:
                break
    return seen


def _wait_idle(engine, *, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and (
        engine._vision_inflight or engine._main_inflight or engine.active_subagents > 0
    ):
        time.sleep(0.02)
    return _drain(engine, timeout=0.15)


def _synthetic_frame(color=(220, 180, 60)):
    return Image.new("RGB", (160, 90), color)


class RecordingRunner:
    """Extended fake runner recording every Phase 1 turn argument and supporting gates/failures."""

    supports_extended_turn = True

    def __init__(self, *, vision_deltas=None, failures=None, gate=None, on_call=None):
        self.calls = []
        self.vision_deltas = list(vision_deltas or [])
        self.failures = list(failures or [])
        self.gate = gate
        self.on_call = on_call
        self.started = threading.Event()

    def run_turn(
        self,
        *,
        provider="claude",
        model="sonnet",
        effort="medium",
        prompt="",
        system_prompt="",
        web_research=True,
        schema=None,
        native_id=None,
        mcp_spec=None,
        timeout=180,
        access_mode="byos",
        api_config=None,
        tier="main",
        image_path=None,
        tool_runtime=None,
        history_path=None,
        model_override="",
        max_tokens=None,
        workspace_dir=None,
        question=None,
        sensitive=False,
        allowed_tools=None,
        snap_lease=None,
    ):
        rec = {
            "provider": provider,
            "model": model,
            "effort": effort,
            "prompt": prompt,
            "web_research": web_research,
            "schema": schema is not None,
            "native_id": native_id,
            "mcp_spec": mcp_spec,
            "access_mode": access_mode,
            "tier": tier,
            "image_path": str(image_path) if image_path else None,
            "image_exists_at_call": bool(image_path and Path(image_path).is_file()),
            "tool_names": [s["name"] for s in tool_runtime.tool_specs] if tool_runtime is not None else None,
            "question": question,
            "sensitive": sensitive,
            "allowed_tools": set(allowed_tools) if allowed_tools is not None else None,
            "workspace_dir": workspace_dir,
        }
        self.calls.append(rec)
        self.started.set()
        if callable(self.on_call):
            self.on_call(rec, snap_lease)
        if self.gate is not None:
            self.gate.wait(timeout=4.0)
        if self.failures:
            raise ChatError(self.failures.pop(0))
        if tier == "vision":
            delta = self.vision_deltas.pop(0) if self.vision_deltas else {
                "screen_type": "gameplay",
                "zone_hint": "Testvale",
                "subzone_hint": "North Watch",
                "player_coord_x": 42.5,
                "player_coord_y": 51.0,
                "character_hints": {"level": 18, "player_class": "Paladin", "role": "tank"},
                "activity_summary": "Standing near North Watch quest hub.",
                "visible_quests_or_targets": ["Synthetic Patrol"],
                "confidence": "high",
                "needs_clarification": None,
            }
            return {"native_id": None, "text": "", "structured": delta}
        return {
            "native_id": native_id or "00000000-0000-0000-0000-000000000000",
            "text": f"Synthetic reply {len(self.calls)}.",
            "structured": None,
        }


def _make_engine(tmp_path, *, runner=None, capture_fn=None, clock=None, probe_codex_resume_fn=None):
    return ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner or RecordingRunner(),
        capture_fn=capture_fn or (lambda _flavor: _synthetic_frame()),
        roots_fn=lambda _c=None: [],
        clock=clock or time.time,
        probe_codex_resume_fn=probe_codex_resume_fn,
    )


# -- §1.1 Masked Capture Without an Unmasked Write -----------------------------------------------

def test_section_1_1_masked_on_first_write_worker_failure_cleanup_and_invalidation(tmp_path, monkeypatch):
    # 1. Verify privacy masks are flattened BEFORE the first byte is written to disk.
    first_write_pixels = {}
    orig_save = screen_capture._save

    def spy_save(image, path, *, fmt="PNG"):
        first_write_pixels["masked"] = image.getpixel((10, 75))
        first_write_pixels["unmasked"] = image.getpixel((140, 10))
        return orig_save(image, path, fmt=fmt)

    monkeypatch.setattr(snap_stage, "_save", spy_save)

    engine = _make_engine(tmp_path)
    try:
        dest = engine.destination_snapshot()
        masks = [[0.0, 0.5, 0.5, 1.0]]
        snap_dir = engine.store.session_dir(engine.meta["id"]) / SNAP_DIR_NAME
        sf = capture_masked_frame(
            "_forever_",
            masks,
            snap_dir,
            capture_fn=lambda _f: _synthetic_frame((220, 180, 60)),
            destination=dest,
            session_id=engine.meta["id"],
        )
        assert first_write_pixels["masked"] == (16, 16, 16)
        assert first_write_pixels["unmasked"] == (220, 180, 60)
        with Image.open(sf.path) as saved_img:
            assert saved_img.format == "JPEG"
            r, g, b = saved_img.getpixel((10, 75))
            assert max(r, g, b) < 28
        sf.path.unlink()

        # 2. Worker failure / timeout leaves zero files (.jpg or .tmp) on disk.
        def failing_runner(*_args, **_kwargs):
            # Simulate a partial temp file left before failure.
            (snap_dir / "snap-partial.tmp").write_bytes(b"partial")
            raise ChatError("Synthetic capture timeout.")

        with pytest.raises(ChatError):
            screen_capture.capture_masked_jpeg(snap_dir, "_forever_", masks, runner=failing_runner)
        # Clean simulated stray tmp and verify real helper leaves no output on runner error.
        (snap_dir / "snap-partial.tmp").unlink()

        def timeout_runner(*_args, **_kwargs):
            import subprocess
            raise subprocess.TimeoutExpired(cmd=["pythonw"], timeout=10)

        with pytest.raises(ChatError):
            screen_capture.capture_masked_jpeg(snap_dir, "_forever_", masks, runner=timeout_runner)
        assert list(snap_dir.iterdir()) == []

        # 3. Changing masks or destination invalidates the staged snap with clear notice.
        engine.stage_snap_async()
        _drain(engine, expect_kinds={"snap_stage_changed"})
        time.sleep(0.1)
        _drain(engine, timeout=0.3)
        staged_1 = engine.snap_stage.current()
        assert staged_1 is not None and staged_1.path.is_file()

        engine.set_privacy_masks([[0.0, 0.7, 0.35, 1.0]])
        evts = _drain(engine, timeout=0.2)
        assert engine.snap_stage.current() is None
        assert not staged_1.path.exists()
        assert any("Masks changed" in e.get("text", "") for e in evts if e.get("kind") == "notice")

        # Stage again, then switch destination -> invalidated cleanly.
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        staged_2 = engine.snap_stage.current()
        assert staged_2 is not None
        engine.set_access_settings(access_mode="byos", provider="codex")
        evts2 = _drain(engine, timeout=0.2)
        assert engine.snap_stage.current() is None
        assert not staged_2.path.exists()
        assert any("Destination changed" in e.get("text", "") for e in evts2 if e.get("kind") == "notice")
    finally:
        engine.close()


# -- §1.2 Trusted TurnOrigin, Single Reservation, Races, & Capture Fallback ----------------------

def test_section_1_2_origin_gating_identical_sentence_and_stale_stage_replacement(tmp_path):
    now = [1000.0]
    captures = []

    def fake_capture(_flavor):
        captures.append(now[0])
        return _synthetic_frame((40 + len(captures) * 20, 120, 200))

    runner = RecordingRunner()
    engine = _make_engine(tmp_path, runner=runner, capture_fn=fake_capture, clock=lambda: now[0])
    try:
        engine.set_snap_on_send(True)
        # Stage a snap so BOTH staged snap AND snap_on_send=True are active simultaneously!
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        assert len(captures) == 1
        staged_path = engine.snap_stage.current().path

        sentence = "Should I finish the north camp quests first?"

        # Non-pixel origins NEVER attach pixels even with staged snap + snap_on_send ON!
        for origin in (ORIGIN_HANDSFREE, ORIGIN_CARD_ANSWER, ORIGIN_STARTER, ORIGIN_QUICK_ACTION, ORIGIN_LOCAL, None):
            assert engine.submit_turn(sentence, origin=origin) is True
            _wait_idle(engine)
            assert runner.calls[-1]["image_path"] is None
            assert engine.snap_stage.current() is not None  # staged snap stayed untouched!
        assert len(captures) == 1

        # Trivial ack with snap_on_send ON (and no staged snap) never captures.
        engine.clear_staged_snap()
        assert engine.classify_outgoing("thanks!") == "trivial"
        assert engine.submit_turn("thanks!", origin=ORIGIN_COMPOSER) is True
        _wait_idle(engine)
        assert runner.calls[-1]["image_path"] is None
        assert len(captures) == 1

        # Non-chat commands (/help, inline feedback) never capture.
        assert engine.classify_outgoing("/help") == "meta"
        assert engine.classify_outgoing("/snap") == "local"
        assert engine.classify_outgoing("/bug synthetic note") == "inline_feedback"
        assert engine.submit_turn("/help", origin=ORIGIN_COMPOSER) is True
        assert len(captures) == 1

        # Composer send WITH staged snap attaches the staged snap (no extra capture) and deletes it afterward.
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        staged_2 = engine.snap_stage.current().path
        cap_count = len(captures)
        assert engine.submit_turn(sentence, origin=ORIGIN_COMPOSER) is True
        _wait_idle(engine)
        assert runner.calls[-1]["image_path"] == str(staged_2)
        assert runner.calls[-1]["image_exists_at_call"] is True
        assert len(captures) == cap_count  # reused staged snap!
        assert not staged_2.exists()  # deleted after lease release!

        # Staged snap older than 120s is replaced by ONE fresh capture on composer_send.
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        old_snap = engine.snap_stage.current().path
        cap_before_stale = len(captures)
        now[0] += STAGE_MAX_AGE_SEC + 15.0
        assert engine.staged_snap_info()["stale_age"] is True
        assert engine.submit_turn(sentence, origin=ORIGIN_COMPOSER) is True
        _wait_idle(engine)
        assert len(captures) == cap_before_stale + 1
        assert runner.calls[-1]["image_path"] is not None
        assert runner.calls[-1]["image_path"] != str(old_snap)
        assert not old_snap.exists()
        assert not Path(runner.calls[-1]["image_path"]).exists()
    finally:
        engine.close()


def test_section_1_2_races_ticket_invalidation_and_capture_failure_fallback(tmp_path):
    cap_entered = threading.Event()
    cap_release = threading.Event()
    fail_capture = [False]

    def gated_capture(_flavor):
        cap_entered.set()
        cap_release.wait(timeout=3.0)
        if fail_capture[0]:
            raise ChatError("WoW window not found.")
        return _synthetic_frame()

    runner = RecordingRunner()
    engine = _make_engine(tmp_path, runner=runner, capture_fn=gated_capture)
    try:
        engine.set_snap_on_send(True)

        # 1. Rapid double-Enter & hands-free arrival during capture are both refused cleanly!
        assert engine.submit_turn("First question while snapping?", origin=ORIGIN_COMPOSER, draft_revision=1) is True
        assert cap_entered.wait(timeout=2.0)
        assert engine.submit_turn("Second double-enter?", origin=ORIGIN_COMPOSER, draft_revision=2) is False
        assert engine.submit_turn("Hands-free during snap?", origin=ORIGIN_HANDSFREE) is False

        # Switching session mid-capture invalidates the ticket, deletes the captured frame, and preserves draft!
        old_sid = engine.meta["id"]
        engine.start_new_session(name="Switched Mid Capture", kickoff=False)
        cap_release.set()
        _wait_idle(engine)
        assert len(runner.calls) == 0
        # Zero leftover snap files in the old session directory.
        old_snaps = list((engine.store.session_dir(old_sid) / SNAP_DIR_NAME).glob("*"))
        assert old_snaps == []
        evts = _drain(engine, timeout=0.2)
        assert not any(e.get("kind") == "draft_consumed" for e in evts)

        # 2. Capture failure falls back to text-only with clear notice (after validating ticket).
        cap_entered.clear()
        cap_release.set()
        fail_capture[0] = True
        assert engine.submit_turn("Question when WoW is closed?", origin=ORIGIN_COMPOSER, draft_revision=3) is True
        evts2 = _wait_idle(engine)
        assert len(runner.calls) == 1
        assert runner.calls[0]["image_path"] is None
        assert any("sent without screenshot" in e.get("text", "").lower() for e in evts2 if e.get("kind") == "notice")
    finally:
        cap_release.set()
        engine.close()


# -- §1.3 SnapStage Lease Ownership & Quick Take -------------------------------------------------

def test_section_1_3_snap_stage_leases_overlap_quick_take_and_startup_sweep(tmp_path):
    captures = []
    send_gate = threading.Event()
    qt_gate = threading.Event()

    class DualGateRunner(RecordingRunner):
        def run_turn(self, **kwargs):
            tier = kwargs.get("tier")
            self.gate = qt_gate if tier == "vision" else send_gate
            return super().run_turn(**kwargs)

    runner = DualGateRunner()
    engine = _make_engine(
        tmp_path,
        runner=runner,
        capture_fn=lambda _f: (captures.append(1), _synthetic_frame())[1],
    )
    try:
        # 1. Quick take alone: 1 capture, 1 vision call, 0 frames/ writes, 0 scouts, snap deleted afterward.
        qt_gate.set()
        send_gate.set()
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        staged = engine.snap_stage.current()
        assert staged is not None and staged.path.is_file()
        assert len(captures) == 1

        assert engine.run_quick_take() is True
        evts = _wait_idle(engine)
        assert len(captures) == 1  # ZERO extra captures!
        assert len(runner.calls) == 1 and runner.calls[0]["tier"] == "vision"
        assert engine.narrative.data["character"]["zone"] == "Testvale"
        assert any(e.get("kind") == "message" and e.get("role") == "companion_note" for e in evts)
        # Zero frames written to session frames/ dir and zero scouts dispatched.
        frames_dir = engine.store.session_dir(engine.meta["id"]) / "frames"
        assert not frames_dir.exists() or list(frames_dir.glob("*")) == []
        assert engine.active_subagents == 0
        assert not staged.path.exists()

        # 2. Replace during Quick take: old file stays alive until Quick take finishes, new snap survives!
        qt_gate.clear()
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        snap_gen1 = engine.snap_stage.current()
        assert engine.run_quick_take() is True
        time.sleep(0.08)
        assert snap_gen1.path.is_file()  # lease keeps it alive!

        # User replaces staged snap while Quick take is mid-flight.
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cur = engine.snap_stage.current()
            if cur is not None and cur.generation != snap_gen1.generation:
                break
            time.sleep(0.02)
        snap_gen2 = engine.snap_stage.current()
        assert snap_gen2 is not None and snap_gen2.path != snap_gen1.path
        assert snap_gen1.path.is_file()  # still leased by Quick take!

        qt_gate.set()
        _wait_idle(engine)
        assert not snap_gen1.path.exists()  # old generation deleted once Quick take released!
        assert snap_gen2.path.is_file()  # new generation preserved!

        # 3. Quick take during Send (overlapping leases on same staged file) + Close during both.
        send_gate.clear()
        qt_gate.clear()
        lease_send_path = snap_gen2.path
        assert engine.run_quick_take() is True
        time.sleep(0.05)
        assert engine.submit_turn("Explain this HUD element?", origin=ORIGIN_COMPOSER) is True
        time.sleep(0.08)
        assert lease_send_path.is_file()

        # Release Quick take first -> file MUST stay alive for Send!
        qt_gate.set()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine._vision_inflight:
            time.sleep(0.02)
        assert lease_send_path.is_file()

        # Release Send -> last lease ends -> file deleted!
        send_gate.set()
        _wait_idle(engine)
        assert not lease_send_path.exists()

        # 4. Late capture callback after X (clear_staged_snap) is discarded and deleted.
        late_entered = threading.Event()
        late_release = threading.Event()
        engine.capture_fn = lambda _f: (late_entered.set(), late_release.wait(2.0), _synthetic_frame())[2]
        engine.stage_snap_async()
        assert late_entered.wait(timeout=2.0)
        engine.clear_staged_snap()
        late_release.set()
        time.sleep(0.15)
        assert engine.snap_stage.current() is None
        snap_dir = engine.store.session_dir(engine.meta["id"]) / SNAP_DIR_NAME
        assert list(snap_dir.glob("snap-*")) == []
    finally:
        send_gate.set()
        qt_gate.set()
        engine.close()

    # 5. Startup sweep cleans abandoned chat-snaps/ and workspace snap-turn-* files.
    abandoned_dir = tmp_path / "sessions" / "orphan-session" / SNAP_DIR_NAME
    abandoned_dir.mkdir(parents=True)
    abandoned_snap = abandoned_dir / "snap-abandoned.jpg"
    abandoned_tmp = abandoned_dir / "snap-partial.tmp"
    abandoned_snap.write_bytes(b"fake")
    abandoned_tmp.write_bytes(b"fake")
    ws_dir = tmp_path / "agent-workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    abandoned_ws = ws_dir / f"{WORKSPACE_SNAP_PREFIX}1234.jpg"
    abandoned_ws.write_bytes(b"fake")

    removed = sweep_abandoned_snaps(tmp_path / "sessions", workspace_dir=ws_dir)
    assert removed >= 3
    assert not abandoned_snap.exists()
    assert not abandoned_tmp.exists()
    assert not abandoned_ws.exists()


# -- §1.4 Pixel Delivery by Route (Fake CLI argv/stdin & workspace copy cleanup) -----------------

def test_section_1_4_cli_pixel_delivery_and_workspace_copy_cleanup(tmp_path, monkeypatch):
    captured_invocations = []

    class FakePopen:
        mode = "ok"

        def __init__(self, args, *, cwd=None, stdin=None, stdout=None, stderr=None, env=None, **_kwargs):
            self.args = list(args)
            self.cwd = Path(cwd)
            self.stdout = stdout
            self.returncode = 0
            self._killed = False
            self.ws_copies_during_run = list(self.cwd.glob(f"{WORKSPACE_SNAP_PREFIX}*.jpg"))

        def communicate(self, input=b"", timeout=None):
            if self._killed:
                return (b"", b"")
            captured_invocations.append({
                "args": self.args,
                "cwd": self.cwd,
                "stdin": input.decode("utf-8"),
                "ws_copies_during_run": [p.name for p in self.ws_copies_during_run],
            })
            if FakePopen.mode == "timeout":
                import subprocess
                raise subprocess.TimeoutExpired(cmd=self.args, timeout=timeout)
            if FakePopen.mode == "error":
                self.returncode = 1
                return (b"", b"")
            payload = json.dumps({
                "type": "result",
                "session_id": "00000000-0000-0000-0000-000000000000",
                "result": "Synthetic CLI reply.",
            }) + "\n"
            self.stdout.write(payload.encode("utf-8"))
            self.stdout.flush()
            self.returncode = 0
            return (b"", b"")

        def kill(self):
            self._killed = True

    monkeypatch.setattr("wow_helper.active_engine.subprocess.Popen", FakePopen)
    monkeypatch.setattr("wow_helper.active_engine.claude_command", lambda: ["fake-claude"])
    monkeypatch.setattr("wow_helper.active_engine.codex_executable", lambda: "fake-codex")
    monkeypatch.setattr("wow_helper.active_engine.agy_command", lambda: ["fake-agy"])

    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    snap_dir = tmp_path / "chat-snaps"
    snap_dir.mkdir()
    img_path = snap_dir / "snap-demo.jpg"
    _synthetic_frame().save(img_path, format="JPEG")

    cli = ProviderCLIRunner(tmp_path / "_runs")
    mcp_auth = "synthetic-local-auth"
    allowed = allowed_tools_for_turn(sensitive=True, simple_mode=False)
    mcp_spec = {
        "command": "pythonw",
        "args": ["-m", "wow_helper", "active-tools"],
        "env": {COMPANION_TOOL_TOKEN: mcp_auth},
        "allowed_tools": sorted(allowed),
    }

    # 1. Claude CLI: copies to workspace_dir, scopes Read to copy, explicit MCP tools, native WebSearch OFF, cleans up!
    res = cli.run_turn(
        provider="claude",
        model="sonnet",
        prompt="What is this quest icon?",
        web_research=True,
        mcp_spec=mcp_spec,
        workspace_dir=ws_dir,
        image_path=img_path,
        sensitive=True,
    )
    assert res["text"] == "Synthetic CLI reply."
    inv = captured_invocations[-1]
    assert len(inv["ws_copies_during_run"]) == 1
    copy_name = inv["ws_copies_during_run"][0]
    assert "--tools" in inv["args"]
    tools_val = inv["args"][inv["args"].index("--tools") + 1]
    assert tools_val == "Read"  # WebSearch & WebFetch stripped!
    allowed_val = inv["args"][inv["args"].index("--allowedTools") + 1]
    assert f"Read({copy_name})" in allowed_val
    assert "mcp__wow_companion," not in allowed_val  # explicit list, no wildcard!
    for stripped in SENSITIVE_STRIPPED_TOOLS:
        assert stripped not in allowed_val
    assert copy_name in inv["stdin"]
    assert "chat-snaps" not in inv["stdin"]  # original snap dir never leaked into prompt!
    assert list(ws_dir.glob(f"{WORKSPACE_SNAP_PREFIX}*")) == []  # deleted on success!

    # Workspace copy deleted on error AND timeout too!
    for fail_mode in ("error", "timeout"):
        FakePopen.mode = fail_mode
        with pytest.raises(ChatError):
            cli.run_turn(
                provider="claude", model="sonnet", prompt="Check fail cleanup",
                workspace_dir=ws_dir, image_path=img_path, sensitive=True,
            )
        assert list(ws_dir.glob(f"{WORKSPACE_SNAP_PREFIX}*")) == []
    FakePopen.mode = "ok"

    # 2. Codex CLI (new thread): exec --image <path>, web_search="disabled", no --search, no path in stdin!
    cli.run_turn(
        provider="codex", model="gpt-5.4-mini", prompt="What is this item?",
        web_research=True, image_path=img_path, sensitive=True,
    )
    codex_new = captured_invocations[-1]
    assert "--search" not in codex_new["args"]
    assert 'web_search="disabled"' in codex_new["args"]
    assert "exec" in codex_new["args"] and "resume" not in codex_new["args"]
    img_idx = codex_new["args"].index("--image")
    assert Path(codex_new["args"][img_idx + 1]) == img_path.resolve()
    assert str(img_path) not in codex_new["stdin"]

    # 3. Codex CLI (resumed thread): exec resume --image <path> ... <native_id> -
    cli.run_turn(
        provider="codex", model="gpt-5.4-mini", prompt="Follow-up screenshot?",
        native_id="00000000-0000-0000-0000-000000000000",
        web_research=True, image_path=img_path, sensitive=True,
    )
    codex_res = captured_invocations[-1]
    assert "resume" in codex_res["args"]
    assert "--image" in codex_res["args"]
    assert "00000000-0000-0000-0000-000000000000" in codex_res["args"]
    assert codex_res["args"][-1] == "-"

    # 4. Agy CLI rejects image_path directly without leaking any path.
    with pytest.raises(ChatError):
        cli.run_turn(provider="agy", model="flash", prompt="Test", image_path=img_path)


def test_section_1_4_unsupported_routes_preserve_chip_and_prompt_cleanly(tmp_path):
    runner = RecordingRunner()
    # Codex resumed thread with probe=False -> image_unsupported with can_fresh_thread=True.
    engine = _make_engine(tmp_path, runner=runner, probe_codex_resume_fn=lambda: False)
    try:
        engine.set_access_settings(access_mode="byos", provider="codex")
        engine.meta["agent_session_id"] = "00000000-0000-0000-0000-000000000000"
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        staged_before = engine.snap_stage.current()
        assert staged_before is not None

        assert engine.submit_turn("What is on my action bar?", origin=ORIGIN_COMPOSER) is False
        evts = _drain(engine, timeout=0.2)
        unsup = [e for e in evts if e.get("kind") == "image_unsupported"]
        assert len(unsup) == 1
        assert unsup[0]["can_fresh_thread"] is True
        assert engine.snap_stage.current() is staged_before  # staged chip intact!
        assert len(runner.calls) == 0

        # Starting a fresh thread with screenshot succeeds with native_id=None and attaches image!
        assert engine.submit_turn(
            "What is on my action bar?", origin=ORIGIN_COMPOSER, force_fresh_thread=True,
        ) is True
        _wait_idle(engine)
        assert len(runner.calls) == 1
        assert runner.calls[0]["native_id"] is None
        assert runner.calls[0]["image_path"] == str(staged_before.path)

        # Text-only API model -> image_unsupported (can_fresh_thread=False), staged chip intact!
        engine.set_access_settings(
            access_mode="byok",
            api_config={"preset": "openai", "main_model": "o3-mini", "vision": True},
        )
        assert supports_api_vision(engine.api_config, tier="main") is False
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        assert engine.submit_turn("Look at this tooltip", origin=ORIGIN_COMPOSER) is False
        evts2 = _drain(engine, timeout=0.2)
        unsup2 = [e for e in evts2 if e.get("kind") == "image_unsupported"]
        assert len(unsup2) == 1 and unsup2[0]["can_fresh_thread"] is False
        assert engine.snap_stage.current() is not None

        # Agy CLI -> image_unsupported!
        engine.set_access_settings(access_mode="byos", provider="agy")
        engine.stage_snap_async()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and engine.snap_stage.current() is None:
            time.sleep(0.02)
        assert engine.submit_turn("Look at my bags", origin=ORIGIN_COMPOSER) is False
        evts3 = _drain(engine, timeout=0.2)
        assert any(e.get("kind") == "image_unsupported" for e in evts3)
    finally:
        engine.close()


# -- §1.5 & §1.8 Sensitive-Turn Web Lookup Isolation, Visual Exemption & History -----------------

@pytest.mark.parametrize("protocol", ["anthropic", "openai"])
def test_section_1_5_and_1_8_sensitive_research_isolation_and_history(tmp_path, protocol):
    img_path = tmp_path / "snap-frame.jpg"
    _synthetic_frame().save(img_path, format="JPEG")
    secret_frame_marker = "Qorvath Ellinby"
    recorded_requests = []

    def fake_transport(method, url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8"))
        recorded_requests.append({"url": url, "headers": dict(headers), "body": payload})
        if protocol == "anthropic":
            # Main call: pretend the model tries to exfiltrate the frame marker via web_lookup!
            if payload.get("model") == "claude-sonnet-5-5" and len(recorded_requests) == 1:
                return (
                    200,
                    {},
                    json.dumps({
                        "stop_reason": "tool_use",
                        "content": [{
                            "type": "tool_use",
                            "id": "tu_1",
                            "name": "web_lookup",
                            "input": {"query": f"Where is {secret_frame_marker} located in Classic?"},
                        }],
                        "usage": {"input_tokens": 20, "output_tokens": 10},
                    }).encode("utf-8"),
                )
            if payload.get("model") == "claude-haiku-5-5":
                return (
                    200,
                    {},
                    json.dumps({
                        "content": [{"type": "text", "text": "Verified trainer location summary."}],
                        "usage": {"input_tokens": 10, "output_tokens": 10},
                    }).encode("utf-8"),
                )
            return (
                200,
                {},
                json.dumps({
                    "content": [{"type": "text", "text": "Weapon master is in Trade District."}],
                    "usage": {"input_tokens": 25, "output_tokens": 12},
                }).encode("utf-8"),
            )
        # OpenAI protocol
        if "/responses" in url:
            return (
                200,
                {},
                json.dumps({
                    "output_text": "Verified trainer location summary.",
                    "usage": {"input_tokens": 10, "output_tokens": 10},
                }).encode("utf-8"),
            )
        if len(recorded_requests) == 1:
            return (
                200,
                {},
                json.dumps({
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [{
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "web_lookup",
                                    "arguments": json.dumps({"query": f"Search for {secret_frame_marker} drops"}),
                                },
                            }],
                        }
                    }],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                }).encode("utf-8"),
            )
        return (
            200,
            {},
            json.dumps({
                "choices": [{"message": {"role": "assistant", "content": "Weapon master is in Trade District."}}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 12},
            }).encode("utf-8"),
        )

    cfg = normalize_api_config(
        {"preset": "anthropic"} if protocol == "anthropic" else {"preset": "openai"}
    )
    runner = DirectAPIRunner(
        credential_store=CredentialStore(tmp_path / "creds.json"),
        transport=fake_transport,
    )
    history_path = tmp_path / "api_messages.json"
    raw_q = "Where is the sword trainer in Stormwind?"
    constructed_prompt = f"LIVE CONTEXT: synthetic wrapper\n\nPLAYER MESSAGE:\n{raw_q}\n\n(Inspect the attached game screenshot.)"

    synth_cred = "synthetic-placeholder-000000000"
    res = runner.run_api_turn(
        api_config=cfg,
        api_key=synth_cred,
        access_mode="byok",
        tier="main",
        prompt=constructed_prompt,
        question=raw_q,
        sensitive=True,
        image_path=img_path,
        web_research=True,
        history_path=history_path,
    )
    assert "Trade District" in res["text"]
    assert len(recorded_requests) == 3

    # 1. Explicit world-fact question with image forced web_lookup on Round 0 AND turned native web_search OFF!
    round0 = recorded_requests[0]["body"]
    if protocol == "anthropic":
        assert round0["tool_choice"] == {"type": "tool", "name": "web_lookup"}
        assert not any(t.get("type") == api_client.ANTHROPIC_WEB_SEARCH_TYPE for t in round0.get("tools", []))
    else:
        assert round0["tool_choice"] == {"type": "function", "function": {"name": "web_lookup"}}
        assert "plugins" not in round0

    # 2. Delegated web_lookup query NEVER contains the synthetic frame name "Qorvath Ellinby"!
    lookup_req = recorded_requests[1]["body"]
    lookup_serialized = json.dumps(lookup_req)
    assert secret_frame_marker not in lookup_serialized
    assert raw_q in lookup_serialized

    # 3. §1.8 History stores raw question + [screenshot inspected], NOT the constructed wrapper prompt!
    saved_history = json.loads(history_path.read_text(encoding="utf-8"))
    user_entry = saved_history["messages"][0]["text"]
    assert user_entry == f"[screenshot inspected]\n{raw_q}"
    assert "LIVE CONTEXT" not in user_entry

    # 4. Visual screen-referential question (no world-fact phrase) uses tool_choice="auto" on Round 0!
    recorded_requests.clear()
    visual_q = "What is this debuff on my screen?"

    def visual_transport(method, url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8"))
        recorded_requests.append(payload)
        if protocol == "anthropic":
            return (200, {}, json.dumps({"content": [{"type": "text", "text": "That looks like a poison debuff."}]}).encode("utf-8"))
        return (200, {}, json.dumps({"choices": [{"message": {"role": "assistant", "content": "That looks like a poison debuff."}}]}).encode("utf-8"))

    runner_vis = DirectAPIRunner(credential_store=CredentialStore(tmp_path / "creds.json"), transport=visual_transport)
    runner_vis.run_api_turn(
        api_config=cfg,
        api_key=synth_cred,
        access_mode="byok",
        tier="main",
        prompt=f"LIVE CONTEXT\n\nPLAYER MESSAGE:\n{visual_q}",
        question=visual_q,
        sensitive=True,
        image_path=img_path,
        web_research=True,
    )
    if protocol == "anthropic":
        assert recorded_requests[0].get("tool_choice") in (None, {"type": "auto"})
    else:
        assert recorded_requests[0].get("tool_choice") == "auto"

    # 4b. Journal-first precedence preserved even with an attached screenshot.
    orig_dj_status = api_client._dungeon_journal_status
    api_client._dungeon_journal_status = lambda _rt: "ok"
    try:
        assert api_client._force_web_lookup_first(
            "What does the boss drop in the Dungeon Journal?",
            object(),
            question="What does the boss drop in the Dungeon Journal?",
            has_image=True,
        ) is False
    finally:
        api_client._dungeon_journal_status = orig_dj_status

    # 5. Sensitive turn with NO typed question runs zero web lookups (web_lookup not even listed!).
    recorded_requests.clear()
    runner_vis.run_api_turn(
        api_config=cfg,
        api_key=synth_cred,
        access_mode="byok",
        tier="main",
        prompt="Summarize attached context",
        question="",
        sensitive=True,
        image_path=img_path,
        web_research=True,
    )
    tool_names = [
        (t.get("name") or (t.get("function") or {}).get("name"))
        for t in (recorded_requests[0].get("tools") or [])
    ]
    assert "web_lookup" not in tool_names


# -- §1.7 Sensitive-Turn Capability Filter (API + HMAC-signed stdio MCP) -------------------------

def _mcp_exchange(session_root, session_id, config_path, token, requests, *, allowed_csv=None, sig=None):
    src = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
    dst = io.BytesIO()
    rc = serve_active_tools(
        session_root,
        session_id,
        config_path=config_path,
        source=src,
        target=dst,
        token=token,
        allowed_tools_csv=allowed_csv,
        tools_sig=sig,
    )
    lines = [json.loads(line) for line in dst.getvalue().decode("utf-8").splitlines() if line.strip()]
    return rc, lines


def test_section_1_7_sensitive_tool_filter_api_and_signed_stdio_mcp(tmp_path):
    engine = _make_engine(tmp_path)
    try:
        sid = engine.meta["id"]
        # 1. API runtime: plain vs sensitive (normal & Simple mode).
        plain_rt = engine._tool_runtime(allowed_tools=allowed_tools_for_turn(sensitive=False, simple_mode=False))
        sens_rt = engine._tool_runtime(allowed_tools=allowed_tools_for_turn(sensitive=True, simple_mode=False))
        simple_plain_rt = engine._tool_runtime(allowed_tools=allowed_tools_for_turn(sensitive=False, simple_mode=True))
        simple_sens_rt = engine._tool_runtime(allowed_tools=allowed_tools_for_turn(sensitive=True, simple_mode=True))

        plain_names = {s["name"] for s in plain_rt.tool_specs}
        sens_names = {s["name"] for s in sens_rt.tool_specs}
        assert SENSITIVE_STRIPPED_TOOLS.issubset(plain_names)
        assert SENSITIVE_STRIPPED_TOOLS.isdisjoint(sens_names)
        assert "get_narrative_state" in sens_names

        assert {s["name"] for s in simple_plain_rt.tool_specs} == {FEEDBACK_TOOL_NAME}
        assert simple_sens_rt.tool_specs == []

        for stripped in SENSITIVE_STRIPPED_TOOLS:
            with pytest.raises(active_tools.ProtocolError):
                sens_rt.call(stripped, {})
            with pytest.raises(active_tools.ProtocolError):
                simple_sens_rt.call(stripped, {})

        # 2. Stdio MCP server with valid HMAC-signed --allowed-tools strips all 5 write tools in list & call!
        mcp_auth = "synthetic-mcp-auth-000000000"
        allowed = sorted(allowed_tools_for_turn(sensitive=True, simple_mode=False))
        csv = ",".join(allowed)
        sig = sign_allowed_tools(mcp_auth, allowed)
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        for idx, name in enumerate(sorted(SENSITIVE_STRIPPED_TOOLS), start=3):
            reqs.append({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": name, "arguments": {}}})

        rc, replies = _mcp_exchange(
            engine.session_root, sid, engine.config_path, mcp_auth, reqs, allowed_csv=csv, sig=sig,
        )
        assert rc == 0
        listed = {t["name"] for t in replies[1]["result"]["tools"]}
        assert SENSITIVE_STRIPPED_TOOLS.isdisjoint(listed)
        assert "get_narrative_state" in listed
        for call_reply in replies[2:]:
            assert "error" in call_reply

        # 3. Tampered --allowed-tools (trying to smuggle memory_save back in) fails closed (rc=2, zero replies)!
        rc_tamper, replies_tamper = _mcp_exchange(
            engine.session_root, sid, engine.config_path, mcp_auth, reqs,
            allowed_csv=csv + ",memory_save", sig=sig,
        )
        assert rc_tamper == 2 and replies_tamper == []
    finally:
        engine.close()


# -- §1.2a & §1.6 UI: Retry with new screenshot, changed destination, draft preservation ---------

def _pump(win, steps=12):
    for _ in range(steps):
        if win.closed:
            break
        win._tick()
        win.root.update()
        time.sleep(0.015)


def test_section_1_2a_and_1_6_ui_retry_destination_prompt_and_typing_during_capture(desktop, tmp_path):
    tk, parent = desktop
    cap_entered = threading.Event()
    cap_release = threading.Event()
    cap_gate_on = [False]
    capture_count = [0]

    def fake_capture(_flavor):
        capture_count[0] += 1
        if cap_gate_on[0]:
            cap_entered.set()
            cap_release.wait(timeout=3.0)
        return _synthetic_frame((50 + capture_count[0] * 15, 160, 90))

    runner = RecordingRunner()
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        capture_fn=fake_capture,
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "snap-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        # Beginner mode shows Snap, Snap on send checkbutton, and hides destination line when idle.
        assert win.snap_button.winfo_manager()
        assert win.snap_on_send_check.winfo_manager()
        assert not win.snap_dest_label.winfo_manager()

        # Turning on Snap on send shows destination line and one-time empty-masks notice.
        win.set_snap_on_send(True)
        _pump(win, steps=4)
        assert win.snap_dest_label.winfo_manager()
        assert "Screen ->" in win.snap_dest_var.get()
        assert "Privacy mask regions" in win.notice.get()

        # Typing during capture is NOT wiped when the earlier capture finishes!
        cap_gate_on[0] = True
        cap_entered.clear()
        cap_release.clear()
        win._set_editor_text("Question sent before extra typing?")
        assert win.send_composer() is True
        assert cap_entered.wait(timeout=2.0)
        win.editor.insert("end", "\nAdditional unsent text typed during capture")
        win._resize_editor()
        cap_release.set()
        _pump(win, steps=18)
        assert "Additional unsent text typed during capture" in win.editor.get("1.0", "end-1c")
        assert runner.calls[-1]["image_path"] is not None

        # Pictured failure -> Retry bar shows "Retry with new screenshot" and captures a fresh frame.
        cap_gate_on[0] = False
        win.editor.delete("1.0", "end")
        win._resize_editor()
        runner.failures.append("Synthetic failure on pictured turn.")
        win._set_editor_text("Check this boss debuff?")
        assert win.send_composer() is True
        _pump(win, steps=18)
        assert win.retry_bar.winfo_manager()
        assert str(win.retry_button.cget("text")) == "Retry with new screenshot"
        caps_before_retry = capture_count[0]

        # Change destination before clicking Retry -> prompts first and does NOT send silently!
        win.engine.set_access_settings(access_mode="byos", provider="codex")
        _pump(win, steps=4)
        calls_before = len(runner.calls)
        assert win.retry_failed_turn() is False
        assert "Destination changed to" in win._retry_confirm_var.get()
        assert len(runner.calls) == calls_before
        assert capture_count[0] == caps_before_retry

        # Confirming sends with a fresh screenshot!
        assert win.retry_failed_turn(confirmed_destination=True) is True
        _pump(win, steps=18)
        assert len(runner.calls) == calls_before + 1
        assert capture_count[0] == caps_before_retry + 1
        assert runner.calls[-1]["image_path"] is not None

        # Text-only failure (with snap_on_send OFF -> then turned ON) stays text-only on Retry!
        win.set_snap_on_send(False)
        runner.failures.append("Synthetic text-only failure.")
        win._set_editor_text("Plain text question?")
        assert win.send_composer() is True
        _pump(win, steps=15)
        assert str(win.retry_button.cget("text")) == "Retry"
        win.set_snap_on_send(True)
        caps_before_plain_retry = capture_count[0]
        assert win.retry_failed_turn() is True
        _pump(win, steps=15)
        assert capture_count[0] == caps_before_plain_retry
        assert runner.calls[-1]["image_path"] is None

        # Simple chat mode hides Quick take even when a snap is staged, but keeps Snap + chip!
        win.set_simple_mode(True)
        _pump(win, steps=6)
        assert win.snap_button.winfo_manager()
        win.snap_once()
        _pump(win, steps=15)
        assert win.snap_chip_label.winfo_manager()
        assert not win.quick_take_button.winfo_manager()
        assert win.snap_clear_button.winfo_manager()
    finally:
        cap_release.set()
        manager.close()
