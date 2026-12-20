import redis.asyncio as aioredis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError
from app.config import get_settings

_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis | None:
    """Shared Redis client, or None when REDIS_URL is unset (single-process development)."""
    global _client
    url = get_settings().redis_url
    if not url:
        return None
    if _client is None:
        # Bounded pool: callers wait for a free connection instead of opening thousands under burst.
        pool = aioredis.BlockingConnectionPool.from_url(
            url, decode_responses=True, health_check_interval=30,
            max_connections=get_settings().redis_max_connections, timeout=10,
            retry=Retry(ExponentialBackoff(cap=1.0, base=0.05), 3),
            retry_on_error=[RedisConnectionError, RedisTimeoutError, OSError],
            socket_connect_timeout=5, socket_keepalive=True,
        )
        _client = aioredis.Redis(connection_pool=pool)
    return _client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
