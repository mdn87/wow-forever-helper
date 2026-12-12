"""The README and the binding product rules describe what the code does."""

from pathlib import Path
import re

from wow_helper import local_commands

REPO = Path(__file__).resolve().parent.parent


def _paragraph(text, start):
    return next(block for block in text.split("\n\n") if block.startswith(start))


def test_the_readme_conveniences_list_names_every_local_command():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    paragraph = _paragraph(readme, "**Active Companion conveniences.**")
    listed = set(re.findall(r"`/([a-z]+)`", paragraph))
    # `/character` is the long form of `/char`, which the list names.
    assert set(local_commands.NAMES) - {"character"} <= listed
    assert "`/wdj`" in paragraph


def test_the_journal_rule_says_a_size_limit_stop_replaces_an_earlier_export():
    agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    rule = next(line for line in agents.splitlines() if line.startswith("- Dungeon Journal reading"))
    assert "or stops early with fewer details, never replaces" not in rule
    assert "a run stopped by the size limit replaces it" in rule


def test_the_addon_rule_keeps_names_out_of_hands_free_answers():
    agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    rule = next(line for line in agents.splitlines() if line.startswith("- Addon management"))
    assert "in the hands-free answer when the player chooses one of those entries by voice" not in rule
    assert "gives an entry's position, never its name" in rule
