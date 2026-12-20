import time
from fastapi import HTTPException, Request
from app.config import get_settings
from app.redis_client import get_redis

_local_windows: dict[str, tuple[int, float]] = {}


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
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


def rate_limit(name: str, limit: int, window_seconds: int = 60):
    async def dependency(request: Request):
        if not await hit(f"{name}:{client_ip(request)}", limit, window_seconds):
            raise HTTPException(429, "Too many requests, please slow down", headers={"Retry-After": str(window_seconds)})
    return dependency
