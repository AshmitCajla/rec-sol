import asyncio
import contextvars
import json
import logging
import re
import time
import httpx
from groq import AsyncGroq
from pydantic import BaseModel, ValidationError
from app.config import get_settings
from app.services.limiter import DistributedLimiter, ProviderBusy

logger = logging.getLogger(__name__)

__all__ = ["llm_gateway", "LLMResponse", "ProviderBusy", "LLMUnavailable"]


class LLMUnavailable(Exception):
    pass


# Set to a list by a caller that wants the time spent in LLM calls (e.g. per interview turn).
llm_timings: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_timings", default=None)
# Set for live interview turns only: a lower reasoning effort roughly halves Groq gpt-oss latency (measured 1.1 s ->
# 0.5 s per call). The post-interview evaluation never sets it and keeps the model's full reasoning.
llm_reasoning_effort: contextvars.ContextVar[str | None] = contextvars.ContextVar("llm_reasoning_effort", default=None)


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
        self._unhealthy_until = {"groq": 0.0, "openrouter": 0.0}
        self.limiter = DistributedLimiter("llm", self.settings.llm_max_concurrency)

    @property
    def groq_client(self):
        if self._groq_client is None and self.settings.groq_api_key:
            self._groq_client = AsyncGroq(api_key=self.settings.groq_api_key,
                                          timeout=self.settings.llm_request_timeout_seconds, max_retries=0)
        return self._groq_client

    @property
    def http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=self.settings.llm_request_timeout_seconds)
        return self._http_client

    def _available(self, provider: str) -> bool:
        return time.monotonic() >= self._unhealthy_until[provider]

    def _trip(self, provider: str, seconds: float = 30) -> None:
        self._unhealthy_until[provider] = time.monotonic() + seconds

    async def _call_groq(self, messages, temperature, max_tokens: int) -> LLMResponse:
        effort = llm_reasoning_effort.get()
        extra = {"extra_body": {"reasoning_effort": effort}} if effort and "gpt-oss" in self.settings.groq_model else {}
        response = await self.groq_client.chat.completions.create(
            model=self.settings.groq_model, messages=messages, temperature=temperature, max_tokens=max_tokens, **extra,
        )
        return LLMResponse(response.choices[0].message.content or "", "groq", self.settings.groq_model)

    async def _call_openrouter(self, messages, temperature, max_tokens: int) -> LLMResponse:
        response = await self.http_client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
            json={"model": self.settings.openrouter_model, "messages": messages,
                  "temperature": temperature, "max_tokens": max_tokens},
        )
        response.raise_for_status()
        data = response.json()
        return LLMResponse(data["choices"][0]["message"]["content"] or "", "openrouter", self.settings.openrouter_model)

    async def _call_mock(self, messages, schema: type[BaseModel] | None) -> LLMResponse:
        if self.settings.llm_mock_latency_ms:
            await asyncio.sleep(self.settings.llm_mock_latency_ms / 1000)
        content = json.dumps(_mock_structured(schema, messages)) if schema else _mock_text(messages)
        return LLMResponse(content, "mock", "mock-1")

    async def call(self, messages: list[dict], temperature: float = 0.7,
                   _schema: type[BaseModel] | None = None, max_tokens: int | None = None) -> LLMResponse:
        """Raises ProviderBusy when global capacity is exhausted, LLMUnavailable when every provider fails."""
        started = time.monotonic()
        try:
            return await self._call(messages, temperature, _schema, max_tokens or self.settings.llm_max_tokens)
        finally:
            timings = llm_timings.get()
            if timings is not None:
                timings.append(time.monotonic() - started)

    async def _call(self, messages: list[dict], temperature: float, _schema: type[BaseModel] | None,
                    max_tokens: int) -> LLMResponse:
        async with self.limiter.slot(self.settings.llm_queue_timeout_seconds):
            if self.settings.llm_provider == "mock":
                return await self._call_mock(messages, _schema)
            attempts = []
            if self.groq_client and self._available("groq"):
                attempts.append(("groq", self._call_groq))
            if self.settings.openrouter_api_key and self._available("openrouter"):
                attempts.append(("openrouter", self._call_openrouter))
            for name, fn in attempts:
                try:
                    return await fn(messages, temperature, max_tokens)
                except Exception as e:
                    status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "status_code", None)
                    logger.warning(f"{name} call failed ({status}): {e}")
                    self._trip(name, 60 if status == 429 else 30)
            raise LLMUnavailable("All LLM providers unavailable")

    async def call_structured(
        self, messages: list[dict], schema: type[BaseModel], temperature: float = 0.3, retries: int = 1,
        max_tokens: int | None = None,
    ) -> tuple[BaseModel, LLMResponse]:
        messages = [dict(m) for m in messages]
        messages[-1]["content"] += (
            f"\n\nRespond with valid JSON matching this schema:\n{json.dumps(schema.model_json_schema())}"
            "\nReturn ONLY the JSON object."
        )
        last_error = None
        for attempt in range(retries + 1):
            response = await self.call(messages, temperature, _schema=schema, max_tokens=max_tokens)
            try:
                return schema.model_validate_json(_extract_json(response.content)), response
            except (ValidationError, json.JSONDecodeError, ValueError) as e:
                last_error = e
                logger.warning(f"Structured output invalid (attempt {attempt + 1}): {e}")
        raise ValueError(f"Invalid structured output after {retries + 1} attempts: {last_error}")


def _extract_json(content: str) -> str:
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in response")
    return content[start:end + 1]


def _mock_text(messages) -> str:
    system = messages[0]["content"] if messages else ""
    m = re.search(r"QUESTION TO ASK:\s*(.+)", system)
    return m.group(1).strip() if m else "Could you tell me more about that?"


def _mock_structured(schema, messages) -> dict:
    """Deterministic outputs for tests/load tests. Evaluation quotes are real candidate text."""
    name = schema.__name__
    prompt = "\n".join(m["content"] for m in messages)
    if name == "LLMAnswerAnalysis":
        return {"quality": "partial", "concepts_demonstrated": [], "concepts_missing": [],
                "should_follow_up": False, "follow_up_question": None, "reasoning": "mock"}
    if name == "LLMFullEvaluation":
        answers = {}
        for comp, text in re.findall(r"^CANDIDATE \[([a-z_]+)\]: (.+)$", prompt, flags=re.M):
            answers.setdefault(comp, text)
        comps = re.findall(r"^- ([a-z_]+): \d+%", prompt, flags=re.M)
        return {"summary": "mock evaluation", "competency_scores": [
            {"competency": c, "assessed": c in answers, "score": 4 if c in answers else None,
             "evidence_quotes": [answers[c][:60]] if c in answers else [], "expected_elements": [],
             "missing_concepts": [], "explanation": "mock", "confidence": "medium"} for c in comps]}
    if name == "ParsedResume":
        # Deterministic test double: reads only what is literally in the resume text.
        body = prompt.split("<resume>")[-1].split("</resume>")[0].strip()
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        email = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", body)
        phone = re.search(r"\+?\d[\d\s().-]{8,16}\d", body)
        known = ["Python", "Go", "Kafka", "PostgreSQL", "Redis", "Kubernetes", "React", "TypeScript", "Java"]
        skills = [k for k in known if re.search(rf"\b{re.escape(k)}\b", body)]
        projects = [{"name": ln.split(":", 1)[1].strip()[:80], "description": ln, "technologies": skills[:3],
                     "contribution": ""} for ln in lines if ln.lower().startswith("project:")]
        return {"name": lines[0][:80] if lines else "Unknown", "email": email.group(0) if email else "",
                "phone": phone.group(0) if phone else "", "skills": skills, "experience": [], "education": [],
                "projects": projects, "achievements": [], "summary": "", "years_of_experience": 0}
    if name == "_GeneratedBlueprint":
        raise ValueError("mock: use template")
    return {}


llm_gateway = LLMGateway()
