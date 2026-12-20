"""Long documents (blueprints, evaluations) get the large output budget; interview turns keep the small one, because
providers count the requested budget against per-minute token limits."""
import pytest
from app.config import get_settings
from app.services.llm_service import llm_gateway
from app.services.blueprint import generate_blueprint, DEFAULT_WEIGHTS

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_output_budgets(monkeypatch):
    seen = []
    original = llm_gateway._call

    async def spy(messages, temperature, _schema, max_tokens):
        seen.append(max_tokens)
        return await original(messages, temperature, _schema, max_tokens)
    monkeypatch.setattr(llm_gateway, "_call", spy)
    s = get_settings()
    await generate_blueprint("Backend Developer", ["APIs"], dict(DEFAULT_WEIGHTS))
    assert seen and seen[0] == s.llm_max_tokens_long > s.llm_max_tokens
    seen.clear()
    await llm_gateway.call([{"role": "user", "content": "hi"}])
    assert seen == [s.llm_max_tokens]
