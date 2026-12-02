"""Synthetic cached text never becomes executable instructions or a send queue."""

from wow_helper.chat import Message
from wow_helper.window_state import MAX_HISTORY_CHARS, history_state, restored_history, saved_selection


def test_saved_history_is_bounded_to_recent_human_and_agent_text():
    messages = [Message(str(i), "assistant", "A" * 10_000) for i in range(150)]
    messages.append(Message("tool", "tool", "This is not chat text"))
    saved = history_state(messages)
    assert len(saved) <= 100
    assert sum(len(item["text"]) for item in saved) <= MAX_HISTORY_CHARS
    assert saved[-1]["id"] == "149"
    assert all(item["role"] == "assistant" for item in saved)


def test_long_saved_preview_is_marked_without_mutating_source():
    original = Message("long", "assistant", "B" * 80_000)
    saved = history_state([original])
    assert "Saved preview shortened" in saved[0]["text"]
    assert len(original.text) == 80_000


def test_malformed_saved_content_is_ignored():
    raw = [None, 3, {"id": [], "role": "assistant", "text": "bad"},
           {"id": "tool", "role": "tool", "text": "bad"},
           {"id": "valid", "role": "user", "text": "Synthetic message"}]
    assert restored_history(raw) == [Message("valid", "user", "Synthetic message")]
    assert restored_history({}) == []
    assert saved_selection({"provider": [], "id": "invalid"}) is None
    assert saved_selection({"provider": "codex", "id": "invalid"}) is None


def test_active_default_bounds_clamp_across_displays_and_negative_monitors():
    from wow_helper.active_state import ACTIVE_DEFAULT_BOUNDS, ACTIVE_MINIMUM
    from wow_helper.window_state import window_bounds

    # 1440p & 1080p keep generous default size.
    b1440 = window_bounds(ACTIVE_DEFAULT_BOUNDS, [(0, 0, 2560, 1400)], ACTIVE_MINIMUM)
    assert b1440["width"] == 600 and b1440["height"] == 840

    b1080 = window_bounds(ACTIVE_DEFAULT_BOUNDS, [(0, 0, 1920, 1040)], ACTIVE_MINIMUM)
    assert b1080["width"] == 600 and b1080["height"] == 840

    # 1366x768 / 150%-DPI / 1024x728 CI displays clamp safely down to workarea without dropping below ACTIVE_MINIMUM.
    for areas in ([(0, 0, 1366, 728)], [(0, 0, 1280, 680)], [(0, 0, 1024, 728)]):
        clamped = window_bounds(ACTIVE_DEFAULT_BOUNDS, areas, ACTIVE_MINIMUM)
        assert ACTIVE_MINIMUM[0] <= clamped["width"] <= areas[0][2]
        assert ACTIVE_MINIMUM[1] <= clamped["height"] <= areas[0][3]
        assert clamped["x"] >= areas[0][0] and clamped["y"] >= areas[0][1]

    # Negative-x secondary monitor preserves monitor placement; removed monitor falls back to primary.
    neg = window_bounds({"x": -1800, "y": -100, "width": 600, "height": 840},
                        [(0, 0, 1920, 1040), (-1920, -200, 0, 880)], ACTIVE_MINIMUM)
    assert -1920 <= neg["x"] < 0 and neg["width"] == 600
    recovered = window_bounds({"x": -1800, "y": -100, "width": 600, "height": 840},
                              [(0, 0, 1920, 1040)], ACTIVE_MINIMUM)
    assert 0 <= recovered["x"] < 1920
