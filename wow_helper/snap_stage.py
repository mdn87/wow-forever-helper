"""Phase 1 snap staging, mask-before-write capture, lease ownership, and trusted turn origins.

Safety invariants (Gate D1):
- Privacy masks are flattened before the first byte is written to disk.
- Every staged file and turn-workspace derivative lives in ignored local storage,
  is deleted when its last lease ends, and is swept on startup.
- Pixel eligibility comes only from a trusted TurnOrigin set by the gesture handler;
  omitting an origin defaults to attachments_allowed=False.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import uuid

from .chat import ChatError
from .screen_capture import (
    _normalize_masks,
    _save,
    apply_privacy_masks,
    capture_masked_jpeg,
)

ORIGIN_COMPOSER = "composer_send"
ORIGIN_RETRY = "retry"
ORIGIN_ANSWER60 = "answer60"
ORIGIN_QUICK_TAKE = "quick_take"
ORIGIN_HANDSFREE = "handsfree"
ORIGIN_CARD_ANSWER = "card_answer"
ORIGIN_STARTER = "starter"
ORIGIN_QUICK_ACTION = "quick_action"
ORIGIN_LOCAL = "local"

VALID_ORIGINS = frozenset({
    ORIGIN_COMPOSER,
    ORIGIN_RETRY,
    ORIGIN_ANSWER60,
    ORIGIN_QUICK_TAKE,
    ORIGIN_HANDSFREE,
    ORIGIN_CARD_ANSWER,
    ORIGIN_STARTER,
    ORIGIN_QUICK_ACTION,
    ORIGIN_LOCAL,
})

PIXEL_ALLOWED_ORIGINS = frozenset({
    ORIGIN_COMPOSER,
    ORIGIN_RETRY,
    ORIGIN_ANSWER60,
    ORIGIN_QUICK_TAKE,
})

STAGE_MAX_AGE_SEC = 120.0
SNAP_DIR_NAME = "chat-snaps"
WORKSPACE_SNAP_DIR_NAME = "_snap_stage"
WORKSPACE_SNAP_PREFIX = "snap-turn-"
_OWNED_WORKSPACE_SNAP_RE = re.compile(r"^snap-turn-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.(?:jpg|tmp)$", re.IGNORECASE)
_OWNED_CHAT_SNAP_RE = re.compile(r"^snap-[0-9a-f]{32}\.(?:jpg|tmp)$", re.IGNORECASE)


def origin_allows_pixels(origin: str | None) -> bool:
    """Return True only for explicitly trusted gesture origins."""
    return isinstance(origin, str) and origin in PIXEL_ALLOWED_ORIGINS


def mask_signature(masks) -> str:
    """Deterministic digest of normalized privacy mask rectangles."""
    canonical = json.dumps(_normalize_masks(masks), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _safe_unlink(path: Path | None) -> None:
    if path is None:
        return
    try:
        p = Path(path)
        if p.exists():
            p.unlink()
    except OSError:
        pass


@dataclass(frozen=True)
class DestinationSnapshot:
    """Immutable snapshot of every receiving outbound tier when a snap or turn was prepared."""

    access_mode: str
    provider: str
    model: str
    base_url: str
    vision_model: str
    scout_model: str
    simple_mode: bool
    simple_thinking: str
    label: str
    vision_label: str
    researcher_label: str = ""
    protocol: str = ""
    kickoff_model: str = ""
    credential_generation: int = 0

    def identity(self) -> tuple:
        return (
            self.access_mode,
            self.provider,
            self.protocol,
            self.model,
            self.base_url,
            self.vision_model,
            self.scout_model,
            self.kickoff_model,
            self.simple_mode,
            self.simple_thinking,
            self.credential_generation,
        )

    def matches(self, other: DestinationSnapshot | None) -> bool:
        return isinstance(other, DestinationSnapshot) and self.identity() == other.identity()


@dataclass
class SnapFile:
    """One privacy-masked frame file owned by SnapStage until its last lease ends."""

    path: Path
    generation: int
    captured_at: float
    mask_signature: str
    destination: DestinationSnapshot
    session_id: str
    leases: int = 0
    retired: bool = False
    derivatives: list[Path] = field(default_factory=list)


class SnapLease:
    """Reference-counted reader lease keeping a SnapFile (and derivatives) alive until completion."""

    def __init__(self, stage: SnapStage, snap: SnapFile):
        self._stage = stage
        self.snap = snap
        self._released = False
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self.snap.path

    @property
    def released(self) -> bool:
        return self._released

    def register_derivative(self, path: Path | str) -> Path:
        p = Path(path)
        self._stage.add_derivative(self.snap, p)
        return p

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._stage.release_lease(self.snap)


class SnapStage:
    """Thread-safe owner of at most one staged SnapFile plus active reader leases."""

    def __init__(self):
        self._lock = threading.Lock()
        self._current: SnapFile | None = None
        self._leased: set[int] = set()
        self._leased_snaps: dict[int, SnapFile] = {}
        self._generation = 0
        self._closed = False

    def active_paths(self) -> set[Path]:
        """Return all staged or actively leased snap & derivative paths so sweep never unlinks live leases."""
        paths: set[Path] = set()
        with self._lock:
            snaps = list(self._leased_snaps.values())
            if self._current is not None:
                snaps.append(self._current)
            for snap in snaps:
                paths.add(snap.path.resolve())
                for deriv in snap.derivatives:
                    paths.add(deriv.resolve())
        return paths

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    def current(self) -> SnapFile | None:
        with self._lock:
            return self._current

    def bump_generation(self) -> int:
        with self._lock:
            self._generation += 1
            return self._generation

    def _delete_snap_files(self, snap: SnapFile) -> None:
        _safe_unlink(snap.path)
        for deriv in list(snap.derivatives):
            _safe_unlink(deriv)
        snap.derivatives.clear()

    def stage(
        self,
        path: Path,
        *,
        captured_at: float,
        mask_sig: str,
        destination: DestinationSnapshot,
        session_id: str,
        expected_generation: int | None = None,
    ) -> SnapFile | None:
        """Install a newly captured masked file as current; returns None (and deletes) if stale or closed."""
        to_delete: list[SnapFile] = []
        with self._lock:
            if self._closed or (expected_generation is not None and expected_generation != self._generation):
                _safe_unlink(path)
                return None
            if self._current is not None:
                prev = self._current
                prev.retired = True
                self._current = None
                if prev.leases <= 0:
                    to_delete.append(prev)
            self._generation += 1
            snap = SnapFile(
                path=Path(path),
                generation=self._generation,
                captured_at=float(captured_at),
                mask_signature=mask_sig,
                destination=destination,
                session_id=session_id,
            )
            self._current = snap
        for old in to_delete:
            self._delete_snap_files(old)
        return snap

    def acquire_current(self) -> SnapLease | None:
        with self._lock:
            if self._closed or self._current is None:
                return None
            self._current.leases += 1
            self._leased_snaps[id(self._current)] = self._current
            return SnapLease(self, self._current)

    def acquire_ephemeral(self, snap: SnapFile) -> SnapLease:
        """Register a one-shot non-staged frame as retired with one lease so release deletes it."""
        with self._lock:
            snap.retired = True
            snap.leases = 1
            self._leased_snaps[id(snap)] = snap
            return SnapLease(self, snap)

    def add_derivative(self, snap: SnapFile, path: Path) -> None:
        with self._lock:
            if path not in snap.derivatives:
                snap.derivatives.append(path)

    def retire_current(self, *, only_generation: int | None = None) -> bool:
        """Retire the current staged snap; delete immediately if no active leases hold it."""
        to_delete: SnapFile | None = None
        with self._lock:
            cur = self._current
            if cur is None:
                return False
            if only_generation is not None and cur.generation != only_generation:
                return False
            cur.retired = True
            self._current = None
            self._generation += 1
            if cur.leases <= 0:
                to_delete = cur
        if to_delete is not None:
            self._delete_snap_files(to_delete)
        return True

    def invalidate_if_stale(
        self,
        *,
        mask_sig: str | None = None,
        destination: DestinationSnapshot | None = None,
        session_id: str | None = None,
    ) -> str | None:
        """Retire the staged snap when masks, destination, or session changed; return notice reason or None."""
        to_delete: SnapFile | None = None
        reason: str | None = None
        with self._lock:
            cur = self._current
            if cur is None:
                return None
            if session_id is not None and cur.session_id != session_id:
                reason = "Session changed — staged screenshot cleared."
            elif mask_sig is not None and cur.mask_signature != mask_sig:
                reason = "Masks changed — snap again."
            elif destination is not None and not cur.destination.matches(destination):
                reason = "Destination changed — snap again."
            if reason is None:
                return None
            cur.retired = True
            self._current = None
            self._generation += 1
            if cur.leases <= 0:
                to_delete = cur
        if to_delete is not None:
            self._delete_snap_files(to_delete)
        return reason

    def release_lease(self, snap: SnapFile) -> None:
        should_delete = False
        with self._lock:
            snap.leases = max(0, snap.leases - 1)
            if snap.leases <= 0:
                self._leased_snaps.pop(id(snap), None)
            if snap.retired and snap.leases <= 0:
                should_delete = True
        if should_delete:
            self._delete_snap_files(snap)

    def close(self) -> None:
        to_delete: SnapFile | None = None
        with self._lock:
            self._closed = True
            self._generation += 1
            cur = self._current
            if cur is not None:
                cur.retired = True
                self._current = None
                if cur.leases <= 0:
                    to_delete = cur
        if to_delete is not None:
            self._delete_snap_files(to_delete)


@dataclass(frozen=True)
class FailedTurn:
    """Bounded retry metadata; holds no pixels, paths, spoken text, or provider error bodies."""

    text: str
    origin: str
    had_image: bool
    destination: DestinationSnapshot
    session_id: str
    voice_card_id: str | None = None
    answer_60s: bool = False
    typed_question: str = ""


@dataclass
class TurnTicket:
    """Single-turn reservation claimed before any capture or dispatch begins."""

    ticket_id: str
    origin: str
    attachments_allowed: bool
    session_id: str
    destination: DestinationSnapshot
    mask_signature: str
    draft_revision: int | None
    snap_generation: int
    edition: str = ""
    reserved_at: float = 0.0
    voice_generations: tuple[int, int, int] = (0, 0, 0)
    voice_sensitive: bool = False
    released: bool = False


def capture_masked_frame(
    flavor: str,
    masks,
    dest_dir: Path,
    *,
    capture_fn=None,
    clock=time.time,
    destination: DestinationSnapshot,
    session_id: str,
    generation: int = 0,
    runner=None,
) -> SnapFile:
    """Capture one fresh game-window frame with privacy masks applied before the first write."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    sig = mask_signature(masks)
    if capture_fn is not None:
        raw_img = capture_fn(flavor)
        masked = apply_privacy_masks(raw_img, masks)
        out_path = dest / f"snap-{uuid.uuid4().hex}.jpg"
        try:
            _save(masked, out_path, fmt="JPEG")
        except Exception as err:
            _safe_unlink(out_path)
            if isinstance(err, ChatError):
                raise
            raise ChatError("Could not save masked screenshot locally.") from None
    else:
        out_path = capture_masked_jpeg(dest, flavor, masks, runner=runner)
    return SnapFile(
        path=out_path,
        generation=generation,
        captured_at=float(clock()),
        mask_signature=sig,
        destination=destination,
        session_id=session_id,
    )


def _is_owned_workspace_snap(name: str) -> bool:
    return bool(_OWNED_WORKSPACE_SNAP_RE.fullmatch(str(name or "")))


def sweep_abandoned_snaps(
    session_root: Path,
    workspace_dir: Path | None = None,
    *,
    active_paths: set[Path] | None = None,
) -> int:
    """Remove leftover owned snap files from ignored companion storage without touching user files or active leases."""
    removed = 0
    protected = {Path(p).resolve() for p in (active_paths or ())}
    root = Path(session_root)
    if root.is_dir():
        for snap_dir in root.glob(f"*/{SNAP_DIR_NAME}"):
            if not snap_dir.is_dir():
                continue
            for item in snap_dir.iterdir():
                if not item.is_file():
                    continue
                if item.resolve() in protected:
                    continue
                if item.name.startswith("snap-") or item.suffix == ".tmp":
                    try:
                        item.unlink()
                        removed += 1
                    except OSError:
                        pass
    # Only sweep companion-owned private staging directories (and strictly UUID-owned filenames if workspace_dir given).
    private_dirs = [root / "_runs", root / "_runs" / WORKSPACE_SNAP_DIR_NAME]
    for wdir in private_dirs:
        if not wdir.is_dir():
            continue
        for item in wdir.iterdir():
            if not item.is_file() or item.resolve() in protected:
                continue
            if _is_owned_workspace_snap(item.name):
                try:
                    item.unlink()
                    removed += 1
                except OSError:
                    pass
    if workspace_dir is not None:
        wdir = Path(workspace_dir)
        if wdir.is_dir():
            for item in wdir.iterdir():
                if not item.is_file() or item.resolve() in protected:
                    continue
                if _is_owned_workspace_snap(item.name):
                    try:
                        item.unlink()
                        removed += 1
                    except OSError:
                        pass
    return removed
