"""Draft persistence and prompt history for the composer. Pure: synthetic text, tmp_path only, no Tk."""

import json

import pytest

from wow_helper import composer_state
from wow_helper.composer_state import DRAFT_LIMIT, MAX_SESSIONS, History, load_draft, save_draft, user_prompts

SESSION = "synthetic-session-a"
OTHER = "synthetic-session-b"


def stored(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_draft_round_trips_per_session(tmp_path):
    path = tmp_path / "sessions" / "composer.json"
    assert load_draft(path, SESSION) == ""
    assert save_draft(path, SESSION, "Where do I train\nfirst aid? ") is True
    assert save_draft(path, OTHER, "Zażółć “quotes” 🙂") is True
    assert load_draft(path, SESSION) == "Where do I train\nfirst aid? "
    assert load_draft(path, OTHER) == "Zażółć “quotes” 🙂"
    assert stored(path) == {"version": 1, "drafts": {SESSION: "Where do I train\nfirst aid? ",
                                                      OTHER: "Zażółć “quotes” 🙂"}}
    assert load_draft(str(path), SESSION) == "Where do I train\nfirst aid? "
    assert [entry.name for entry in path.parent.iterdir()] == ["composer.json"]


def test_simple_mode_uses_its_own_key(tmp_path):
    path = tmp_path / "composer.json"
    save_draft(path, "_simple", "quick question")
    save_draft(path, SESSION, "long question")
    assert load_draft(path, "_simple") == "quick question"
    assert load_draft(path, SESSION) == "long question"


@pytest.mark.parametrize("empty", ["", "   ", "\n\t\n", None])
def test_empty_text_removes_the_draft(tmp_path, empty):
    path = tmp_path / "composer.json"
    save_draft(path, SESSION, "keep me")
    save_draft(path, OTHER, "and me")
    assert save_draft(path, SESSION, empty) is True
    assert load_draft(path, SESSION) == ""
    assert stored(path) == {"version": 1, "drafts": {OTHER: "and me"}}


def test_clearing_a_draft_that_was_never_saved_writes_nothing(tmp_path):
    path = tmp_path / "composer.json"
    assert save_draft(path, SESSION, "") is True
    assert not path.exists()


def test_an_unchanged_draft_is_not_rewritten(tmp_path, monkeypatch):
    path = tmp_path / "composer.json"
    save_draft(path, SESSION, "same text")
    writes = []
    monkeypatch.setattr(composer_state, "write_json", lambda *args: writes.append(args))
    assert save_draft(path, SESSION, "same text") is True
    assert writes == []
    assert save_draft(path, SESSION, "new text") is True
    assert len(writes) == 1


def test_a_draft_is_bounded_on_save_and_on_load(tmp_path):
    path = tmp_path / "composer.json"
    assert save_draft(path, SESSION, "a" * (DRAFT_LIMIT + 500)) is True
    assert load_draft(path, SESSION) == "a" * DRAFT_LIMIT == stored(path)["drafts"][SESSION]
    assert DRAFT_LIMIT == 12_000
    path.write_text(json.dumps({"version": 1, "drafts": {SESSION: "b" * 13_000}}), encoding="utf-8")
    assert load_draft(path, SESSION) == "b" * DRAFT_LIMIT


def test_only_the_most_recent_sessions_keep_a_draft(tmp_path):
    path = tmp_path / "composer.json"
    assert MAX_SESSIONS == 20
    for number in range(MAX_SESSIONS + 5):
        assert save_draft(path, f"session-{number}", f"draft {number}") is True
    kept = stored(path)["drafts"]
    assert list(kept) == [f"session-{number}" for number in range(5, MAX_SESSIONS + 5)]
    assert load_draft(path, "session-4") == "" and load_draft(path, "session-5") == "draft 5"
    # Saving an old session again makes it the newest, so it outlives the others.
    save_draft(path, "session-5", "draft 5 edited")
    save_draft(path, "session-new", "fresh")
    kept = stored(path)["drafts"]
    assert len(kept) == MAX_SESSIONS and "session-6" not in kept
    assert list(kept)[-2:] == ["session-5", "session-new"]


@pytest.mark.parametrize("content", [
    b"", b"{not json", b"[1, 2, 3]", b'"text"', b'{"version": 1}', b'{"drafts": []}', b'{"drafts": "x"}', b"\xff\xfe\x00",
])
def test_a_corrupt_file_reads_as_empty_and_is_replaced_by_the_next_save(tmp_path, content):
    path = tmp_path / "composer.json"
    path.write_bytes(content)
    assert load_draft(path, SESSION) == ""
    assert save_draft(path, SESSION, "typed after the damage") is True
    assert stored(path) == {"version": 1, "drafts": {SESSION: "typed after the damage"}}


def test_malformed_entries_are_ignored_and_dropped(tmp_path):
    path = tmp_path / "composer.json"
    path.write_text(json.dumps({"version": 1, "drafts": {
        SESSION: "good", OTHER: 7, "list": ["x"], "blank": "   ", "": "no key", "k" * 500: "long key"}}),
        encoding="utf-8")
    assert load_draft(path, SESSION) == "good"
    assert load_draft(path, OTHER) == "" and load_draft(path, "blank") == "" and load_draft(path, "list") == ""
    save_draft(path, "next", "more")
    assert stored(path)["drafts"] == {SESSION: "good", "next": "more"}


def test_a_directory_in_place_of_the_file_reads_as_empty_and_save_reports_failure(tmp_path):
    path = tmp_path / "composer.json"
    path.mkdir()
    assert load_draft(path, SESSION) == ""
    assert save_draft(path, SESSION, "cannot land") is False
    assert path.is_dir()
    assert [entry.name for entry in tmp_path.iterdir()] == ["composer.json"]   # no temporary is left behind


def test_a_failed_write_reports_false_and_keeps_the_old_draft(tmp_path, monkeypatch):
    path = tmp_path / "composer.json"
    save_draft(path, SESSION, "first")

    def denied(*_args):
        raise PermissionError("synthetic denial")

    monkeypatch.setattr(composer_state, "write_json", denied)
    assert save_draft(path, SESSION, "second") is False
    assert save_draft(path, SESSION, "") is False
    assert load_draft(path, SESSION) == "first"


def test_an_unusable_session_id_stores_and_loads_nothing(tmp_path):
    path = tmp_path / "composer.json"
    for session_id in (None, "", "   ", 7, "x" * 101, "bad" + chr(0xD800) + "key"):
        assert save_draft(path, session_id, "text") is False
        assert load_draft(path, session_id) == ""
    assert not path.exists()


def test_a_lone_surrogate_from_the_editor_cannot_break_the_file(tmp_path):
    path = tmp_path / "composer.json"
    assert save_draft(path, SESSION, "half an emoji " + chr(0xD83D) + " here") is True
    assert load_draft(path, SESSION) == "half an emoji ? here"
    assert [entry.name for entry in tmp_path.iterdir()] == ["composer.json"]


def entry(role, text):
    return {"at": 1.0, "role": role, "text": text}


def test_user_prompts_keeps_the_players_lines_in_order():
    transcript = [
        entry("user", "first"), entry("assistant", "reply"), entry("system", "note"),
        entry("companion_note", "aside"), entry("user", "  second  "), entry("user", "/quests"),
    ]
    assert user_prompts(transcript) == ["first", "second", "/quests"]


def test_user_prompts_drops_consecutive_repeats_only():
    transcript = [
        entry("user", "again"), entry("assistant", "reply"), entry("user", "again"), entry("user", "again "),
        entry("user", "other"), entry("user", "again"),
    ]
    assert user_prompts(transcript) == ["again", "other", "again"]


def test_user_prompts_skips_generated_and_broken_entries():
    transcript = [
        entry("user", "x" * 2000), entry("user", "y" * 2001), entry("user", ""), entry("user", "   "),
        entry("user", None), entry("user", 12), {"role": "user"}, "text", None, entry("USER", "wrong role"),
    ]
    assert user_prompts(transcript) == ["x" * 2000]
    assert composer_state.PROMPT_LIMIT == 2000


@pytest.mark.parametrize("transcript", [None, {}, "user", 5, ()])
def test_user_prompts_survives_a_missing_transcript(transcript):
    assert user_prompts(transcript) == []


def test_history_walks_back_and_forward_and_returns_the_stash():
    history = History(["one", "two", "three"])
    assert history.browsing is False
    assert history.prev("half typed") == "three"
    assert history.browsing is True
    assert history.prev("three") == "two"
    assert history.prev("two") == "one"
    assert history.prev("one") is None          # already at the oldest: nothing changes
    assert history.browsing is True
    assert history.next() == "two"
    assert history.next() == "three"
    assert history.next() == "half typed"       # past the newest: the in-progress text comes back
    assert history.browsing is False
    assert history.next() is None


def test_history_stashes_only_on_the_first_prev():
    history = History(["one", "two"])
    assert history.prev("") == "two"
    assert history.prev("edited while browsing") == "one"
    assert history.next() == "two"
    assert history.next() == ""
    # A new browse stashes afresh.
    assert history.prev("second draft") == "two"
    assert history.next() == "second draft"


def test_history_with_no_entries_never_starts_browsing():
    for entries in ([], [None, "", 3]):
        history = History(entries)
        assert history.prev("draft") is None
        assert history.browsing is False
        assert history.next() is None and history.cancel() is None


def test_history_with_one_entry():
    history = History(["only"])
    assert history.prev("draft") == "only"
    assert history.prev("only") is None
    assert history.next() == "draft"
    assert history.browsing is False


def test_history_cancel_restores_the_stash_and_reset_forgets_it():
    history = History(["one", "two"])
    history.prev("escape me")
    history.prev()
    assert history.cancel() == "escape me"
    assert history.browsing is False and history.cancel() is None
    history.prev("sent instead")
    history.reset()
    assert history.browsing is False
    assert history.next() is None
    assert history.prev("") == "two"            # reset starts again from the newest
    assert history.next() == ""


def test_history_keeps_the_newest_entries_within_the_limit():
    history = History([f"prompt {number}" for number in range(120)])
    assert len(history.entries) == 50 == composer_state.HISTORY_LIMIT
    assert history.prev("") == "prompt 119"
    for _ in range(200):
        history.prev()
    assert history.prev() is None and history.next() == "prompt 71"
    small = History(["a", "b", "c"], limit=2)
    assert small.entries == ["b", "c"]
    assert History(["a", "b"], limit=0).entries == ["b"]


def test_history_does_not_alias_or_change_the_callers_list():
    source = ["one", "two"]
    history = History(source)
    source.append("three")
    assert history.prev("") == "two"
    assert source == ["one", "two", "three"]


def test_history_takes_user_prompts_output():
    transcript = [entry("user", "first"), entry("assistant", "reply"), entry("user", "second")]
    history = History(user_prompts(transcript))
    assert history.prev("") == "second" and history.prev() == "first"
