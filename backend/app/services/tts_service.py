"""Gnani (Vachana) text-to-speech over REST, built to the documented contract.

Source: https://docs.gnani.ai/api/TTS/tts-inference.md (read 2026-12-20):
  POST {base}/api/v1/tts/inference, header X-API-Key-ID, JSON {text (max 2048 chars), model, voice,
  language, audio_config{sample_rate, num_channels, sample_width, encoding, container}}.
  200 -> raw audio bytes (container wav -> audio/wav), not JSON or base64.

Any failure returns None and the browser reads the question aloud with its own speech synthesis;
the question text is always shown on screen as well.

Verified only against a local fake (tests/fake_gnani.py). NOT verified against the live service.
"""
import logging
import httpx
from app.config import get_settings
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

    async def synthesize(self, text: str) -> bytes | None:
        """WAV bytes, or None when unavailable (the browser then speaks the text itself)."""
        if not self.available or not text.strip():
            return None
        s = self.settings
        body = {
            "text": text[:MAX_TEXT_CHARS], "model": s.gnani_tts_model, "voice": s.gnani_tts_voice,
            "language": s.gnani_tts_language,
            "audio_config": {"sample_rate": s.gnani_tts_sample_rate, "num_channels": 1, "sample_width": 2,
                             "encoding": "linear_pcm", "container": "wav"},
        }
        try:
            async with self.limiter.slot(QUEUE_TIMEOUT_SECONDS):
                response = await self.client.post("/api/v1/tts/inference", json=body,
                                                  headers={"X-API-Key-ID": s.gnani_api_key})
        except ProviderBusy:
            logger.info("Gnani TTS busy; the browser will speak this turn")
            return None
        except httpx.HTTPError as e:
            logger.warning("Gnani TTS transport error: %s", type(e).__name__)
            return None
        content_type = response.headers.get("content-type", "")
        if response.status_code == 200 and content_type.startswith("audio/") and response.content:
            return response.content
        logger.warning("Gnani TTS failed: HTTP %d, content-type %s", response.status_code, content_type or "-")
        return None


tts_service = TTSService()
