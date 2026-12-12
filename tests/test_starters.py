"""Starter prompts for an empty chat. Pure: hand-written narrative data, no Tk."""

from dataclasses import FrozenInstanceError

import pytest

from wow_helper import starters
from wow_helper.active_state import NarrativeState, default_narrative_state
from wow_helper.starters import AI, ASK, SETUP, Starter, suggest


def narrative(*, quest="Synthetic Delivery", level=12, zone="Testvale", source="snapshot", free=11, total=40):
    data = default_narrative_state("_forever_")
    data["character"].update(level=level, zone=zone, source=source)
    data["snapshot"].update(available=True, top_quest=quest, bags_free=free, bags_total=total)
    return data


def labels(found):
    return [starter.label for starter in found]


def test_a_snapshot_gives_quest_place_and_gear_starters():
    found = suggest(narrative(), has_snapshot=True, ai_ready=True)
    assert found == [
        Starter("Help with my quest", "Help me finish Synthetic Delivery.", ASK),
        Starter("What next here?", "What should I do next at level 12 in Testvale?", ASK),
        Starter("Check my gear", "Check my gear. What should I repair or upgrade first?", ASK),
    ]


def test_nearly_full_bags_take_the_place_of_gear():
    found = suggest(narrative(free=2), has_snapshot=True, ai_ready=True)
    assert labels(found) == ["Help with my quest", "Bags nearly full", "What next here?"]
    assert found[1].prompt == "My bags are nearly full. What should I sell or bank?"
    full = suggest(narrative(free=0), has_snapshot=True, ai_ready=True)
    assert full[1] == Starter("Bags are full", "My bags are full. What should I sell or bank?", ASK)


@pytest.mark.parametrize("free, total", [(3, 40), (None, 40), (2, 0), (2, None), (-1, 40), ("2", 40), (True, 40)])
def test_bags_are_mentioned_only_when_known_to_be_low(free, total):
    found = suggest(narrative(free=free, total=total), has_snapshot=True, ai_ready=True)
    assert not any(label.startswith("Bags") for label in labels(found))


def test_without_a_quest_the_rest_still_show():
    for quest in (None, "", "   ", 7):
        found = suggest(narrative(quest=quest), has_snapshot=True, ai_ready=True)
        assert labels(found) == ["What next here?", "Check my gear"]
    assert labels(suggest(narrative(quest=None, free=1), has_snapshot=True, ai_ready=True)) == [
        "Bags nearly full", "What next here?", "Check my gear"]


@pytest.mark.parametrize("changes", [
    {"level": None}, {"level": 0}, {"level": "12"}, {"level": True}, {"zone": None}, {"zone": ""}, {"zone": 5},
])
def test_the_place_starter_needs_both_level_and_zone(changes):
    found = suggest(narrative(**changes), has_snapshot=True, ai_ready=True)
    assert labels(found) == ["Help with my quest", "Check my gear"]


@pytest.mark.parametrize("source", ["vision", "unknown", None])
def test_a_level_or_zone_guessed_from_the_screen_is_not_used(source):
    found = suggest(narrative(source=source), has_snapshot=True, ai_ready=True)
    assert labels(found) == ["Help with my quest", "Check my gear"]
    assert "Testvale" not in " ".join(starter.prompt for starter in found)


def test_a_snapshot_with_nothing_usable_still_offers_gear():
    for data in (default_narrative_state(), {}, None, [], {"character": "x", "snapshot": 3}):
        assert suggest(data, has_snapshot=True, ai_ready=True) == [starters.GEAR]


def test_no_snapshot_offers_the_addon_step_and_claims_no_character_facts():
    found = suggest(narrative(), has_snapshot=False, ai_ready=True)
    assert found == [Starter("Connect the addon", "", SETUP),
                     Starter("What can you do?", "What can you help me with while I play?", ASK)]
    text = " ".join(starter.label + starter.prompt for starter in found)
    assert "Synthetic Delivery" not in text and "Testvale" not in text


def test_without_ai_access_only_setup_steps_are_offered():
    assert suggest(narrative(), has_snapshot=True, ai_ready=False) == [Starter("Connect AI", "", AI)]
    assert suggest(narrative(), has_snapshot=False, ai_ready=False) == [
        Starter("Connect AI", "", AI), Starter("Connect the addon", "", SETUP)]
    assert suggest(None, has_snapshot=False, ai_ready=False)[0].action == AI


def every_case():
    for ai_ready in (True, False):
        for has_snapshot in (True, False):
            for quest in ("Synthetic Delivery", None, "Q" * 300):
                for zone in ("Testvale", None, "Z" * 300):
                    for free in (0, 2, 11, None):
                        for source in ("snapshot", "vision"):
                            yield suggest(narrative(quest=quest, zone=zone, free=free, source=source),
                                          has_snapshot=has_snapshot, ai_ready=ai_ready)


def test_every_combination_keeps_the_chip_rules():
    for found in every_case():
        assert 1 <= len(found) <= 3 == starters.MAX_STARTERS
        names = labels(found)
        assert len({name.casefold() for name in names}) == len(names)
        for starter in found:
            assert isinstance(starter, Starter)
            assert 0 < len(starter.label) <= 28 == starters.LABEL_LIMIT
            assert not starter.label.casefold().startswith("send")
            assert starter.label == starter.label.strip() and "\n" not in starter.label
            assert starter.action in (ASK, SETUP, AI)
            if starter.action == ASK:
                assert starter.prompt.strip() and "\n" not in starter.prompt and len(starter.prompt) <= 200
            else:
                assert starter.prompt == ""


def test_setup_steps_come_first_and_at_most_once():
    for found in every_case():
        actions = [starter.action for starter in found]
        assert actions.count(AI) <= 1 and actions.count(SETUP) <= 1
        assert actions == sorted(actions, key=lambda action: action == ASK)


def test_names_from_the_snapshot_are_flattened_and_bounded():
    found = suggest(narrative(quest="  The\tSynthetic\n\nErrand \x00\x07 ", zone="Test\r\nvale"),
                    has_snapshot=True, ai_ready=True)
    assert found[0].prompt == "Help me finish The Synthetic Errand."
    assert found[1].prompt == "What should I do next at level 12 in Test vale?"
    long = suggest(narrative(quest="Q" * 300), has_snapshot=True, ai_ready=True)[0].prompt
    assert long == "Help me finish " + "Q" * 79 + "…"
    assert suggest(narrative(quest="Wanted: Synthetic Boar!"), has_snapshot=True, ai_ready=True)[0].prompt == (
        "Help me finish Wanted: Synthetic Boar!")


def test_a_starter_cannot_be_changed_after_it_is_made():
    starter = Starter("Check my gear", "Check my gear.")
    assert starter.action == ASK
    with pytest.raises(FrozenInstanceError):
        starter.label = "Other"


def test_suggest_does_not_change_the_narrative():
    data = narrative(free=1)
    before = repr(data)
    suggest(data, has_snapshot=True, ai_ready=True)
    assert repr(data) == before


def test_it_reads_a_real_narrative_state_after_a_snapshot_merge():
    state = NarrativeState(edition="_forever_")
    assert suggest(state.data, has_snapshot=state.data["snapshot"]["available"], ai_ready=True)[0].action == SETUP
    quest_report = {"snapshot_at": 100.0, "data": {
        "age_seconds": 0, "plan": [{"title": "Synthetic Delivery"}],
        "player": {"level": 12, "class": "WARRIOR", "zone": "Testvale", "subzone": "Example Crossing"}}}
    char_report = {"snapshot_at": 100.0, "data": {"age_seconds": 0, "gold": "1g", "bags": {"free": 1, "total": 40}}}
    state.merge_snapshot(quest_report, char_report, now=100.0)
    found = suggest(state.data, has_snapshot=state.data["snapshot"]["available"], ai_ready=True)
    assert labels(found) == ["Help with my quest", "Bags nearly full", "What next here?"]
    assert found[0].prompt == "Help me finish Synthetic Delivery."
    assert found[2].prompt == "What should I do next at level 12 in Testvale?"
