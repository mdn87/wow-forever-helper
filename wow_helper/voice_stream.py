"""Local live voice VAD, anti-resurrection capture_epoch, and RAM-only VoiceTranscriptStore (§2.2, §2.4).

Safety invariants (Gate D2):
- Zero disk persistence: VoiceTranscriptStore lives strictly in RAM and vanishes on Clear, session switch, or close.
- `capture_epoch` bumps atomically with `voice_generation` on Clear, Stop, Pause, and session switch,
  resetting pre-roll, open utterance, hangover, and residual bytes so pre-Clear audio can NEVER resurrect.
- Each utterance binds its generation & epoch from its FIRST VAD speech frame.
- 60-second slices select segments individually by absolute segment midpoint so a 12s utterance
  straddling the 60s boundary contributes only the segments inside `[now - 60, now]`.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import threading
import time

from .wasapi_loopback import TARGET_RATE, compute_rms_i16

FRAME_MS = 30
FRAME_SAMPLES = (TARGET_RATE * FRAME_MS) // 1000  # 480 samples
FRAME_BYTES = FRAME_SAMPLES * 2  # 960 bytes
PREROLL_FRAMES = 10  # 300 ms
HANGOVER_FRAMES = 23  # ~700 ms
MIN_UTTERANCE_FRAMES = 12  # ~0.35 s
MAX_UTTERANCE_FRAMES = 400  # 12.0 s

STORE_MAX_AGE_SEC = 900.0  # 15 min
STORE_MAX_LINES = 120
STORE_MAX_CHARS = 24_000
PASSIVE_WINDOW_SEC = 300.0  # 5 min
PASSIVE_MAX_CHARS = 1_800
ANSWER60_WINDOW_SEC = 60.0
ANSWER60_MAX_CHARS = 2_400


@dataclass(frozen=True)
class CompletedUtterance:
    """One VAD-bounded speech chunk ready for SpeechService."""

    speaker: str
    pcm_i16: bytes
    capture_start: float
    capture_end: float
    voice_generation: int
    capture_epoch: int


@dataclass(frozen=True)
class VoiceSegment:
    """One timestamped transcript line held strictly in RAM."""

    seq_id: int
    speaker: str  # "You" | "Partner" | "System"
    start: float
    end: float
    text: str
    voice_generation: int
    is_gap: bool = False

    @property
    def midpoint(self) -> float:
        return (self.start + self.end) * 0.5

    def format_line(self) -> str:
        if self.is_gap:
            return f"[{self.text}]"
        return f"[{self.speaker}] {self.text}"


class UtteranceVAD:
    """30 ms energy VAD with 300 ms pre-roll, adaptive noise floor, 700 ms hangover, and capture_epoch."""

    def __init__(
        self,
        speaker: str,
        *,
        clock=time.time,
        min_threshold: float = 0.015,
        floor_multiplier: float = 3.0,
        preroll_frames: int = PREROLL_FRAMES,
        hangover_frames: int = HANGOVER_FRAMES,
        min_frames: int = MIN_UTTERANCE_FRAMES,
        max_frames: int = MAX_UTTERANCE_FRAMES,
    ):
        self.speaker = str(speaker)
        self._clock = clock
        self._min_threshold = float(min_threshold)
        self._floor_multiplier = float(floor_multiplier)
        self._preroll_limit = int(preroll_frames)
        self._hangover_limit = int(hangover_frames)
        self._min_frames = int(min_frames)
        self._max_frames = int(max_frames)

        self._lock = threading.Lock()
        self._epoch = 1
        self._generation = 1
        self._residual = bytearray()
        self._preroll: deque[tuple[bytes, float]] = deque(maxlen=self._preroll_limit)
        self._active_frames: list[bytes] = []
        self._active_start: float = 0.0
        self._active_generation: int = 1
        self._active_epoch: int = 1
        self._speech_frames: int = 0
        self._silence_run: int = 0
        self._noise_floor: float = 0.004
        self.last_rms: float = 0.0

    def reset(self, *, capture_epoch: int, voice_generation: int) -> None:
        """Atomically reset VAD buffers and bind new capture_epoch + voice_generation."""
        with self._lock:
            self._epoch = int(capture_epoch)
            self._generation = int(voice_generation)
            self._residual.clear()
            self._preroll.clear()
            self._active_frames.clear()
            self._active_start = 0.0
            self._speech_frames = 0
            self._silence_run = 0
            self.last_rms = 0.0

    def feed(
        self,
        pcm_i16: bytes,
        *,
        packet_epoch: int | None = None,
        now: float | None = None,
        suppress_bleed: bool = False,
    ) -> list[CompletedUtterance]:
        """Consume 16 kHz mono int16 PCM and return any newly finalized utterances."""
        if not pcm_i16:
            return []
        completed: list[CompletedUtterance] = []
        frame_sec = FRAME_MS / 1000.0
        t_end = float(self._clock() if now is None else now)

        with self._lock:
            if packet_epoch is not None and int(packet_epoch) != self._epoch:
                return []
            self._residual.extend(pcm_i16)
            total_frames = len(self._residual) // FRAME_BYTES
            if total_frames <= 0:
                return []
            # Timestamp each frame back from t_end so capture_start/capture_end are monotonic and accurate.
            first_frame_t = t_end - (total_frames * frame_sec)
            for idx in range(total_frames):
                frame = bytes(self._residual[idx * FRAME_BYTES : (idx + 1) * FRAME_BYTES])
                frame_t = first_frame_t + idx * frame_sec
                rms = compute_rms_i16(frame)
                self.last_rms = rms
                threshold = max(self._min_threshold, self._noise_floor * self._floor_multiplier)
                is_speech = (not suppress_bleed) and (rms >= threshold)

                if not self._active_frames:
                    if is_speech:
                        # Start new utterance; acquire generation & epoch from its FIRST speech frame!
                        self._active_generation = self._generation
                        self._active_epoch = self._epoch
                        if self._preroll:
                            self._active_start = self._preroll[0][1]
                            self._active_frames.extend(f for f, _ in self._preroll)
                            self._preroll.clear()
                        else:
                            self._active_start = frame_t
                        self._active_frames.append(frame)
                        self._speech_frames = 1
                        self._silence_run = 0
                    else:
                        # Update adaptive noise floor slowly during non-speech frames.
                        self._noise_floor = 0.95 * self._noise_floor + 0.05 * min(rms, 0.05)
                        self._preroll.append((frame, frame_t))
                else:
                    self._active_frames.append(frame)
                    if is_speech:
                        self._speech_frames += 1
                        self._silence_run = 0
                    else:
                        self._silence_run += 1

                    hit_max = len(self._active_frames) >= self._max_frames
                    hit_hangover = self._silence_run >= self._hangover_limit
                    if hit_max or hit_hangover:
                        if self._speech_frames >= self._min_frames:
                            completed.append(
                                CompletedUtterance(
                                    speaker=self.speaker,
                                    pcm_i16=b"".join(self._active_frames),
                                    capture_start=self._active_start,
                                    capture_end=frame_t + frame_sec,
                                    voice_generation=self._active_generation,
                                    capture_epoch=self._active_epoch,
                                )
                            )
                        self._active_frames.clear()
                        self._speech_frames = 0
                        self._silence_run = 0
                        self._preroll.clear()

            del self._residual[: total_frames * FRAME_BYTES]
        return completed

    def flush(self, *, now: float | None = None) -> CompletedUtterance | None:
        """Finalize an open utterance if it already met the minimum speech duration."""
        t_end = float(self._clock() if now is None else now)
        with self._lock:
            if self._active_frames and self._speech_frames >= self._min_frames:
                utt = CompletedUtterance(
                    speaker=self.speaker,
                    pcm_i16=b"".join(self._active_frames),
                    capture_start=self._active_start,
                    capture_end=t_end,
                    voice_generation=self._active_generation,
                    capture_epoch=self._active_epoch,
                )
                self._active_frames.clear()
                self._speech_frames = 0
                self._silence_run = 0
                self._preroll.clear()
                return utt
            self._active_frames.clear()
            self._speech_frames = 0
            self._silence_run = 0
            self._preroll.clear()
            return None


class VoiceTranscriptStore:
    """RAM-only capture-time ordered transcript store with expiry at read time (§2.4)."""

    def __init__(
        self,
        *,
        clock=time.time,
        max_age_sec: float = STORE_MAX_AGE_SEC,
        max_lines: int = STORE_MAX_LINES,
        max_chars: int = STORE_MAX_CHARS,
    ):
        self._clock = clock
        self._max_age = float(max_age_sec)
        self._max_lines = int(max_lines)
        self._max_chars = int(max_chars)
        self._lock = threading.Lock()
        self._segments: list[VoiceSegment] = []
        self._seq = 0
        self._voice_generation = 1
        self._capture_epoch = 1

    @property
    def voice_generation(self) -> int:
        with self._lock:
            return self._voice_generation

    @property
    def capture_epoch(self) -> int:
        with self._lock:
            return self._capture_epoch

    def bump_generation_and_epoch(self, *, clear_entries: bool = False) -> tuple[int, int]:
        """Atomically bump voice_generation and capture_epoch; optionally wipe RAM entries."""
        with self._lock:
            self._voice_generation += 1
            self._capture_epoch += 1
            if clear_entries:
                self._segments.clear()
            return self._voice_generation, self._capture_epoch

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self._max_age
        if self._segments:
            self._segments = [s for s in self._segments if s.end >= cutoff]
        if len(self._segments) > self._max_lines:
            self._segments = self._segments[-self._max_lines :]
        total_chars = sum(len(s.format_line()) + 1 for s in self._segments)
        while self._segments and total_chars > self._max_chars:
            dropped = self._segments.pop(0)
            total_chars -= len(dropped.format_line()) + 1

    def add_segments(
        self,
        *,
        speaker: str,
        raw_segments: list[dict],
        capture_start: float,
        voice_generation: int,
        now: float | None = None,
    ) -> list[VoiceSegment]:
        """Insert timestamped segments from one recognized utterance; ignores stale generations."""
        cur_now = float(self._clock() if now is None else now)
        added: list[VoiceSegment] = []
        with self._lock:
            if int(voice_generation) != self._voice_generation:
                return []
            for seg in raw_segments or []:
                text = " ".join(str(seg.get("text") or "").split()).strip()
                if not text:
                    continue
                abs_start = float(capture_start) + float(seg.get("start") or 0.0)
                abs_end = float(capture_start) + float(seg.get("end") or float(seg.get("start") or 0.0))
                if abs_end < abs_start:
                    abs_end = abs_start
                self._seq += 1
                item = VoiceSegment(
                    seq_id=self._seq,
                    speaker=str(speaker),
                    start=abs_start,
                    end=abs_end,
                    text=text,
                    voice_generation=int(voice_generation),
                    is_gap=False,
                )
                self._segments.append(item)
                added.append(item)
            if added:
                self._segments.sort(key=lambda s: (s.start, s.seq_id))
            self._prune_locked(cur_now)
        return added

    def add_gap(self, message: str, *, voice_generation: int | None = None, now: float | None = None) -> VoiceSegment | None:
        cur_now = float(self._clock() if now is None else now)
        with self._lock:
            gen = self._voice_generation if voice_generation is None else int(voice_generation)
            if gen != self._voice_generation:
                return None
            self._seq += 1
            item = VoiceSegment(
                seq_id=self._seq,
                speaker="System",
                start=cur_now,
                end=cur_now,
                text=str(message or "audio gap").strip()[:160],
                voice_generation=gen,
                is_gap=True,
            )
            self._segments.append(item)
            self._segments.sort(key=lambda s: (s.start, s.seq_id))
            self._prune_locked(cur_now)
            return item

    def clear(self) -> tuple[int, int]:
        return self.bump_generation_and_epoch(clear_entries=True)

    def entries(self, *, now: float | None = None) -> list[VoiceSegment]:
        cur_now = float(self._clock() if now is None else now)
        with self._lock:
            self._prune_locked(cur_now)
            return list(self._segments)

    def count(self, *, now: float | None = None) -> int:
        return len(self.entries(now=now))

    def slice_window(
        self,
        start_at: float,
        end_at: float,
        *,
        max_chars: int = PASSIVE_MAX_CHARS,
        include_gaps: bool = True,
        now: float | None = None,
    ) -> list[VoiceSegment]:
        """Return segments whose midpoint falls in [start_at, end_at], trimmed to newest max_chars."""
        cur_now = float(self._clock() if now is None else now)
        with self._lock:
            self._prune_locked(cur_now)
            matched = [
                s for s in self._segments
                if (include_gaps or not s.is_gap) and (start_at <= s.midpoint <= end_at)
            ]
        if not matched:
            return []
        # Keep the newest segments that fit within max_chars.
        selected: list[VoiceSegment] = []
        used = 0
        for seg in reversed(matched):
            line_len = len(seg.format_line()) + 1
            if selected and used + line_len > max_chars:
                break
            if not selected and line_len > max_chars:
                # Truncate single overly long segment safely
                trunc_text = seg.text[: max(20, max_chars - len(seg.speaker) - 5)]
                selected.append(
                    VoiceSegment(
                        seq_id=seg.seq_id,
                        speaker=seg.speaker,
                        start=seg.start,
                        end=seg.end,
                        text=trunc_text,
                        voice_generation=seg.voice_generation,
                        is_gap=seg.is_gap,
                    )
                )
                break
            selected.append(seg)
            used += line_len
        selected.reverse()
        return selected

    def format_window(
        self,
        start_at: float,
        end_at: float,
        *,
        max_chars: int = PASSIVE_MAX_CHARS,
        include_gaps: bool = True,
        now: float | None = None,
    ) -> str:
        segs = self.slice_window(
            start_at, end_at, max_chars=max_chars, include_gaps=include_gaps, now=now,
        )
        return "\n".join(s.format_line() for s in segs)

    def passive_text(self, *, now: float | None = None, window_sec: float = PASSIVE_WINDOW_SEC, max_chars: int = PASSIVE_MAX_CHARS) -> str:
        cur_now = float(self._clock() if now is None else now)
        return self.format_window(cur_now - window_sec, cur_now, max_chars=max_chars, now=cur_now)

    def answer_60s_text(self, *, now: float | None = None, window_sec: float = ANSWER60_WINDOW_SEC, max_chars: int = ANSWER60_MAX_CHARS) -> str:
        cur_now = float(self._clock() if now is None else now)
        return self.format_window(cur_now - window_sec, cur_now, max_chars=max_chars, now=cur_now)

    def delta_since(self, last_seq_id: int, *, now: float | None = None, max_chars: int = 1200) -> tuple[list[VoiceSegment], int]:
        cur_now = float(self._clock() if now is None else now)
        with self._lock:
            self._prune_locked(cur_now)
            newer = [s for s in self._segments if (not s.is_gap) and s.seq_id > last_seq_id]
        if not newer:
            return [], last_seq_id
        newest_id = newer[-1].seq_id
        selected: list[VoiceSegment] = []
        used = 0
        for seg in reversed(newer):
            ln = len(seg.format_line()) + 1
            if selected and used + ln > max_chars:
                break
            selected.append(seg)
            used += ln
        selected.reverse()
        return selected, newest_id
