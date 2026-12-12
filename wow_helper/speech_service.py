"""Shared local offline SpeechService owning one persistent LocalWhisper child (§2.3).

Design invariants:
- Single persistent offline `LocalWhisper` child using in-memory WAV-over-pipe (zero audio files on disk).
- Priority queue: dictation = 0 (preempts queued live chunks), live = 1.
- Bounded live backlog: max 30s of queued PCM (~960 KB) per live stream; overflow drops the oldest
  queued job for that stream at enqueue and invokes `on_drop`. Dequeue also drops live jobs >30s old.
- Per-subscriber cancellation: cancelling live discards its queued jobs/results without killing the child;
  dictation cancel preserves existing LocalWhisper cancellation behavior.
- PCM bytes are cleared/freed immediately after recognition or drop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import heapq
import io
import threading
import time
import wave

from .chat import ChatError
from .voice_transcription import LIVE_MODEL_DIR, MODEL_DIR, LocalWhisper, RATE, live_model_ready

PRIORITY_DICTATION = 0
PRIORITY_LIVE = 1
MAX_LIVE_QUEUE_BYTES_PER_STREAM = RATE * 2 * 30  # 30s @ 16 kHz mono int16 (~960 KB)
MAX_LIVE_JOB_AGE_SEC = 30.0


def pcm_to_wav_bytes(pcm_i16: bytes, *, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm_i16)
    return buf.getvalue()


@dataclass(order=True)
class _SpeechJob:
    priority: int
    seq: int
    kind: str = field(compare=False)
    stream: str = field(compare=False)
    wav_bytes: bytes | None = field(compare=False)
    pcm_bytes_len: int = field(compare=False)
    enqueued_at: float = field(compare=False)
    capture_start: float = field(compare=False, default=0.0)
    capture_end: float = field(compare=False, default=0.0)
    voice_generation: int = field(compare=False, default=0)
    capture_epoch: int = field(compare=False, default=0)
    cancelled: threading.Event | None = field(compare=False, default=None)
    done_event: threading.Event | None = field(compare=False, default=None)
    result_box: dict = field(compare=False, default_factory=dict)
    on_result: object = field(compare=False, default=None)
    on_error: object = field(compare=False, default=None)
    on_drop: object = field(compare=False, default=None)


class SpeechService:
    """Thread-safe shared priority transcription queue for dictation and live voice."""

    def __init__(
        self,
        *,
        recognizer=None,
        model_dir=None,
        clock=time.monotonic,
        max_live_bytes_per_stream: int = MAX_LIVE_QUEUE_BYTES_PER_STREAM,
        max_live_age_sec: float = MAX_LIVE_JOB_AGE_SEC,
    ):
        if model_dir is None:
            # Prefer base.en (Spike S2 live model) when installed, else preserve prior small.en dictation installs.
            resolved_dir = LIVE_MODEL_DIR if live_model_ready(LIVE_MODEL_DIR) else (
                MODEL_DIR if live_model_ready(MODEL_DIR) else LIVE_MODEL_DIR
            )
        else:
            resolved_dir = model_dir
        self._model_dir = resolved_dir
        self._recognizer = recognizer if recognizer is not None else LocalWhisper(model_dir=resolved_dir)
        self._owns_recognizer = recognizer is None
        self._clock = clock
        self._max_live_bytes = int(max_live_bytes_per_stream)
        self._max_live_age = float(max_live_age_sec)

        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._heap: list[_SpeechJob] = []
        self._seq = 0
        self._closed = False
        self._live_min_generation = 0
        self._live_min_epoch = 0
        self._stream_queued_bytes: dict[str, int] = {}
        self.dropped_overflow = 0
        self.dropped_stale = 0
        self.discarded_post_cancel = 0

        self._worker = threading.Thread(target=self._run, daemon=True, name="companion-speech-service")
        self._worker.start()

    def ensure_live_model(self, model_dir=LIVE_MODEL_DIR) -> None:
        """Switch an owned recognizer from a legacy small.en dictation install to base.en once base.en is present."""
        if not self._owns_recognizer:
            return
        with self._cv:
            if self._model_dir == model_dir:
                return
            old = self._recognizer
            self._model_dir = model_dir
            self._recognizer = LocalWhisper(model_dir=model_dir)
        try:
            old.close()
        except Exception:
            pass

    def queued_live_bytes(self, stream: str) -> int:
        with self._lock:
            return int(self._stream_queued_bytes.get(stream, 0))

    def transcribe_dictation(self, wav_bytes: bytes, cancelled: threading.Event | None = None) -> str:
        """Blocking high-priority (priority=0) dictation transcription preserving existing contract."""
        if not wav_bytes:
            return ""
        if cancelled is not None and cancelled.is_set():
            return ""
        done = threading.Event()
        with self._cv:
            if self._closed:
                return ""
            self._seq += 1
            job = _SpeechJob(
                priority=PRIORITY_DICTATION,
                seq=self._seq,
                kind="dictation",
                stream="dictation",
                wav_bytes=wav_bytes,
                pcm_bytes_len=len(wav_bytes),
                enqueued_at=float(self._clock()),
                cancelled=cancelled,
                done_event=done,
            )
            heapq.heappush(self._heap, job)
            self._cv.notify()

        while not done.wait(timeout=0.05):
            if cancelled is not None and cancelled.is_set():
                # Cancel queued job if it hasn't started yet; if in-flight, LocalWhisper checks `cancelled`.
                with self._cv:
                    if job in self._heap:
                        self._heap.remove(job)
                        heapq.heapify(self._heap)
                        job.wav_bytes = None
                        done.set()
                return ""
            if self._closed:
                return ""
        if "error" in job.result_box:
            raise job.result_box["error"]
        return str(job.result_box.get("text") or "")

    def submit_live(
        self,
        *,
        stream: str,
        pcm_i16: bytes,
        capture_start: float,
        capture_end: float,
        voice_generation: int,
        capture_epoch: int,
        on_result,
        on_error=None,
        on_drop=None,
    ) -> bool:
        """Enqueue a live utterance (priority=1), dropping oldest queued chunk on overflow."""
        if not pcm_i16:
            return False
        pcm_len = len(pcm_i16)
        wav_bytes = pcm_to_wav_bytes(pcm_i16)
        dropped_callbacks = []
        with self._cv:
            if self._closed:
                return False
            if voice_generation < self._live_min_generation or capture_epoch < self._live_min_epoch:
                self.discarded_post_cancel += 1
                return False
            cur_bytes = self._stream_queued_bytes.get(stream, 0)
            while cur_bytes + pcm_len > self._max_live_bytes:
                # Find oldest queued live job for this stream and evict it at enqueue time.
                candidates = [j for j in self._heap if j.kind == "live" and j.stream == stream]
                if not candidates:
                    break
                oldest = min(candidates, key=lambda j: j.seq)
                self._heap.remove(oldest)
                heapq.heapify(self._heap)
                cur_bytes = max(0, cur_bytes - oldest.pcm_bytes_len)
                self._stream_queued_bytes[stream] = cur_bytes
                oldest.wav_bytes = None
                self.dropped_overflow += 1
                if callable(oldest.on_drop):
                    dropped_callbacks.append((oldest.on_drop, stream, "queue_overflow", oldest.voice_generation))
            if pcm_len > self._max_live_bytes:
                self.dropped_overflow += 1
                if callable(on_drop):
                    dropped_callbacks.append((on_drop, stream, "queue_overflow", voice_generation))
                return False
            self._seq += 1
            job = _SpeechJob(
                priority=PRIORITY_LIVE,
                seq=self._seq,
                kind="live",
                stream=stream,
                wav_bytes=wav_bytes,
                pcm_bytes_len=pcm_len,
                enqueued_at=float(self._clock()),
                capture_start=float(capture_start),
                capture_end=float(capture_end),
                voice_generation=int(voice_generation),
                capture_epoch=int(capture_epoch),
                on_result=on_result,
                on_error=on_error,
                on_drop=on_drop,
            )
            heapq.heappush(self._heap, job)
            self._stream_queued_bytes[stream] = cur_bytes + pcm_len
            self._cv.notify()

        for cb, st, reason, gen in dropped_callbacks:
            try:
                cb(st, reason, gen)
            except Exception:
                pass
        return True

    def cancel_live(self, *, min_generation: int | None = None, min_epoch: int | None = None) -> int:
        """Discard queued live jobs & suppress stale live results WITHOUT killing the Whisper child."""
        removed = 0
        with self._cv:
            if min_generation is not None:
                self._live_min_generation = max(self._live_min_generation, int(min_generation))
            if min_epoch is not None:
                self._live_min_epoch = max(self._live_min_epoch, int(min_epoch))
            kept = []
            for job in self._heap:
                if job.kind == "live":
                    stale = (
                        (min_generation is None and min_epoch is None)
                        or job.voice_generation < self._live_min_generation
                        or job.capture_epoch < self._live_min_epoch
                    )
                    if stale:
                        job.wav_bytes = None
                        self._stream_queued_bytes[job.stream] = max(
                            0, self._stream_queued_bytes.get(job.stream, 0) - job.pcm_bytes_len
                        )
                        removed += 1
                        continue
                kept.append(job)
            if removed:
                self._heap = kept
                heapq.heapify(self._heap)
        return removed

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._heap and not self._closed:
                    self._cv.wait(timeout=0.2)
                if self._closed:
                    # Drain and free any pending jobs cleanly.
                    for leftover in self._heap:
                        leftover.wav_bytes = None
                        if leftover.done_event is not None:
                            leftover.done_event.set()
                    self._heap.clear()
                    self._stream_queued_bytes.clear()
                    return
                job = heapq.heappop(self._heap)
                if job.kind == "live":
                    self._stream_queued_bytes[job.stream] = max(
                        0, self._stream_queued_bytes.get(job.stream, 0) - job.pcm_bytes_len
                    )
                min_gen = self._live_min_generation
                min_ep = self._live_min_epoch

            wav_data = job.wav_bytes
            job.wav_bytes = None  # Free reference immediately once dequeued!
            if not wav_data:
                if job.done_event is not None:
                    job.done_event.set()
                continue

            if job.kind == "dictation":
                try:
                    text = self._recognizer.transcribe(wav_data, job.cancelled)
                    job.result_box["text"] = text
                except Exception as err:
                    job.result_box["error"] = err
                finally:
                    del wav_data
                    if job.done_event is not None:
                        job.done_event.set()
                continue

            # Live job checks: generation/epoch & 30s dequeue staleness
            if job.voice_generation < min_gen or job.capture_epoch < min_ep:
                del wav_data
                with self._lock:
                    self.discarded_post_cancel += 1
                continue
            age = float(self._clock()) - job.enqueued_at
            if age > self._max_live_age:
                del wav_data
                with self._lock:
                    self.dropped_stale += 1
                if callable(job.on_drop):
                    try:
                        job.on_drop(job.stream, "stale_dequeue", job.voice_generation)
                    except Exception:
                        pass
                continue

            try:
                segments = self._recognizer.transcribe_live(wav_data, None)
            except Exception as err:
                del wav_data
                if callable(job.on_error):
                    try:
                        job.on_error(job.stream, str(err) if isinstance(err, ChatError) else "Local speech transcription failed.", job.voice_generation)
                    except Exception:
                        pass
                continue
            del wav_data

            # Re-verify generation/epoch AFTER transcription finishes (never resurrect post-Clear!).
            with self._lock:
                still_valid = (
                    not self._closed
                    and job.voice_generation >= self._live_min_generation
                    and job.capture_epoch >= self._live_min_epoch
                )
                if not still_valid:
                    self.discarded_post_cancel += 1
            if not still_valid:
                continue
            if callable(job.on_result):
                try:
                    job.on_result(
                        stream=job.stream,
                        segments=segments,
                        capture_start=job.capture_start,
                        capture_end=job.capture_end,
                        voice_generation=job.voice_generation,
                        capture_epoch=job.capture_epoch,
                    )
                except Exception:
                    pass

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self._cv.notify_all()
        if self._owns_recognizer:
            try:
                self._recognizer.close()
            except Exception:
                pass
        if self._worker.is_alive() and self._worker is not threading.current_thread():
            self._worker.join(timeout=2.0)
