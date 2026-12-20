"""Single-use refresh tokens and revocation on sign-out (Redis; an in-process map without Redis, e.g. tests).

Each refresh token has a jti. Using it marks it "used"; using it again after REUSE_GRACE_SECONDS means a copy is
being replayed (theft, or a stale cookie), so every session of the user is revoked. The grace window lets two tabs
that load at the same moment both refresh. Signing out marks the token "revoked". Entries expire with the token.
"""
import time
from app.redis_client import get_redis

REUSE_GRACE_SECONDS = 30
_local: dict[str, tuple[str, float]] = {}


def _key(jti: str) -> str:
    return f"rec:rt:{jti}"


async def _get(jti: str) -> str | None:
    redis = get_redis()
    if redis is not None:
        v = await redis.get(_key(jti))
        return v.decode() if isinstance(v, bytes) else v
    v = _local.get(jti)
    if v and v[1] > time.time():
        return v[0]
    _local.pop(jti, None)
    return None


async def _set(jti: str, value: str, ttl: int, only_if_new: bool = False) -> bool:
    ttl = max(1, ttl)
    redis = get_redis()
    if redis is not None:
        return bool(await redis.set(_key(jti), value, ex=ttl, nx=only_if_new))
    if only_if_new and await _get(jti) is not None:
        return False
    _local[jti] = (value, time.time() + ttl)
    return True


async def consume(payload: dict) -> str:
    """Returns "ok", "grace" (concurrent tab), "reused" (replay: revoke the user) or "revoked" (signed out)."""
    jti, exp = payload.get("jti"), int(payload.get("exp", 0))
    if not jti:
        return "ok"
    ttl = exp - int(time.time())
    if await _set(jti, f"used:{time.time():.0f}", ttl, only_if_new=True):
        return "ok"
    state = await _get(jti) or ""
    if state == "revoked":
        return "revoked"
    if state.startswith("used:") and time.time() - float(state[5:]) <= REUSE_GRACE_SECONDS:
        return "grace"
    return "reused"


async def revoke(payload: dict) -> None:
    jti, exp = payload.get("jti"), int(payload.get("exp", 0))
    if jti:
        await _set(jti, "revoked", exp - int(time.time()))
