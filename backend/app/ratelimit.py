import time
from fastapi import HTTPException, Request
from app.config import get_settings
from app.redis_client import get_redis

_local_windows: dict[str, tuple[int, float]] = {}


def client_ip(request: Request) -> str:
    """Client address for rate limiting.

    Behind our own proxies, X-Forwarded-For is "<whatever the client sent>, ..., <addr our proxy saw>".
    Only the entries appended by proxies we run are trustworthy, so read from the right.
    """
    s = get_settings()
    if s.trust_proxy_headers:
        parts = [p.strip() for p in (request.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        hops = max(1, s.trusted_proxy_hops)
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"


async def hit(key: str, limit: int, window_seconds: int) -> bool:
    """Fixed-window counter. Returns True if the call is allowed."""
    redis = get_redis()
    bucket = f"rec:rl:{key}:{int(time.time() // window_seconds)}"
    if redis is not None:
        count = await redis.incr(bucket)
        if count == 1:
            await redis.expire(bucket, window_seconds + 1)
        return count <= limit

    count, expires = _local_windows.get(bucket, (0, time.time() + window_seconds))
    count += 1
    _local_windows[bucket] = (count, expires)
    if len(_local_windows) > 10000:
        now = time.time()
        for k in [k for k, (_, exp) in _local_windows.items() if exp < now]:
            _local_windows.pop(k, None)
    return count <= limit


async def count(key: str, window_seconds: int) -> int:
    """Current value of a fixed-window counter without incrementing it."""
    bucket = f"rec:rl:{key}:{int(time.time() // window_seconds)}"
    redis = get_redis()
    if redis is not None:
        return int(await redis.get(bucket) or 0)
    return _local_windows.get(bucket, (0, 0))[0]


def rate_limit(name: str, limit: int, window_seconds: int = 60):
    async def dependency(request: Request):
        if not await hit(f"{name}:{client_ip(request)}", limit, window_seconds):
            raise HTTPException(429, "Too many requests, please slow down", headers={"Retry-After": str(window_seconds)})
    return dependency
