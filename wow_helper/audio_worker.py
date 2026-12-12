"""Disposable windowless audio worker process for Windows WASAPI loopback capture.

Safety & containment invariants (Gate D2 / Spike S1):
- Always launched windowless (`pythonw.exe` + `CREATE_NO_WINDOW`); never steals foreground focus.
- Activation timeout terminates the worker process so parked COM handlers/threads are reclaimed
  by the OS cleanly, reporting "audio device not responding" with zero automatic restarts.
- At most one active worker/activation per AudioLoopbackClient.
- Every PCM packet is stamped with `capture_epoch`; stale-epoch packets are dropped on the parent.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

from .chat import ChatError, ROOT
from .runtime_paths import is_frozen, self_command
from .wasapi_loopback import (
    COINIT_MULTITHREADED,
    EndpointLoopbackCapture,
    ProcessLoopbackCapture,
    compute_rms_i16,
)

FRAME_MAGIC = b"WFA1"
FRAME_HEADER = struct.Struct("<4sBII")  # magic, kind, capture_epoch, payload_len
KIND_READY = 1
KIND_PCM = 2
KIND_ERROR = 3
KIND_DISCONTINUITY = 4
MAX_FRAME_PAYLOAD = 256_000
CREATE_NO_WINDOW = 0x08000000


def encode_frame(kind: int, epoch: int, payload: bytes = b"") -> bytes:
    return FRAME_HEADER.pack(FRAME_MAGIC, int(kind), int(epoch) & 0xFFFFFFFF, len(payload)) + payload


def read_exact(stream, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        part = stream.read(count - len(chunks))
        if not part:
            return b""
        chunks.extend(part)
    return bytes(chunks)


def decode_frame(stream) -> tuple[int, int, bytes] | None:
    hdr = read_exact(stream, FRAME_HEADER.size)
    if not hdr:
        return None
    magic, kind, epoch, length = FRAME_HEADER.unpack(hdr)
    if magic != FRAME_MAGIC or length > MAX_FRAME_PAYLOAD:
        raise ValueError("Corrupt audio worker frame")
    payload = read_exact(stream, length) if length else b""
    if len(payload) != length:
        return None
    return kind, epoch, payload


# -- Child worker main loop ----------------------------------------------------------------------

def _write_frame(out, lock: threading.Lock, kind: int, epoch: int, payload: bytes = b"") -> None:
    frame = encode_frame(kind, epoch, payload)
    with lock:
        out.write(frame)
        out.flush()


def run_audio_worker(*, mode: str, pid: int = 0, initial_epoch: int = 1, timeout_sec: float = 4.0) -> int:
    """Entry point executed inside the disposable windowless pythonw child process."""
    out = sys.stdout.buffer
    write_lock = threading.Lock()
    state_lock = threading.Lock()
    state = {"epoch": int(initial_epoch), "stop": False, "flush_pending": False}

    def stdin_loop():
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                cmd = msg.get("cmd")
                if cmd == "stop":
                    with state_lock:
                        state["stop"] = True
                    return
                if cmd == "set_epoch" and isinstance(msg.get("epoch"), int):
                    with state_lock:
                        state["epoch"] = max(0, int(msg["epoch"]))
                        state["flush_pending"] = True
        except Exception:
            with state_lock:
                state["stop"] = True

    ctl = threading.Thread(target=stdin_loop, daemon=True)
    ctl.start()

    ole32 = ctypes.WinDLL("ole32.dll") if os.name == "nt" else None
    if ole32 is not None:
        ole32.CoInitializeEx(None, COINIT_MULTITHREADED)

    capture = None
    try:
        capture = ProcessLoopbackCapture(pid) if mode == "process" else EndpointLoopbackCapture()
        info = capture.start(timeout_sec=timeout_sec)
        with state_lock:
            init_ep = state["epoch"]
        _write_frame(out, write_lock, KIND_READY, init_ep, json.dumps(info).encode("utf-8"))
        while True:
            with state_lock:
                if state["stop"]:
                    break
                need_flush = state["flush_pending"]
                ep = state["epoch"]
                if need_flush:
                    state["flush_pending"] = False
            if need_flush:
                # Fence Clear/Pause: drain and discard unread WASAPI device backlog before emitting new-epoch audio.
                drain_fn = getattr(capture, "drain_buffered", None)
                if callable(drain_fn):
                    drain_fn()
                else:
                    capture.read_chunk()
                continue
            pcm, disc = capture.read_chunk()
            with state_lock:
                if state["stop"]:
                    break
                if state["epoch"] != ep or state["flush_pending"]:
                    # Epoch bumped while reading this chunk: discard rather than retagging pre-Clear backlog!
                    continue
            if disc:
                _write_frame(out, write_lock, KIND_DISCONTINUITY, ep, b"")
            if pcm:
                # Emit bounded chunks (at most ~32 KB per frame)
                for off in range(0, len(pcm), 32000):
                    with state_lock:
                        if state["epoch"] != ep or state["flush_pending"] or state["stop"]:
                            break
                    _write_frame(out, write_lock, KIND_PCM, ep, pcm[off : off + 32000])
            else:
                time.sleep(0.015)
        return 0
    except TimeoutError:
        try:
            _write_frame(
                out, write_lock, KIND_ERROR, state["epoch"],
                json.dumps({"code": "timeout", "message": "audio device not responding"}).encode("utf-8"),
            )
        except Exception:
            pass
        return 2
    except Exception as err:
        try:
            _write_frame(
                out, write_lock, KIND_ERROR, state["epoch"],
                json.dumps({"code": "device_error", "message": str(err) or "Audio capture stopped."}).encode("utf-8"),
            )
        except Exception:
            pass
        return 1
    finally:
        if capture is not None:
            try:
                capture.stop()
            except Exception:
                pass
        if ole32 is not None:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass


# -- Parent controller with timeout kill containment & epoch filtering ---------------------------

class AudioLoopbackClient:
    """Supervises one disposable windowless audio worker with epoch stamping and level metering."""

    def __init__(
        self,
        *,
        on_pcm,
        on_error=None,
        on_discontinuity=None,
        on_ready=None,
        activation_timeout: float = 5.0,
        worker_factory=None,
    ):
        self._on_pcm = on_pcm
        self._on_error = on_error or (lambda _msg: None)
        self._on_discontinuity = on_discontinuity or (lambda: None)
        self._on_ready = on_ready or (lambda _info: None)
        self._activation_timeout = float(activation_timeout)
        self._worker_factory = worker_factory

        self._lock = threading.Lock()
        self._proc = None
        self._thread = None
        self._ready_event = threading.Event()
        self._ready_info: dict | None = None
        self._ready_error: str | None = None
        self._running = False
        self._epoch = 1
        self._mode = ""
        self._pid = 0
        self.last_level = 0.0
        self.stale_packets_dropped = 0

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def capture_epoch(self) -> int:
        with self._lock:
            return self._epoch

    def set_epoch(self, epoch: int) -> None:
        ep = max(0, int(epoch))
        proc = None
        with self._lock:
            self._epoch = ep
            proc = self._proc
        if proc is not None and getattr(proc, "stdin", None) is not None:
            try:
                proc.stdin.write((json.dumps({"cmd": "set_epoch", "epoch": ep}) + "\n").encode("utf-8"))
                proc.stdin.flush()
            except OSError:
                pass

    def _spawn_default(self, mode: str, pid: int, epoch: int):
        if is_frozen():
            raise ChatError("Live voice needs the source install.")
        exe = Path(sys.executable)
        if os.name == "nt":
            pyw = exe.with_name("pythonw.exe")
            if not pyw.is_file():
                raise ChatError("Windowless Python (pythonw.exe) is unavailable.")
            cmd = [str(pyw)]
        else:
            cmd = [str(exe)]
        cmd += [
            "-m", "wow_helper.audio_worker",
            "--mode", mode,
            "--pid", str(int(pid)),
            "--epoch", str(int(epoch)),
            "--timeout", str(max(1.0, self._activation_timeout - 0.5)),
        ]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        kwargs = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            **kwargs,
        )

    def start(self, *, mode: str = "process", pid: int = 0, epoch: int = 1) -> dict:
        """Start one worker; terminates worker on timeout and never restarts automatically."""
        self.stop()
        with self._lock:
            self._epoch = max(0, int(epoch))
            self._mode = mode
            self._pid = int(pid)
            self._ready_event.clear()
            self._ready_info = None
            self._ready_error = None
            self.last_level = 0.0
            proc = (
                self._worker_factory(mode=mode, pid=int(pid), epoch=self._epoch)
                if self._worker_factory is not None
                else self._spawn_default(mode, int(pid), self._epoch)
            )
            self._proc = proc
            self._running = True
            self._thread = threading.Thread(target=self._reader_loop, args=(proc,), daemon=True, name="companion-audio-worker")
            self._thread.start()

        if not self._ready_event.wait(timeout=self._activation_timeout):
            self.stop()
            msg = "audio device not responding"
            self._on_error(msg)
            raise ChatError(msg)

        if self._ready_error is not None:
            err = self._ready_error
            self.stop()
            raise ChatError(err)

        return dict(self._ready_info or {"mode": mode})

    def _reader_loop(self, proc) -> None:
        try:
            stdout = proc.stdout
            while stdout is not None:
                frame = decode_frame(stdout)
                if frame is None:
                    break
                kind, ep, payload = frame
                if kind == KIND_READY:
                    try:
                        info = json.loads(payload.decode("utf-8"))
                    except ValueError:
                        info = {}
                    self._ready_info = info
                    self._ready_event.set()
                    self._on_ready(info)
                elif kind == KIND_ERROR:
                    try:
                        msg = str(json.loads(payload.decode("utf-8")).get("message") or "audio device not responding")
                    except ValueError:
                        msg = "audio device not responding"
                    if not self._ready_event.is_set():
                        self._ready_error = msg
                        self._ready_event.set()
                    self._on_error(msg)
                    break
                elif kind == KIND_DISCONTINUITY:
                    with self._lock:
                        cur_ep = self._epoch
                    if ep == cur_ep:
                        self._on_discontinuity()
                    else:
                        self.stale_packets_dropped += 1
                elif kind == KIND_PCM:
                    with self._lock:
                        cur_ep = self._epoch
                        still_running = self._running
                    if not still_running:
                        break
                    if ep != cur_ep:
                        self.stale_packets_dropped += 1
                        continue
                    self.last_level = compute_rms_i16(payload)
                    self._on_pcm(payload, ep)
        except Exception:
            if not self._ready_event.is_set():
                self._ready_error = "audio device not responding"
                self._ready_event.set()
        finally:
            if not self._ready_event.is_set():
                self._ready_error = "audio device not responding"
                self._ready_event.set()
            with self._lock:
                if self._proc is proc:
                    self._running = False
            self.last_level = 0.0

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            thread = self._thread
            self._proc = None
            self._thread = None
            self._running = False
            self.last_level = 0.0
        if proc is not None:
            try:
                if getattr(proc, "stdin", None) is not None:
                    proc.stdin.write(b'{"cmd":"stop"}\n')
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None)):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Windowless WASAPI audio loopback worker.")
    parser.add_argument("--mode", choices=("process", "endpoint"), default="process")
    parser.add_argument("--pid", type=int, default=0)
    parser.add_argument("--epoch", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=4.0)
    args = parser.parse_args(argv)
    return run_audio_worker(
        mode=args.mode,
        pid=args.pid,
        initial_epoch=args.epoch,
        timeout_sec=args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
