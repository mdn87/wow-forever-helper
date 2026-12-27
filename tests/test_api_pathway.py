"""Synthetic offline tests for DPAPI key storage, invite tokens, dual-protocol API client, engine, CLI, and UI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from types import SimpleNamespace

from PIL import Image
import pytest

from wow_helper import __main__ as cli
from wow_helper.active_engine import ActiveCompanionEngine, DISCOVERY_BATCH_SCHEMA, VISION_DELTA_SCHEMA
from wow_helper.active_state import load_active_config, session_review
from wow_helper.active_tools import ActiveToolRuntime
from wow_helper.active_window import ActiveCompanionManager
from wow_helper.api_client import (
    APIAuthError,
    APIBudgetError,
    APIRateLimitError,
    DirectAPIRunner,
    check_api_access,
    default_api_config,
    encode_vision_image,
    normalize_api_config,
)
from wow_helper.api_keys import (
    CredentialStore,
    ENV_API_KEY,
    detect_key_input,
    encode_invite_token,
    parse_invite_token,
    redact_secrets,
    validate_base_url,
)
from wow_helper.chat import ChatError

SYNTH_GW_KEY = "wfh_live_" + "synthetic0000111122223333"
SYNTH_ANT_KEY = "sk-ant-" + "synthetic0000111122223333"
SYNTH_OR_KEY = "sk-or-v1-" + "synthetic0000111122223333"
SYNTH_OAI_KEY = "sk-" + "synthetic0000111122223333"
SYNTH_GEM_KEY = "AIza" + "SySynthetic0000111122223333"
SYNTH_GW_URL = "https://gateway.example.workers.dev"


def _drain(engine, *, timeout=3.0, expect_kinds=None):
    seen = []
    deadline = time.monotonic() + timeout
    need = set(expect_kinds or ())
    while time.monotonic() < deadline:
        try:
            evt = engine.events.get(timeout=0.05)
            seen.append(evt)
            need.discard(evt["kind"])
            if expect_kinds and not need:
                break
        except Exception:
            if not expect_kinds and seen:
                break
    return seen


def _pump(win, *, steps=20, delay=0.02):
    for _ in range(steps):
        if win.closed:
            return
        win._tick()
        win.root.update()
        time.sleep(delay)


def test_credential_store_dpapi_and_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    cred_file = tmp_path / "api-credentials.json"
    store = CredentialStore(cred_file)

    assert store.status()["present"] is False
    assert store.load() is None

    meta = store.save(SYNTH_GW_KEY)
    assert meta["present"] is True
    assert meta["source"] == "stored"
    assert meta["key_hint"].startswith("wfh_")
    assert meta["key_hint"].endswith("3333")
    if os.name == "nt":
        assert meta["scheme"] == "win_dpapi"
        raw_disk = cred_file.read_text(encoding="utf-8")
        assert SYNTH_GW_KEY not in raw_disk  # Never plaintext on disk!

    assert store.load() == SYNTH_GW_KEY
    assert store.status()["present"] is True

    # Environment variable overrides disk without writing it.
    monkeypatch.setenv(ENV_API_KEY, SYNTH_ANT_KEY)
    assert store.load() == SYNTH_ANT_KEY
    assert store.status()["source"] == "env"
    monkeypatch.delenv(ENV_API_KEY, raising=False)

    assert store.clear() is True
    assert store.load() is None
    assert store.status()["present"] is False


def test_invite_tokens_detection_url_validation_and_redaction():
    invite = encode_invite_token(SYNTH_GW_URL, SYNTH_GW_KEY, protocol="anthropic", label="tester-01")
    assert invite.startswith("wfh1:")
    parsed = parse_invite_token(invite)
    assert parsed["base_url"] == SYNTH_GW_URL
    assert parsed["api_key"] == SYNTH_GW_KEY
    assert parsed["protocol"] == "anthropic"
    assert parsed["label"] == "tester-01"

    assert detect_key_input(invite)["kind"] == "invite"
    assert detect_key_input(SYNTH_GW_KEY)["preset"] == "gateway"
    assert detect_key_input(SYNTH_ANT_KEY)["preset"] == "anthropic"
    assert detect_key_input(SYNTH_OR_KEY)["preset"] == "openrouter"
    assert detect_key_input(SYNTH_OAI_KEY)["preset"] == "openai"
    assert detect_key_input(SYNTH_GEM_KEY)["preset"] == "gemini"

    # URL validation blocks plain HTTP on remote hosts and embedded credentials, allows loopback.
    assert validate_base_url("http://127.0.0.1:8787/") == "http://127.0.0.1:8787"
    with pytest.raises(ChatError):
        validate_base_url("http://gateway.example.workers.dev")
    with pytest.raises(ChatError):
        validate_base_url("https://user:synthetic@example.com")

    leaked = f"Failed using {invite} and Bearer {SYNTH_GW_KEY} plus {SYNTH_ANT_KEY}"
    clean = redact_secrets(leaked, extra_secrets=(SYNTH_GW_KEY,))
    assert SYNTH_GW_KEY not in clean
    assert SYNTH_ANT_KEY not in clean
    assert invite not in clean


def test_anthropic_runner_tools_vision_downscale_history_and_errors(tmp_path):
    calls = []
    responses = [
        # Round 1 of main chat: asks for local search_command_library tool
        (
            200,
            {"x-wfh-budget-usd": "5.00", "x-wfh-spent-usd": "0.10", "x-wfh-remaining-usd": "4.90", "x-wfh-label": "tester-01"},
            json.dumps({
                "id": "msg_1",
                "stop_reason": "tool_use",
                "content": [
                    {"type": "tool_use", "id": "tu_1", "name": "search_command_library", "input": {"query": "flicker"}},
                ],
                "usage": {"input_tokens": 500, "cache_read_input_tokens": 200, "output_tokens": 40},
            }).encode("utf-8"),
        ),
        # Round 2 of main chat: final answer
        (
            200,
            {"x-wfh-budget-usd": "5.00", "x-wfh-spent-usd": "0.12", "x-wfh-remaining-usd": "4.88", "x-wfh-turn-cost-usd": "0.02"},
            json.dumps({
                "id": "msg_2",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Try disabling fidelity sharpening to fix flicker."}],
                "usage": {"input_tokens": 600, "cache_read_input_tokens": 400, "output_tokens": 60, "server_tool_use": {"web_search_requests": 1}},
            }).encode("utf-8"),
        ),
        # Turn 2: vision structured tool output
        (
            200,
            {"x-wfh-remaining-usd": "4.87"},
            json.dumps({
                "id": "msg_3",
                "stop_reason": "tool_use",
                "content": [{
                    "type": "tool_use",
                    "id": "tu_v",
                    "name": "submit_structured_output",
                    "input": {
                        "screen_type": "gameplay",
                        "zone_hint": "Testvale",
                        "subzone_hint": "North Camp",
                        "player_coord_x": 42.5,
                        "player_coord_y": 61.0,
                        "character_hints": {"level": 24, "player_class": "Mage", "role": "dps"},
                        "activity_summary": "Questing near north camp.",
                        "visible_quests_or_targets": ["Synthetic Delivery"],
                        "confidence": "high",
                        "needs_clarification": None,
                    },
                }],
                "usage": {"input_tokens": 900, "output_tokens": 95},
            }).encode("utf-8"),
        ),
    ]

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body.decode("utf-8")) if body else None})
        return responses.pop(0)

    store = CredentialStore(tmp_path / "creds.json")
    store.save(SYNTH_GW_KEY)
    runner = DirectAPIRunner(credential_store=store, transport=transport)
    cfg = normalize_api_config({"preset": "gateway", "protocol": "anthropic", "base_url": SYNTH_GW_URL})

    # Build a synthetic ActiveToolRuntime
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
    )
    tool_rt = ActiveToolRuntime(engine.store, engine.meta["id"], settings_path=engine.settings_path, config_path=engine.config_path, journal_storage=engine.journal_storage, roots_fn=lambda _c=None: [])
    history_path = tmp_path / "api_messages.json"

    # Large synthetic screenshot to test downscaling & non-persistence in chat history.
    big_img = tmp_path / "big.png"
    Image.new("RGB", (2560, 1440), (30, 50, 90)).save(big_img)
    encoded_b64 = encode_vision_image(big_img, max_width=1280)
    assert len(encoded_b64) > 100

    res = runner.run_api_turn(
        api_config=cfg,
        access_mode="sponsored",
        tier="main",
        prompt="Why is my screen flickering?",
        question="Why is my screen flickering?",
        image_path=big_img,
        web_research=True,
        tool_runtime=tool_rt,
        history_path=history_path,
    )
    assert "flicker" in res["text"].lower()
    assert res["usage"]["input_tokens"] == 1100
    assert res["usage"]["cached_tokens"] == 600
    assert res["usage"]["web_searches"] == 1
    assert res["gateway"]["remaining_usd"] == 4.88
    assert calls[0]["headers"]["X-WFH-Tier"] == "main"
    assert calls[0]["url"] == f"{SYNTH_GW_URL}/v1/messages"
    # Verify Haiku-delegated web_lookup tool + prompt-cache breakpoints + inline image block on round 1.
    assert any(t.get("name") == "web_lookup" for t in calls[0]["body"]["tools"])
    assert not any(t.get("name") == "web_search" for t in calls[0]["body"]["tools"])
    assert calls[0]["body"]["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert calls[0]["body"]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert calls[0]["body"]["messages"][0]["content"][0]["type"] == "image"
    # Round 2 puts a rolling ephemeral cache breakpoint on the latest tool_result block.
    assert calls[1]["body"]["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    # Verify history stripped raw base64 image data.
    saved_hist = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(saved_hist["messages"]) == 2
    assert "[screenshot inspected]" in saved_hist["messages"][0]["text"]
    assert encoded_b64[:40] not in history_path.read_text(encoding="utf-8")

    # Vision turn forces structured output tool and uses kickoff/vision fast model (haiku).
    vres = runner.run_api_turn(
        api_config=cfg,
        access_mode="sponsored",
        tier="vision",
        prompt="Inspect the attached game screenshot.",
        image_path=big_img,
        web_research=False,
        schema=VISION_DELTA_SCHEMA,
    )
    assert vres["structured"]["zone_hint"] == "Testvale"
    assert calls[2]["body"]["model"] == "claude-haiku-5-5"
    assert calls[2]["body"]["tool_choice"]["name"] == "submit_structured_output"

    # Retired Anthropic aliases auto-migrate cleanly during config normalization.
    migrated = normalize_api_config({
        "preset": "gateway",
        "protocol": "anthropic",
        "main_model": "claude-sonnet-4-5",
        "kickoff_model": "claude-haiku-4-5",
        "vision_model": "claude-3-5-haiku-latest",
        "scout_model": "claude-3-5-sonnet-latest",
    })
    assert migrated["main_model"] == "claude-sonnet-5-5"
    assert migrated["kickoff_model"] == "claude-haiku-5-5"
    assert migrated["vision_model"] == "claude-haiku-5-5"
    assert migrated["scout_model"] == "claude-sonnet-5-5"

    # Error handling: 402 budget_exceeded, 401 auth, 429 rate-limit (zero retries!).
    for code, exc_cls, payload in (
        (402, APIBudgetError, {"error": {"type": "budget_exceeded", "message": "Cap reached"}}),
        (401, APIAuthError, {"error": {"type": "authentication_error", "message": f"Bad key {SYNTH_GW_KEY}"}}),
        (429, APIRateLimitError, {"error": {"type": "rate_limit_exceeded", "message": "Slow down"}}),
    ):
        err_calls = []
        err_runner = DirectAPIRunner(
            credential_store=store,
            transport=lambda m, u, h, b, t, c=code, p=payload: (err_calls.append(1) or (c, {"x-wfh-remaining-usd": "0.0"}, json.dumps(p).encode("utf-8"))),
        )
        with pytest.raises(exc_cls) as exc_info:
            err_runner.run_api_turn(api_config=cfg, access_mode="sponsored", tier="kickoff", prompt="Hi")
        assert len(err_calls) == 1  # Zero automatic retries!
        assert SYNTH_GW_KEY not in str(exc_info.value)
    engine.close()


def _count_cache_breakpoints(body: dict) -> int:
    total = 0
    for tool in body.get("tools") or []:
        if isinstance(tool, dict) and "cache_control" in tool:
            total += 1
    for blk in body.get("system") or []:
        if isinstance(blk, dict) and "cache_control" in blk:
            total += 1
    for msg in body.get("messages") or []:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for blk in content:
                if isinstance(blk, dict) and "cache_control" in blk:
                    total += 1
    return total


def test_anthropic_haiku_web_lookup_delegation_and_prompt_cache_breakpoints(tmp_path):
    calls = []
    responses = [
        # Sonnet Round 1: delegates web lookup to Haiku via web_lookup tool
        (
            200,
            {"x-wfh-remaining-usd": "4.99", "x-wfh-turn-cost-usd": "0.010"},
            json.dumps({
                "id": "msg_s1",
                "stop_reason": "tool_use",
                "content": [
                    {"type": "tool_use", "id": "tu_web", "name": "web_lookup", "input": {"query": "Classic Forever Defias Bandana drop"}},
                ],
                "usage": {"input_tokens": 120, "cache_read_input_tokens": 1400, "output_tokens": 35},
            }).encode("utf-8"),
        ),
        # Delegated Haiku scout sub-call: runs native Anthropic web_search
        (
            200,
            {"x-wfh-remaining-usd": "4.978", "x-wfh-turn-cost-usd": "0.012"},
            json.dumps({
                "id": "msg_h1",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Red Defias Bandana drops from Defias mobs in Westfall (https://www.wowhead.com/classic)."}],
                "usage": {"input_tokens": 400, "output_tokens": 45, "server_tool_use": {"web_search_requests": 1}},
            }).encode("utf-8"),
        ),
        # Sonnet Round 2: calls local command library tool (tests rolling breakpoint replacement!)
        (
            200,
            {"x-wfh-remaining-usd": "4.973", "x-wfh-turn-cost-usd": "0.005"},
            json.dumps({
                "id": "msg_s2",
                "stop_reason": "tool_use",
                "content": [
                    {"type": "tool_use", "id": "tu_cmd", "name": "search_command_library", "input": {"query": "flicker"}},
                ],
                "usage": {"input_tokens": 150, "cache_read_input_tokens": 1650, "output_tokens": 30},
            }).encode("utf-8"),
        ),
        # Sonnet Round 3: final answer
        (
            200,
            {"x-wfh-remaining-usd": "4.968", "x-wfh-turn-cost-usd": "0.005"},
            json.dumps({
                "id": "msg_s3",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "Farm Defias mobs in Westfall for Red Defias Bandanas."}],
                "usage": {"input_tokens": 90, "cache_read_input_tokens": 1900, "output_tokens": 40},
            }).encode("utf-8"),
        ),
    ]

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body.decode("utf-8")) if body else None})
        return responses.pop(0)

    store = CredentialStore(tmp_path / "creds.json")
    store.save(SYNTH_GW_KEY)
    runner = DirectAPIRunner(credential_store=store, transport=transport)
    cfg = normalize_api_config({"preset": "gateway", "protocol": "anthropic", "base_url": SYNTH_GW_URL})

    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
    )
    tool_rt = ActiveToolRuntime(
        engine.store, engine.meta["id"],
        settings_path=engine.settings_path, config_path=engine.config_path,
        journal_storage=engine.journal_storage, roots_fn=lambda _c=None: [],
    )

    # Seed existing conversation history so Turn 2 exercises history[-1] caching too.
    history_path = tmp_path / "api_messages.json"
    history_path.write_text(json.dumps({
        "version": 1,
        "messages": [
            {"role": "user", "text": "Where should I quest at level 12?"},
            {"role": "assistant", "text": "Finish Elwynn Forest then head to Westfall."},
        ],
    }), encoding="utf-8")

    res = runner.run_api_turn(
        api_config=cfg,
        access_mode="sponsored",
        tier="main",
        prompt="Where do Red Defias Bandanas drop?",
        web_research=True,
        tool_runtime=tool_rt,
        history_path=history_path,
    )
    assert "Westfall" in res["text"]
    assert res["model"] == "claude-sonnet-5-5"
    assert len(calls) == 4

    # Call 0: Sonnet main with history[-1] cached and web_lookup tool exposed.
    assert calls[0]["body"]["model"] == "claude-sonnet-5-5"
    assert calls[0]["body"]["messages"][1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert _count_cache_breakpoints(calls[0]["body"]) == 3

    # Call 1: Delegated Haiku scout sub-call using native Anthropic web_search!
    assert calls[1]["headers"]["X-WFH-Tier"] == "scout"
    assert calls[1]["body"]["model"] == "claude-haiku-5-5"
    assert any(t.get("type") == "web_search_20250305" for t in calls[1]["body"]["tools"])
    assert _count_cache_breakpoints(calls[1]["body"]) <= 4

    # Call 2 & Call 3: Rolling tool_result cache breakpoint stays at <= 4 total breakpoints!
    assert _count_cache_breakpoints(calls[2]["body"]) == 4
    assert _count_cache_breakpoints(calls[3]["body"]) == 4
    # Prior round's tool_result breakpoint was cleared when round 2's tool_result became the newest breakpoint.
    assert "cache_control" not in calls[3]["body"]["messages"][4]["content"][-1]
    assert calls[3]["body"]["messages"][6]["content"][-1]["cache_control"] == {"type": "ephemeral"}

    # Usage and gateway turn costs sum accurately across Sonnet rounds AND the Haiku web lookup sub-call.
    assert res["usage"]["web_searches"] == 1
    assert res["usage"]["cached_tokens"] == 4950
    assert res["gateway"]["remaining_usd"] == 4.968
    assert res["gateway"]["turn_cost_usd"] == pytest.approx(0.032)
    assert res["usage"]["est_usd"] == pytest.approx(0.032)

    # HTTP 402 during delegated Haiku web_lookup propagates as APIBudgetError (never silently swallowed).
    cap_responses = [
        (
            200,
            {},
            json.dumps({
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": "tu_w2", "name": "web_lookup", "input": {"query": "Stormwind"}}],
                "usage": {"input_tokens": 100, "output_tokens": 20},
            }).encode("utf-8"),
        ),
        (
            402,
            {"x-wfh-remaining-usd": "0.0"},
            json.dumps({"error": {"type": "budget_exceeded", "message": "Cap reached"}}).encode("utf-8"),
        ),
    ]
    cap_runner = DirectAPIRunner(
        credential_store=store,
        transport=lambda m, u, h, b, t: cap_responses.pop(0),
    )
    with pytest.raises(APIBudgetError):
        cap_runner.run_api_turn(api_config=cfg, access_mode="sponsored", tier="main", prompt="Lookup", web_research=True)
    engine.close()


def test_openai_compatible_openrouter_tools_web_plugin_and_usage_check(tmp_path):
    calls = []
    responses = [
        (
            200,
            {},
            json.dumps({
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "search_command_library", "arguments": json.dumps({"query": "flicker"})},
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 300, "completion_tokens": 25, "prompt_tokens_details": {"cached_tokens": 100}},
            }).encode("utf-8"),
        ),
        (
            200,
            {},
            json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Use the sharpness CVar command to clear flicker."},
                }],
                "usage": {"prompt_tokens": 450, "completion_tokens": 40},
            }).encode("utf-8"),
        ),
        # OpenRouter /key credit check
        (
            200,
            {},
            json.dumps({"data": {"label": "tester-or", "limit": 10.0, "usage": 1.25, "limit_remaining": 8.75}}).encode("utf-8"),
        ),
    ]

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body.decode("utf-8")) if body else None})
        return responses.pop(0)

    store = CredentialStore(tmp_path / "creds.json")
    store.save(SYNTH_OR_KEY)
    cfg = default_api_config("openrouter")
    runner = DirectAPIRunner(credential_store=store, transport=transport)

    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
    )
    tool_rt = ActiveToolRuntime(engine.store, engine.meta["id"], settings_path=engine.settings_path, config_path=engine.config_path, journal_storage=engine.journal_storage, roots_fn=lambda _c=None: [])
    res = runner.run_api_turn(
        api_config=cfg,
        access_mode="byok",
        tier="main",
        prompt="How do I fix WoW flickering?",
        web_research=True,
        tool_runtime=tool_rt,
    )
    assert "flicker" in res["text"].lower()
    assert calls[0]["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert calls[0]["body"]["plugins"] == [{"id": "web", "max_results": 3}]
    assert res["usage"]["cached_tokens"] == 100

    info = check_api_access(cfg, SYNTH_OR_KEY, access_mode="byok", transport=transport)
    assert info["ok"] is True
    assert info["remaining_usd"] == 8.75
    engine.close()


def test_openai_gateway_web_lookup_multiround_cost_sum_and_protocol_models(tmp_path):
    from wow_helper.api_client import gateway_models_for_protocol, supports_api_web_research

    assert default_api_config("gateway")["protocol"] == "openai"
    assert default_api_config("gateway")["main_model"] == "gpt-5.4-mini"
    assert default_api_config("gateway")["kickoff_model"] == "gpt-6-luna"
    assert normalize_api_config({"preset": "gateway", "kickoff_model": "gpt-4.1-nano"})["kickoff_model"] == "gpt-6-luna"
    # Existing v0.1.5 sponsored tester configs auto-upgrade main_model to gpt-5.4-mini; BYOK stays respected.
    assert normalize_api_config({"preset": "gateway", "protocol": "openai", "main_model": "gpt-4.1-mini"})["main_model"] == "gpt-5.4-mini"
    assert normalize_api_config({"preset": "openai", "protocol": "openai", "main_model": "gpt-4.1-mini"})["main_model"] == "gpt-4.1-mini"
    assert gateway_models_for_protocol("openai")["main_model"] == "gpt-5.4-mini"
    assert gateway_models_for_protocol("openai")["kickoff_model"] == "gpt-6-luna"
    assert gateway_models_for_protocol("anthropic")["main_model"] == "claude-sonnet-5-5"
    assert supports_api_web_research(default_api_config("gateway"), access_mode="sponsored") is True
    assert supports_api_web_research(default_api_config("openai"), access_mode="byok") is True
    assert supports_api_web_research(default_api_config("openrouter"), access_mode="byok") is True
    assert supports_api_web_research(default_api_config("gemini"), access_mode="byok") is False

    calls = []
    responses = [
        # Round 1: gpt-4.1-mini calls local command tool + web_lookup
        (
            200,
            {"x-wfh-remaining-usd": "4.9995", "x-wfh-turn-cost-usd": "0.0005"},
            json.dumps({
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_cmd",
                                "type": "function",
                                "function": {"name": "search_command_library", "arguments": json.dumps({"query": "flicker"})},
                            },
                            {
                                "id": "call_web",
                                "type": "function",
                                "function": {"name": "web_lookup", "arguments": json.dumps({"query": "Classic Forever Red Linen Goods"})},
                            },
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 500, "completion_tokens": 40, "prompt_tokens_details": {"cached_tokens": 200}},
            }).encode("utf-8"),
        ),
        # Delegated OpenAI Responses API web_search sub-call
        (
            200,
            {"x-wfh-remaining-usd": "4.9893", "x-wfh-turn-cost-usd": "0.0102"},
            json.dumps({
                "id": "resp_web_1",
                "status": "completed",
                "output": [
                    {"id": "ws_1", "type": "web_search_call", "status": "completed"},
                    {
                        "id": "msg_w1",
                        "type": "message",
                        "role": "assistant",
                        "content": [{
                            "type": "output_text",
                            "text": "Turn in Red Linen Goods at Eastvale Logging Camp.",
                            "annotations": [{"type": "url_citation", "url": "https://www.wowhead.com/classic/quest=83"}],
                        }],
                    },
                ],
                "usage": {"input_tokens": 600, "input_tokens_details": {"cached_tokens": 100}, "output_tokens": 60},
            }).encode("utf-8"),
        ),
        # Round 2: final gpt-4.1-mini reply
        (
            200,
            {"x-wfh-remaining-usd": "4.9889", "x-wfh-turn-cost-usd": "0.0004"},
            json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Turn in Red Linen Goods at Eastvale Logging Camp."},
                }],
                "usage": {"prompt_tokens": 800, "completion_tokens": 35, "prompt_tokens_details": {"cached_tokens": 500}},
            }).encode("utf-8"),
        ),
        # Extra call: verify gpt-5-mini uses max_completion_tokens instead of max_tokens
        (
            200,
            {},
            json.dumps({
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "GPT-5 mini works."}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 15},
            }).encode("utf-8"),
        ),
    ]

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body.decode("utf-8")) if body else None})
        return responses.pop(0)

    store = CredentialStore(tmp_path / "creds.json")
    store.save(SYNTH_GW_KEY)
    runner = DirectAPIRunner(credential_store=store, transport=transport)
    cfg = default_api_config("gateway")
    cfg["base_url"] = SYNTH_GW_URL

    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
    )
    tool_rt = ActiveToolRuntime(
        engine.store, engine.meta["id"],
        settings_path=engine.settings_path, config_path=engine.config_path,
        journal_storage=engine.journal_storage, roots_fn=lambda _c=None: [],
    )
    res = runner.run_api_turn(
        api_config=cfg,
        access_mode="sponsored",
        tier="main",
        prompt="Where do I turn in Red Linen Goods?",
        web_research=True,
        tool_runtime=tool_rt,
    )
    assert "Eastvale" in res["text"]
    assert res["model"] == "gpt-5.4-mini"
    assert calls[0]["url"] == f"{SYNTH_GW_URL}/v1/chat/completions"
    assert any(t["function"]["name"] == "web_lookup" for t in calls[0]["body"]["tools"])
    assert calls[1]["url"] == f"{SYNTH_GW_URL}/v1/responses"
    assert calls[1]["body"]["store"] is False
    assert calls[1]["body"]["tools"] == [{"type": "web_search"}]
    # PR #51 P2: gateway turn cost sums across all HTTP rounds AND delegated web_lookup!
    assert res["usage"]["web_searches"] == 1
    assert res["gateway"]["turn_cost_usd"] == pytest.approx(0.0111)
    assert res["usage"]["est_usd"] == pytest.approx(0.0111)
    assert res["gateway"]["remaining_usd"] == 4.9889

    g5 = runner.run_api_turn(
        api_config=cfg,
        access_mode="sponsored",
        tier="main",
        model_override="gpt-5-mini",
        prompt="Quick check",
        web_research=False,
    )
    assert g5["text"] == "GPT-5 mini works."
    assert "max_completion_tokens" in calls[3]["body"]
    assert "max_tokens" not in calls[3]["body"]
    engine.close()


def test_engine_sponsored_api_loop_usage_review_and_402_auto_pause(tmp_path):
    calls = []

    def transport(method, url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8")) if body else None
        calls.append({"method": method, "url": url, "headers": dict(headers), "body": payload})
        if method == "GET" and url.endswith("/v1/usage"):
            return 200, {}, json.dumps({
                "label": "tester-01", "budget_usd": 5.0, "spent_usd": 0.38, "remaining_usd": 4.62,
            }).encode("utf-8")
        tier = headers.get("X-WFH-Tier")
        if tier == "kickoff":
            return 200, {"x-wfh-remaining-usd": "4.6199", "x-wfh-turn-cost-usd": "0.0001"}, json.dumps({
                "choices": [{"message": {"role": "assistant", "content": "Welcome tester! Ready to observe your WoW session."}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 20},
            }).encode("utf-8")
        if tier == "vision" and len([c for c in calls if c["headers"].get("X-WFH-Tier") == "vision"]) == 1:
            return 200, {"x-wfh-remaining-usd": "4.619", "x-wfh-turn-cost-usd": "0.0009"}, json.dumps({
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": json.dumps({
                            "screen_type": "gameplay", "zone_hint": "Testvale", "subzone_hint": None,
                            "player_coord_x": 50.0, "player_coord_y": 50.0,
                            "character_hints": {"level": 24, "player_class": "Mage", "role": "dps"},
                            "activity_summary": "Running along road in Testvale.",
                            "visible_quests_or_targets": [], "confidence": "high", "needs_clarification": None,
                        }),
                    },
                }],
                "usage": {"prompt_tokens": 800, "completion_tokens": 70},
            }).encode("utf-8")
        if tier == "scout":
            return 200, {"x-wfh-remaining-usd": "4.608", "x-wfh-turn-cost-usd": "0.011"}, json.dumps({
                "id": "resp_scout_1",
                "status": "completed",
                "output": [
                    {"id": "ws_s1", "type": "web_search_call", "status": "completed"},
                    {
                        "id": "msg_s1",
                        "type": "message",
                        "role": "assistant",
                        "content": [{
                            "type": "output_text",
                            "text": json.dumps({"discoveries": [{
                                "category": "rares", "zone": "Testvale", "subject": "Frostfang",
                                "title": "Synthetic Frostfang", "why_for_you": "Drops cloth belt.",
                                "location_hint": "North ridge", "coord_x": 52.0, "coord_y": 48.0,
                                "confidence": "high", "sources": ["https://www.wowhead.com/classic/npc=91234"],
                            }]}),
                        }],
                    },
                ],
                "usage": {"input_tokens": 700, "output_tokens": 90},
            }).encode("utf-8")
        # Second vision tick triggers hard budget cap -> HTTP 402!
        return 402, {"x-wfh-budget-usd": "5.0", "x-wfh-spent-usd": "5.0", "x-wfh-remaining-usd": "0.0"}, json.dumps({
            "error": {"type": "budget_exceeded", "message": "Tester credit exhausted."},
        }).encode("utf-8")

    frames = [
        Image.new("RGB", (320, 180), (40, 80, 120)),
        Image.new("RGB", (320, 180), (220, 160, 40)),
    ]
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "api-credentials.json",
        api_transport=transport,
        capture_fn=lambda _f: frames.pop(0),
        roots_fn=lambda _c=None: [],
    )
    api_cfg = default_api_config("gateway")
    api_cfg["base_url"] = SYNTH_GW_URL
    api_cfg["label"] = "tester-01"
    api_cfg["privacy_acknowledged"] = True
    engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_GW_KEY)

    # Confirm active-companion.json NEVER contains the secret key.
    disk_cfg = (tmp_path / "active-companion.json").read_text(encoding="utf-8")
    assert SYNTH_GW_KEY not in disk_cfg
    assert load_active_config(tmp_path / "active-companion.json")["access_mode"] == "sponsored"

    check_info = engine.check_api_access_now()
    assert check_info["remaining_usd"] == 4.62
    assert "$4.62 left" in engine.api_status_summary()

    # Kickoff runs via OpenAI gateway on gpt-6-luna
    engine.run_kickoff()
    evts = _drain(engine, expect_kinds={"message"})
    assert any(e.get("role") == "kickoff" and "Welcome tester" in e.get("text", "") for e in evts)
    kickoff_call = next(c for c in calls if c["headers"].get("X-WFH-Tier") == "kickoff")
    assert kickoff_call["body"]["model"] == "gpt-6-luna"
    assert "max_completion_tokens" in kickoff_call["body"]

    # Visual tick 1 succeeds with inline image (no local Windows path leaked in prompt!)
    # and triggers OpenAI Responses API scout with native web_search!
    engine.set_armed(True)
    engine.trigger_visual_tick(force=True)
    evts = _drain(engine, expect_kinds={"narrative_updated"})
    time.sleep(0.25)  # allow triggered scout to finish
    _drain(engine, timeout=0.4)
    vision_call = next(c for c in calls if c["headers"].get("X-WFH-Tier") == "vision")
    assert vision_call["body"]["model"] == "gpt-4.1-mini"
    vision_prompt_text = vision_call["body"]["messages"][1]["content"][0]["text"]
    assert "Inspect the attached game screenshot" in vision_prompt_text
    assert str(tmp_path) not in vision_prompt_text
    scout_call = next(c for c in calls if c["headers"].get("X-WFH-Tier") == "scout")
    assert scout_call["url"] == f"{SYNTH_GW_URL}/v1/responses"
    assert scout_call["body"]["tools"] == [{"type": "web_search"}]

    # session_review aggregates API usage cleanly with zero secrets/paths.
    review = session_review(tmp_path / "sessions")
    assert review["api_usage"]["turns"] >= 2
    assert review["api_usage"]["est_usd"] > 0
    assert "vision" in review["api_usage"]["by_tier"]

    # Visual tick 2 hits HTTP 402 -> automatically disarms Observing and notifies player!
    assert engine.armed is True
    engine.trigger_visual_tick(force=True)
    evts = _drain(engine, expect_kinds={"notice"})
    assert engine.armed is False
    assert any("credit limit reached" in e.get("text", "").lower() for e in evts if e.get("kind") == "notice")
    engine.close()


def test_api_cli_subcommands(tmp_path, capsys):
    cfg_path = tmp_path / "active-companion.json"
    cred_path = tmp_path / "api-credentials.json"

    # 1. make-invite (OpenAI default protocol -> configures OpenAI tier models automatically, fixing PR #51 P2!)
    rc = cli.api_cli(
        SimpleNamespace(api_action="make-invite", url=SYNTH_GW_URL, protocol="openai", label="tester-02"),
        config_path=cfg_path, credential_path=cred_path, stdin_text=SYNTH_GW_KEY,
    )
    assert rc == 0
    invite_out = json.loads(capsys.readouterr().out)
    invite_tok = invite_out["invite_token"]
    assert invite_tok.startswith("wfh1:")

    # 2. configure using the invite token over stdin
    rc = cli.api_cli(
        SimpleNamespace(api_action="configure", preset=None, base_url=None, protocol=None, label="", ack_privacy=True),
        config_path=cfg_path, credential_path=cred_path, stdin_text=invite_tok,
    )
    assert rc == 0
    cfg_out = json.loads(capsys.readouterr().out)
    assert cfg_out["access_mode"] == "sponsored"
    assert cfg_out["protocol"] == "openai"
    assert cfg_out["label"] == "tester-02"
    assert SYNTH_GW_KEY not in json.dumps(cfg_out)
    saved_cfg = load_active_config(cfg_path)
    assert saved_cfg["api"]["main_model"] == "gpt-5.4-mini"
    assert saved_cfg["api"]["kickoff_model"] == "gpt-6-luna"

    # 3. status --check with fake gateway transport
    def fake_transport(method, url, headers, body, timeout):
        return 200, {}, json.dumps({"label": "tester-02", "budget_usd": 5.0, "spent_usd": 0.5, "remaining_usd": 4.5}).encode("utf-8")

    rc = cli.api_cli(
        SimpleNamespace(api_action="status", check=True),
        config_path=cfg_path, credential_path=cred_path, transport=fake_transport,
    )
    assert rc == 0
    st_out = json.loads(capsys.readouterr().out)
    assert st_out["check"]["remaining_usd"] == 4.5
    assert SYNTH_GW_KEY not in json.dumps(st_out)

    # 4. set-byos & clear-key
    assert cli.api_cli(SimpleNamespace(api_action="set-byos", provider="codex"), config_path=cfg_path, credential_path=cred_path) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == "codex"
    assert cli.api_cli(SimpleNamespace(api_action="clear-key"), config_path=cfg_path, credential_path=cred_path) == 0
    assert json.loads(capsys.readouterr().out)["removed"] is True


def test_ai_access_dialog_onboarding_byok_byos_and_review_ui(desktop, tmp_path):
    tk, parent = desktop

    def fake_transport(method, url, headers, body, timeout):
        if method == "GET" and url.endswith("/v1/usage"):
            return 200, {}, json.dumps({
                "label": "tester-ui", "budget_usd": 5.0, "spent_usd": 0.38, "remaining_usd": 4.62,
            }).encode("utf-8")
        return 200, {"x-wfh-remaining-usd": "4.618", "x-wfh-turn-cost-usd": "0.002"}, json.dumps({
            "choices": [{"message": {"role": "assistant", "content": "API companion reply works!"}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 30},
        }).encode("utf-8")

    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "api-credentials.json",
        api_transport=fake_transport,
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "api-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        # Game & setup keeps WoW setup first and AI access second.
        menu = win._settings_groups["Game & setup"]
        end = menu.index("end")
        labels = [
            str(menu.entrycget(i, "label"))
            for i in range((end or 0) + 1)
            if menu.type(i) in ("command", "cascade", "checkbutton")
        ]
        assert labels[0] == "WoW setup & addon health…"
        assert labels[1] == "AI access & API key…"

        # Open AI Access dialog and paste a one-paste invite token.
        win.show_api_access()
        dlg = win._api_access_dialog
        assert dlg is not None
        invite = encode_invite_token(SYNTH_GW_URL, SYNTH_GW_KEY, protocol="openai", label="tester-ui")
        detected = dlg.apply_pasted_text(invite)
        assert detected is not None and detected["kind"] == "invite"
        assert dlg.mode_var.get() == "sponsored"
        assert dlg.protocol_var.get() == "openai"
        assert dlg.main_model_var.get() == "gpt-5.4-mini"
        assert dlg.kickoff_model_var.get() == "gpt-6-luna"
        assert dlg.base_url_var.get() == SYNTH_GW_URL
        assert dlg.label_var.get() == "tester-ui"

        # 1-click default WoW chat-box mask + privacy consent + Save & Activate.
        dlg.apply_default_mask()
        assert len(win.engine.config["privacy_masks"]) == 1
        dlg.privacy_ack_var.set(True)
        dlg.save_settings()
        _pump(win, steps=15)
        dlg.root.update()
        assert win.engine.access_mode == "sponsored"
        assert "$4.62" in dlg.usage_status_var.get() or "$4.62" in win.status.get()

        # Send a real chat turn through the Sponsored API path; verify stale error notices clear on reply
        # and SessionReviewDialog shows API cost!
        win.set_notice("AI API request failed (HTTP 404): stale error")
        assert "stale error" in win.notice.get()
        win.editor.insert("1.0", "Where is the mage trainer?")
        assert win.send_composer() is True
        _pump(win, steps=15)
        assert "API companion reply works!" in win.transcript.get("1.0", "end-1c")
        assert win.notice.get() == ""

        win.show_session_review()
        assert "API USAGE & ESTIMATED COST" in win._review_dialog.box.get("1.0", "end-1c")
        win._review_dialog.close()

        # Switch live to BYOS (Codex) inside the dialog.
        dlg.mode_var.set("byos")
        dlg._on_mode_changed()
        dlg.byos_provider_var.set("codex")
        dlg.save_settings()
        assert win.engine.access_mode == "byos"
        assert win.engine.config["provider"] == "codex"
        dlg.close()
        assert win._api_access_dialog is None
    finally:
        manager.close()


def test_world_fact_queries_force_round0_web_lookup_and_skip_local_queries(tmp_path):
    from wow_helper.api_client import WEB_LOOKUP_TOOL_NAME, _needs_world_web_lookup

    # Real WoW questions (locations, UI settings, follow-ups, strategy) default to mandatory Round-0 web verification.
    for q in (
        "where's the weapon trainer in stormwind",
        "how can i add back my healthbar near the center of the screen below my character model?",
        "yeah no didnt work",
        "whats the command to set my tomtom waypoint to the entrance to westfall",
        "who teaches polearms in classic",
        "give me /way for the dungeon entrance",
        "PLAYER CONTEXT: {}\n\nPLAYER MESSAGE:\nWhere is the flight master in Testvale?",
    ):
        assert _needs_world_web_lookup(q) is True, f"Expected web lookup for {q!r}"

    # Purely local companion / personal state / short acks keep tool_choice='auto'.
    for q in (
        "where in the companion is the slash commands to change wow settings",
        "how is my gear durability looking?",
        "what should I focus on in my quests next?",
        "check my bags and gold",
        "thanks!",
        "ok",
    ):
        assert _needs_world_web_lookup(q) is False, f"Did not expect forced web lookup for {q!r}"

    # Verify _run_openai actually sends tool_choice=web_lookup on Round 0 and switches back to 'auto' on Round 1!
    seen_bodies = []
    responses = [
        (
            200,
            {"x-wfh-remaining-usd": "9.9990", "x-wfh-turn-cost-usd": "0.0004"},
            json.dumps({
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "call_wl_1",
                            "type": "function",
                            "function": {
                                "name": WEB_LOOKUP_TOOL_NAME,
                                "arguments": json.dumps({"query": "Classic WoW Stormwind weapon trainer NPC coordinates"}),
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 300, "completion_tokens": 25},
            }).encode("utf-8"),
        ),
        (
            200,
            {"x-wfh-remaining-usd": "9.9885", "x-wfh-turn-cost-usd": "0.0105"},
            json.dumps({
                "id": "resp_wl_1",
                "status": "completed",
                "output": [
                    {"id": "ws_1", "type": "web_search_call", "status": "completed"},
                    {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "content": [{
                            "type": "output_text",
                            "text": "Synthetic Master Example is in the Trade District at (57.1, 57.7).",
                            "annotations": [{"type": "url_citation", "url": "https://www.wowhead.com/classic/npc=11867"}],
                        }],
                    },
                ],
                "usage": {"input_tokens": 500, "output_tokens": 45},
            }).encode("utf-8"),
        ),
        (
            200,
            {"x-wfh-remaining-usd": "9.9880", "x-wfh-turn-cost-usd": "0.0005"},
            json.dumps({
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Talk to Synthetic Master Example at `/way Stormwind City 57.1 57.7`."},
                }],
                "usage": {"prompt_tokens": 550, "completion_tokens": 30},
            }).encode("utf-8"),
        ),
    ]

    def fake_transport(method, url, headers, body, timeout):
        seen_bodies.append((url, json.loads(body.decode("utf-8"))))
        return responses.pop(0)

    cfg = default_api_config("gateway")
    cfg["base_url"] = SYNTH_GW_URL
    runner = DirectAPIRunner(credential_store=CredentialStore(tmp_path / "creds.json"), transport=fake_transport)
    out = runner.run_api_turn(
        api_config=cfg,
        api_key=SYNTH_GW_KEY,
        access_mode="sponsored",
        tier="main",
        prompt="PLAYER MESSAGE:\nwhere's the weapon trainer in stormwind",
        web_research=True,
    )
    assert len(seen_bodies) == 3
    assert seen_bodies[0][1]["tool_choice"] == {"type": "function", "function": {"name": WEB_LOOKUP_TOOL_NAME}}
    assert seen_bodies[1][0].endswith("/v1/responses")
    assert seen_bodies[2][1]["tool_choice"] == "auto"
    assert out["usage"]["web_searches"] == 1
    assert "57.1 57.7" in out["text"]


# -- Dungeon, raid and boss questions may check the saved Dungeon Journal before any web lookup --

JOURNAL_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "savedvariables_dungeon_journal.lua"
QUESTS_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"


def _journal_tool_runtime(tmp_path, monkeypatch, fixture, **kwargs):
    from wow_helper import dungeon_journal, savedvars
    from wow_helper.active_state import ActiveSessionStore, default_active_config, save_active_config

    real = savedvars.read_stable
    monkeypatch.setattr(savedvars, "read_stable",
                        lambda path, *, wait=1.0, sleep=None: real(path, wait=wait, sleep=lambda _s: None))
    dungeon_journal.clear_cache()
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")
    cfg_path = tmp_path / "active-companion.json"
    save_active_config(default_active_config(), cfg_path)
    store = ActiveSessionStore(tmp_path / "sessions")
    sid = store.create(edition="_forever_", name="Synthetic Journal Session")["id"]
    return ActiveToolRuntime(store, sid, settings_path=tmp_path / "companion.json", config_path=cfg_path,
                             journal_storage=tmp_path / "chat", roots_fn=lambda _c=None: [wow_root], **kwargs)


def _first_round_tool_choice(tmp_path, tool_rt, question):
    from wow_helper import dungeon_journal

    seen = []

    def fake_transport(method, url, headers, body, timeout):
        seen.append(json.loads(body.decode("utf-8")))
        return 200, {}, json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Synthetic answer."}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }).encode("utf-8")

    cfg = default_api_config("gateway")
    cfg["base_url"] = SYNTH_GW_URL
    runner = DirectAPIRunner(credential_store=CredentialStore(tmp_path / "creds.json"), transport=fake_transport)
    try:
        runner.run_api_turn(api_config=cfg, api_key=SYNTH_GW_KEY, access_mode="sponsored", tier="main",
                            prompt=f"PLAYER MESSAGE:\n{question}", web_research=True, tool_runtime=tool_rt)
    finally:
        dungeon_journal.clear_cache()
    return seen[0]["tool_choice"]


def test_a_boss_question_with_a_saved_journal_lets_the_model_check_the_journal_first(tmp_path, monkeypatch):
    from wow_helper.api_client import _force_web_lookup_first, _journal_first

    tool_rt = _journal_tool_runtime(tmp_path, monkeypatch, JOURNAL_FIXTURE)
    for question in ("what does the Test Warden boss drop?", "tips for the Example Depths dungeon",
                     "which raid has the best loot for warriors?"):
        assert _journal_first(f"PLAYER MESSAGE:\n{question}", tool_rt) is True, question
        assert _force_web_lookup_first(f"PLAYER MESSAGE:\n{question}", tool_rt) is False, question
    assert _first_round_tool_choice(tmp_path, tool_rt, "what does the Test Warden boss drop?") == "auto"


def test_other_questions_keep_the_forced_first_round_web_lookup(tmp_path, monkeypatch):
    from wow_helper.api_client import WEB_LOOKUP_TOOL_NAME, _force_web_lookup_first

    forced = {"type": "function", "function": {"name": WEB_LOOKUP_TOOL_NAME}}
    tool_rt = _journal_tool_runtime(tmp_path, monkeypatch, JOURNAL_FIXTURE)
    for question in ("where is the flight master in Testvale?", "give me /way for the Testvale weapon trainer"):
        assert _force_web_lookup_first(f"PLAYER MESSAGE:\n{question}", tool_rt) is True, question
    assert _first_round_tool_choice(tmp_path, tool_rt, "where is the flight master in Testvale?") == forced


def test_a_boss_question_without_a_usable_journal_or_tool_is_still_looked_up_on_the_web(tmp_path, monkeypatch):
    from wow_helper.api_client import WEB_LOOKUP_TOOL_NAME, _force_web_lookup_first
    from wow_helper.active_tools import FEEDBACK_TOOL_NAME

    forced = {"type": "function", "function": {"name": WEB_LOOKUP_TOOL_NAME}}
    question = "what does the Test Warden boss drop?"
    no_journal = _journal_tool_runtime(tmp_path / "missing", monkeypatch, QUESTS_FIXTURE)
    assert _first_round_tool_choice(tmp_path, no_journal, question) == forced
    no_tool = _journal_tool_runtime(tmp_path / "no-tool", monkeypatch, JOURNAL_FIXTURE,
                                    allowed_tools=(FEEDBACK_TOOL_NAME,))
    assert _first_round_tool_choice(tmp_path, no_tool, question) == forced
    assert _force_web_lookup_first(f"PLAYER MESSAGE:\n{question}", None) is True


def test_leveling_progression_questions_check_quest_context_first_and_keep_snap_safe(tmp_path, monkeypatch):
    from wow_helper.api_client import WEB_LOOKUP_TOOL_NAME, _force_web_lookup_first
    from wow_helper.active_tools import FEEDBACK_TOOL_NAME

    forced = {"type": "function", "function": {"name": WEB_LOOKUP_TOOL_NAME}}
    tool_rt = _journal_tool_runtime(tmp_path, monkeypatch, QUESTS_FIXTURE)
    for question in (
        "ok where should i go to level now",
        "where should i level next?",
        "what zone should i go to next?",
        "which quests should i do now?",
    ):
        assert _force_web_lookup_first(f"PLAYER MESSAGE:\n{question}", tool_rt) is False, question
        # Image/Snap turns preserve Gate D1 forced typed lookup and never depend on free-form quest text.
        assert _force_web_lookup_first(f"PLAYER MESSAGE:\n{question}", tool_rt, has_image=True) is True, question
    assert _first_round_tool_choice(tmp_path, tool_rt, "ok where should i go to level now") == "auto"

    # Without get_quest_plan (e.g. Simple chat), leveling questions still trigger forced Round-0 web_lookup.
    no_quest_rt = _journal_tool_runtime(tmp_path / "simple", monkeypatch, QUESTS_FIXTURE,
                                        allowed_tools=(FEEDBACK_TOOL_NAME,))
    assert _first_round_tool_choice(tmp_path, no_quest_rt, "ok where should i go to level now") == forced


def test_openai_reasoning_effort_and_upgraded_web_lookup_defaults(tmp_path):
    assert default_api_config("gateway")["scout_model"] == "gpt-5.4-mini"
    assert default_api_config("openai")["scout_model"] == "gpt-5.4-mini"
    assert default_api_config("openrouter")["scout_model"] == "openai/gpt-5.4-mini"

    seen = []

    def fake_transport(method, url, headers, body, timeout):
        payload = json.loads(body.decode("utf-8"))
        seen.append((url, payload))
        if len(seen) == 1:
            return 200, {}, json.dumps({
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "call_wl_effort",
                            "type": "function",
                            "function": {"name": "web_lookup", "arguments": json.dumps({"query": "Classic Forever level 24 zones"})},
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 120, "completion_tokens": 20},
            }).encode("utf-8")
        if len(seen) == 2:
            return 200, {}, json.dumps({
                "id": "resp_wl_effort",
                "status": "completed",
                "output": [{
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Synthetic 20-30 zone guide."}],
                }],
                "usage": {"input_tokens": 200, "output_tokens": 40},
            }).encode("utf-8")
        return 200, {}, json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Go to Example Zone next."}}],
            "usage": {"prompt_tokens": 180, "completion_tokens": 25},
        }).encode("utf-8")

    cfg = default_api_config("gateway")
    cfg["base_url"] = SYNTH_GW_URL
    runner = DirectAPIRunner(credential_store=CredentialStore(tmp_path / "creds.json"), transport=fake_transport)
    out = runner.run_api_turn(
        api_config=cfg,
        api_key=SYNTH_GW_KEY,
        access_mode="sponsored",
        tier="main",
        model_override="gpt-6.1-terra",
        effort="high",
        prompt="PLAYER MESSAGE:\nWhere is the weapon trainer in Stormwind?",
        web_research=True,
    )
    assert "Example Zone" in out["text"]
    assert seen[0][1]["reasoning_effort"] == "high"
    assert seen[1][0].endswith("/v1/responses")
    assert seen[1][1]["model"] == "gpt-5.4-mini"
    assert seen[1][1]["max_output_tokens"] == 1100

    # Non-reasoning model (gpt-4.1-mini) and kickoff tier do NOT emit reasoning_effort.
    seen.clear()
    def simple_ok(method, url, headers, body, timeout):
        seen.append(json.loads(body.decode("utf-8")))
        return 200, {}, json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5},
        }).encode("utf-8")

    runner2 = DirectAPIRunner(credential_store=CredentialStore(tmp_path / "creds.json"), transport=simple_ok)
    runner2.run_api_turn(api_config=cfg, api_key=SYNTH_GW_KEY, access_mode="sponsored", tier="main",
                         model_override="gpt-4.1-mini", effort="high", prompt="Hi", web_research=False)
    runner2.run_api_turn(api_config=cfg, api_key=SYNTH_GW_KEY, access_mode="sponsored", tier="kickoff",
                         effort="low", prompt="Hi", web_research=False)
    assert "reasoning_effort" not in seen[0]
    assert "reasoning_effort" not in seen[1]


def test_ai_level_presets_meta_commands_and_byos_model_persistence(tmp_path):
    from wow_helper.api_client import ai_level_spec, detect_ai_level, model_choices_for

    # Gateway / OpenAI / BYOS preset specs are consistent and round-trip through detect_ai_level.
    for mode, prov, api_cfg in (
        ("sponsored", "api", default_api_config("gateway")),
        ("byok", "api", default_api_config("openai")),
        ("byok", "api", default_api_config("openrouter")),
        ("byok", "api", default_api_config("gemini")),
        ("byok", "api", default_api_config("anthropic")),
        ("byos", "claude", None),
        ("byos", "codex", None),
        ("byos", "agy", None),
    ):
        for lvl in ("fast", "balanced", "smart"):
            spec = ai_level_spec(lvl, access_mode=mode, provider=prov, api_config=api_cfg)
            if mode == "byos":
                assert detect_ai_level(access_mode="byos", provider=prov, model=spec["model"], main_effort=spec["main_effort"]) == lvl
                assert model_choices_for(access_mode="byos", provider=prov)
            else:
                merged = {**api_cfg, "main_model": spec["main_model"], "scout_model": spec["scout_model"]}
                assert detect_ai_level(access_mode=mode, main_effort=spec["main_effort"], api_config=merged) == lvl
                assert model_choices_for(access_mode=mode, api_config=merged)

    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
    )
    try:
        # BYOS Claude: switch to Smart via /model smart meta-command -> opus + high effort.
        assert engine.current_ai_level() == "balanced"
        assert engine.send_user_message("/model smart") is True
        assert engine.config["model"] == "opus"
        assert engine.config["main_effort"] == "high"
        assert engine.current_ai_level() == "smart"
        assert "Opus" in engine.api_status_summary()

        # Bare /model emits open_api_access locally with zero AI turn.
        assert engine.send_user_message("/model") is True
        evts = _drain(engine, expect_kinds={"open_api_access"})
        assert any(e.get("kind") == "open_api_access" for e in evts)

        # Sponsored API: set_ai_level("smart") switches to gpt-6.1-terra + gpt-5.4-mini scout + high effort.
        api_cfg = default_api_config("gateway")
        api_cfg["base_url"] = SYNTH_GW_URL
        api_cfg["privacy_acknowledged"] = True
        engine.set_access_settings(access_mode="sponsored", api_config=api_cfg, api_key=SYNTH_GW_KEY)
        engine.set_ai_level("smart")
        assert engine.api_config["main_model"] == "gpt-6.1-terra"
        assert engine.api_config["scout_model"] == "gpt-5.4-mini"
        assert engine.config["main_effort"] == "high"
        assert engine.current_ai_level() == "smart"
        assert "gpt-6.1-terra" in engine.api_status_summary()
    finally:
        engine.close()


def test_footer_ai_level_button_quick_actions_and_byos_model_picker_ui(desktop, tmp_path):
    from wow_helper.palette import filter_rows, window_rows

    tk, parent = desktop
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=tmp_path / "creds.json",
        roots_fn=lambda _c=None: [],
        lock_path=tmp_path / "ai-level-ui.lock",
        run_kickoff=False,
    )
    win = manager.window
    try:
        _pump(win, steps=6)
        assert win.ai_level_button.winfo_manager()
        assert "Balanced" in str(win.ai_level_button.cget("text"))

        # Clicking Smart via the footer AI level menu switches live and updates the button + status bar.
        win.set_ai_level("smart")
        _pump(win, steps=6)
        assert win.engine.config["model"] == "opus"
        assert win.engine.config["main_effort"] == "high"
        assert "Smart" in str(win.ai_level_button.cget("text"))
        assert "Opus" in win.status.get()

        # Ctrl+K Quick actions finds both AI access and AI level when searching for "model" or "better model".
        rows = window_rows(win)
        model_labels = [r["label"] for r in filter_rows(rows, "model")]
        assert "AI access & API key…" in model_labels
        assert any("Smart AI" in lbl for lbl in model_labels)
        better_labels = [r["label"] for r in filter_rows(rows, "better model")]
        assert "AI access & API key…" in better_labels

        # AI Access dialog lets BYOS users pick provider + model + effort directly (including Codex!).
        win.show_api_access()
        dlg = win._api_access_dialog
        assert dlg is not None
        dlg.mode_var.set("byos")
        dlg._on_mode_changed()
        dlg.byos_provider_var.set("codex")
        dlg._on_byos_provider_changed()
        dlg.apply_ai_level("smart")
        assert dlg.byos_model_var.get() == "gpt-5.4"
        assert dlg.byos_effort_var.get() == "high"
        dlg.save_settings()
        _pump(win, steps=6)
        assert win.engine.config["provider"] == "codex"
        assert win.engine.config["model"] == "gpt-5.4"
        assert win.engine.config["main_effort"] == "high"
        assert "Smart" in str(win.ai_level_button.cget("text"))
        dlg.close()
    finally:
        manager.close()
