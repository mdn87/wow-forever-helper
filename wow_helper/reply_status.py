"""Passive waiting and arrival feedback for the chat window: elapsed time and an unread count.

Text only. The window puts these strings in its status line and caption; nothing here
raises, reveals or activates a window, and nothing makes a sound.
"""

import math
import time

from .response_wait import elapsed

HINT_AFTER = 60
HINT = "can take up to 6 min"
DOT = "●"


def busy_text(base, started, now=None):
    """The busy status with the time waited so far, e.g. 'Companion is replying… 0:05'.

    From HINT_AFTER seconds on it also says how long a reply may take. A missing or
    unusable start time leaves the base text unchanged.
    """
    at = time.time() if now is None else now
    if any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in (started, at)):
        return base
    waited = max(0, int(at - started))
    return f"{base} {elapsed(started, at)}" + (f" · {HINT}" if waited >= HINT_AFTER else "")


def hidden_notice(count):
    """What to say after a reveal when replies arrived unseen; '' when there were none."""
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        return ""
    return "1 new reply while hidden." if count == 1 else f"{count} new replies while hidden."


class Unread:
    """Replies that arrived while the window was hidden, unfocused or scrolled away."""

    def __init__(self):
        self.count = 0

    def mark(self):
        """Count one more unseen reply; returns the new count."""
        self.count += 1
        return self.count

    def clear(self):
        """Forget the unseen replies; returns how many there were."""
        count, self.count = self.count, 0
        return count

    def caption(self, base):
        """The window caption, led by a dot and the count while anything is unseen."""
        return f"{DOT} {self.count} new · {base}" if self.count else base
