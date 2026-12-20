"""Gnani (Vachana) speech-to-text over REST, built to the documented contract.

Source: https://docs.gnani.ai/api/STT/speech-to-text.md (read 2026-12-20):
  POST {base}/stt/v3, header X-API-Key-ID, multipart/form-data with `audio_file` (WAV, MP3, OGG,
  FLAC, AAC, M4A; max 30 s), `language_code` (e.g. en-IN), optional `model` and `format`.
  200 -> {"success": true, "request_id", "transcript", "model", ...}; errors use
  {"success": false, "error": {"type", "message"}}, 429 uses {"detail": {"error_code": "RATE_LIMITED"}}.

Browsers record WebM/MP4, which Gnani does not accept, so the browser converts each answer to
16 kHz mono 16-bit WAV. Answers longer than 30 s are split here into <=28 s chunks, transcribed in
order and joined. A failure raises STTUnavailable: a failed or empty transcription is never stored
as a candidate answer, and the candidate is offered text input instead.

Verified only against a local fake that implements the documented contract (tests/fake_gnani.py).
NOT verified against the live Gnani service: no API key was available.
"""
import asyncio
import io
import logging
import time
import wave
from dataclasses import dataclass
import httpx
from app.config import get_settings
from app.services.limiter import DistributedLimiter, ProviderBusy

logger = logging.getLogger(__name__)

MAX_CHUNK_SECONDS = 28  # documented limit is 30 s per request; keep a margin
MAX_AUDIO_SECONDS = 600
RETRY_DELAY_SECONDS = 1.0


class STTUnavailable(Exception):
    code = "stt_unavailable"


class STTBusy(STTUnavailable):
    code = "stt_busy"


class AudioRejected(STTUnavailable):
    code = "audio_invalid"


@dataclass
class Transcription:
    text: str
    audio_seconds: float
    chunks: int
    provider_ms: int


def split_wav(data: bytes, max_seconds: float = MAX_CHUNK_SECONDS) -> tuple[list[bytes], float]:
    """Validate a PCM WAV and cut it into WAV chunks of at most max_seconds. Returns (chunks, duration)."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            pcm = w.readframes(frames)
    except (wave.Error, EOFError) as e:
        raise AudioRejected("The recording could not be read. Please try again or answer in text.") from e
    if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 48000:
        raise AudioRejected("Unsupported recording format. Please try again or answer in text.")
    duration = frames / rate
    if duration > MAX_AUDIO_SECONDS:
        raise AudioRejected("That recording is too long. Please keep answers under 10 minutes.")
    step = int(max_seconds * rate) * channels * width
    chunks = []
    for start in range(0, len(pcm), step):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(width)
            out.setframerate(rate)
            out.writeframes(pcm[start:start + step])
        chunks.append(buf.getvalue())
    return chunks, duration


class STTService:
    def __init__(self):
        self.settings = get_settings()
        self.transport: httpx.AsyncBaseTransport | None = None  # tests inject the fake Gnani here
        self._client: httpx.AsyncClient | None = None
        self.limiter = DistributedLimiter("gnani_stt", max(1, self.settings.gnani_stt_concurrency), lease_seconds=60)

    @property
    def available(self) -> bool:
        return bool(self.settings.gnani_api_key)

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(base_url=self.settings.gnani_base_url, transport=self.transport,
                                             timeout=self.settings.gnani_timeout_seconds)
        return self._client

    def reset_client(self) -> None:
        self._client = None

    async def transcribe(self, audio_data: bytes, mime: str = "audio/wav") -> Transcription:
        if not self.available:
            raise STTUnavailable("Voice answers are not available right now. Please answer in text.")
        if not mime.startswith("audio/wav") and not mime.startswith("audio/x-wav"):
            raise AudioRejected("Please refresh the page: this recording format is not supported.")
        chunks, duration = split_wav(audio_data)
        parts, provider_ms = [], 0
        for i, chunk in enumerate(chunks):
            started = time.monotonic()
            parts.append(await self._transcribe_chunk(chunk, i))
            provider_ms += int((time.monotonic() - started) * 1000)
        text = " ".join(p for p in parts if p).strip()
        return Transcription(text, round(duration, 2), len(chunks), provider_ms)

    async def _transcribe_chunk(self, chunk: bytes, index: int) -> str:
        s = self.settings
        for attempt in (1, 2):
            try:
                async with self.limiter.slot(s.gnani_queue_timeout_seconds):
                    response = await self.client.post(
                        "/stt/v3",
                        headers={"X-API-Key-ID": s.gnani_api_key},
                        files={"audio_file": (f"answer-{index}.wav", chunk, "audio/wav")},
                        data={"language_code": s.gnani_stt_language, "model": s.gnani_stt_model,
                              "format": s.gnani_stt_format},
                    )
            except ProviderBusy:
                raise STTBusy("Speech recognition is busy. Please try again in a moment or answer in text.")
            except httpx.HTTPError as e:
                logger.warning("Gnani STT transport error (attempt %d): %s", attempt, type(e).__name__)
                if attempt == 1:
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise STTUnavailable("Speech recognition did not respond. Please try again or answer in text.")

            code = response.status_code
            if code == 200:
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                if data.get("success") is not False and isinstance(data.get("transcript"), str):
                    return data["transcript"].strip()
                logger.error("Gnani STT returned an unexpected body (request %s)", data.get("request_id"))
                raise STTUnavailable("Speech recognition failed. Please try again or answer in text.")
            error = _error_code(response)
            logger.warning("Gnani STT HTTP %d %s (attempt %d)", code, error, attempt)
            if code in (401, 403):
                raise STTUnavailable("Voice answers are not available right now. Please answer in text.")
            if code in (400, 413, 415, 422):
                raise AudioRejected("The recording could not be processed. Please try again or answer in text.")
            if attempt == 1 and code in (429, 500, 502, 503, 504):
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue
            if code == 429:
                raise STTBusy("Speech recognition is busy. Please try again in a moment or answer in text.")
            raise STTUnavailable("Speech recognition failed. Please try again or answer in text.")
        raise STTUnavailable("Speech recognition failed. Please try again or answer in text.")


def _error_code(response: httpx.Response) -> str:
    """Documented error shapes: {"error": {"type"}}, {"detail": {"error_code"}}, {"code"}. Never logs the body."""
    try:
        data = response.json()
    except ValueError:
        return "non-json"
    if isinstance(data.get("error"), dict):
        return str(data["error"].get("type", ""))
    if isinstance(data.get("detail"), dict):
        return str(data["detail"].get("error_code", ""))
    return str(data.get("code") or data.get("error") or "")


stt_service = STTService()
