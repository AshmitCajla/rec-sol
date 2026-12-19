import asyncio
import json
import logging
import time
import httpx
from groq import AsyncGroq
from pydantic import BaseModel, ValidationError
from app.config import get_settings

logger = logging.getLogger(__name__)


class LLMResponse:
    def __init__(self, content: str, provider: str, model: str):
        self.content = content
        self.provider = provider
        self.model = model


class LLMGateway:
    def __init__(self):
        self.settings = get_settings()
        self._groq_client = None
        self._http_client: httpx.AsyncClient | None = None
        self._groq_healthy = True
        self._openrouter_healthy = True
        self._groq_unhealthy_until = 0.0
        self._openrouter_unhealthy_until = 0.0

    @property
    def groq_client(self):
        if self._groq_client is None and self.settings.groq_api_key:
            self._groq_client = AsyncGroq(api_key=self.settings.groq_api_key)
        return self._groq_client

    @property
    def http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=30)
        return self._http_client

    async def _call_groq(self, messages: list[dict], temperature: float = 0.7) -> LLMResponse:
        if time.monotonic() < self._groq_unhealthy_until or not self.groq_client:
            raise Exception("Groq unavailable")

        try:
            response = await self.groq_client.chat.completions.create(
                model=self.settings.groq_model,
                messages=messages,
                temperature=temperature,
                max_tokens=2048,
            )
            self._groq_healthy = True
            return LLMResponse(
                content=response.choices[0].message.content,
                provider="groq",
                model=self.settings.groq_model,
            )
        except Exception as e:
            logger.warning(f"Groq call failed: {e}")
            self._groq_healthy = False
            self._groq_unhealthy_until = time.monotonic() + 30
            raise

    async def _call_openrouter(self, messages: list[dict], temperature: float = 0.7) -> LLMResponse:
        if time.monotonic() < self._openrouter_unhealthy_until or not self.settings.openrouter_api_key:
            raise Exception("OpenRouter unavailable")

        try:
            response = await self.http_client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.settings.openrouter_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.settings.openrouter_model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": 2048,
                },
            )
            response.raise_for_status()
            data = response.json()
            self._openrouter_healthy = True
            return LLMResponse(
                content=data["choices"][0]["message"]["content"],
                provider="openrouter",
                model=self.settings.openrouter_model,
            )
        except Exception as e:
            logger.warning(f"OpenRouter call failed: {e}")
            self._openrouter_healthy = False
            self._openrouter_unhealthy_until = time.monotonic() + 30
            raise

    async def call(self, messages: list[dict], temperature: float = 0.7) -> LLMResponse:
        try:
            return await self._call_groq(messages, temperature)
        except Exception:
            logger.info("Falling back to OpenRouter")
        try:
            return await self._call_openrouter(messages, temperature)
        except Exception:
            raise Exception("All LLM providers unavailable")

    async def call_structured(
        self, messages: list[dict], schema: type[BaseModel], temperature: float = 0.3, retries: int = 2
    ) -> tuple[BaseModel, LLMResponse]:
        schema_json = schema.model_json_schema()
        messages = messages.copy()
        messages[-1]["content"] += (
            f"\n\nRespond with valid JSON matching this schema:\n{json.dumps(schema_json, indent=2)}"
            "\n\nReturn ONLY valid JSON, no other text."
        )

        for attempt in range(retries + 1):
            response = await self.call(messages, temperature)
            try:
                content = response.content.strip()
                if content.startswith("```"):
                    content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                parsed = schema.model_validate_json(content)
                return parsed, response
            except (ValidationError, json.JSONDecodeError) as e:
                logger.warning(f"Structured output validation failed (attempt {attempt + 1}): {e}")
                if attempt == retries:
                    raise ValueError(f"Failed to get valid structured output after {retries + 1} attempts: {e}")


llm_gateway = LLMGateway()
