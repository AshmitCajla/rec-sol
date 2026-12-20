import logging
import base64
import httpx
from app.config import get_settings

logger = logging.getLogger(__name__)


class TTSService:
    def __init__(self):
        self.settings = get_settings()
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=30)
        return self._client

    @property
    def available(self) -> bool:
        return bool(self.settings.gnani_api_key)

    async def synthesize(self, text: str, language: str = "en") -> bytes | None:
        """Returns None when unavailable; the browser then falls back to Web Speech TTS. UNVERIFIED adapter."""
        if not self.available:
            return None

        try:
            response = await self.client.post(
                self.settings.gnani_tts_url,
                headers={
                    "Authorization": f"Bearer {self.settings.gnani_api_key}",
                    "Content-Type": "application/json",
                },
                json={"text": text, "lang": language},
            )
            response.raise_for_status()
            data = response.json()
            audio_b64 = data.get("audio", data.get("audioContent", ""))
            if audio_b64:
                return base64.b64decode(audio_b64)
            return response.content
        except Exception as e:
            logger.error(f"Gnani TTS failed: {e}")
            return None


tts_service = TTSService()
