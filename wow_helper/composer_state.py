"""Composer state that must survive a hide, restart or failed turn: drafts and prompt history.

Drafts live in one small local file, `composer.json` under the session root:
`{"version": 1, "drafts": {session_id: text}}`. The most recently saved draft is last;
the oldest are dropped past MAX_SESSIONS. History is in memory only and is rebuilt from
the session transcript. No Tk here.
"""

import glob
from pathlib import Path

from .chat import read_json, write_json

VERSION = 1
# The engine keeps at most this much of one message; the Put-in-draft actions allow the same.
DRAFT_LIMIT = 12_000
MAX_SESSIONS = 20
PROMPT_LIMIT = 2000
HISTORY_LIMIT = 50
_KEY_LIMIT = 100


def _clean(text):
    """Text that can always be written as UTF-8: a lone surrogate from the editor becomes `?`."""
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _key(session_id):
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > _KEY_LIMIT:
        return None
    return session_id if _clean(session_id) == session_id else None


def _drafts(path):
    """The stored drafts, oldest first. A missing, unreadable or malformed file is empty."""
    stored = read_json(Path(path)).get("drafts")
    if not isinstance(stored, dict):
        return {}
    return {key: text[:DRAFT_LIMIT] for key, text in stored.items()
            if _key(key) and isinstance(text, str) and text.strip()}


def load_draft(path, session_id):
    """The draft saved for this session, or '' when there is none or the file cannot be read."""
    key = _key(session_id)
    return _drafts(path).get(key, "") if key else ""


def save_draft(path, session_id, text):
    """Store the draft for this session; empty or blank text removes it.

    Returns True when the file now reflects the request and False when it could not be
    written (the caller keeps the text in the editor; nothing is retried here).
    """
    key = _key(session_id)
    if key is None:
        return False
    text = _clean(text)[:DRAFT_LIMIT] if isinstance(text, str) else ""
    drafts = _drafts(path)
    before = list(drafts.items())
    drafts.pop(key, None)
    if text.strip():
        drafts[key] = text
    while len(drafts) > MAX_SESSIONS:
        del drafts[next(iter(drafts))]
    if list(drafts.items()) == before:
        return True
    path = Path(path)
    try:
        write_json(path, {"version": VERSION, "drafts": drafts})
    except (OSError, ValueError):
        _discard_temporaries(path)
        return False
    return True


def _discard_temporaries(path):
    """Remove the temporary a failed write left beside the file, so repeated failures do not pile up."""
    try:
        for leftover in path.parent.glob(glob.escape(path.name) + ".*.tmp"):
            if leftover.is_file():
                leftover.unlink()
    except OSError:
        pass


def user_prompts(transcript):
    """The player's own messages from a session transcript, oldest first, for Up-arrow recall.

    Consecutive repeats collapse to one, and entries over PROMPT_LIMIT characters are
    skipped (they are generated prompts, not something the player typed).
    """
    prompts = []
    for entry in transcript if isinstance(transcript, list) else []:
        if not isinstance(entry, dict) or entry.get("role") != "user" or not isinstance(entry.get("text"), str):
            continue
        text = entry["text"].strip()
        if not text or len(text) > PROMPT_LIMIT or (prompts and prompts[-1] == text):
            continue
        prompts.append(text)
    return prompts


class History:
    """Shell-style recall over earlier prompts.

    `prev` steps toward the oldest entry and `next` back toward the newest. The text in the
    editor when browsing starts is stashed, and `next` past the newest entry (or `cancel`)
    hands it back and ends browsing.
    """

    def __init__(self, entries, limit=HISTORY_LIMIT):
        limit = max(1, int(limit))
        self.entries = [entry for entry in entries if isinstance(entry, str) and entry][-limit:]
        self._index = None
        self._stash = ""

    @property
    def browsing(self):
        return self._index is not None

    def prev(self, current=""):
        """The next older entry, or None when there is none (the editor is left alone)."""
        if self._index is None:
            if not self.entries:
                return None
            self._stash = current if isinstance(current, str) else ""
            self._index = len(self.entries) - 1
        elif self._index == 0:
            return None
        else:
            self._index -= 1
        return self.entries[self._index]

    def next(self):
        """The next newer entry; past the newest, the stashed text. None when not browsing."""
        if self._index is None:
            return None
        if self._index < len(self.entries) - 1:
            self._index += 1
            return self.entries[self._index]
        return self.cancel()

    def cancel(self):
        """Stop browsing and return the stashed text, or None when not browsing."""
        if self._index is None:
            return None
        stash = self._stash
        self.reset()
        return stash

    def reset(self):
        """Stop browsing and forget the stash, for example after a send or an edit."""
        self._index = None
        self._stash = ""
