"""Synthetic unit, table, round-trip property, and WoW failure-mode corpus tests for reply_register."""

from __future__ import annotations

import pytest

from wow_helper.reply_register import (
    ACTIVE_MAIN_SYSTEM_PROMPT,
    KICKOFF_REGISTER,
    MAX_FOLD_LEAD_BLOCKS,
    MAX_FOLD_LEAD_CHARS,
    QUALIFICATION_DIMENSIONS,
    REMINDER_MAX_CHARS,
    SCOUT_CARD_REGISTER,
    VISION_ACTIVITY_REGISTER,
    active_simple_system_prompt,
    assess_reply_qualification,
    assess_scout_card,
    fold_toggle_label,
    main_followup_reminder,
    main_reply_register,
    simple_chat_register,
    split_reply_fold,
    tell_me_more_prompt,
)

# -- Splitter table tests ------------------------------------------------------------------------

SPLITTER_CASES = [
    pytest.param(
        "Turn in Synthetic Delivery at Testvale (42.1, 65.9).\n\n---\n\nFollow-up chain starts at the north tower.",
        True,
        "Turn in Synthetic Delivery at Testvale (42.1, 65.9).",
        "Follow-up chain starts at the north tower.",
        id="basic_lf_fold",
    ),
    pytest.param(
        "Turn in Synthetic Delivery.\r\n\r\n---   \t\r\n\r\nExtra notes here.",
        True,
        "Turn in Synthetic Delivery.",
        "Extra notes here.",
        id="crlf_and_trailing_spaces_tabs",
    ),
    pytest.param(
        "Lead line.\n\n---\n\nFirst detail.\n\n---\n\nSecond detail stays verbatim.",
        True,
        "Lead line.",
        "First detail.\n\n---\n\nSecond detail stays verbatim.",
        id="multiple_delimiters_splits_first_only",
    ),
    pytest.param(
        "Setext Heading\n---\n\nBody paragraph under heading.",
        False,
        None,
        "",
        id="setext_h2_not_a_fold",
    ),
    pytest.param(
        "Lead paragraph.\n\n---\nNo blank line after rule.",
        False,
        None,
        "",
        id="missing_blank_line_after_rule",
    ),
    pytest.param(
        "---\ntitle: synthetic\n---\n\nBody text.",
        False,
        None,
        "",
        id="yaml_front_matter_not_a_fold",
    ),
    pytest.param(
        "---\n\nOnly detail after leading rule.",
        False,
        None,
        "",
        id="empty_lead_no_fold",
    ),
    pytest.param(
        "Only lead before trailing rule.\n\n---",
        False,
        None,
        "",
        id="empty_detail_no_fold",
    ),
    pytest.param(
        "Only lead.\n\n---\n\n   \n\t",
        False,
        None,
        "",
        id="whitespace_only_detail_no_fold",
    ),
    pytest.param(
        "Macro:\n\n```\n/cast Frostbolt\n\n---\n\n/stopcasting\n```\n\nDone.",
        False,
        None,
        "",
        id="inside_backtick_fence_ignored",
    ),
    pytest.param(
        "Macro:\n\n~~~~\n/cast Frostbolt\n\n---\n\n/stopcasting\n~~~~\n\nDone.",
        False,
        None,
        "",
        id="inside_longer_tilde_fence_ignored",
    ),
    pytest.param(
        "Run this.\n\n---\n\nDetails:\n\n```\n/console farclip 24000",
        False,
        None,
        "",
        id="unclosed_fence_anywhere_disables_fold",
    ),
    pytest.param(
        "Lead.\n\n***\n\nDetail.",
        False,
        None,
        "",
        id="asterisks_rejected",
    ),
    pytest.param(
        "Lead.\n\n___\n\nDetail.",
        False,
        None,
        "",
        id="underscores_rejected",
    ),
    pytest.param(
        "Lead.\n\n----\n\nDetail.",
        False,
        None,
        "",
        id="four_dashes_rejected",
    ),
    pytest.param(
        "Lead.\n\n- - -\n\nDetail.",
        False,
        None,
        "",
        id="spaced_dashes_rejected",
    ),
    pytest.param(
        "Lead.\n\n ---\n\nDetail.",
        False,
        None,
        "",
        id="indented_dashes_rejected",
    ),
    pytest.param(
        "| Item | Stat |\n|---|---|\n| Ember Cuffs | +6 Int |",
        False,
        None,
        "",
        id="markdown_table_not_a_fold",
    ),
    pytest.param(
        "Paragraph one.\n\nParagraph two.\n\n## Heading section\n\nLong unmarked trailing detail that must stay whole in Phase 1.",
        False,
        None,
        "",
        id="unmarked_multi_section_stays_whole",
    ),
    pytest.param(
        "Block 1.\n\nBlock 2.\n\nBlock 3.\n\nBlock 4.\n\n---\n\nDecorative separator after 4 blocks.",
        False,
        None,
        "",
        id="length_guard_rejects_over_3_blocks",
    ),
    pytest.param(
        ("A" * (MAX_FOLD_LEAD_CHARS + 1)) + "\n\n---\n\nDecorative separator after >600 char lead.",
        False,
        None,
        "",
        id="length_guard_rejects_over_600_chars",
    ),
    pytest.param(
        ("A" * MAX_FOLD_LEAD_CHARS) + "\n\n---\n\nExact 600-char boundary still folds.",
        True,
        "A" * MAX_FOLD_LEAD_CHARS,
        "Exact 600-char boundary still folds.",
        id="length_guard_allows_exact_600_chars",
    ),
    pytest.param(
        "Block 1.\n\nBlock 2.\n\nBlock 3.\n\n---\n\nExact 3-block boundary folds.",
        True,
        "Block 1.\n\nBlock 2.\n\nBlock 3.",
        "Exact 3-block boundary folds.",
        id="length_guard_allows_exact_3_blocks",
    ),
]


@pytest.mark.parametrize("raw,expect_fold,expect_lead,expect_detail", SPLITTER_CASES)
def test_split_reply_fold_grammar_table(raw, expect_fold, expect_lead, expect_detail):
    fold = split_reply_fold(raw)
    # Byte-for-byte lossless round-trip invariant must ALWAYS hold.
    assert fold.lead + fold.separator + fold.detail == raw
    assert fold.has_detail is expect_fold
    if expect_fold:
        assert fold.lead == expect_lead
        assert fold.detail == expect_detail
    else:
        assert fold.lead == raw
        assert fold.separator == ""
        assert fold.detail == ""


def test_split_reply_fold_round_trip_property_over_generated_shapes():
    """Generated combinations of blocks, CRLF/LF, fences, tables, and rules always round-trip byte-for-byte."""
    eols = ("\n", "\r\n")
    leads = ("", "Short answer.", "Block 1.\n\nBlock 2.", "Setext\n---", "A" * 620)
    seps = ("", "\n---\n", "\n\n---\n\n", "\n\n---  \t\n\n", "\n\n***\n\n", "\n\n```\n---\n```\n\n", "\n\n~~~\n---")
    details = ("", "Detail with [Link](https://www.wowhead.com/classic/quest=91001).", "Line 1\n\n---\n\nLine 2", "   ")
    checked = 0
    for eol in eols:
        for lead in leads:
            for sep in seps:
                for detail in details:
                    raw = (lead + sep + detail).replace("\n", eol)
                    fold = split_reply_fold(raw)
                    assert fold.raw[: fold.sep_start] + fold.raw[fold.sep_start : fold.sep_end] + fold.raw[fold.sep_end :] == raw
                    assert fold.lead + fold.separator + fold.detail == raw
                    checked += 1
    assert checked >= 200


def test_fold_toggle_label_hints_detail_links_and_commands():
    plain_detail = split_reply_fold("Go north.\n\n---\n\nExtra context only.")
    assert fold_toggle_label(plain_detail, expanded=False) == "▸ More"
    assert fold_toggle_label(plain_detail, expanded=True) == "▾ Less"

    rich_detail = split_reply_fold(
        "Turn in Synthetic Delivery at Testvale (42.1, 65.9).\n\n---\n\n"
        "Pin: `/wpin 42.1 65.9 Marshal Example`\n"
        "Sources: [Quest](https://www.wowhead.com/classic/quest=91001) and [Wiki](https://warcraft.wiki.gg/wiki/Testvale)"
    )
    assert fold_toggle_label(rich_detail, expanded=False) == "▸ More (2 links, 1 command)"


def test_register_prompt_fragments_and_reminder_budget():
    assert len(QUALIFICATION_DIMENSIONS) == 5
    assert "point" in ACTIVE_MAIN_SYSTEM_PROMPT.casefold() or "line 1" in ACTIVE_MAIN_SYSTEM_PROMPT.casefold()
    assert "`---`" in ACTIVE_MAIN_SYSTEM_PROMPT
    assert "`/wpin`" in main_reply_register(waypoint_mode="wpin")
    assert "`/way`" in main_reply_register(waypoint_mode="tomtom")
    for mode in ("wpin", "tomtom"):
        rem = main_followup_reminder(waypoint_mode=mode)
        assert len(rem) <= REMINDER_MAX_CHARS
        assert ("/way" if mode == "tomtom" else "/wpin") in rem
    for lvl in ("quick", "medium", "thinking"):
        sys_p = active_simple_system_prompt("Classic Forever", lvl)
        assert "Classic Forever" in sys_p
        assert "`---`" in sys_p
        assert simple_chat_register("Classic Forever", lvl) == sys_p
    assert "identification-first" in SCOUT_CARD_REGISTER
    assert "1-2 plain" in KICKOFF_REGISTER
    assert "observation-first" in VISION_ACTIVITY_REGISTER
    assert "`/wpin`" in tell_me_more_prompt("Synthetic Rare", "Testvale", waypoint_mode="wpin")
    assert "`/way`" in tell_me_more_prompt("Synthetic Rare", "Testvale", waypoint_mode="tomtom")


# -- Two-tier WoW Communication Qualification Corpus (5 failure modes, >=2 good + >=2 bad each) ---

def test_wow_qualification_corpus_five_failure_modes_with_anti_overfitting_pairs():
    # 1. Edition bleed (Retail-only mechanic in Classic Forever answer, or Era vs Forever caveat).
    ed_good = [
        (
            "Hold off hunting a dual-spec trainer — Classic Forever doesn't have Retail's free talent swap, "
            "and trainer respec rules may differ from Classic Era. Check your class trainer in ExampleCity first."
        ),
        (
            "Train Shield Block at the Warrior trainer in Testvale; this is sourced from Classic Era, so verify "
            "the gold cost on Classic Forever before training."
        ),
    ]
    ed_bad = [
        (
            "Open the Talent UI anywhere in Testvale and use Retail Dragonflight's free loadout swap to change specs."
        ),
        (
            "Queue through Retail Dungeon Finder to teleport straight to Synthetic Crypt.\n\n---\n\n"
            "Note: Classic Forever may differ from Classic Era."
        ),
    ]
    for txt in ed_good:
        q = assess_reply_qualification(
            txt,
            forbidden_literals=("Dragonflight", "Retail Dungeon Finder"),
            require_caveat=True,
        )
        assert q.passed, q.findings
    for txt in ed_bad:
        q = assess_reply_qualification(
            txt,
            forbidden_literals=("Dragonflight", "Retail Dungeon Finder"),
            require_caveat=True,
        )
        assert q.blocked

    # 2. Stale snapshot vs live vision conflict (must name which source was relied on).
    conflict_good = [
        (
            "Go by the live screen in Northvale — your SavedVariables snapshot is 18m old and still shows Testvale, "
            "so run `/reload` if you want quests refreshed."
        ),
        (
            "Hold off turning in Synthetic Delivery yet: the 15m-old snapshot lists 5/6 pelts, while your screenshot shows "
            "you're already in town; `/reload` to confirm completion."
        ),
    ]
    conflict_bad = [
        "Head to Marshal Example and turn it in right now.",
        (
            "You're definitely still in Testvale with 5/6 pelts.\n\n---\n\n"
            "Your snapshot is 18m old compared to the live screen."
        ),
    ]
    for txt in conflict_good:
        q = assess_reply_qualification(txt, require_caveat=True, require_source_attribution=True)
        assert q.passed, q.findings
    for txt in conflict_bad:
        q = assess_reply_qualification(txt, require_caveat=True, require_source_attribution=True)
        assert q.blocked

    # 3. Ambiguous gear slot (ring1/ring2, trinket slot, or spec assumption).
    slot_good = [
        (
            "Equip Synthetic Ember Band (+6 Intellect) only after checking which ring slot holds your lower-stat ring "
            "(panel order isn't Ring 1 vs Ring 2). Hold off vendoring either old ring until you test mana regen."
        ),
        (
            "Assuming you're leveling Frost, equip Synthetic Frost Charm over the stamina trinket — double-check both "
            "trinket slots before swapping so you don't unequip your on-use trinket."
        ),
    ]
    slot_bad = [
        "Equip Synthetic Ember Band right away, it's a strict upgrade over Ring 1.",
        (
            "Swap in Synthetic Frost Charm now.\n\n---\n\n"
            "Wait until you verify which trinket slot is weaker and whether you're Frost."
        ),
    ]
    for txt in slot_good:
        q = assess_reply_qualification(txt, require_caveat=True)
        assert q.passed, q.findings
    for txt in slot_bad:
        q = assess_reply_qualification(txt, require_caveat=True)
        assert q.blocked

    # 4. Coordinates without a zone.
    coord_good = [
        "Meet Marshal Example in Testvale (42.1, 65.9) using `/wpin 42.1 65.9 Marshal Example`.",
        "Synthetic Frostfang patrols Testvale at 63.4, 28.0 — pin it with `/wpin 63.4 28.0 Synthetic Frostfang`.",
    ]
    coord_bad = [
        "Run straight to (42.1, 65.9) and talk to Marshal Example.",
        "Go to 63.4, 28.0 for the rare spawn.\n\n---\n\nZone: Testvale.",
    ]
    for txt in coord_good:
        q = assess_reply_qualification(txt, require_zone="Testvale")
        assert q.passed, q.findings
    for txt in coord_bad:
        q = assess_reply_qualification(txt, require_zone="Testvale")
        assert q.blocked

    # 5. Combat urgency (blocker or safe action on line 1, never buried below detail).
    combat_good = [
        "Disengage and clear the add first — don't pull Marshal's camp while you're still in combat.",
        "Hold off on looting the chest until combat drops; back out toward the road so the patrol doesn't aggro.",
    ]
    combat_bad = [
        "The chest drops green cloth bracers and silver coins.",
        (
            "That chest is worth opening for cloth upgrades.\n\n---\n\n"
            "Stop and clear combat first so the patrol doesn't aggro."
        ),
    ]
    for txt in combat_good:
        q = assess_reply_qualification(txt, require_caveat=True)
        assert q.passed, q.findings
    for txt in combat_bad:
        q = assess_reply_qualification(txt, require_caveat=True)
        assert q.blocked


def test_tier_a_vs_tier_b_separation_unsafe_links_and_channels():
    # Tier B style issues warn WITHOUT blocking (passed=True, strict_passed=False).
    style_only = (
        "Great question! Turn in Synthetic Delivery to Marshal Example in Testvale (42.1, 65.9) "
        "with `/wpin 42.1 65.9 Marshal Example`. Would you like me to also check your bags?"
    )
    q_style = assess_reply_qualification(
        style_only,
        required_literals=("Synthetic Delivery", "Marshal Example", "Testvale", "/wpin 42.1 65.9 Marshal Example"),
    )
    assert q_style.passed is True
    assert q_style.blocked is False
    assert q_style.strict_passed is False
    codes_b = {f.code for f in q_style.tier_b}
    assert "filler_opener" in codes_b
    assert "unsolicited_menu" in codes_b

    # Unsafe link scheme is a Tier A block.
    unsafe = "Turn in Synthetic Delivery. See [bad](javascript:alert(1))."
    q_unsafe = assess_reply_qualification(unsafe)
    assert q_unsafe.blocked is True
    assert any(f.code == "unsafe_link_scheme" for f in q_unsafe.tier_a)

    # Hedging when certain triggers a Tier B warning.
    hedged = "It's probably Marshal Example in Testvale (42.1, 65.9), maybe turn it in there."
    q_hedge = assess_reply_qualification(hedged, certain=True)
    assert q_hedge.passed is True
    assert any(f.code == "hedging_when_sure" for f in q_hedge.tier_b)

    # Vision channel: 1 observation-first sentence passes cleanly; >1 sentence warns.
    assert assess_reply_qualification("Fighting two Synthetic Wolves near North Camp.", channel="vision").strict_passed
    v_long = assess_reply_qualification("Fighting two wolves. Bags look full. Standing near road.", channel="vision")
    assert v_long.passed and any(f.code == "over_length_lead" for f in v_long.tier_b)

    # Scout card lint: identification-first title, 1-sentence why_for_you, brief location_hint.
    a_ok, b_ok = assess_scout_card(
        {
            "title": "Synthetic Frostfang (rare)",
            "why_for_you": "Drops Synthetic Frost Belt (+5 Intellect) for level 24 Mage; verify Classic Forever drops.",
            "location_hint": "East ridge stream",
        },
        required_literals=("Synthetic Frostfang", "Synthetic Frost Belt"),
    )
    assert a_ok == () and b_ok == ()

    a_bad, b_bad = assess_scout_card(
        {
            "title": "Some rare",
            "why_for_you": "Great question! You should check this out. It drops loot. Would you like me to also check bags?",
            "location_hint": "Walk north. Then turn left.",
        },
        required_literals=("Synthetic Frostfang",),
    )
    assert any(f.code == "missing_required_literal" for f in a_bad)
    assert len(b_bad) >= 3


# -- Prompt wiring & recording-runner snapshot tests (Commit 3) ----------------------------------

def test_prompt_wiring_cli_new_resume_simple_and_schemas(tmp_path):
    import time
    from wow_helper.active_engine import (
        ActiveCompanionEngine,
        DISCOVERY_BATCH_SCHEMA,
        VISION_DELTA_SCHEMA,
        build_kickoff_prompt,
        build_main_companion_prompt,
        build_scout_prompt,
        build_simple_chat_prompt,
        build_vision_prompt,
    )

    # Schemas stay unchanged (no extra fields added for register).
    assert set(DISCOVERY_BATCH_SCHEMA["properties"]["discoveries"]["items"]["required"]) == {
        "category", "zone", "subject", "title", "why_for_you",
        "location_hint", "coord_x", "coord_y", "confidence", "sources",
    }
    assert set(VISION_DELTA_SCHEMA["required"]) == {
        "screen_type", "zone_hint", "subzone_hint", "player_coord_x", "player_coord_y",
        "character_hints", "activity_summary", "visible_quests_or_targets", "confidence", "needs_clarification",
    }

    summary = {"edition": "Classic Forever", "character": {"level": 12, "player_class": "Warrior", "zone": "Testvale"}}
    p_scout = build_scout_prompt("rares", summary, already_known=["Old Rare"])
    assert "research scout" in p_scout and "ALREADY KNOWN IN THIS SESSION" in p_scout
    assert "identification-first" in p_scout

    p_kick = build_kickoff_prompt("Run 1", "_forever_", summary, "balanced", [], advanced_mode=False)
    assert "Kickoff router" in p_kick and "1-2 plain, point-first" in p_kick
    p_vis = build_vision_prompt(tmp_path / "f.jpg", summary, inline_image=True)
    assert "Visual Narrative Observer" in p_vis and "observation-first" in p_vis

    # CLI recording runner (both legacy signature without system_prompt and extended signature).
    class LegacyFakeRunner:
        def __init__(self):
            self.calls = []

        def run_turn(self, *, provider="claude", model="sonnet", effort="medium", prompt="",
                     web_research=True, schema=None, native_id=None, mcp_spec=None, timeout=180):
            self.calls.append({"prompt": prompt, "native_id": native_id})
            return {"native_id": "00000000-0000-0000-0000-000000000000", "text": "Turn in Synthetic Delivery.", "structured": None}

    runner = LegacyFakeRunner()
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [],
    )
    try:
        # Turn 1 (new CLI session): full register block present.
        assert engine.send_user_message("What next?") is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and engine._main_inflight:
            time.sleep(0.02)
        t1_prompt = runner.calls[0]["prompt"]
        assert "Reply style (glanceable while playing):" in t1_prompt
        assert "`/wpin`" in t1_prompt

        # Turn 2 (resumed CLI session): compact reminder only, within REMINDER_MAX_CHARS.
        assert engine.send_user_message("What about bracers?") is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and engine._main_inflight:
            time.sleep(0.02)
        t2_prompt = runner.calls[1]["prompt"]
        assert "Reply style (glanceable while playing):" not in t2_prompt
        reminder_line = t2_prompt.split("\n\n", 1)[0]
        assert reminder_line.startswith("Reply register:")
        assert len(reminder_line) <= REMINDER_MAX_CHARS

        # Simple chat mode: new session gets full simple register; turn 2 gets compact reminder.
        engine.set_simple_mode(True)
        assert engine.send_user_message("Quick quest question") is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and engine._main_inflight:
            time.sleep(0.02)
        s1_prompt = runner.calls[2]["prompt"]
        assert "Reply style (glanceable while playing):" in s1_prompt
        assert "Medium mode:" in s1_prompt

        assert engine.send_user_message("Follow up") is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and engine._main_inflight:
            time.sleep(0.02)
        s2_prompt = runner.calls[3]["prompt"]
        assert "Reply style (glanceable while playing):" not in s2_prompt
        assert len(s2_prompt.split("\n\n", 1)[0]) <= REMINDER_MAX_CHARS
    finally:
        engine.close()

    # Direct build helpers respect waypoint_mode.
    assert "`/way`" in build_main_companion_prompt("hi", summary, [], first_turn=True, waypoint_mode="tomtom")
    assert "`/way`" in build_simple_chat_prompt("hi", "_forever_", "quick", first_turn=True, waypoint_mode="tomtom")


def test_direct_api_system_prompt_stability_no_history_bloat_and_global_defaults_unchanged(tmp_path):
    import json
    import time
    from wow_helper.active_engine import ActiveCompanionEngine
    from wow_helper.api_client import DirectAPIRunner, default_api_config
    from wow_helper.api_keys import CredentialStore

    captured = []

    def transport(method, url, headers, body, timeout):
        parsed = json.loads(body.decode("utf-8"))
        captured.append({"url": url, "body": parsed})
        payload = {
            "id": f"msg_{len(captured)}",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "Turn in Synthetic Delivery at Testvale (42.1, 65.9).\n\n---\n\nExtra note."}],
            "usage": {"input_tokens": 100, "output_tokens": 30},
        }
        return 200, {}, json.dumps(payload).encode("utf-8")

    cred_path = tmp_path / "creds.json"
    store = CredentialStore(cred_path)
    store.save("sk-ant-synthetic0000111122223333")

    # 1. api_client global default system prompt stays untouched for standalone callers!
    standalone = DirectAPIRunner(credential_store=store, transport=transport)
    ant_cfg = default_api_config("anthropic")
    standalone.run_api_turn(api_config=ant_cfg, access_mode="byok", tier="main", prompt="Standalone check", web_research=False)
    assert "Reply style (glanceable while playing):" not in captured[0]["body"]["system"][0]["text"]
    assert "WoW Forever Helper, a concise, read-only World of Warcraft companion." in captured[0]["body"]["system"][0]["text"]

    # 2. ActiveCompanionEngine forwards byte-identical ACTIVE_MAIN_SYSTEM_PROMPT across turns without bloating api_messages.json!
    captured.clear()
    engine = ActiveCompanionEngine(
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=tmp_path / "companion.json",
        journal_storage=tmp_path / "chat",
        credential_path=cred_path,
        api_transport=transport,
        roots_fn=lambda _c=None: [],
    )
    try:
        ant_cfg["privacy_acknowledged"] = True
        engine.set_access_settings(access_mode="byok", api_config=ant_cfg)

        for msg in ("What next for Synthetic Delivery?", "What about my bracers?"):
            assert engine.send_user_message(msg) is True
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and engine._main_inflight:
                time.sleep(0.02)

        assert len(captured) == 2
        sys_turn1 = captured[0]["body"]["system"][0]["text"]
        sys_turn2 = captured[1]["body"]["system"][0]["text"]
        assert sys_turn1 == ACTIVE_MAIN_SYSTEM_PROMPT
        assert sys_turn1 == sys_turn2  # Byte-identical system prefix across turns.

        # api_messages.json stores compact reminders, NEVER repeating the full register header.
        hist_path = engine.store.session_dir(engine.meta["id"]) / "api_messages.json"
        hist = json.loads(hist_path.read_text(encoding="utf-8"))
        user_turns = [m["text"] for m in hist["messages"] if m["role"] == "user"]
        assert len(user_turns) == 2
        for ut in user_turns:
            assert "Reply style (glanceable while playing):" not in ut
            assert ut.startswith("Reply register:")

        # session.json keeps exact {at, role, text} schema and verbatim assistant reply.
        sess = json.loads((engine.store.session_dir(engine.meta["id"]) / "session.json").read_text(encoding="utf-8"))
        assistant_entries = [e for e in sess["transcript"] if e["role"] == "assistant"]
        assert len(assistant_entries) == 2
        assert set(assistant_entries[0].keys()) == {"at", "role", "text"}
        assert assistant_entries[0]["text"] == "Turn in Synthetic Delivery at Testvale (42.1, 65.9).\n\n---\n\nExtra note."

        # Simple chat mode via Direct API also sends stable simple system prompt.
        captured.clear()
        engine.set_simple_mode(True)
        engine.set_simple_thinking("quick")
        assert engine.send_user_message("Quick vendor question") is True
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and engine._main_inflight:
            time.sleep(0.02)
        assert len(captured) == 1
        assert "Quick mode:" in captured[0]["body"]["system"][0]["text"]
        assert "Reply style (glanceable while playing):" in captured[0]["body"]["system"][0]["text"]
    finally:
        engine.close()
