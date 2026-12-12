"""Explicit local push-to-talk. No provider requests, game input, or audio files."""

import array
import io
import math
import os
import queue
import threading
import time
import wave

from .chat import ChatError
from .voice_transcription import LocalWhisper

MAX_SECONDS = 30
RATE = 16000


def _pcm_rms(data: bytes) -> float:
    n = len(data) // 2
    if n <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(data[: n * 2])
    total = 0.0
    for s in samples:
        total += float(s) * float(s)
    return min(1.0, math.sqrt(total / n) / 32768.0)


def list_input_devices(*, sd_module=None) -> list[dict]:
    """Return available audio input devices for the microphone selector without opening any stream.

    Always starts with `{"id": None, "index": None, "name": "System default microphone", "default": True}`.
    Prefers the default host API to avoid listing 3-4 duplicate entries per physical microphone,
    and skips virtual mapper aliases when real input devices are present.
    """
    entries = [{"id": None, "index": None, "name": "System default microphone", "default": True}]
    try:
        sd = sd_module
        if sd is None:
            import sounddevice as sd  # type: ignore[no-redef]
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = None
        try:
            default_dev = sd.default.device
            if isinstance(default_dev, int):
                default_in = default_dev
            elif default_dev is not None:
                # sounddevice.default.device is an _InputOutputPair (indexable, not list/tuple).
                default_in = int(default_dev[0])
            if isinstance(default_in, int) and default_in < 0:
                default_in = None
        except Exception:
            default_in = None
        preferred_hostapi = None
        if isinstance(default_in, int) and 0 <= default_in < len(devices):
            preferred_hostapi = devices[default_in].get("hostapi")

        def _supports_16k(idx: int) -> bool:
            check_fn = getattr(sd, "check_input_settings", None)
            if not callable(check_fn):
                return True
            try:
                check_fn(device=idx, samplerate=RATE, channels=1, dtype="int16")
                return True
            except Exception:
                return False

        def _collect(hostapi_filter):
            found = []
            seen_names: set[str] = set()
            for idx, dev in enumerate(devices):
                if not isinstance(dev, dict) or int(dev.get("max_input_channels") or 0) <= 0:
                    continue
                if hostapi_filter is not None and dev.get("hostapi") != hostapi_filter:
                    continue
                name = str(dev.get("name") or f"Input {idx}").strip()[:120]
                key = name.casefold()
                if key in ("microsoft sound mapper - input", "primary sound capture driver"):
                    continue
                if key in seen_names:
                    continue
                if not _supports_16k(idx):
                    continue
                seen_names.add(key)
                api_name = ""
                h_idx = dev.get("hostapi")
                if isinstance(h_idx, int) and 0 <= h_idx < len(hostapis):
                    api_name = str(hostapis[h_idx].get("name") or "").strip()
                found.append({
                    "id": idx,
                    "index": idx,
                    "name": name,
                    "hostapi": api_name,
                    "default": (idx == default_in),
                })
            return found

        collected = _collect(preferred_hostapi)
        if not collected and preferred_hostapi is not None:
            collected = _collect(None)
        default_entry = next((item for item in collected if item.get("default")), None)
        if default_entry is not None and default_entry.get("name"):
            resolved = str(default_entry["name"])
            entries[0]["name"] = f"System default ({resolved})"
            entries[0]["resolved_name"] = resolved
        entries.extend(collected)
    except Exception:
        pass
    return entries


class MicHub:
    """Single owner of the companion's `sd.RawInputStream`, shared by push-to-talk dictation and live voice.

    Safety invariants (§2.2a):
    - Dictation subscription retains audio STRICTLY between hold-start and release; idle samples are discarded
      immediately (tracked by `idle_samples_buffered` which stays 0 when not holding).
    - Live subscription receives audio ONLY while Local listening runs, and chunks overlapping a dictation
      hold are discarded from live delivery.
    - Changing microphone device closes and reopens the single stream once for both subscribers and cancels
      any active dictation hold ("Microphone changed — hold again.", no auto-retry).
    """

    def __init__(self, *, device=None, stream_factory=None):
        self._lock = threading.Lock()
        self._device = device
        self._stream_factory = stream_factory
        self._dictation_subscribed = False
        self._dictation_notify = None
        self._live_subscribed = False
        self._live_callback = None
        self._live_callback_takes_epoch = False
        self._live_notify = None
        self._live_epoch = 1
        self._segment = None
        self._ready = threading.Event()
        self._stop_stream = threading.Event()
        self._closed = False
        self._error: str | None = None
        self._thread: threading.Thread | None = None
        self._stream_gen = 0
        self.last_level = 0.0
        self.idle_samples_buffered = 0
        self.live_hold_overlaps_discarded = 0

    def set_live_epoch(self, epoch: int) -> None:
        """Atomically advance the epoch stamped on acquired live PCM packets (anti-resurrection fence)."""
        with self._lock:
            self._live_epoch = max(0, int(epoch))

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._error
    @property
    def device(self):
        with self._lock:
            return self._device

    def _start_stream_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stream_gen += 1
        gen = self._stream_gen
        device = self._device
        self._stop_stream = threading.Event()
        self._ready = threading.Event()
        self._error = None
        stop_ev = self._stop_stream
        ready_ev = self._ready
        self._thread = threading.Thread(
            target=self._run_stream,
            args=(gen, device, stop_ev, ready_ev),
            daemon=True,
            name="companion-mic-hub",
        )
        self._thread.start()

    def _stop_stream_locked(self) -> threading.Thread | None:
        self._stream_gen += 1
        self._stop_stream.set()
        if self._segment is not None:
            self._segment["stop"].set()
        thread = self._thread
        self._thread = None
        self.last_level = 0.0
        return thread

    def _notify_subscribers(self, event: str, detail: str) -> None:
        with self._lock:
            d_cb = self._dictation_notify if self._dictation_subscribed else None
            l_cb = self._live_notify if self._live_subscribed else None
        for cb in (d_cb, l_cb):
            if callable(cb):
                try:
                    cb(event, detail)
                except Exception:
                    pass

    def _run_stream(self, gen: int, device, stop_ev: threading.Event, ready_ev: threading.Event) -> None:
        try:
            if self._stream_factory is not None:
                ctx = self._stream_factory(
                    samplerate=RATE,
                    channels=1,
                    dtype="int16",
                    device=device,
                    callback=lambda data, frames, timing, status: self._receive(gen, data, frames, timing, status),
                )
            else:
                try:
                    import sounddevice as sd
                except ImportError:
                    raise ChatError(
                        "Voice dependencies are missing. Install the optional voice package, then reopen this panel."
                    ) from None
                kwargs = {"samplerate": RATE, "channels": 1, "dtype": "int16", "callback": lambda data, frames, timing, status: self._receive(gen, data, frames, timing, status)}
                if device is not None:
                    kwargs["device"] = device
                ctx = sd.RawInputStream(**kwargs)
            with ctx:
                ready_ev.set()
                if not stop_ev.is_set() and not self._closed:
                    self._notify_subscribers("ready", "")
                stop_ev.wait()
        except Exception as error:
            msg = (
                str(error) if isinstance(error, ChatError)
                else "Microphone unavailable. Check Windows input and microphone permissions."
            )
            with self._lock:
                if self._stream_gen == gen:
                    self._error = msg
            ready_ev.set()
            if not stop_ev.is_set() and not self._closed:
                self._notify_subscribers("device_error", msg)
        finally:
            with self._lock:
                if self._stream_gen == gen:
                    self.last_level = 0.0

    def _receive(self, gen: int, data, frames, timing, status) -> None:
        live_cb = None
        live_takes_epoch = False
        pcm_bytes = None
        acquired_epoch = 0
        with self._lock:
            if self._closed or self._stream_gen != gen:
                return
            segment = self._segment
            holding = segment is not None and not segment["stop"].is_set()
            if holding:
                if time.monotonic() >= segment["deadline"]:
                    segment["stop"].set()
                else:
                    if status:
                        segment["overflow"] = True
                    remaining = RATE * 2 * MAX_SECONDS - segment["size"]
                    chunk = bytes(data[:remaining])
                    segment["chunks"].append(chunk)
                    segment["size"] += len(chunk)
                    if len(data) >= remaining:
                        segment["stop"].set()
                # Live chunks overlapping a push-to-talk hold are discarded!
                if self._live_subscribed:
                    self.live_hold_overlaps_discarded += 1
                pcm_bytes = bytes(data)
            elif self._live_subscribed and callable(self._live_callback):
                pcm_bytes = bytes(data)
                live_cb = self._live_callback
                live_takes_epoch = self._live_callback_takes_epoch
                acquired_epoch = self._live_epoch
            else:
                # Dictation-only idle: retain ZERO samples!
                self.last_level = 0.0
                return

        if pcm_bytes is not None:
            self.last_level = _pcm_rms(pcm_bytes)
        if live_cb is not None and pcm_bytes:
            with self._lock:
                if self._closed or not self._live_subscribed or self._live_epoch != acquired_epoch:
                    return
            try:
                if live_takes_epoch:
                    live_cb(pcm_bytes, acquired_epoch)
                else:
                    live_cb(pcm_bytes)
            except Exception:
                pass

    def subscribe_dictation(self, notify=lambda *_: None) -> None:
        already_ready = False
        err = None
        with self._lock:
            if self._closed:
                return
            self._dictation_subscribed = True
            self._dictation_notify = notify
            if self._thread is not None and self._thread.is_alive() and self._ready.is_set():
                already_ready = True
                err = self._error
            else:
                self._start_stream_locked()
        if already_ready and callable(notify):
            notify("device_error" if err else "ready", err or "")

    def unsubscribe_dictation(self) -> None:
        thread = None
        with self._lock:
            self._dictation_subscribed = False
            self._dictation_notify = None
            if self._segment is not None:
                self._segment["stop"].set()
            if not self._live_subscribed:
                thread = self._stop_stream_locked()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def subscribe_live(self, on_pcm, *, notify=lambda *_: None, epoch: int | None = None) -> None:
        already_ready = False
        err = None
        takes_epoch = False
        if callable(on_pcm):
            try:
                import inspect
                params = list(inspect.signature(on_pcm).parameters.values())
                positional = [
                    p for p in params
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                has_varargs = any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params)
                takes_epoch = has_varargs or len(positional) >= 2
            except (TypeError, ValueError):
                takes_epoch = False
        with self._lock:
            if self._closed:
                return
            self._live_subscribed = True
            self._live_callback = on_pcm
            self._live_callback_takes_epoch = takes_epoch
            self._live_notify = notify
            if epoch is not None:
                self._live_epoch = max(0, int(epoch))
            if self._thread is not None and self._thread.is_alive() and self._ready.is_set():
                already_ready = True
                err = self._error
            else:
                self._start_stream_locked()
        if already_ready and callable(notify):
            notify("device_error" if err else "ready", err or "")

    def unsubscribe_live(self) -> None:
        thread = None
        with self._lock:
            self._live_subscribed = False
            self._live_callback = None
            self._live_notify = None
            if not self._dictation_subscribed:
                thread = self._stop_stream_locked()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def set_device(self, device) -> None:
        """Switch microphone device once for both subscribers, cancelling any active dictation hold."""
        old_thread = None
        reopen = False
        with self._lock:
            if device == self._device and self._thread is not None and self._thread.is_alive():
                return
            self._device = device
            if self._segment is not None:
                self._segment["device_changed"] = True
                self._segment["stop"].set()
            reopen = (self._dictation_subscribed or self._live_subscribed) and not self._closed
            old_thread = self._stop_stream_locked()
        if old_thread is not None and old_thread is not threading.current_thread():
            old_thread.join(timeout=1.0)
        if reopen:
            with self._lock:
                if (self._dictation_subscribed or self._live_subscribed) and not self._closed:
                    self._start_stream_locked()

    def capture_dictation(self, stop, listening) -> bytes:
        while True:
            with self._lock:
                ready_ev = self._ready
                closed = self._closed or not self._dictation_subscribed
            if closed or stop.is_set():
                return b""
            if ready_ev.wait(0.02):
                break
        with self._lock:
            if self._closed or not self._dictation_subscribed or stop.is_set():
                return b""
            if self._error:
                raise ChatError(self._error)
            segment = dict(
                stop=stop,
                deadline=time.monotonic() + MAX_SECONDS,
                chunks=[],
                size=0,
                overflow=False,
                device_changed=False,
            )
            self._segment = segment
        try:
            listening()
            stop.wait(MAX_SECONDS)
        finally:
            with self._lock:
                if self._segment is segment:
                    self._segment = None
        if self._closed:
            return b""
        if segment["device_changed"]:
            raise ChatError("Microphone changed — hold again.")
        if segment["overflow"]:
            raise ChatError("Audio was interrupted. Your draft is unchanged; try another recording.")
        if segment["size"] < RATE // 2:
            return b""
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(RATE)
            audio.writeframes(b"".join(segment["chunks"]))
        return output.getvalue()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._dictation_subscribed = False
            self._dictation_notify = None
            self._live_subscribed = False
            self._live_callback = None
            self._live_notify = None
            thread = self._stop_stream_locked()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)


class Microphone:
    """Keep one input stream open; retain samples only inside an explicit hold."""
    def __init__(self, notify=lambda *_: None):
        self.notify = notify
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.error = None
        self.segment = None
        self.thread = threading.Thread(target=self._run, daemon=True, name='companion-microphone')
        self.thread.start()

    def _run(self):
        try:
            try:
                import sounddevice as sd
            except ImportError:
                raise ChatError('Voice dependencies are missing. Install the optional voice package, then reopen this panel.') from None
            with sd.RawInputStream(samplerate=RATE, channels=1, dtype='int16', callback=self._receive):
                self.ready.set()
                if not self.closed.is_set():
                    self.notify('ready', '')
                self.closed.wait()
        except Exception as error:
            self.error = (str(error) if isinstance(error, ChatError) else
                          'Microphone unavailable. Check Windows input and microphone permissions.')
            self.ready.set()
            if not self.closed.is_set():
                self.notify('device_error', self.error)

    def _receive(self, data, frames, timing, status):
        with self.lock:
            segment = self.segment
            if segment is None or segment['stop'].is_set() or self.closed.is_set():
                return  # No idle audio retained, including during transcription.
            if time.monotonic() >= segment['deadline']:
                segment['stop'].set(); return
            if status:
                segment['overflow'] = True
            remaining = RATE * 2 * MAX_SECONDS - segment['size']
            chunk = bytes(data[:remaining])
            segment['chunks'].append(chunk)
            segment['size'] += len(chunk)
            if len(data) >= remaining:
                segment['stop'].set()

    def capture(self, stop, listening):
        while not self.ready.wait(.02):
            if stop.is_set() or self.closed.is_set():
                return b''
        if stop.is_set() or self.closed.is_set():
            return b''
        if self.error:
            raise ChatError(self.error)
        segment = dict(stop=stop, deadline=time.monotonic() + MAX_SECONDS, chunks=[], size=0, overflow=False)
        with self.lock:
            if self.closed.is_set() or stop.is_set():
                return b''
            self.segment = segment
        try:
            listening()
            stop.wait(MAX_SECONDS)
        finally:
            with self.lock:
                self.segment = None
        if self.closed.is_set():
            return b''
        if segment['overflow']:
            raise ChatError('Audio was interrupted. Your draft is unchanged; try another recording.')
        if segment['size'] < RATE // 2:
            return b''
        output = io.BytesIO()
        with wave.open(output, 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(RATE)
            audio.writeframes(b''.join(segment['chunks']))
        return output.getvalue()

    def close(self):
        self.closed.set()
        with self.lock:
            if self.segment:
                self.segment['stop'].set()
        self.thread.join(timeout=1)


class Dictation:
    def __init__(self, *, capture=None, transcribe=None, mic_hub=None, speech_service=None):
        self.events = queue.Queue()
        self.release = threading.Event()
        self.cancelled = threading.Event()
        self._speech_service = speech_service
        if transcribe is not None:
            self.recognizer = None
            self.transcribe = transcribe
        elif speech_service is not None:
            self.recognizer = None
            self.transcribe = lambda audio: speech_service.transcribe_dictation(audio, self.cancelled)
        else:
            self.recognizer = LocalWhisper()
            self.transcribe = lambda audio: self.recognizer.transcribe(audio, self.cancelled)
        self.busy = False
        self.thread = None
        self._mic_hub = mic_hub
        if capture is not None:
            self.microphone = None
            self.capture = capture
        elif mic_hub is not None:
            self.microphone = None
            mic_hub.subscribe_dictation(lambda *event: self.events.put(event))
            self.capture = mic_hub.capture_dictation
        else:
            self.microphone = Microphone(lambda *event: self.events.put(event))
            self.capture = self.microphone.capture

    def start(self):
        if self.busy or self.cancelled.is_set():
            return False
        self.busy = True
        self.release.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name='companion-dictation')
        self.thread.start()
        return True

    def _run(self):
        try:
            audio = self.capture(self.release, lambda: self.events.put(('listening', '')))
            if self.cancelled.is_set():
                return
            self.events.put(('transcribing', ''))
            text = self.transcribe(audio) if audio else ''
            if not self.cancelled.is_set():
                self.events.put(('text', text))
        except Exception as error:
            if not self.cancelled.is_set():
                message = str(error) if isinstance(error, ChatError) else 'Microphone unavailable. Check Windows input and microphone permissions.'
                self.events.put(('error', message))

    def stop(self):
        self.release.set()

    def poll(self):
        events = []
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return events
            if event[0] in ('text', 'error'):
                self.busy = False
            events.append(event)

    def close(self):
        self.cancelled.set(); self.release.set()
        if self._mic_hub is not None:
            self._mic_hub.unsubscribe_dictation()
        if self.microphone:
            self.microphone.close()
        if self.recognizer:
            self.recognizer.close()
        if self.thread:
            self.thread.join(timeout=1)


class PushToTalkKey:
    """Register unmodified keypad minus and observe only its held state; no hooks."""
    def __init__(self, *, api=None):
        self.api = api
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._listen, daemon=True, name='companion-voice-shortcut')
        self.thread.start()

    def _listen(self):
        if os.name != 'nt' and self.api is None:
            self.events.put('unavailable'); return
        from .window_access import WindowsAPI
        api = self.api if self.api is not None else WindowsAPI()
        registered = False
        held = False
        try:
            registered = api.register(0x6D, modifiers=0)  # VK_SUBTRACT, distinct from row minus.
            self.events.put('ready' if registered else 'unavailable')
            while registered and not self.stop.wait(.02):
                pressed = api.poll_hotkey()
                down = api.key_down(0x6D)
                if pressed and down and not held:
                    held = True; self.events.put('press')
                elif pressed and not down:
                    self.events.put('tap')
                if held and not down:
                    held = False; self.events.put('release')
        except Exception:
            self.events.put('unavailable')
        finally:
            if registered:
                api.unregister()
            if held:
                self.events.put('release')

    def poll(self):
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except queue.Empty:
                return items

    def close(self):
        self.stop.set(); self.thread.join(timeout=1)
