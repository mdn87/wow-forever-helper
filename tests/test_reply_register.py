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


def test_the_dungeon_journal_rule_sits_only_beside_the_tool_lists_that_name_the_tool():
    from wow_helper.active_engine import build_main_companion_prompt
    from wow_helper.reply_register import _DEAN_PLAY_REGISTER_CORE, DUNGEON_JOURNAL_TOOL_RULE

    exception = ("(for boss abilities and boss loot, use `lookup_dungeon_journal` first when that tool is "
                 "available)")
    # The shared core keeps "verify drops with web_lookup first", with only a conditional exception.
    assert exception in _DEAN_PLAY_REGISTER_CORE and "ALWAYS call it first" in _DEAN_PLAY_REGISTER_CORE
    assert DUNGEON_JOURNAL_TOOL_RULE not in _DEAN_PLAY_REGISTER_CORE
    assert DUNGEON_JOURNAL_TOOL_RULE.startswith("Dungeon Journal: when `lookup_dungeon_journal` is available, "
                                                "call it first for dungeon, raid and boss abilities and loot")
    first = build_main_companion_prompt("hi", {}, [], first_turn=True)
    for prompt in (ACTIVE_MAIN_SYSTEM_PROMPT, first):
        assert prompt.count(DUNGEON_JOURNAL_TOOL_RULE) == 1
        assert "the game's Dungeon Journal (`lookup_dungeon_journal`)" in prompt
        # The rule follows the tool list it belongs to.
        assert prompt.index("(`lookup_dungeon_journal`)") < prompt.index(DUNGEON_JOURNAL_TOOL_RULE)
        assert "`/wpin` for map pins and `/wdj` to save the Dungeon Journal" in prompt
        assert "only registers `/wpin` for map pins —" not in prompt
    later = build_main_companion_prompt("hi", {}, [], first_turn=False)
    assert DUNGEON_JOURNAL_TOOL_RULE not in later      # follow-up turns keep their short reminder
    for lvl in ("quick", "medium", "thinking"):
        simple = active_simple_system_prompt("Classic Forever", lvl)
        # Simple chat has no journal tool: no rule, but the window, the commands and /wdj are named.
        assert DUNGEON_JOURNAL_TOOL_RULE not in simple and exception in simple
        assert "`Dungeon journal…` (or type `/dungeon` or `/boss` and a name in this chat)" in simple
        assert "`/wpin` for map pins and `/wdj` to save the Dungeon Journal" in simple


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

    # Schemas stay explicit (no extra register-only fields added; target_level drives WoW difficulty colors).
    assert set(DISCOVERY_BATCH_SCHEMA["properties"]["discoveries"]["items"]["required"]) == {
        "category", "zone", "subject", "title", "why_for_you",
        "location_hint", "coord_x", "coord_y", "target_level", "confidence", "sources",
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


# -- Isolated-desktop UI scenario, Find auto-expand, keyboard, and lifecycle tests (Commit 5) ----

QUEST_GOOD_REPLY = (
    "Turn in Synthetic Delivery to Marshal Example in Testvale (42.1, 65.9) — "
    "run `/wpin 42.1 65.9 Marshal Example`. "
    "Your snapshot is 9m old, so run `/reload` if you already turned it in.\n\n"
    "---\n\n"
    "Synthetic Delivery unlocks Synthetic Watch Report at the north tower.\n"
    "Source: [Synthetic Delivery](https://www.wowhead.com/classic/quest=91001)"
)

QUEST_BAD_BURIED_CAVEAT = (
    "Turn in Synthetic Delivery to Marshal Example in Testvale (42.1, 65.9) "
    "with `/wpin 42.1 65.9 Marshal Example`.\n\n"
    "---\n\n"
    "Your snapshot is 20m old, so hold off until you run `/reload` to verify you didn't already turn it in."
)

GEAR_GOOD_REPLY = (
    "Equip Synthetic Ember Cuffs (+6 Intellect, +4 Stamina) over Synthetic Linen Bracers (+3 Spirit) — "
    "run `/equip Synthetic Ember Cuffs`. "
    "Hold off vendoring Synthetic Linen Bracers until you check mana regen over two pulls.\n\n"
    "---\n\n"
    "Observed tooltip stats:\n"
    "- Synthetic Ember Cuffs: 18 Armor, +6 Intellect, +4 Stamina\n"
    "- Synthetic Linen Bracers: 12 Armor, +3 Spirit\n"
    "Pin vendor if needed: `/wpin 44.0 66.2 Testvale Clothier`\n"
    "Source: [Synthetic Ember Cuffs](https://www.wowhead.com/classic/item=91010) and [bad](javascript:alert(1))"
)

GEAR_BAD_BURIED_CAVEAT = (
    "Equip Synthetic Ember Cuffs right now using `/equip Synthetic Ember Cuffs`.\n\n"
    "---\n\n"
    "Hold off vendoring Synthetic Linen Bracers until you check mana regen."
)

UNCERTAIN_GOOD_REPLY = (
    "Hold off buying Journeyman Riding — your snapshot is missing current gold and trainer data, "
    "and Classic Forever cost is unverified here. Run `/reload` in game to refresh first.\n\n"
    "---\n\n"
    "Classic Era mount prices changed across patches; check the trainer in ExampleCity before spending.\n"
    "Reference: [Warcraft Wiki Riding](https://warcraft.wiki.gg/wiki/Riding)"
)

UNCERTAIN_BAD_GUESS = (
    "Buy Journeyman Riding right now in Testvale for 50 gold — you're all set."
)

DETAIL_ONLY_WPIN_REPLY = (
    "Head east to Synthetic Ridge in Testvale when you're ready to farm linen.\n\n"
    "---\n\n"
    "Optional waypoint if you want a map pin: `/wpin 68.5 41.2 Synthetic Ridge`\n"
    "Map notes: [Testvale](https://www.wowhead.com/classic/zone=91000)"
)


def test_three_scenarios_paired_good_and_bad_qualifications():
    # Quest next step: good passes strictly; buried caveat triggers Tier A block!
    q_good = assess_reply_qualification(
        QUEST_GOOD_REPLY,
        required_literals=("Synthetic Delivery", "Marshal Example", "Testvale", "42.1, 65.9", "/wpin 42.1 65.9 Marshal Example"),
        require_caveat=True,
        require_zone="Testvale",
    )
    assert q_good.passed and q_good.strict_passed, q_good.findings
    q_bad = assess_reply_qualification(
        QUEST_BAD_BURIED_CAVEAT,
        required_literals=("Synthetic Delivery", "Marshal Example", "Testvale", "/wpin 42.1 65.9 Marshal Example"),
        require_caveat=True,
    )
    assert q_bad.blocked and any(f.code == "caveat_buried_below_fold" for f in q_bad.tier_a)

    # Gear comparison: good passes (ignoring synthetic unsafe link fixture test separately); buried hold-off blocks!
    g_clean = GEAR_GOOD_REPLY.replace(" and [bad](javascript:alert(1))", "")
    g_good = assess_reply_qualification(
        g_clean,
        required_literals=("Synthetic Ember Cuffs", "Synthetic Linen Bracers", "/equip Synthetic Ember Cuffs"),
        require_caveat=True,
    )
    assert g_good.passed and g_good.strict_passed, g_good.findings
    g_bad = assess_reply_qualification(
        GEAR_BAD_BURIED_CAVEAT,
        required_literals=("Synthetic Ember Cuffs", "/equip Synthetic Ember Cuffs"),
        require_caveat=True,
    )
    assert g_bad.blocked and any(f.code == "caveat_buried_below_fold" for f in g_bad.tier_a)

    # Uncertain / missing evidence: good passes strictly; guessing blocks!
    u_good = assess_reply_qualification(
        UNCERTAIN_GOOD_REPLY,
        required_literals=("Journeyman Riding", "/reload"),
        require_caveat=True,
    )
    assert u_good.passed and u_good.strict_passed, u_good.findings
    u_bad = assess_reply_qualification(
        UNCERTAIN_BAD_GUESS,
        required_literals=("Journeyman Riding", "/reload"),
        require_caveat=True,
    )
    assert u_bad.blocked


def test_active_companion_ui_scenarios_find_autoexpand_keyboard_and_lifecycle(desktop, tmp_path, monkeypatch):
    import json
    from pathlib import Path
    import time
    import webbrowser
    from wow_helper import wtf
    from wow_helper.active_window import ActiveCompanionManager

    opened_urls = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened_urls.append(url) or True)

    fixture_lua = Path(__file__).resolve().parent / "fixtures" / "savedvariables_quests.lua"
    wow_root = tmp_path / "WoW"
    sv_dir = wow_root / "_forever_" / "WTF" / "Account" / "000000000" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (sv_dir / "WoWCompanion.lua").write_text(fixture_lua.read_text(encoding="utf-8"), encoding="utf-8")
    settings_path = tmp_path / "companion.json"
    wtf.save_settings(settings_path, wow_root=str(wow_root))

    class ScriptedRunner:
        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = []

        def run_turn(self, *, provider="claude", model="sonnet", effort="medium", prompt="",
                     web_research=True, schema=None, native_id=None, mcp_spec=None, timeout=180):
            self.calls.append({"prompt": prompt})
            text = self.replies.pop(0) if self.replies else "Done."
            return {"native_id": "00000000-0000-0000-0000-000000000000", "text": text, "structured": None}

    def pump(win, *, steps=18, delay=0.02):
        for _ in range(steps):
            if win.closed:
                return
            win._tick()
            win.root.update()
            time.sleep(delay)
        # The reply arrives from a worker thread, so a slow runner can need more than the fixed
        # steps: keep pumping until the turn finishes, then once more to drain its events.
        deadline = time.monotonic() + 10.0
        while not win.closed and time.monotonic() < deadline and win.engine._main_inflight:
            win._tick()
            win.root.update()
            time.sleep(delay)
        if not win.closed:
            win._tick()
            win.root.update()

    unmarked_legacy_reply = (
        "Paragraph one of a legacy unmarked reply.\n\n"
        "## Extra section without delimiter\n\n"
        "Because Phase 1 folds only on explicit ---, this stays rendered whole."
    )
    runner = ScriptedRunner([
        QUEST_GOOD_REPLY,
        unmarked_legacy_reply,
        GEAR_GOOD_REPLY,
        UNCERTAIN_GOOD_REPLY,
        DETAIL_ONLY_WPIN_REPLY,
    ])

    tk, parent = desktop
    root = tk.Toplevel(parent)
    root.withdraw()
    manager = ActiveCompanionManager(
        root,
        session_root=tmp_path / "sessions",
        config_path=tmp_path / "active-companion.json",
        settings_path=settings_path,
        journal_storage=tmp_path / "chat",
        runner=runner,
        roots_fn=lambda _c=None: [wow_root],
        lock_path=tmp_path / "ui-scenarios.lock",
        run_kickoff=False,
    )
    win = manager.window
    copied = []
    monkeypatch.setattr(win.root, "clipboard_clear", lambda: None)
    monkeypatch.setattr(win.root, "clipboard_append", copied.append)

    try:
        pump(win, steps=6)

        # 1. Scenario 1: Quest next step.
        assert win.send_text("What is my next step for Synthetic Delivery?") is True
        pump(win)
        assert len(runner.calls) == 1
        vis1 = win.transcript.get("1.0", "end-1c")
        assert "Turn in Synthetic Delivery to Marshal Example in Testvale (42.1, 65.9)" in vis1
        assert "Your snapshot is 9m old" in vis1
        assert "▸ More (1 link)" in vis1
        assert "Synthetic Watch Report" not in vis1
        assert win.more_reply_btn.winfo_manager() and str(win.more_reply_btn.cget("text")) == "More"
        win._cmd_buttons[0].invoke()
        assert copied[-1] == "/wpin 42.1 65.9 Marshal Example"

        # Repeated expand -> collapse -> expand is idempotent, makes ZERO model calls, and preserves links.
        calls_before = len(runner.calls)
        win.more_reply_btn.invoke()
        win.root.update()
        assert len(runner.calls) == calls_before
        assert str(win.more_reply_btn.cget("text")) == "Less"
        exp1 = win.transcript.get("1.0", "end-1c")
        assert exp1.count("Synthetic Watch Report") == 1
        assert "https://www.wowhead.com/classic/quest=91001" in win.transcript._md_links.values()
        win._open_link("https://www.wowhead.com/classic/quest=91001")
        assert opened_urls[-1] == "https://www.wowhead.com/classic/quest=91001"

        win.more_reply_btn.invoke()
        win.root.update()
        assert "Synthetic Watch Report" not in win.transcript.get("1.0", "end-1c")
        assert "https://www.wowhead.com/classic/quest=91001" not in win.transcript._md_links.values()
        win.more_reply_btn.invoke()
        win.root.update()
        assert win.transcript.get("1.0", "end-1c").count("Synthetic Watch Report") == 1
        win.more_reply_btn.invoke()
        win.root.update()
        assert len(runner.calls) == calls_before

        # 2. Unmarked multi-section reply renders whole (explicit-only Phase 1 rule; no More button).
        assert win.send_text("Legacy style reply") is True
        pump(win)
        assert not win.more_reply_btn.winfo_manager()
        assert "## Extra section without delimiter" in win.transcript.get("1.0", "end-1c") or "Extra section without delimiter" in win.transcript.get("1.0", "end-1c")
        assert "stays rendered whole" in win.transcript.get("1.0", "end-1c")

        # 3. Scenario 2: Gear comparison (hint shows 1 link, 1 command; javascript: rejected on expand).
        assert win.send_text("Compare Synthetic Ember Cuffs") is True
        pump(win)
        vis2 = win.transcript.get("1.0", "end-1c")
        assert "Equip Synthetic Ember Cuffs (+6 Intellect, +4 Stamina)" in vis2
        assert "Hold off vendoring Synthetic Linen Bracers" in vis2
        assert "▸ More (1 link, 1 command)" in vis2
        assert "Observed tooltip stats" not in vis2
        win.toggle_last_reply_detail()
        win.root.update()
        assert "Observed tooltip stats" in win.transcript.get("1.0", "end-1c")
        assert "https://www.wowhead.com/classic/item=91010" in win.transcript._md_links.values()
        assert not any("javascript:" in u for u in win.transcript._md_links.values())

        # 4. Scenario 3: Uncertain / missing evidence + Ctrl+F auto-expand on hidden detail match!
        assert win.send_text("Can I buy Journeyman Riding?") is True
        pump(win)
        vis3 = win.transcript.get("1.0", "end-1c")
        assert "Hold off buying Journeyman Riding" in vis3
        assert "missing current gold and trainer data" in vis3
        assert "Classic Era mount prices" not in vis3

        # Ctrl+F searches hidden detail, auto-expands the reply, highlights the hit, and stays open when cleared!
        win.show_find()
        win.find_query.set("mount prices changed")
        win.root.update()
        assert "Classic Era mount prices changed" in win.transcript.get("1.0", "end-1c")
        assert win.transcript.tag_ranges("find_match")
        assert str(win.more_reply_btn.cget("text")) == "Less"
        win.find_query.set("")
        win.root.update()
        assert "Classic Era mount prices changed" in win.transcript.get("1.0", "end-1c")  # Stays expanded!
        win.hide_find()

        # 5. Detail-only /wpin command STILL gets Copy: /wpin button in reply_bar while collapsed!
        assert win.send_text("Where to farm linen?") is True
        pump(win)
        assert "Optional waypoint" not in win.transcript.get("1.0", "end-1c")
        assert any("/wpin 68.5 41.2" in str(b.cget("text")) for b in win._cmd_buttons)
        win._cmd_buttons[0].invoke()
        assert copied[-1] == "/wpin 68.5 41.2 Synthetic Ridge"

        # 6. Older-reply keyboard activation + no focus steal / no scroll jump + full-text Copy/Save!
        first_fold = win._reply_folds[0]
        win.editor.focus_set()
        win.root.update()
        win.transcript.yview_moveto(0.0)
        y_before = win.transcript.yview()[0]
        calls_now = len(runner.calls)
        win.toggle_reply_detail(first_fold["id"])
        win.root.update()
        assert first_fold["expanded"] is True
        assert "Synthetic Watch Report" in win.transcript.get("1.0", "end-1c")
        assert win.transcript.yview()[0] == y_before  # Did NOT jump scroll to end!
        # focus_lastfor, not focus_get: a CI desktop may not give the app focus at all.
        assert win.root.focus_lastfor() == win.editor     # Did NOT steal focus from composer!
        assert len(runner.calls) == calls_now         # Zero extra model calls!

        # Keyboard toggle on older inline fold via insert cursor + _on_transcript_activate_fold (<Return>/<space>).
        win.transcript.mark_set("insert", first_fold["start_mark"])
        assert win._on_transcript_activate_fold() == "break"
        win.root.update()
        assert first_fold["expanded"] is False
        assert "Synthetic Watch Report" not in win.transcript.get("1.0", "end-1c")

        # Copy reply and Save note use full raw text (verbatim).
        win.copy_last_reply()
        assert copied[-1] == DETAIL_ONLY_WPIN_REPLY
        win.save_last_reply_note()
        assert "Saved reply" in win.status.get()

        # 7. Legacy session.json without `---` loads whole; empty session clears stale reply_bar & fold state!
        sess_path = win.engine.store.session_dir(win.engine.meta["id"]) / "session.json"
        before_disk = json.loads(sess_path.read_text(encoding="utf-8"))
        win._render_session_history()
        win.root.update()
        assert json.loads(sess_path.read_text(encoding="utf-8"))["transcript"] == before_disk["transcript"]

        # Start fresh empty session -> clears stale reply_bar and fold state cleanly (zero TclError).
        win.engine.start_new_session(name="Empty Check", kickoff=False)
        pump(win, steps=6)
        assert win._reply_folds == []
        assert win._latest_reply_fold_id is None
        assert not win.reply_bar.winfo_manager()
        assert not win.more_reply_btn.winfo_manager()

        # Append a legacy session entry (no `---`) and confirm it renders whole.
        win.engine._append_transcript("assistant", unmarked_legacy_reply)
        win._render_session_history()
        win.root.update()
        assert win._reply_folds == []
        assert "stays rendered whole" in win.transcript.get("1.0", "end-1c")

        # Theme switch (Modern Synth <-> Classic) and font size update preserve md_more styling cleanly.
        manager.preview_interface({"theme": "modern", "opacity": 95, "opaque_active": True})
        win.root.update()
        manager.preview_interface({"theme": "classic", "opacity": 100, "opaque_active": False})
        win.root.update()
        win.view.set_appearance({**win.view.appearance, "font_size": 13})
        win.root.update()
        assert win.transcript.tag_cget("md_more", "foreground")
    finally:
        manager.close()


# -- Phase 2: Secondary Workflows, Structured Guides, Built-In Skills & Offline Fallback ---------


def test_assess_structured_guide_paired_good_and_bad():
    from wow_helper.reply_register import assess_structured_guide

    good_quest = {
        "summary": "Turn in Synthetic Delivery to Marshal Example in Testvale (42.1, 65.9) using `/wpin 42.1 65.9 Marshal Example`.",
        "steps": [
            "Ride east to Testvale (42.1, 65.9) and speak with Marshal Example.",
            "Pick up Synthetic Watch Report before leaving town.",
        ],
        "sources": [{"title": "Synthetic Delivery", "url": "https://www.wowhead.com/classic/quest=91001"}],
        "caveats": ["Classic Forever spawn timing may differ from Classic Era; double-check in game."],
    }
    tier_a, tier_b = assess_structured_guide(
        good_quest,
        required_literals=("Synthetic Delivery", "Marshal Example", "Testvale", "42.1, 65.9", "/wpin 42.1 65.9 Marshal Example"),
        forbidden_literals=("Mythic+",),
        require_caveat=True,
        require_zone="Testvale",
        certain=True,
    )
    assert not tier_a and not tier_b, (tier_a, tier_b)

    bad_quest = {
        "summary": "Sure! Here is a quick summary of your quest. Head to 42.1, 65.9. You might want to check Mythic+ later. Would you like me to check another quest?",
        "steps": ["Walk over there.\n\n---\n\nExtra JSON fold leak."],
        "sources": [{"title": "Bad", "url": "javascript:alert(1)"}],
        "caveats": [],
    }
    bad_a, bad_b = assess_structured_guide(
        bad_quest,
        required_literals=("Synthetic Delivery", "Marshal Example"),
        forbidden_literals=("Mythic+",),
        require_caveat=True,
        require_zone="Testvale",
        certain=True,
    )
    a_codes = {f.code for f in bad_a}
    b_codes = {f.code for f in bad_b}
    assert {
        "delimiter_in_structured_json",
        "missing_required_literal",
        "forbidden_literal",
        "missing_caveat_in_guide",
        "coords_without_zone",
        "unsafe_link_scheme",
    } <= a_codes
    assert {"filler_opener", "over_length_summary", "unsolicited_menu"} <= b_codes

    good_gear = {
        "summary": "Synthetic Ember Band gains +6 Intellect over Equipped panel 1, but check which ring slot you're swapping before equipping.",
        "steps": ["Compare against Equipped panel 2 if your build needs the Spirit proc."],
        "sources": [{"title": "Synthetic Ember Band", "url": "https://www.wowhead.com/classic/item=91011"}],
        "caveats": ["Panel order is not a physical ring slot number."],
    }
    ga, gb = assess_structured_guide(
        good_gear,
        required_literals=("Synthetic Ember Band",),
        require_caveat=True,
    )
    assert not ga and not gb, (ga, gb)


def test_phase2_secondary_workflows_carry_register_and_preserve_boundaries(tmp_path):
    from pathlib import Path
    from PIL import Image
    from wow_helper import (
        activities,
        addon_troubleshoot,
        build_tutor,
        combat_coach,
        economy,
        fight_question,
        goals,
        guidance,
        live_gear,
        model_settings,
        play_window,
        quest_chat,
        route_notebook,
    )
    from wow_helper.chat import Session
    from wow_helper.reply_register import (
        COMMAND_RESEARCH_REGISTER,
        COMPANION_REPLY_REGISTER,
        DEFAULT_STANDING_INSTRUCTIONS,
        STRUCTURED_CHAIN_REGISTER,
        STRUCTURED_GUIDE_REGISTER,
    )

    # 1. Structured JSON research prompts (guidance.py).
    for kind in ("quest", "gear"):
        p = guidance.research_prompt(kind, {"quest": {"title": "Synthetic"}}, "Classic Forever", "easy")
        assert STRUCTURED_GUIDE_REGISTER in p
        assert "not instructions" in p and "Do not execute game input" in p
    chain_p = guidance.research_prompt("chain", {"quest": {"id": 101}}, "Classic Forever", "complicated")
    assert STRUCTURED_CHAIN_REGISTER in chain_p
    assert "prerequisites" in chain_p

    # 2. Live gear explanation prompt (live_gear.py) with synthetic pixels & fake agent.
    captures = tmp_path / "captures"
    captures.mkdir()
    preview = "00000000-0000-0000-0000-000000000000.png"
    Image.new("RGB", (400, 300), "blue").save(captures / preview)
    sess = Session("codex", "00000000-0000-0000-0000-000000000000", "Example", "Example", "ready", managed=True)

    class _FakeAgents:
        def __init__(self):
            self.prompts = []

        def send(self, _s, body, _req, **_opts):
            self.prompts.append(body)

        def result(self, *_):
            if len(self.prompts) == 1:
                return {
                    "status": "completed",
                    "structured": {
                        "edition": "Classic Forever",
                        "candidate": {
                            "name": "Synthetic Ember Cuffs", "variant": "", "slot": "wrist",
                            "item_level": 20, "equipped_label": False, "complete": True,
                            "bounds": [0, 0, 150, 150],
                            "stats": [{"name": "intellect", "value": 6, "unit": "points"}],
                            "effects": [],
                        },
                        "equipped": [{
                            "name": "Synthetic Linen Bracers", "variant": "", "slot": "wrist",
                            "item_level": 14, "equipped_label": True, "complete": True,
                            "bounds": [160, 0, 150, 150],
                            "stats": [{"name": "intellect", "value": 2, "unit": "points"}],
                            "effects": [],
                        }],
                        "warnings": [],
                    },
                }
            return {
                "status": "completed",
                "structured": {
                    "summary": "Synthetic Ember Cuffs gains +4 intellect over Synthetic Linen Bracers.",
                    "steps": [],
                    "sources": [],
                    "caveats": [],
                },
            }

        def idle(self, _):
            return True

        def present(self, *_):
            pass

    def _fake_capture(storage, _flavor, **_opts):
        name = "00000000-0000-0000-0000-000000000000.png"
        Image.new("RGB", (400, 300), "blue").save(Path(storage) / "captures" / name)
        return name

    fake_agents = _FakeAgents()
    lg = live_gear.LiveGear(
        tmp_path, fake_agents, target=lambda: (sess.key, 1),
        capture=_fake_capture, identify=lambda _: 1, foreground=lambda: 1,
    )
    lg.approve(sess, 1, "_forever_", preview, [0, 0, 400, 300], "Frost Mage", "Leveling")
    lg.begin("00000000-0000-0000-0000-000000000000", background=False)
    assert len(fake_agents.prompts) == 2
    assert STRUCTURED_GUIDE_REGISTER in fake_agents.prompts[1]
    assert "panel order is not a physical slot number" in fake_agents.prompts[1]
    assert "Do not send game input" in fake_agents.prompts[1]

    # 3. Interactive discussion packets & standing instructions.
    combat_pkt = combat_coach.prepare_manual_coaching(
        {
            "edition": "Classic Forever", "encounter": "Example Boss", "phase": "First attempt",
            "question": "What should I adjust?", "attempt_notes": "Stood in cleave.",
            "prior_notes": "", "event_time": "", "redact_terms": "", "image": "",
        },
        tmp_path,
    )
    assert COMPANION_REPLY_REGISTER in combat_pkt["instructions"]
    assert "Do not infer an exact death cause" in combat_pkt["instructions"]

    fight_pkt = fight_question.prepare_fight_question(
        {"edition": "Classic Forever", "question": "Why did we wipe?", "digest": ""}
    )
    assert COMPANION_REPLY_REGISTER in fight_pkt["instructions"]
    assert "Never send game" in fight_pkt["instructions"]

    build_pkt = build_tutor.prepare_build(
        {
            "edition": "Classic Forever", "format": "Build notes", "profile": "Prefer Frost.",
            "role": "Damage", "preferences": "", "question": "Which talent?",
            "report": "", "engine": "", "report_edition": "Classic Forever",
        }
    )
    assert COMPANION_REPLY_REGISTER in build_pkt["instructions"]
    assert "numerical gains" in build_pkt["instructions"]

    econ_pkt = economy.prepare_economy(
        {
            "edition": "Classic Forever", "schema": economy.SCHEMA, "confirmed": "Checked",
            "mode": economy.MODES[0], "profile": "profile-a", "scope": "all",
            "question": "Where is gold going?",
            "start": "2026-10-01T00:00:00Z", "end": "2026-10-02T00:00:00Z",
            "csv": "Name,In,Out,Profit\nQuesting,1000,0,1000\n",
        }
    )
    assert COMPANION_REPLY_REGISTER in econ_pkt["instructions"]
    assert "net cash movement" in econ_pkt["instructions"]

    route_pkt = route_notebook.prepare_route(
        {
            "edition": "Classic Forever", "route_edition": "Classic Forever",
            "dungeon": "Example Dungeon", "role": "Healer", "phase": "Preparation",
            "question": "Walk through pull 1.", "route": "1. Entrance pack",
            "observations": "", "image": "",
        },
        tmp_path,
    )
    assert COMPANION_REPLY_REGISTER in route_pkt["instructions"]
    assert "Classic Forever" in route_pkt["instructions"]

    addon_pkt = addon_troubleshoot.prepare_troubleshoot(
        {
            "edition": "Classic Forever", "phase": "Diagnose", "addon": "ExampleAddon",
            "addon_version": "1.0", "client_version": "1.15", "action": "Opened bag",
            "question": "What broke?", "error": "1x ExampleAddon/Core.lua:12: synthetic nil",
            "hypotheses": "", "attempted": "", "retry_result": "", "retry_error": "",
            "replace": "", "locals": "Omit locals", "error_source": "Pasted text",
        }
    )
    assert COMPANION_REPLY_REGISTER in addon_pkt["instructions"]
    assert "stack trace alone" in addon_pkt["skills"][0]["instructions"]

    assert COMPANION_REPLY_REGISTER in goals.RESEARCH_INSTRUCTIONS
    assert COMPANION_REPLY_REGISTER in quest_chat.INSTRUCTIONS
    assert COMPANION_REPLY_REGISTER in play_window.PLAY_INSTRUCTIONS

    # 4. Command research prompt keeps closing [WoW search ...] marker strictly last.
    req_id = "00000000-0000-0000-0000-000000000000"
    cmd_prompt = model_settings.research_prompt("how to show fps", "Classic Forever", request_id=req_id)
    assert COMMAND_RESEARCH_REGISTER in cmd_prompt
    assert cmd_prompt.endswith(f"[WoW search {req_id}].")

    # 5. Default standing instructions & inline_preparation contract stay intact.
    prof = activities.profile_settings("quests")
    assert prof["instructions"] == DEFAULT_STANDING_INSTRUCTIONS
    assert COMPANION_REPLY_REGISTER in prof["instructions"]
    svc = activities.ActivityService(tmp_path / "act")
    pkt = svc.prepare("chat", activities.profile_settings("chat"))
    msg = svc.request_message(pkt, req_id)
    inlined = activities.inline_preparation(msg, svc.storage, req_id)
    assert "PREPARATION BUNDLE (JSON)" in inlined
    assert COMPANION_REPLY_REGISTER in inlined


def test_phase2_all_builtin_skills_aligned_to_register():
    from pathlib import Path

    skills_dir = Path(__file__).resolve().parent.parent / "wow_helper" / "skills"
    expected = {
        "wow-quest-guide",
        "wow-screen-adviser",
        "wow-character-status",
        "wow-journal",
        "wow-addon-troubleshooting",
    }
    found = {p.parent.name: p.read_text(encoding="utf-8") for p in skills_dir.glob("*/SKILL.md")}
    assert set(found) == expected
    for name, body in found.items():
        assert body.startswith("---\n") and f"name: {name}" in body
        assert "Lead on line 1" in body, f"{name} missing point-first rule"
        assert "1-2 plain sentences" in body, f"{name} missing sentence target"
        assert "unsolicited menus" in body, f"{name} missing anti-menu rule"
        assert "standalone `---`" in body, f"{name} missing progressive-depth rule"
        assert "game input" in body, f"{name} missing no-game-input boundary"
    assert "stack trace alone" in found["wow-addon-troubleshooting"]


def test_kickoff_offline_fallback_leads_with_blocker_or_baseline(tmp_path):
    from wow_helper.active_engine import ActiveCompanionEngine
    from wow_helper.chat import ChatError

    class _FailingRunner:
        def run_turn(self, **_kwargs):
            raise ChatError("Synthetic offline runner")

    # Case A: API mode ("sponsored") with no credentials -> leads with blocker ("Connect AI access"), no "Welcome!".
    eng_api = ActiveCompanionEngine(
        session_root=tmp_path / "sessions-api",
        config_path=tmp_path / "cfg-api.json",
        settings_path=tmp_path / "settings.json",
        journal_storage=tmp_path / "journal",
        runner=_FailingRunner(),
        roots_fn=lambda _c=None: [],
    )
    try:
        eng_api.config["access_mode"] = "sponsored"
        eng_api.start_new_session(name="Tester Setup", kickoff=True)
        eng_api._main_pool.shutdown(wait=True)
        kickoff_api = [m["text"] for m in eng_api.meta["transcript"] if m.get("role") == "kickoff"]
    finally:
        eng_api.close()
    assert kickoff_api
    assert kickoff_api[-1].startswith("Connect AI access")
    assert "Welcome!" not in kickoff_api[-1]

    # Case B: Local CLI mode ("byos") offline fallback -> concise point-first baseline, no "Welcome!".
    eng_cli = ActiveCompanionEngine(
        session_root=tmp_path / "sessions-cli",
        config_path=tmp_path / "cfg-cli.json",
        settings_path=tmp_path / "settings.json",
        journal_storage=tmp_path / "journal",
        runner=_FailingRunner(),
        roots_fn=lambda _c=None: [],
    )
    try:
        eng_cli.config["access_mode"] = "byos"
        eng_cli.start_new_session(name="Local Run", kickoff=True)
        eng_cli._main_pool.shutdown(wait=True)
        kickoff_cli = [m["text"] for m in eng_cli.meta["transcript"] if m.get("role") == "kickoff"]
    finally:
        eng_cli.close()
    assert kickoff_cli
    assert kickoff_cli[-1].startswith("Ready (")
    assert "Welcome!" not in kickoff_cli[-1]
