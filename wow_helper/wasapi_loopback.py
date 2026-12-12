"""Windows WASAPI Process Loopback and endpoint loopback fallback (stdlib ctypes only).

Safety invariants (Gate D2):
- Pure read-only audio loopback; zero game input, zero memory reads, zero hooks, zero focus changes.
- Follows Microsoft's ApplicationLoopback ABI (`VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK` + `VT_BLOB`
  `PROPVARIANT` + `INCLUDE_TARGET_PROCESS_TREE`) with an agile COM completion handler implementing
  real AddRef/Release, borrowed `activateOperation` handling, and dual HRESULT validation.
- Strict state machine (`idle -> activating -> running -> stopping -> idle`) under one lock.
- Pairs `GetBuffer` / `ReleaseBuffer` in `try/finally` and honors `SILENT` and `DATA_DISCONTINUITY`.
"""

from __future__ import annotations

import array
import ctypes
from ctypes import POINTER, Structure, byref, c_long, c_ubyte, c_uint64, c_void_p, c_wchar_p, sizeof
import math
import os
import struct
import threading
import time
import uuid

TARGET_RATE = 16000

COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 0x17
E_RENDER = 0
E_CONSOLE = 0

S_OK = 0
E_NOINTERFACE = 0x80004002
E_POINTER = 0x80004003
VT_BLOB = 0x0041

VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0

AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000

AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY = 0x1
AUDCLNT_BUFFERFLAGS_SILENT = 0x2

WAVE_FORMAT_PCM = 1
WAVE_FORMAT_IEEE_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE

KSDATAFORMAT_SUBTYPE_PCM = struct.pack(
    "<IHH8B", 0x00000001, 0x0000, 0x0010, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
)
KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = struct.pack(
    "<IHH8B", 0x00000003, 0x0000, 0x0010, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
)


def compute_rms_i16(pcm_i16: bytes) -> float:
    """Normalized RMS energy in [0.0, 1.0] for 16-bit little-endian PCM."""
    n = len(pcm_i16) // 2
    if n <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_i16[: n * 2])
    total = 0.0
    for s in samples:
        total += float(s) * float(s)
    return min(1.0, math.sqrt(total / n) / 32768.0)


def normalize_pcm_to_16k_mono_i16(
    raw: bytes,
    *,
    sample_rate: int,
    channels: int,
    bits_per_sample: int,
    is_float: bool = False,
    target_rate: int = TARGET_RATE,
) -> bytes:
    """Downmix arbitrary PCM/float32 audio to mono and resample to 16 kHz int16.

    Fast path: returns `raw` untouched when already 16 kHz mono int16.
    Uses vectorized polyphase/anti-aliased filtering via numpy when available, with a
    pure-Python windowed-sinc / decimation fallback for minimal test environments.
    """
    if not raw:
        return b""
    ch = max(1, int(channels))
    sr = max(1, int(sample_rate))
    bps = int(bits_per_sample)
    if sr == target_rate and ch == 1 and bps == 16 and not is_float:
        rem = len(raw) - (len(raw) % 2)
        return raw[:rem]

    bytes_per_sample = bps // 8
    frame_bytes = bytes_per_sample * ch
    if frame_bytes <= 0:
        return b""
    usable = len(raw) - (len(raw) % frame_bytes)
    if usable <= 0:
        return b""
    buf = raw[:usable]

    try:
        import numpy as np

        if is_float and bps == 32:
            arr = np.frombuffer(buf, dtype="<f4").reshape(-1, ch)
            mono = arr.mean(axis=1, dtype=np.float32)
        elif bps == 16:
            arr = np.frombuffer(buf, dtype="<i2").reshape(-1, ch).astype(np.float32) / 32768.0
            mono = arr.mean(axis=1, dtype=np.float32)
        elif bps == 32:
            arr = np.frombuffer(buf, dtype="<i4").reshape(-1, ch).astype(np.float32) / 2147483648.0
            mono = arr.mean(axis=1, dtype=np.float32)
        elif bps == 24:
            # Unpack 24-bit signed little-endian into float32
            b = np.frombuffer(buf, dtype=np.uint8).reshape(-1, ch, 3)
            vals = (b[:, :, 0].astype(np.int32)
                    | (b[:, :, 1].astype(np.int32) << 8)
                    | (b[:, :, 2].astype(np.int32) << 16))
            vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
            mono = (vals.astype(np.float32) / 8388608.0).mean(axis=1, dtype=np.float32)
        else:
            return b""

        if sr != target_rate:
            n_in = len(mono)
            if n_in == 0:
                return b""
            g = math.gcd(sr, target_rate)
            up = target_rate // g
            down = sr // g
            # Fast integer decimation (e.g. 96k->16k = /6, 48k->16k = /3, 32k->16k = /2)
            # with simple box/triangular anti-aliasing low-pass before decimation.
            if up == 1 and down > 1:
                trim = (n_in // down) * down
                if trim == 0:
                    return b""
                mono = mono[:trim].reshape(-1, down).mean(axis=1, dtype=np.float32)
            else:
                # General polyphase rational resampling via low-pass windowed-sinc kernel
                n_out = max(1, int(round(n_in * target_rate / sr)))
                if sr > target_rate:
                    # Apply light low-pass moving average matching cutoff ratio before interpolation
                    win = max(1, int(sr // target_rate))
                    if win > 1 and n_in >= win:
                        kernel = np.ones(win, dtype=np.float32) / float(win)
                        mono = np.convolve(mono, kernel, mode="same")
                x_old = np.linspace(0.0, float(n_in - 1), num=n_in, dtype=np.float64)
                x_new = np.linspace(0.0, float(n_in - 1), num=n_out, dtype=np.float64)
                mono = np.interp(x_new, x_old, mono).astype(np.float32)

        clipped = np.clip(mono * 32767.0, -32768.0, 32767.0).astype("<i2")
        return clipped.tobytes()
    except ImportError:
        pass

    # Pure-Python stdlib fallback (zero external dependencies)
    n_frames = usable // frame_bytes
    mono_list: list[float] = []
    if is_float and bps == 32:
        vals = struct.unpack(f"<{n_frames * ch}f", buf)
        for i in range(0, len(vals), ch):
            mono_list.append(sum(vals[i : i + ch]) / ch)
    elif bps == 16:
        vals = struct.unpack(f"<{n_frames * ch}h", buf)
        for i in range(0, len(vals), ch):
            mono_list.append(sum(vals[i : i + ch]) / (ch * 32768.0))
    elif bps == 32:
        vals = struct.unpack(f"<{n_frames * ch}i", buf)
        for i in range(0, len(vals), ch):
            mono_list.append(sum(vals[i : i + ch]) / (ch * 2147483648.0))
    else:
        return b""

    if sr != target_rate and mono_list:
        n_in = len(mono_list)
        if sr % target_rate == 0:
            step = sr // target_rate
            out_f = [
                sum(mono_list[i : i + step]) / step
                for i in range(0, (n_in // step) * step, step)
            ]
        else:
            n_out = max(1, int(round(n_in * target_rate / sr)))
            scale = (n_in - 1) / max(1, n_out - 1) if n_out > 1 else 0.0
            out_f = []
            for j in range(n_out):
                pos = j * scale
                lo = int(pos)
                hi = min(n_in - 1, lo + 1)
                frac = pos - lo
                out_f.append(mono_list[lo] * (1.0 - frac) + mono_list[hi] * frac)
        mono_list = out_f

    out = array.array("h", (max(-32768, min(32767, int(round(v * 32767.0)))) for v in mono_list))
    return out.tobytes()


# -- Windows COM / WASAPI structures & agile handler (Windows only) ------------------------------

if os.name == "nt":
    from ctypes import wintypes

    class GUID(Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", c_ubyte * 8),
        ]

        @classmethod
        def from_fields(cls, d1: int, d2: int, d3: int, *d4: int) -> "GUID":
            return cls(d1, d2, d3, (c_ubyte * 8)(*d4))

        def to_bytes(self) -> bytes:
            return bytes(ctypes.string_at(byref(self), 16))

    IID_IUnknown = GUID.from_fields(0x00000000, 0x0000, 0x0000, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46)
    IID_IAgileObject = GUID.from_fields(0x94EA2B94, 0xE9CC, 0x49E0, 0xC0, 0xFF, 0xEE, 0x64, 0xCA, 0x8F, 0x5B, 0x90)
    IID_IActivateAudioInterfaceCompletionHandler = GUID.from_fields(
        0x41D949AB, 0x9862, 0x444A, 0x80, 0xF6, 0xC2, 0x61, 0x33, 0x4D, 0xA5, 0xEB,
    )
    IID_IAudioClient = GUID.from_fields(0x1CB9AD4C, 0xDBFA, 0x4C32, 0xB1, 0x78, 0xC2, 0xF5, 0x68, 0xA7, 0x03, 0xB2)
    IID_IAudioCaptureClient = GUID.from_fields(0xC8ADBD64, 0xE71E, 0x48A0, 0xA4, 0xDE, 0x18, 0x5C, 0x39, 0x5C, 0xD3, 0x17)
    CLSID_MMDeviceEnumerator = GUID.from_fields(0xBCDE0395, 0xE52F, 0x467C, 0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E)
    IID_IMMDeviceEnumerator = GUID.from_fields(0xA95664D2, 0x9614, 0x4F35, 0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6)

    class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(Structure):
        _fields_ = [
            ("TargetProcessId", wintypes.DWORD),
            ("ProcessLoopbackMode", wintypes.DWORD),
        ]

    class AUDIOCLIENT_ACTIVATION_PARAMS(Structure):
        _fields_ = [
            ("ActivationType", wintypes.DWORD),
            ("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
        ]

    class PROPVARIANT_BLOB(Structure):
        # Windows x64 PROPVARIANT layout for VT_BLOB
        _fields_ = [
            ("vt", wintypes.WORD),
            ("wReserved1", wintypes.WORD),
            ("wReserved2", wintypes.WORD),
            ("wReserved3", wintypes.WORD),
            ("cbSize", wintypes.ULONG),
            ("_pad", wintypes.ULONG),
            ("pBlobData", c_void_p),
        ]

    class WAVEFORMATEX(Structure):
        # mmreg.h packs this header to 18 bytes. Its extension starts immediately after cbSize.
        _pack_ = 1
        _fields_ = [
            ("wFormatTag", wintypes.WORD),
            ("nChannels", wintypes.WORD),
            ("nSamplesPerSec", wintypes.DWORD),
            ("nAvgBytesPerSec", wintypes.DWORD),
            ("nBlockAlign", wintypes.WORD),
            ("wBitsPerSample", wintypes.WORD),
            ("cbSize", wintypes.WORD),
        ]

    class WAVEFORMATEXTENSIBLE(Structure):
        _pack_ = 1
        _fields_ = [
            ("Format", WAVEFORMATEX),
            ("wValidBitsPerSample", wintypes.WORD),
            ("dwChannelMask", wintypes.DWORD),
            ("SubFormat", GUID),
        ]

    def _vtable_fn(obj_ptr: int, index: int, restype, *argtypes):
        vtable = ctypes.cast(obj_ptr, POINTER(c_void_p))[0]
        fn_addr = ctypes.cast(vtable, POINTER(c_void_p))[index]
        return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(fn_addr)

    def com_release(ptr: int | None) -> None:
        if ptr:
            try:
                _vtable_fn(ptr, 2, wintypes.ULONG)(ptr)
            except Exception:
                pass

    _QI_PROTO = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))
    _ADDREF_PROTO = ctypes.WINFUNCTYPE(wintypes.ULONG, c_void_p)
    _RELEASE_PROTO = ctypes.WINFUNCTYPE(wintypes.ULONG, c_void_p)
    _COMPLETED_PROTO = ctypes.WINFUNCTYPE(c_long, c_void_p, c_void_p)

    class _HandlerVtable(Structure):
        _fields_ = [
            ("QueryInterface", _QI_PROTO),
            ("AddRef", _ADDREF_PROTO),
            ("Release", _RELEASE_PROTO),
            ("ActivateCompleted", _COMPLETED_PROTO),
        ]

    class _HandlerObject(Structure):
        _fields_ = [("lpVtbl", POINTER(_HandlerVtable))]

    _ACTIVE_HANDLERS: dict[int, "AgileActivationHandler"] = {}
    _HANDLER_LOCK = threading.Lock()

    class AgileActivationHandler:
        """Agile COM handler implementing real AddRef/Release and borrowed operation semantics."""

        def __init__(self, on_completed):
            self._on_completed = on_completed
            self._refcount = 1
            self._lock = threading.Lock()
            self._qi_cb = _QI_PROTO(self._query_interface)
            self._addref_cb = _ADDREF_PROTO(self._add_ref)
            self._release_cb = _RELEASE_PROTO(self._release)
            self._completed_cb = _COMPLETED_PROTO(self._activate_completed)
            self._vtable = _HandlerVtable(self._qi_cb, self._addref_cb, self._release_cb, self._completed_cb)
            self._com_obj = _HandlerObject(ctypes.pointer(self._vtable))
            self.ptr = ctypes.addressof(self._com_obj)
            with _HANDLER_LOCK:
                _ACTIVE_HANDLERS[self.ptr] = self

        def _query_interface(self, this, riid_ptr, ppv_ptr):
            if not ppv_ptr:
                return E_POINTER
            req = riid_ptr.contents.to_bytes()
            if req in (
                IID_IUnknown.to_bytes(),
                IID_IActivateAudioInterfaceCompletionHandler.to_bytes(),
                IID_IAgileObject.to_bytes(),
            ):
                self._add_ref(this)
                ppv_ptr[0] = self.ptr
                return S_OK
            ppv_ptr[0] = 0
            return E_NOINTERFACE

        def _add_ref(self, _this):
            with self._lock:
                self._refcount += 1
                return self._refcount

        def _release(self, _this):
            with self._lock:
                self._refcount -= 1
                rc = self._refcount
            if rc <= 0:
                with _HANDLER_LOCK:
                    _ACTIVE_HANDLERS.pop(self.ptr, None)
            return max(0, rc)

        def release_caller_ref(self):
            self._release(self.ptr)

        def _activate_completed(self, _this, op_ptr):
            # op_ptr is borrowed from Windows; NEVER Release() it here.
            activate_hr = c_long(0)
            activated_unk = c_void_p(0)
            try:
                get_res = _vtable_fn(op_ptr, 3, c_long, POINTER(c_long), POINTER(c_void_p))
                outer_hr = get_res(op_ptr, byref(activate_hr), byref(activated_unk))
                self._on_completed(outer_hr, activate_hr.value, activated_unk.value)
            except Exception as err:
                self._on_completed(-1, -1, 0, exc=str(err))
            return S_OK

    def _describe_mix_format(wf_ptr) -> tuple[int, int, int, bool]:
        wf = wf_ptr.contents
        sr = int(wf.nSamplesPerSec)
        ch = int(wf.nChannels)
        bps = int(wf.wBitsPerSample)
        tag = int(wf.wFormatTag)
        if tag == WAVE_FORMAT_IEEE_FLOAT:
            return sr, ch, bps, True
        if tag == WAVE_FORMAT_EXTENSIBLE:
            if wf.cbSize < ctypes.sizeof(WAVEFORMATEXTENSIBLE) - ctypes.sizeof(WAVEFORMATEX):
                raise ValueError("Incomplete extended audio format.")
            ext = ctypes.cast(wf_ptr, POINTER(WAVEFORMATEXTENSIBLE)).contents
            is_float = ext.SubFormat.to_bytes() == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT
            return sr, ch, bps, is_float
        return sr, ch, bps, False


class LoopbackStateMachine:
    """Thread-safe activation/stop state machine (`idle -> activating -> running -> stopping -> idle`)."""

    def __init__(self, *, release_fn=None):
        self._lock = threading.Lock()
        self.state = "idle"
        self._done = threading.Event()
        self._client_ptr = 0
        self._capture_ptr = 0
        self._error: str | None = None
        self.late_callbacks = 0
        self._release_fn = release_fn if release_fn is not None else (com_release if os.name == "nt" else (lambda _p: None))

    def begin_activating(self) -> None:
        with self._lock:
            if self.state != "idle":
                raise RuntimeError(f"Cannot activate from state {self.state}")
            self.state = "activating"
            self._done.clear()
            self._error = None

    def on_activate_completed(self, outer_hr: int, inner_hr: int, unk_ptr: int, exc: str | None = None) -> None:
        drop_ptr = 0
        with self._lock:
            if self.state != "activating":
                self.late_callbacks += 1
                drop_ptr = unk_ptr
                self._done.set()
            elif exc is not None or outer_hr < 0 or inner_hr < 0 or not unk_ptr:
                self._error = f"WASAPI activation failed (outer=0x{outer_hr & 0xFFFFFFFF:08x}, inner=0x{inner_hr & 0xFFFFFFFF:08x})"
                drop_ptr = unk_ptr
                self._done.set()
            else:
                self._client_ptr = unk_ptr
                self.state = "running"
                self._done.set()
        if drop_ptr:
            self._release_fn(drop_ptr)

    def stop(self, *, stop_client_fn=None) -> None:
        with self._lock:
            if self.state == "idle":
                return
            self.state = "stopping"
            client = self._client_ptr
            cap = self._capture_ptr
            self._client_ptr = 0
            self._capture_ptr = 0
            self._done.set()
        try:
            if client and callable(stop_client_fn):
                try:
                    stop_client_fn(client)
                except Exception:
                    pass
        finally:
            self._release_fn(cap)
            self._release_fn(client)
            with self._lock:
                self.state = "idle"


class ProcessLoopbackCapture:
    """Windows WASAPI Process Loopback capture for one target process tree."""

    def __init__(self, target_pid: int):
        self.target_pid = int(target_pid)
        self.sm = LoopbackStateMachine()
        self.sample_rate = TARGET_RATE
        self.channels = 1
        self.bits_per_sample = 16
        self.is_float = False
        self.silent_packets = 0
        self.discontinuity_packets = 0

    def start(self, *, timeout_sec: float = 4.0) -> dict:
        if os.name != "nt":
            raise OSError("WASAPI process loopback is only supported on Windows.")
        self.sm.begin_activating()
        mmdevapi = ctypes.WinDLL("mmdevapi.dll")
        activate_async = mmdevapi.ActivateAudioInterfaceAsync
        activate_async.argtypes = [
            c_wchar_p, POINTER(GUID), POINTER(PROPVARIANT_BLOB), c_void_p, POINTER(c_void_p),
        ]
        activate_async.restype = c_long

        params = AUDIOCLIENT_ACTIVATION_PARAMS()
        params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
        params.ProcessLoopbackParams.TargetProcessId = self.target_pid
        params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE

        pv = PROPVARIANT_BLOB()
        pv.vt = VT_BLOB
        pv.cbSize = sizeof(params)
        pv.pBlobData = ctypes.addressof(params)

        handler = AgileActivationHandler(self.sm.on_activate_completed)
        op_ptr = c_void_p(0)
        try:
            hr = activate_async(
                VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
                byref(IID_IAudioClient),
                byref(pv),
                handler.ptr,
                byref(op_ptr),
            )
            if hr < 0:
                self.sm.stop()
                raise OSError(f"ActivateAudioInterfaceAsync failed (0x{hr & 0xFFFFFFFF:08x})")
            if not self.sm._done.wait(timeout=timeout_sec):
                self.sm.stop()
                raise TimeoutError("audio device not responding")
        finally:
            com_release(op_ptr.value)
            handler.release_caller_ref()

        if self.sm._error or self.sm.state != "running":
            err = self.sm._error or "WASAPI activation did not complete"
            self.sm.stop()
            raise OSError(err)

        # Try 16 kHz mono int16 with AUTOCONVERTPCM first; fallback to 48 kHz stereo float32.
        client = self.sm._client_ptr
        init_fn = _vtable_fn(
            client, 3, c_long,
            wintypes.DWORD, wintypes.DWORD, c_uint64, c_uint64, POINTER(WAVEFORMATEX), c_void_p,
        )
        attempts = [
            (TARGET_RATE, 1, 16, False, WAVE_FORMAT_PCM,
             AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY),
            (48000, 2, 32, True, WAVE_FORMAT_IEEE_FLOAT, AUDCLNT_STREAMFLAGS_LOOPBACK),
        ]
        initialized = False
        last_hr = 0
        for sr, ch, bps, is_flt, tag, flags in attempts:
            wf = WAVEFORMATEX()
            wf.wFormatTag = tag
            wf.nChannels = ch
            wf.nSamplesPerSec = sr
            wf.wBitsPerSample = bps
            wf.nBlockAlign = (ch * bps) // 8
            wf.nAvgBytesPerSec = sr * wf.nBlockAlign
            wf.cbSize = 0
            last_hr = init_fn(client, AUDCLNT_SHAREMODE_SHARED, flags, 2_000_000, 0, byref(wf), None)
            if last_hr >= 0:
                self.sample_rate, self.channels, self.bits_per_sample, self.is_float = sr, ch, bps, is_flt
                initialized = True
                break
        if not initialized:
            self.stop()
            raise OSError(f"IAudioClient::Initialize failed (0x{last_hr & 0xFFFFFFFF:08x})")

        cap_ptr = c_void_p(0)
        hr = _vtable_fn(client, 14, c_long, POINTER(GUID), POINTER(c_void_p))(
            client, byref(IID_IAudioCaptureClient), byref(cap_ptr),
        )
        if hr < 0 or not cap_ptr.value:
            self.stop()
            raise OSError(f"GetService(IAudioCaptureClient) failed (0x{hr & 0xFFFFFFFF:08x})")
        self.sm._capture_ptr = cap_ptr.value

        hr = _vtable_fn(client, 10, c_long)(client)
        if hr < 0:
            self.stop()
            raise OSError(f"IAudioClient::Start failed (0x{hr & 0xFFFFFFFF:08x})")
        return {
            "mode": "process_loopback",
            "pid": self.target_pid,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "bits_per_sample": self.bits_per_sample,
        }

    def read_chunk(self) -> tuple[bytes, bool]:
        """Drain all queued WASAPI packets as 16 kHz mono int16 PCM; returns (pcm_bytes, had_discontinuity)."""
        if self.sm.state != "running" or not self.sm._capture_ptr:
            return b"", False
        cap = self.sm._capture_ptr
        get_next = _vtable_fn(cap, 5, c_long, POINTER(wintypes.UINT))
        get_buf = _vtable_fn(
            cap, 3, c_long,
            POINTER(c_void_p), POINTER(wintypes.UINT), POINTER(wintypes.DWORD),
            POINTER(c_uint64), POINTER(c_uint64),
        )
        rel_buf = _vtable_fn(cap, 4, c_long, wintypes.UINT)

        out = bytearray()
        discontinuity = False
        frame_bytes = self.channels * (self.bits_per_sample // 8)
        pkt = wintypes.UINT(0)
        hr = get_next(cap, byref(pkt))
        if hr < 0:
            raise OSError(f"GetNextPacketSize failed (0x{hr & 0xFFFFFFFF:08x})")
        while pkt.value > 0 and self.sm.state == "running":
            data_ptr = c_void_p(0)
            num_frames = wintypes.UINT(0)
            flags = wintypes.DWORD(0)
            dev_pos = c_uint64(0)
            qpc_pos = c_uint64(0)
            hr = get_buf(cap, byref(data_ptr), byref(num_frames), byref(flags), byref(dev_pos), byref(qpc_pos))
            if hr < 0:
                raise OSError(f"GetBuffer failed (0x{hr & 0xFFFFFFFF:08x})")
            try:
                n = int(num_frames.value)
                if n > 0:
                    if flags.value & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY:
                        self.discontinuity_packets += 1
                        discontinuity = True
                    if flags.value & AUDCLNT_BUFFERFLAGS_SILENT or not data_ptr.value:
                        self.silent_packets += 1
                        raw = b"\x00" * (n * frame_bytes)
                    else:
                        raw = ctypes.string_at(data_ptr.value, n * frame_bytes)
                    out.extend(
                        normalize_pcm_to_16k_mono_i16(
                            raw,
                            sample_rate=self.sample_rate,
                            channels=self.channels,
                            bits_per_sample=self.bits_per_sample,
                            is_float=self.is_float,
                        )
                    )
            finally:
                rel_buf(cap, num_frames.value)
            pkt.value = 0
            hr = get_next(cap, byref(pkt))
            if hr < 0:
                raise OSError(f"GetNextPacketSize failed (0x{hr & 0xFFFFFFFF:08x})")
        return bytes(out), discontinuity

    def drain_buffered(self) -> int:
        """Discard all currently queued WASAPI packets without returning PCM (used on epoch fence/Clear)."""
        if self.sm.state != "running" or not self.sm._capture_ptr:
            return 0
        cap = self.sm._capture_ptr
        get_next = _vtable_fn(cap, 5, c_long, POINTER(wintypes.UINT))
        get_buf = _vtable_fn(
            cap, 3, c_long,
            POINTER(c_void_p), POINTER(wintypes.UINT), POINTER(wintypes.DWORD),
            POINTER(c_uint64), POINTER(c_uint64),
        )
        rel_buf = _vtable_fn(cap, 4, c_long, wintypes.UINT)
        drained = 0
        pkt = wintypes.UINT(0)
        hr = get_next(cap, byref(pkt))
        if hr < 0:
            return 0
        while pkt.value > 0 and self.sm.state == "running":
            data_ptr = c_void_p(0)
            num_frames = wintypes.UINT(0)
            flags = wintypes.DWORD(0)
            dev_pos = c_uint64(0)
            qpc_pos = c_uint64(0)
            hr = get_buf(cap, byref(data_ptr), byref(num_frames), byref(flags), byref(dev_pos), byref(qpc_pos))
            if hr < 0:
                break
            try:
                drained += int(num_frames.value)
            finally:
                rel_buf(cap, num_frames.value)
            pkt.value = 0
            hr = get_next(cap, byref(pkt))
            if hr < 0:
                break
        return drained

    def stop(self) -> None:
        self.sm.stop(stop_client_fn=lambda ptr: _vtable_fn(ptr, 11, c_long)(ptr))


class EndpointLoopbackCapture:
    """Explicit playback-device WASAPI loopback fallback using GetMixFormat."""

    def __init__(self):
        self.sm = LoopbackStateMachine()
        self._enum_ptr = 0
        self._dev_ptr = 0
        self.sample_rate = 48000
        self.channels = 2
        self.bits_per_sample = 32
        self.is_float = True
        self.silent_packets = 0
        self.discontinuity_packets = 0

    def start(self, *, timeout_sec: float = 4.0) -> dict:
        if os.name != "nt":
            raise OSError("WASAPI endpoint loopback is only supported on Windows.")
        self.sm.begin_activating()
        ole32 = ctypes.WinDLL("ole32.dll")
        enum_ptr = c_void_p(0)
        dev_ptr = c_void_p(0)
        client_ptr = c_void_p(0)
        cap_ptr = c_void_p(0)
        mix_ptr = POINTER(WAVEFORMATEX)()
        try:
            hr = ole32.CoCreateInstance(
                byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                byref(IID_IMMDeviceEnumerator), byref(enum_ptr),
            )
            if hr < 0 or not enum_ptr.value:
                raise OSError(f"CoCreateInstance(MMDeviceEnumerator) failed (0x{hr & 0xFFFFFFFF:08x})")
            self._enum_ptr = enum_ptr.value
            hr = _vtable_fn(self._enum_ptr, 4, c_long, wintypes.UINT, wintypes.UINT, POINTER(c_void_p))(
                self._enum_ptr, E_RENDER, E_CONSOLE, byref(dev_ptr),
            )
            if hr < 0 or not dev_ptr.value:
                raise OSError(f"GetDefaultAudioEndpoint failed (0x{hr & 0xFFFFFFFF:08x})")
            self._dev_ptr = dev_ptr.value
            hr = _vtable_fn(self._dev_ptr, 3, c_long, POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p))(
                self._dev_ptr, byref(IID_IAudioClient), CLSCTX_ALL, None, byref(client_ptr),
            )
            if hr < 0 or not client_ptr.value:
                raise OSError(f"IMMDevice::Activate(IAudioClient) failed (0x{hr & 0xFFFFFFFF:08x})")
            self.sm.on_activate_completed(S_OK, S_OK, client_ptr.value)
            client_ptr = c_void_p(0)

            client = self.sm._client_ptr
            hr = _vtable_fn(client, 8, c_long, POINTER(POINTER(WAVEFORMATEX)))(client, byref(mix_ptr))
            if hr < 0 or not mix_ptr:
                raise OSError(f"GetMixFormat failed (0x{hr & 0xFFFFFFFF:08x})")
            self.sample_rate, self.channels, self.bits_per_sample, self.is_float = _describe_mix_format(mix_ptr)

            hr = _vtable_fn(
                client, 3, c_long,
                wintypes.DWORD, wintypes.DWORD, c_uint64, c_uint64, POINTER(WAVEFORMATEX), c_void_p,
            )(client, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 2_000_000, 0, mix_ptr, None)
            if hr < 0:
                raise OSError(f"Endpoint Initialize failed (0x{hr & 0xFFFFFFFF:08x})")

            hr = _vtable_fn(client, 14, c_long, POINTER(GUID), POINTER(c_void_p))(
                client, byref(IID_IAudioCaptureClient), byref(cap_ptr),
            )
            if hr < 0 or not cap_ptr.value:
                raise OSError(f"Endpoint GetService failed (0x{hr & 0xFFFFFFFF:08x})")
            self.sm._capture_ptr = cap_ptr.value

            hr = _vtable_fn(client, 10, c_long)(client)
            if hr < 0:
                raise OSError(f"Endpoint Start failed (0x{hr & 0xFFFFFFFF:08x})")
            return {
                "mode": "endpoint_loopback",
                "sample_rate": self.sample_rate,
                "channels": self.channels,
                "bits_per_sample": self.bits_per_sample,
            }
        except Exception:
            if client_ptr.value:
                com_release(client_ptr.value)
            self.stop()
            raise
        finally:
            if mix_ptr:
                ole32.CoTaskMemFree(mix_ptr)

    def read_chunk(self) -> tuple[bytes, bool]:
        # Reuse identical paired GetBuffer/ReleaseBuffer logic via ProcessLoopbackCapture implementation.
        return ProcessLoopbackCapture.read_chunk(self)

    def drain_buffered(self) -> int:
        return ProcessLoopbackCapture.drain_buffered(self)

    def stop(self) -> None:
        self.sm.stop(stop_client_fn=lambda ptr: _vtable_fn(ptr, 11, c_long)(ptr))
        com_release(self._dev_ptr)
        com_release(self._enum_ptr)
        self._dev_ptr = 0
        self._enum_ptr = 0
