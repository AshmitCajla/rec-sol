import logging
import httpx
from app.config import get_settings

logger = logging.getLogger(__name__)


class STTService:
    def __init__(self):
        self.settings = get_settings()
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=30)
        return self._client

    async def transcribe(self, audio_data: bytes, language: str = "en") -> str:
        if not self.settings.gnani_api_key:
            logger.warning("Gnani API key not configured, using placeholder")
            return "[STT unavailable - Gnani API key not configured]"

        try:
            response = await self.client.post(
                self.settings.gnani_stt_url,
                headers={
                    "Authorization": f"Bearer {self.settings.gnani_api_key}",
                    "Content-Type": "audio/wav",
                },
                params={"lang": language},
                content=audio_data,
            )
            response.raise_for_status()
            data = response.json()
            return data.get("transcript", data.get("text", ""))
        except Exception as e:
            logger.error(f"Gnani STT failed: {e}")
            raise


class BrowserSTTFallback:
    async def transcribe(self, text: str) -> str:
        return text


stt_service = STTService()
browser_stt = BrowserSTTFallback()
