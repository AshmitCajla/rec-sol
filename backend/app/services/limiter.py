import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from app.redis_client import get_redis


class ProviderBusy(Exception):
    """Raised when no capacity frees up within the queue timeout (backpressure signal)."""


# Lease-based semaphore: each holder is a member of a sorted set scored by lease expiry,
# so a crashed process cannot leak capacity for longer than lease_seconds.
_ACQUIRE = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
  return 1
end
return 0
"""


class DistributedLimiter:
    def __init__(self, name: str, capacity: int, lease_seconds: int = 90):
        self.key = f"rec:limiter:{name}"
        self.capacity = capacity
        self.lease_seconds = lease_seconds
        self._local = asyncio.Semaphore(capacity)

    @asynccontextmanager
    async def slot(self, timeout: float):
        redis = get_redis()
        if redis is None:
            try:
                await asyncio.wait_for(self._local.acquire(), timeout=timeout)
            except asyncio.TimeoutError:
                raise ProviderBusy(self.key)
            try:
                yield
            finally:
                self._local.release()
            return

        token = uuid.uuid4().hex
        deadline = time.monotonic() + timeout
        delay = 0.05
        while True:
            now = time.time()
            ok = await redis.eval(_ACQUIRE, 1, self.key, now, self.capacity, now + self.lease_seconds, token)
            if ok:
                break
            if time.monotonic() >= deadline:
                raise ProviderBusy(self.key)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 0.5)
        try:
            yield
        finally:
            await redis.zrem(self.key, token)

    async def in_use(self) -> int:
        redis = get_redis()
        if redis is None:
            return self.capacity - self._local._value
        await redis.zremrangebyscore(self.key, "-inf", time.time())
        return await redis.zcard(self.key)
