"""Gnani STT adapter.

UNVERIFIED: the endpoint URL, auth header and response shape were not confirmed against Gnani
documentation or live credentials (GNANI_API_KEY is unset in this environment). Failures raise
STTUnavailable so a failed transcription is never stored as a candidate answer.
"""
import logging
import httpx
from app.config import get_settings

logger = logging.getLogger(__name__)


class STTUnavailable(Exception):
    pass


class STTService:
    def __init__(self):
        self.settings = get_settings()
        self._client: httpx.AsyncClient | None = None

    @property
    def available(self) -> bool:
        return bool(self.settings.gnani_api_key)

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=30)
        return self._client

    async def transcribe(self, audio_data: bytes, mime: str = "audio/webm", language: str = "en") -> str:
        if not self.available:
            raise STTUnavailable("Voice answers are not available right now. Please switch to text mode.")
        try:
            response = await self.client.post(
                self.settings.gnani_stt_url,
                headers={"Authorization": f"Bearer {self.settings.gnani_api_key}", "Content-Type": mime},
                params={"lang": language},
                content=audio_data,
            )
            response.raise_for_status()
            data = response.json()
            return (data.get("transcript") or data.get("text") or "").strip()
        except Exception as e:
            logger.error(f"Gnani STT failed: {e}")
            raise STTUnavailable("Speech recognition failed. Please try again or switch to text mode.")


stt_service = STTService()
