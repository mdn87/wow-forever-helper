"""Local Whisper dictation with a reusable, cancellable worker and in-memory audio."""

import argparse
import array
import io
import json
import math
import multiprocessing
import os
from pathlib import Path
import struct
import sys
import threading
import time
import wave

from .chat import ChatError, MAX_MESSAGE

RATE = 16000
MAX_AUDIO = RATE * 2 * 30 + 1024
from .runtime_paths import runtime_root

MODEL_DIR = runtime_root() / 'voice-models' / 'small.en'
MODEL_REPO = 'Systran/faster-whisper-small.en'
MODEL_REVISION = 'd1d751a5f8271d482d14ca55d9e2deeebbae577f'

LIVE_MODEL_NAME = 'base.en'
LIVE_MODEL_DIR = runtime_root() / 'voice-models' / 'base.en'
LIVE_MODEL_REPO = 'Systran/faster-whisper-base.en'
LIVE_MODEL_REVISION = '3d3d5dee26484f91867d81cb899cfcf72b96be6c'

MODEL_FILES = ('config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt')

LIVE_WIRE_MAGIC = b'WFVL'
LIVE_MAX_SEGMENTS = 64
LIVE_MAX_SEGMENT_CHARS = 400
LIVE_NO_SPEECH_PROB_THRESHOLD = 0.6
LIVE_AVG_LOGPROB_THRESHOLD = -1.0
LIVE_ENERGY_FLOOR = 0.003


def worker_context():
    context = multiprocessing.get_context('spawn')
    if os.name == 'nt':
        # A headless python.exe parent can otherwise create a visible console
        # for each child. Explicitly select the GUI-subsystem interpreter.
        executable = Path(sys.executable).with_name('pythonw.exe')
        if not executable.is_file():
            raise ChatError('Windowless Python is unavailable. Repair the voice installation before retrying.')
        context.set_executable(str(executable))
    return context


def decode_wave(audio):
    try:
        if not isinstance(audio, bytes) or len(audio) > MAX_AUDIO:
            raise ValueError
        with wave.open(io.BytesIO(audio), 'rb') as stream:
            if (stream.getframerate() != RATE or stream.getnchannels() != 1
                    or stream.getsampwidth() != 2 or stream.getnframes() > RATE * 30):
                raise ValueError
            pcm = stream.readframes(stream.getnframes())
            if len(pcm) != stream.getnframes() * 2:
                raise ValueError
            return pcm
    except (ValueError, wave.Error, EOFError):
        raise ChatError('The recording is invalid or exceeds the 30-second limit. Your draft is unchanged.') from None


def load_model(model_dir):
    if not all((Path(model_dir) / name).is_file() for name in MODEL_FILES):
        raise ChatError('Local speech model is missing. Run python -m wow_helper.voice_transcription --download-model, then retry.')
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ChatError('Whisper voice dependencies are missing. Install the optional voice package, then restart the companion.') from None
    return WhisperModel(str(model_dir), device='cpu', compute_type='int8', cpu_threads=4,
                        num_workers=1, local_files_only=True)


def recognize(model, pcm):
    import numpy as np
    # Our recorder supplies known PCM; avoid a general media decoder and temporary files.
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.0
    segments, _ = model.transcribe(samples, language='en', beam_size=5, temperature=0,
                                   condition_on_previous_text=False, vad_filter=True)
    parts = []
    length = 0
    for segment in segments:
        text = segment.text.strip()
        length += len(text) + 1
        if length > MAX_MESSAGE + 1:
            raise ChatError('Local transcription was too long. Your draft is unchanged.')
        if text:
            parts.append(text)
    return ' '.join(parts)


def _pcm_rms_i16(pcm):
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    samples = array.array('h')
    samples.frombytes(pcm[: n * 2])
    total = 0.0
    for sample in samples:
        total += float(sample) * float(sample)
    return math.sqrt(total / n) / 32768.0


def filter_live_segments(segments, *, pcm_rms=1.0):
    """In-worker live-only hallucination filter (§2.3).

    Drops a segment only when BOTH `no_speech_prob >= 0.6` and `avg_logprob <= -1.0`,
    or when the chunk RMS energy is below `LIVE_ENERGY_FLOOR` (preserving genuine short
    utterances such as "Thank you"). Enforces ≤64 segments and ≤400 chars/segment.
    """
    if pcm_rms < LIVE_ENERGY_FLOOR:
        return []
    out = []
    for seg in segments:
        if len(out) >= LIVE_MAX_SEGMENTS:
            break
        if isinstance(seg, dict):
            text = str(seg.get('text') or '').strip()
            start = float(seg.get('start') or 0.0)
            end = float(seg.get('end') or start)
            nsp = float(seg.get('no_speech_prob') or 0.0)
            alp = float(seg.get('avg_logprob') or 0.0)
        else:
            text = str(getattr(seg, 'text', '') or '').strip()
            start = float(getattr(seg, 'start', 0.0) or 0.0)
            end = float(getattr(seg, 'end', start) or start)
            nsp = float(getattr(seg, 'no_speech_prob', 0.0) or 0.0)
            alp = float(getattr(seg, 'avg_logprob', 0.0) or 0.0)
        if not text:
            continue
        if nsp >= LIVE_NO_SPEECH_PROB_THRESHOLD and alp <= LIVE_AVG_LOGPROB_THRESHOLD:
            continue
        out.append({
            'start': round(max(0.0, start), 3),
            'end': round(max(start, end), 3),
            'text': text[:LIVE_MAX_SEGMENT_CHARS],
            'no_speech_prob': round(nsp, 4),
            'avg_logprob': round(alp, 4),
        })
    return out


def recognize_live(model, pcm):
    """Transcribe a live voice chunk into bounded, filtered timestamped segment records."""
    rms = _pcm_rms_i16(pcm)
    if rms < LIVE_ENERGY_FLOOR:
        return []
    import numpy as np
    samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.0
    segments, _ = model.transcribe(
        samples,
        language='en',
        beam_size=1,
        temperature=0,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    return filter_live_segments(segments, pcm_rms=rms)


def _unpack_worker_request(raw):
    """Parse either legacy raw WAV bytes (mode='dictation') or framed live request."""
    if isinstance(raw, bytes) and raw.startswith(LIVE_WIRE_MAGIC) and len(raw) >= 8:
        hdr_len = struct.unpack('<I', raw[4:8])[0]
        if hdr_len <= 1024 and len(raw) >= 8 + hdr_len:
            meta = json.loads(raw[8 : 8 + hdr_len].decode('utf-8'))
            mode = str(meta.get('mode') or 'dictation')
            return mode, raw[8 + hdr_len :]
    return 'dictation', raw


def _pack_live_request(audio_bytes):
    hdr = json.dumps({'mode': 'live'}).encode('utf-8')
    return LIVE_WIRE_MAGIC + struct.pack('<I', len(hdr)) + hdr + audio_bytes


def _serve(connection, model_dir):
    # The worker is offline. Only the separate, explicit model setup command downloads.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['TOKENIZERS_PARALLELISM'] = 'false'
    model = None
    try:
        while True:
            raw = connection.recv_bytes(MAX_AUDIO + 2048)
            try:
                mode, audio = _unpack_worker_request(raw)
                pcm = decode_wave(audio)
                if not pcm.strip(b'\0'):
                    result = {'segments': []} if mode == 'live' else {'text': ''}
                else:
                    if model is None:
                        model = load_model(model_dir)
                    if mode == 'live':
                        result = {'segments': recognize_live(model, pcm)}
                    else:
                        result = {'text': recognize(model, pcm)}
            except Exception as error:
                result = {'error': str(error) if isinstance(error, ChatError) else
                          'Local Whisper transcription failed. Your draft is unchanged; check the voice installation.'}
            connection.send_bytes(json.dumps(result, ensure_ascii=False).encode('utf-8'))
    except (EOFError, OSError):
        pass
    finally:
        connection.close()


class LocalWhisper:
    """One worker per enabled voice panel. Cancellation stops only our own process."""
    def __init__(self, model_dir=MODEL_DIR, *, timeout=90, worker=_serve):
        self.model_dir, self.timeout, self.worker = model_dir, timeout, worker
        self.process = self.connection = None
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.call_lock = threading.Lock()

    def _stop(self):
        with self.lock:
            if self.process is not None:
                if self.process.pid is not None:
                    if self.process.is_alive():
                        self.process.terminate()
                    self.process.join(timeout=1)
                self.process = None
            if self.connection is not None:
                self.connection.close()
                self.connection = None

    def _exchange(self, wire_payload, cancelled=None, *, max_reply_bytes=64_000):
        with self.call_lock:
            expired = threading.Event()
            timer = None
            def expire():
                expired.set()
                self._stop()
            try:
                with self.lock:
                    if self.closed.is_set() or (cancelled and cancelled.is_set()):
                        return None
                    if self.process is None:
                        context = worker_context()
                        self.connection, child = context.Pipe()
                        self.process = context.Process(target=self.worker, args=(child, self.model_dir), daemon=True)
                        try:
                            self.process.start()
                        finally:
                            child.close()
                    connection = self.connection
                # Do not hold the lifecycle lock during a pipe write: closing the
                # panel must be able to terminate a stalled reader immediately.
                timer = threading.Timer(self.timeout, expire)
                timer.daemon = True
                timer.start()
                connection.send_bytes(wire_payload)
                deadline = time.monotonic() + self.timeout
                while True:
                    if self.closed.is_set() or (cancelled and cancelled.is_set()):
                        self._stop(); return None
                    if connection.poll(.05):
                        result = json.loads(connection.recv_bytes(max_reply_bytes))
                        if self.closed.is_set() or (cancelled and cancelled.is_set()):
                            self._stop(); return None
                        if not isinstance(result, dict):
                            raise ValueError
                        if result.get('error'):
                            raise ChatError(str(result['error']))
                        return result
                    if time.monotonic() >= deadline:
                        raise ChatError('Local transcription timed out. Your draft is unchanged.')
            except (OSError, EOFError, ValueError, RuntimeError, ChatError) as error:
                self._stop()
                if self.closed.is_set() or (cancelled and cancelled.is_set()):
                    return None
                if expired.is_set():
                    raise ChatError('Local transcription timed out. Your draft is unchanged.') from None
                if isinstance(error, ChatError):
                    raise
                raise ChatError('Local transcription did not finish. Your draft is unchanged; try again.') from None
            finally:
                if timer:
                    timer.cancel()
                    timer.join(timeout=2)

    def transcribe(self, audio, cancelled=None):
        if self.closed.is_set() or (cancelled and cancelled.is_set()):
            return ''
        pcm = decode_wave(audio)
        if not pcm.strip(b'\0'):
            return ''
        result = self._exchange(audio, cancelled=cancelled, max_reply_bytes=32_000)
        if result is None:
            return ''
        text = result.get('text')
        if not isinstance(text, str) or len(text) > MAX_MESSAGE or '\0' in text:
            raise ChatError('Local transcription did not finish. Your draft is unchanged; try again.')
        return text.strip()

    def transcribe_live(self, audio, cancelled=None):
        """Transcribe a live voice chunk into bounded timestamped segments without altering dictation."""
        if self.closed.is_set() or (cancelled and cancelled.is_set()):
            return []
        pcm = decode_wave(audio)
        if not pcm.strip(b'\0'):
            return []
        result = self._exchange(_pack_live_request(audio), cancelled=cancelled, max_reply_bytes=64_000)
        if result is None:
            return []
        segs = result.get('segments')
        if not isinstance(segs, list):
            raise ChatError('Local transcription did not finish. Try again.')
        clean = []
        for seg in segs[:LIVE_MAX_SEGMENTS]:
            if not isinstance(seg, dict):
                continue
            txt = str(seg.get('text') or '').strip()
            if not txt or '\0' in txt:
                continue
            start = float(seg.get('start') or 0.0)
            end = float(seg.get('end') or start)
            clean.append({
                'start': max(0.0, start),
                'end': max(start, end),
                'text': txt[:LIVE_MAX_SEGMENT_CHARS],
                'no_speech_prob': float(seg.get('no_speech_prob') or 0.0),
                'avg_logprob': float(seg.get('avg_logprob') or 0.0),
            })
        return clean

    def close(self):
        self.closed.set()
        self._stop()


def live_model_ready(model_dir=LIVE_MODEL_DIR):
    """Return True when the local offline base.en live speech model files are present."""
    return all((Path(model_dir) / name).is_file() for name in MODEL_FILES)


def download_model(name='small.en'):
    model_name = str(name or 'small.en').strip().lower()
    if model_name == 'base.en':
        target_dir = LIVE_MODEL_DIR
        repo = LIVE_MODEL_REPO
        revision = LIVE_MODEL_REVISION
    else:
        target_dir = MODEL_DIR
        repo = MODEL_REPO
        revision = MODEL_REVISION
    root = target_dir.parent
    os.environ['HF_HOME'] = str(root / 'hub-cache')
    os.environ['HF_XET_CACHE'] = str(root / 'xet-cache')
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['HF_HUB_DISABLE_IMPLICIT_TOKEN'] = '1'
    os.environ['HF_HUB_DISABLE_PROGRESS_BARS'] = '1'
    from huggingface_hub import snapshot_download
    kwargs = {'local_dir': target_dir, 'allow_patterns': list(MODEL_FILES), 'token': False}
    if revision:
        kwargs['revision'] = revision
    snapshot_download(repo, **kwargs)


def main():
    parser = argparse.ArgumentParser(description='Set up the local English speech model.')
    parser.add_argument('--download-model', '--setup', dest='download_model', action='store_true', required=True)
    parser.add_argument('--model', choices=('small.en', 'base.en'), default='small.en')
    args = parser.parse_args()
    try:
        download_model(args.model)
    except Exception:
        print('Speech model setup failed. Check the voice dependencies and network connection, then retry.')
        return 1
    print(f'Local English speech model ({args.model}) is ready. Recorded audio is never uploaded.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
