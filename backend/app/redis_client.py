import redis.asyncio as aioredis
from app.config import get_settings

_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis | None:
    """Shared Redis client, or None when REDIS_URL is unset (single-process development)."""
    global _client
    url = get_settings().redis_url
    if not url:
        return None
    if _client is None:
        _client = aioredis.from_url(url, decode_responses=True, health_check_interval=30)
    return _client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
