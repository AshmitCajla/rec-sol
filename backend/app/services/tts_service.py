"""Gnani (Vachana) text-to-speech over REST, built to the documented contract.

Source: https://docs.gnani.ai/api/TTS/tts-inference.md (read 2026-12-20):
  POST {base}/api/v1/tts/inference, header X-API-Key-ID, JSON {text (max 2048 chars), model, voice,
  language, audio_config{sample_rate, num_channels, sample_width, encoding, container}}.
  200 -> raw audio bytes (container wav -> audio/wav), not JSON or base64.

Any failure returns None and the browser reads the question aloud with its own speech synthesis;
the question text is always shown on screen as well.

REST mode was verified live on 2026-12-20. SSE mode (GNANI_TTS_MODE=sse) streams POST /api/v1/tts/sse, whose
events carry {"audio": base64 WAV, "chunk_index"} and end with {"is_final": true}, as implemented by Gnani's
official client (gnani-vachana on PyPI, read 2026-12-20). Tested against a local fake only, NOT the live service.
"""
import base64
import binascii
import json
import logging
from collections.abc import AsyncIterator
import httpx
from app.config import get_settings
from app.services.breaker import CircuitBreaker
from app.services.limiter import DistributedLimiter, ProviderBusy

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 2000  # documented maximum is 2048
QUEUE_TIMEOUT_SECONDS = 5  # a late voice is worse than the browser's own voice


class TTSService:
    def __init__(self):
        self.settings = get_settings()
        self.transport: httpx.AsyncBaseTransport | None = None
        self._client: httpx.AsyncClient | None = None
        self.limiter = DistributedLimiter("gnani_tts", max(1, self.settings.gnani_tts_concurrency), lease_seconds=60)
        self.breaker = CircuitBreaker("gnani_tts")

    @property
    def available(self) -> bool:
        return bool(self.settings.gnani_api_key) and not self.breaker.is_open

    @property
    def mode(self) -> str:
        return "sse" if self.settings.gnani_tts_mode == "sse" else "rest"

    def _body(self, text: str) -> dict:
        s = self.settings
        return {
            "text": text[:MAX_TEXT_CHARS], "model": s.gnani_tts_model, "voice": s.gnani_tts_voice,
            "language": s.gnani_tts_language,
            "audio_config": {"sample_rate": s.gnani_tts_sample_rate, "num_channels": 1, "sample_width": 2,
                             "encoding": "linear_pcm", "container": "wav"},
        }

    async def stream(self, text: str) -> AsyncIterator[bytes]:
        """Raw 16-bit mono PCM chunks at GNANI_TTS_SAMPLE_RATE as Gnani produces them. Yields nothing on failure
        before the first chunk (the caller then falls back); stops early if the provider fails mid-stream."""
        if not self.available or not text.strip():
            return
        got_any = False
        try:
            async with self.limiter.slot(QUEUE_TIMEOUT_SECONDS):
                async with self.client.stream("POST", "/api/v1/tts/sse", json=self._body(text),
                                              headers={"X-API-Key-ID": self.settings.gnani_api_key,
                                                       "Accept": "text/event-stream"}) as response:
                    if response.status_code != 200:
                        logger.warning("Gnani TTS SSE failed: HTTP %d", response.status_code)
                        self.breaker.failure()
                        return
                    buf = ""
                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line or line.startswith("event:"):
                            continue
                        if line.startswith("data:"):
                            line = line[5:].strip()
                        buf += line
                        try:
                            payload = json.loads(buf)
                        except ValueError:
                            continue
                        buf = ""
                        if payload.get("error") or payload.get("status") == "error":
                            logger.warning("Gnani TTS SSE stream error")
                            self.breaker.failure()
                            return
                        audio = payload.get("audio") or ""
                        if audio:
                            try:
                                pcm = _strip_wav(base64.b64decode(audio))
                            except (binascii.Error, ValueError):
                                logger.warning("Gnani TTS SSE sent unreadable audio; skipping the chunk")
                                continue
                            if pcm:
                                got_any = True
                                yield pcm
                        if payload.get("is_final"):
                            break
        except ProviderBusy:
            logger.info("Gnani TTS busy; the browser will speak this turn")
            return
        except httpx.HTTPError as e:
            logger.warning("Gnani TTS SSE transport error: %s", type(e).__name__)
            self.breaker.failure()
            return
        if got_any:
            self.breaker.success()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(base_url=self.settings.gnani_base_url, transport=self.transport,
                                             timeout=self.settings.gnani_timeout_seconds)
        return self._client

    def reset_client(self) -> None:
        self._client = None

    async def synthesize(self, text: str) -> bytes | None:
        """WAV bytes, or None when unavailable (the browser then speaks the text itself)."""
        if not self.available or not text.strip():
            return None
        s = self.settings
        body = self._body(text)
        try:
            async with self.limiter.slot(QUEUE_TIMEOUT_SECONDS):
                response = await self.client.post("/api/v1/tts/inference", json=body,
                                                  headers={"X-API-Key-ID": s.gnani_api_key})
        except ProviderBusy:
            logger.info("Gnani TTS busy; the browser will speak this turn")
            return None
        except httpx.HTTPError as e:
            logger.warning("Gnani TTS transport error: %s", type(e).__name__)
            self.breaker.failure()
            return None
        content_type = response.headers.get("content-type", "")
        if response.status_code == 200 and content_type.startswith("audio/") and response.content:
            self.breaker.success()
            return response.content
        logger.warning("Gnani TTS failed: HTTP %d, content-type %s", response.status_code, content_type or "-")
        self.breaker.failure()
        return None


def _strip_wav(data: bytes) -> bytes:
    """Gnani SSE chunks are complete WAV files; return the PCM payload."""
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        i = 12
        while i + 8 <= len(data):
            cid, size = data[i:i + 4], int.from_bytes(data[i + 4:i + 8], "little")
            if cid == b"data":
                return data[i + 8:i + 8 + size] if size and size < len(data) else data[i + 8:]
            i += 8 + size
        return data[44:]
    return data


tts_service = TTSService()
