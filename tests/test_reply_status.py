"""Elapsed-time status and the passive unread caption. Pure: an injected clock, no Tk."""

import pytest

from wow_helper import reply_status
from wow_helper.reply_status import Unread, busy_text, hidden_notice

BASE = "Companion is replying…"
STARTED = 1_790_000_000.0


@pytest.mark.parametrize("waited, shown", [
    (0, "Companion is replying… 0:00"),
    (5, "Companion is replying… 0:05"),
    (5.9, "Companion is replying… 0:05"),
    (59, "Companion is replying… 0:59"),
    (59.99, "Companion is replying… 0:59"),
])
def test_the_first_minute_shows_only_the_elapsed_time(waited, shown):
    assert busy_text(BASE, STARTED, STARTED + waited) == shown


@pytest.mark.parametrize("waited, shown", [
    (60, "Companion is replying… 1:00 · can take up to 6 min"),
    (62, "Companion is replying… 1:02 · can take up to 6 min"),
    (359, "Companion is replying… 5:59 · can take up to 6 min"),
    (3725, "Companion is replying… 1:02:05 · can take up to 6 min"),
])
def test_after_a_minute_it_says_how_long_a_reply_can_take(waited, shown):
    assert busy_text(BASE, STARTED, STARTED + waited) == shown


def test_the_hint_matches_the_documented_wait():
    assert reply_status.HINT_AFTER == 60 and reply_status.HINT == "can take up to 6 min"


def test_a_clock_that_ran_backwards_reads_as_zero():
    assert busy_text(BASE, STARTED, STARTED - 30) == "Companion is replying… 0:00"


def test_the_base_text_is_used_as_given():
    assert busy_text("Scouting…", 10, 25) == "Scouting… 0:15"
    assert busy_text("", 10, 25) == " 0:15"


def test_now_defaults_to_the_wall_clock(monkeypatch):
    monkeypatch.setattr("time.time", lambda: STARTED + 75)
    assert busy_text(BASE, STARTED) == "Companion is replying… 1:15 · can take up to 6 min"


@pytest.mark.parametrize("started, now", [
    (None, STARTED), ("soon", STARTED), (float("nan"), STARTED), (float("inf"), STARTED), (True, STARTED),
    (STARTED, "later"), (STARTED, float("nan")), (STARTED, float("-inf")),
])
def test_an_unusable_time_leaves_the_base_text(started, now):
    assert busy_text(BASE, started, now) == BASE


def test_unread_counts_marks_and_leads_the_caption_with_a_dot():
    unread = Unread()
    assert unread.count == 0
    assert unread.caption("WoW Companion") == "WoW Companion"
    assert unread.mark() == 1
    assert unread.caption("WoW Companion") == "● 1 new · WoW Companion"
    assert unread.mark() == 2 and unread.mark() == 3
    assert unread.count == 3
    assert unread.caption("WoW Companion") == "● 3 new · WoW Companion"
    assert unread.caption("WoW Companion").startswith(reply_status.DOT)


def test_clear_restores_the_plain_caption_and_reports_what_was_unseen():
    unread = Unread()
    assert unread.clear() == 0
    unread.mark()
    unread.mark()
    assert unread.clear() == 2
    assert unread.count == 0
    assert unread.caption("WoW Companion") == "WoW Companion"
    assert unread.clear() == 0
    assert unread.mark() == 1


def test_the_caption_never_changes_the_count_or_the_base():
    unread = Unread()
    unread.mark()
    first = unread.caption("Simple Chat")
    assert unread.caption("Simple Chat") == first == "● 1 new · Simple Chat"
    assert unread.caption(first) == "● 1 new · ● 1 new · Simple Chat"  # the caller passes the plain caption
    assert unread.count == 1


def test_each_window_keeps_its_own_count():
    one, two = Unread(), Unread()
    one.mark()
    assert (one.count, two.count) == (1, 0)


@pytest.mark.parametrize("count, text", [
    (0, ""), (-1, ""), (None, ""), (True, ""), ("2", ""),
    (1, "1 new reply while hidden."), (2, "2 new replies while hidden."), (14, "14 new replies while hidden."),
])
def test_the_reveal_notice_counts_what_arrived(count, text):
    assert hidden_notice(count) == text


def test_the_reveal_notice_pairs_with_clear():
    unread = Unread()
    for _ in range(3):
        unread.mark()
    assert hidden_notice(unread.clear()) == "3 new replies while hidden."
    assert hidden_notice(unread.clear()) == ""
