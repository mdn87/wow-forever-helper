"""Local Antigravity (Agy) session discovery, bounded transcript reading, and CLI command helpers.

Discovers live Agy conversations from either:
1. The local Antigravity ConversationService HTTP+JSON API when `ANTIGRAVITY_LS_ADDRESS`
   and `ANTIGRAVITY_CSRF_TOKEN` are present on loopback, and/or
2. Local conversation transcripts under `<agy_home>/brain/<uuid>/.system_generated/logs/transcript.jsonl`
   (default `~/.gemini/antigravity`, overridable with `AGY_HOME`).

Never touches game input, never executes a shell, and bounds all transcript reads.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request

from .codex_chat import ChatError

ENV_AGY_HOME = "AGY_HOME"
ENV_LS_ADDRESS = "ANTIGRAVITY_LS_ADDRESS"
ENV_CSRF_TOKEN = "ANTIGRAVITY_CSRF_TOKEN"

MAX_TRANSCRIPT_BYTES = 2_000_000
TITLE_SCAN_BYTES = 16_384
MAX_DISCOVERED_SESSIONS = 25
ACTIVE_WINDOW_SECONDS = 24 * 3600
RECENT_SCAN_WINDOW_SECONDS = 7 * 24 * 3600
BUSY_MTIME_WINDOW_SECONDS = 15.0
MAX_LIVE_RESPONSE_BYTES = 1_000_000


def agy_home_dir(home=None) -> Path:
    if home is not None:
        return Path(home)
    env = os.environ.get(ENV_AGY_HOME, "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".gemini" / "antigravity"


def agy_command() -> list[str]:
    """Locate the Antigravity CLI executable without invoking a shell."""
    found = shutil.which("agy")
    if not found:
        raise ChatError("Antigravity CLI (agy) is not installed or is not on PATH.")
    path = Path(found)
    if os.name != "nt" or path.suffix.lower() == ".exe":
        return [str(path)]
    sibling_exe = path.with_suffix(".exe")
    if sibling_exe.is_file():
        return [str(sibling_exe)]
    for candidate in (
        path.parent / "node_modules" / "@google" / "antigravity" / "bin" / "agy.exe",
        path.parent / "node_modules" / "antigravity-cli" / "bin" / "agy.exe",
    ):
        if candidate.is_file():
            return [str(candidate)]
    raise ChatError("The Antigravity native executable was not found. Repair the agy CLI installation.")


def _parse_iso_timestamp(value) -> float:
    if not isinstance(value, str) or not value.strip():
        return 0.0
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _first_title_from_transcript(path: Path) -> str:
    """Read a bounded prefix of transcript.jsonl to extract a short title from the first USER_INPUT."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(TITLE_SCAN_BYTES)
    except OSError:
        return "Agy session"
    for line in raw.splitlines():
        try:
            item = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(item, dict) or item.get("type") != "USER_INPUT":
            continue
        content = item.get("content")
        if isinstance(content, str):
            text = " ".join(content.split()).strip()
            if text:
                return text[:80]
    return "Agy session"


def agy_messages(path):
    """Read bounded text-only user/assistant turns from an Antigravity transcript.jsonl."""
    from .chat import Message

    if path is None:
        return []
    path = Path(path)
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            start = max(0, stream.tell() - MAX_TRANSCRIPT_BYTES)
            stream.seek(start)
            if start:
                stream.readline()
            raw = stream.read(MAX_TRANSCRIPT_BYTES)
    except OSError:
        raise ChatError("The Agy transcript is unavailable. Refresh the session list.") from None

    messages = []
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            continue
        try:
            item = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "USER_INPUT":
            role = "user"
        elif kind == "PLANNER_RESPONSE":
            role = "assistant"
        else:
            continue
        body = item.get("content")
        if not isinstance(body, str) or not body.strip():
            continue
        step = item.get("step_index")
        msg_id = f"step-{step}" if step is not None else str(len(messages))
        at = _parse_iso_timestamp(item.get("created_at"))
        messages.append(Message(msg_id, role, body.strip(), at))
    return messages[-100:]


def _is_loopback_address(address: str) -> bool:
    raw = str(address or "").strip()
    if not raw or "://" in raw or "/" in raw:
        return False
    parsed = urllib.parse.urlsplit("http://" + raw)
    host = (parsed.hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _default_ls_post(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", resp.getcode())
        raw = resp.read(MAX_LIVE_RESPONSE_BYTES + 1)
        if len(raw) > MAX_LIVE_RESPONSE_BYTES:
            return 502, b""
        return int(status), raw


def agy_live_conversations(*, ls_address=None, csrf_token=None, transport=None, timeout: float = 2.0) -> list[dict]:
    """Query the local Antigravity ConversationService when loopback credentials are available."""
    addr = str(os.environ.get(ENV_LS_ADDRESS, "") if ls_address is None else ls_address).strip()
    csrf = str(os.environ.get(ENV_CSRF_TOKEN, "") if csrf_token is None else csrf_token).strip()
    if not addr or not csrf or not _is_loopback_address(addr):
        return []
    url = f"http://{addr}/product.v1.ConversationService/ListConversations"
    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }
    body = json.dumps({"pageSize": MAX_DISCOVERED_SESSIONS, "includeArchived": False}).encode("utf-8")
    post = transport or _default_ls_post
    try:
        status, raw = post(url, headers, body, timeout)
        if status >= 400 or not raw:
            return []
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeError, urllib.error.URLError):
        return []
    items = data.get("conversations") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            continue
        ann = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
        if ann.get("archived") is True:
            continue
        state = item.get("state") if isinstance(item.get("state"), dict) else {}
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        title = str(ann.get("title") or state.get("summary") or "Agy session").strip()[:100]
        run_state = str(state.get("runState") or "").upper()
        status_label = "busy" if run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING") else "idle"
        project = Path(str(meta.get("projectId") or "Antigravity")).name or "Antigravity"
        updated = _parse_iso_timestamp(state.get("updateTime") or meta.get("createTime"))
        rows.append({
            "id": cid.strip(),
            "title": title or "Agy session",
            "project": project,
            "status": status_label,
            "updated_at": updated,
        })
    return rows


def agy_sessions(home=None, *, ls_address=None, csrf_token=None, transport=None, now=None):
    """Discover local Antigravity (Agy) sessions from ConversationService and/or brain transcripts."""
    from .chat import Session, identifier

    current_time = time.time() if now is None else float(now)
    root = agy_home_dir(home)
    brain_dir = root / "brain"

    merged: dict[str, tuple[float, Session]] = {}

    # 1. Live ConversationService metadata when available.
    for row in agy_live_conversations(ls_address=ls_address, csrf_token=csrf_token, transport=transport):
        try:
            sid = identifier(row["id"])
        except ChatError:
            continue
        transcript = brain_dir / sid / ".system_generated" / "logs" / "transcript.jsonl"
        merged[sid] = (
            row["updated_at"] or current_time,
            Session(
                "agy",
                sid,
                row["title"],
                row["project"],
                row["status"],
                transcript if transcript.is_file() else None,
            ),
        )

    # 2. Local brain transcript discovery (works even when launched outside an Agy shell).
    if brain_dir.is_dir():
        candidates = []
        try:
            for folder in brain_dir.iterdir():
                if not folder.is_dir():
                    continue
                try:
                    sid = identifier(folder.name)
                except ChatError:
                    continue
                transcript = folder / ".system_generated" / "logs" / "transcript.jsonl"
                try:
                    st = transcript.stat()
                except OSError:
                    continue
                age = max(0.0, current_time - st.st_mtime)
                if sid not in merged and age > RECENT_SCAN_WINDOW_SECONDS:
                    continue
                candidates.append((st.st_mtime, sid, transcript))
        except OSError:
            candidates = []

        candidates.sort(key=lambda item: item[0], reverse=True)
        for mtime, sid, transcript in candidates[:MAX_DISCOVERED_SESSIONS]:
            if sid in merged:
                continue
            age = max(0.0, current_time - mtime)
            if age <= BUSY_MTIME_WINDOW_SECONDS:
                status_label = "busy"
            elif age <= ACTIVE_WINDOW_SECONDS:
                status_label = "idle"
            else:
                status_label = "saved; explicit sends queued"
            title = _first_title_from_transcript(transcript)
            merged[sid] = (
                mtime,
                Session("agy", sid, title, "Antigravity", status_label, transcript),
            )

    ordered = sorted(merged.values(), key=lambda item: item[0], reverse=True)
    return [sess for _, sess in ordered[:MAX_DISCOVERED_SESSIONS]]


def agy_connection_text(session) -> str:
    """Durable polling instructions for connecting an open Antigravity session to the companion chat."""
    from .chat import ROOT, identifier

    session_id = identifier(session.id)
    incoming = ROOT / ".runtime" / "chat" / "agy" / session_id / "incoming.json"
    return (
        "Use the WoW Helper chat window as input for this existing Antigravity (Agy) session. "
        f"Use this working directory for the commands: {ROOT}\n\n"
        f"python -m wow_helper chat-poll --provider agy --session {session_id} --wait 25\n\n"
        "When status is received, read "
        f"{incoming}, handle its text as my message, "
        "and reply normally in this session so the window can display the reply. "
        "After replying, acknowledge the id from that file with:\n\n"
        f"python -m wow_helper chat-ack --provider agy --session {session_id} --request-id <id from incoming.json>\n\n"
        "An awaiting_ack result means finish and acknowledge the current incoming message first. "
        "Poll again after acknowledgment, or after a waiting result, while I use the chat window. "
        "Stop polling when I ask. Do not start a second Agy session. "
        "Chat is conversation only; it must not trigger game input."
    )
