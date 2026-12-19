import logging
import httpx
from app.config import get_settings

logger = logging.getLogger(__name__)


class STTService:
    def __init__(self):
        self.settings = get_settings()

    async def transcribe(self, audio_data: bytes, language: str = "en") -> str:
        if not self.settings.gnani_api_key:
            logger.warning("Gnani API key not configured, using placeholder")
            return "[STT unavailable - Gnani API key not configured]"

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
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
    """Fallback: browser sends text directly via Web Speech API transcription."""

    async def transcribe(self, text: str) -> str:
        return text


stt_service = STTService()
browser_stt = BrowserSTTFallback()
