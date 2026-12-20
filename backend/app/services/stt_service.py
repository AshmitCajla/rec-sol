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

REST mode was verified live on 2026-12-20 (see documentation/KNOWN_LIMITATIONS.md). Streaming mode
(GNANI_STT_MODE=stream) follows the realtime protocol implemented by Gnani's official clients
(gnani-vachana / livekit-plugins-gnani on PyPI, read 2026-12-20): wss://{host}/stt/v3/stream, headers
x-api-key-id, x-sample-rate, language_code, model, format; the server answers {"type": "connected"}; the client
sends raw 16-bit mono PCM as binary frames and {"type": "commit"} to close an utterance; the server replies with
one final {"type": "transcript", "text", "is_final"} per utterance (no partials), plus "speech_start",
"processing", "session_end" and "error" messages. It is tested against a local fake of that protocol only, NOT
against the live service.
"""
import asyncio
import io
import logging
import time
import wave
from dataclasses import dataclass
import json
import httpx
from app.config import get_settings
from app.services.breaker import CircuitBreaker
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


def pcm_to_wav(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buf.getvalue()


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
        self.limiter = DistributedLimiter("gnani_stt", max(1, self.settings.gnani_stt_concurrency), lease_seconds=180)
        self.breaker = CircuitBreaker("gnani_stt")
        self.ws_connect = None  # tests inject a fake realtime server here

    @property
    def available(self) -> bool:
        return bool(self.settings.gnani_api_key)

    @property
    def mode(self) -> str:
        return "stream" if self.settings.gnani_stt_mode == "stream" else "rest"

    async def transcribe_pcm(self, pcm: bytes, rate: int = 16000) -> "Transcription":
        return await self.transcribe(pcm_to_wav(pcm, rate), "audio/wav")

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
        if self.breaker.is_open:
            raise STTUnavailable("Speech recognition is temporarily unavailable. Please answer in text, "
                                 "or try speaking again in a moment.")
        if not mime.startswith("audio/wav") and not mime.startswith("audio/x-wav"):
            raise AudioRejected("Please refresh the page: this recording format is not supported.")
        chunks, duration = split_wav(audio_data)
        parts, provider_ms = [], 0
        for i, chunk in enumerate(chunks):
            started = time.monotonic()
            try:
                parts.append(await self._transcribe_chunk(chunk, i))
            except AudioRejected:
                raise
            except STTUnavailable:
                self.breaker.failure()
                raise
            self.breaker.success()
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


class GnaniStream:
    """One realtime STT session for one candidate utterance (GNANI_STT_MODE=stream).

    Holds one Gnani concurrency slot from open() until close(). Transcripts arrive per server-detected
    utterance; on_segment is called with each final segment so the candidate sees text as it is recognised.
    """

    def __init__(self, service: "STTService", rate: int = 16000, on_segment=None):
        self.service, self.rate, self.on_segment = service, rate, on_segment
        self.ws = None
        self.segments: list[str] = []
        self._slot = None
        self._reader: asyncio.Task | None = None
        self._commit_answered = asyncio.Event()
        self._pending_commits = 0
        self._error: str | None = None
        self.opened_at = time.monotonic()

    def _url(self) -> str:
        base = self.service.settings.gnani_base_url
        if base.startswith("https://"):
            return "wss://" + base[len("https://"):] + "/stt/v3/stream"
        if base.startswith("http://"):
            return "ws://" + base[len("http://"):] + "/stt/v3/stream"
        return "wss://" + base + "/stt/v3/stream"

    def _headers(self) -> dict:
        s = self.service.settings
        return {"x-api-key-id": s.gnani_api_key, "x-sample-rate": str(self.rate), "language_code": s.gnani_stt_language,
                "model": s.gnani_stt_model, "format": s.gnani_stt_format}

    async def open(self) -> None:
        svc = self.service
        if not svc.available:
            raise STTUnavailable("Voice answers are not available right now. Please answer in text.")
        if svc.breaker.is_open:
            raise STTUnavailable("Speech recognition is temporarily unavailable. Please try again in a moment.")
        self._slot = svc.limiter.slot(svc.settings.gnani_queue_timeout_seconds)
        try:
            await self._slot.__aenter__()
        except ProviderBusy:
            self._slot = None
            raise STTBusy("Speech recognition is busy. Please try again in a moment or answer in text.")
        try:
            connect = svc.ws_connect
            if connect is None:
                import websockets
                connect = lambda url, headers: websockets.connect(url, additional_headers=headers,  # noqa: E731
                                                                  ping_interval=20, ping_timeout=20, close_timeout=5)
            self.ws = await asyncio.wait_for(connect(self._url(), self._headers()), timeout=10)
            first = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=10))
            if first.get("type") != "connected":
                raise STTUnavailable("Speech recognition could not start. Please try again or answer in text.")
        except STTUnavailable:
            svc.breaker.failure()
            await self.close()
            raise
        except Exception as e:  # noqa: BLE001 - any transport/handshake failure is an STT outage for this turn
            logger.warning("Gnani STT stream connect failed: %s", type(e).__name__)
            svc.breaker.failure()
            await self.close()
            raise STTUnavailable("Speech recognition could not start. Please try again or answer in text.") from e
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                if isinstance(raw, (bytes, bytearray)):
                    continue
                data = json.loads(raw)
                kind = data.get("type")
                if kind == "transcript":
                    if data.get("is_final", True) and (data.get("text") or "").strip():
                        text = data["text"].strip()
                        self.segments.append(text)
                        if self.on_segment:
                            await self.on_segment(text)
                    self._answer()
                elif kind == "error":
                    if data.get("timeout_reason"):
                        continue
                    self._error = str(data.get("message", "error"))[:200]
                    self._answer()
                elif kind == "session_end":
                    break
        except Exception as e:  # noqa: BLE001
            self._error = self._error or type(e).__name__
        finally:
            self._commit_answered.set()

    def _answer(self) -> None:
        if self._pending_commits > 0:
            self._pending_commits -= 1
        if self._pending_commits == 0:
            self._commit_answered.set()

    async def send(self, pcm: bytes) -> None:
        if self.ws is None:
            return
        for i in range(0, len(pcm), 1024):
            await self.ws.send(pcm[i:i + 1024])

    async def finish(self, timeout: float = 15.0) -> Transcription:
        """Close the utterance and wait for its transcript(s)."""
        if self.ws is None:
            raise STTUnavailable("Speech recognition is not connected.")
        started = time.monotonic()
        self._commit_answered.clear()
        self._pending_commits += 1
        await self.ws.send(json.dumps({"type": "commit"}))
        try:
            await asyncio.wait_for(self._commit_answered.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            if not self.segments:
                self.service.breaker.failure()
                raise STTUnavailable("Speech recognition did not respond. Please try again or answer in text.")
        if self._error and not self.segments:
            self.service.breaker.failure()
            raise STTUnavailable("Speech recognition failed. Please try again or answer in text.")
        self.service.breaker.success()
        return Transcription(" ".join(self.segments).strip(), round(time.monotonic() - self.opened_at, 2),
                             len(self.segments), int((time.monotonic() - started) * 1000))

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._reader = None
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass
            self.ws = None
        if self._slot is not None:
            slot, self._slot = self._slot, None
            await slot.__aexit__(None, None, None)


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
