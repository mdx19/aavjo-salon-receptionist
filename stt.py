"""Optional speech adapters. They return text only, never a booking command."""
import io
import math
import os
import threading
import time
import wave
from functools import lru_cache

import httpx

LOCALES = {'gu': 'gu-IN', 'hi': 'hi-IN', 'en': 'en-IN'}
MAX_SECONDS = 15
MAX_BYTES = MAX_SECONDS * 16000 * 2 + 1024
SARVAM_URL = 'https://api.sarvam.ai/speech-to-text'
SARVAM_MODEL = 'saaras:v4'
LOCAL_REPO = 'rahulmandal11/bhashascribe-whisper-small-ct2'
LOCAL_REVISION = '955b9988c0bbfd743e2668b134502778c5364701'
LOCAL_GATE = threading.BoundedSemaphore(1)
SARVAM_GATE = threading.Lock()
_sarvam_seconds = 0


class SpeechError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def modes():
    enabled = {'browser'}
    requested = {value.strip() for value in os.getenv('SALON_SPEECH_MODES', '').split(',')}
    if 'local' in requested:
        enabled.add('local')
    if 'sarvam' in requested and os.getenv('SARVAM_API_KEY'):
        enabled.add('sarvam')
    return sorted(enabled)


def wav_seconds(audio: bytes):
    if len(audio) > MAX_BYTES:
        raise SpeechError('Audio exceeds the demo clip limit.', 413)
    try:
        with wave.open(io.BytesIO(audio)) as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                raise SpeechError('Expected 16 kHz, 16-bit mono WAV.')
            count = wav.getnframes()
            duration = count / 16000
            if not 0.15 <= duration <= MAX_SECONDS:
                raise SpeechError(f'Use a recording between 0.15 and {MAX_SECONDS} seconds.')
            if len(wav.readframes(count)) != count * 2:
                raise SpeechError('Incomplete WAV recording.')
            return duration
    except (EOFError, wave.Error) as exc:
        raise SpeechError('Invalid WAV recording.') from exc


@lru_cache(maxsize=1)
def local_model():
    """Load only on first local use; do not load a model in browser-only mode."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise SpeechError('Install requirements-local.txt to use local speech.', 503) from exc
    source = os.getenv('SALON_WHISPER_DIR')
    return WhisperModel(source or LOCAL_REPO, revision=None if source else LOCAL_REVISION,
                        device='cpu', compute_type='int8', cpu_threads=2)


def local(audio: bytes, language: str):
    if not LOCAL_GATE.acquire(blocking=False):
        raise SpeechError('Local recognizer is busy; try again or type.', 429)
    try:
        try:
            segments, _metadata = local_model().transcribe(io.BytesIO(audio), language=language,
                                                           task='transcribe', beam_size=1, temperature=0.0, max_new_tokens=64,
                                                           condition_on_previous_text=False)
            return ' '.join(s.text.strip() for s in segments if s.text.strip()).strip()
        except SpeechError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise SpeechError('Local speech is unavailable. Check the model setup or type instead.', 503) from exc
    finally:
        LOCAL_GATE.release()


def sarvam(audio: bytes, language: str, duration: float):
    """No retries. Count each attempted clip against a small process-local budget."""
    global _sarvam_seconds
    key = os.getenv('SARVAM_API_KEY')
    if not key:
        raise SpeechError('Hosted speech is not configured.', 503)
    try:
        limit = max(0, min(600, int(os.getenv('SALON_SARVAM_MAX_SECONDS', '120'))))
    except ValueError as exc:
        raise SpeechError('Hosted speech clip limit is invalid.', 503) from exc
    with SARVAM_GATE:
        cost = math.ceil(duration)
        if _sarvam_seconds + cost > limit:
            raise SpeechError('Hosted speech has reached the configured test limit. Type instead.', 429)
        _sarvam_seconds += cost
    try:
        response = httpx.post(SARVAM_URL, headers={'api-subscription-key': key},
                              data={'model': SARVAM_MODEL, 'mode': 'codemix', 'language_code': LOCALES[language]},
                              files={'file': ('clip.wav', audio, 'audio/wav')},
                              timeout=httpx.Timeout(25, connect=5), follow_redirects=False)
        if response.status_code == 402:
            raise SpeechError('Hosted speech has no credits available. Type instead.', 503)
        if response.status_code == 429:
            raise SpeechError('Hosted speech is at its rate limit. Type instead.', 429)
        response.raise_for_status()
        transcript = response.json().get('transcript')
        return transcript.strip() if isinstance(transcript, str) else ''
    except (httpx.HTTPError, ValueError) as exc:
        raise SpeechError('Hosted speech is unavailable. Type instead.', 503) from exc


def transcribe(audio: bytes, language: str, backend: str):
    if language not in LOCALES or backend not in {'local', 'sarvam'} or backend not in modes():
        raise SpeechError('That recognition backend is not enabled.', 404)
    duration = wav_seconds(audio)
    start = time.perf_counter()
    text = local(audio, language) if backend == 'local' else sarvam(audio, language, duration)
    if not text:
        raise SpeechError('No final transcript returned. Try typing instead.', 422)
    return {'text':text[:280], 'backend':backend, 'elapsed_ms':round((time.perf_counter() - start)*1000)}
