"""Cross-instance interview session coordination (Redis), with single-process fallbacks.

- Registry: one live owner connection per candidate; a reconnect anywhere takes over.
- Global cap on connected sessions, counted per candidate across all instances.
- Per-candidate lock so only one turn is processed at a time, whichever instance holds the socket.
"""
import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from app.config import get_settings
from app.redis_client import get_redis

SESSION_TTL = 90
SESSIONS_KEY = "rec:ws:sessions"
LOCK_TTL_MS = 180_000

_RELEASE_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""
_UNREGISTER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  redis.call('DEL', KEYS[1])
  redis.call('ZREM', KEYS[2], ARGV[2])
  return 1
end
return 0
"""
_REGISTER = """
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ARGV[3])
local existing = redis.call('ZSCORE', KEYS[2], ARGV[2])
if (not existing) and redis.call('ZCARD', KEYS[2]) >= tonumber(ARGV[5]) then return 0 end
redis.call('ZADD', KEYS[2], ARGV[4], ARGV[2])
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[6])
return 1
"""


class LockBusy(Exception):
    pass


class SessionRegistry:
    def __init__(self):
        self._owners: dict[str, str] = {}
        self._local_locks: dict[str, asyncio.Lock] = {}
        self._revoked: set[str] = set()

    @staticmethod
    def _owner_key(cid: str) -> str:
        return f"rec:ws:owner:{cid}"

    async def register(self, cid: uuid.UUID, conn_id: str) -> bool:
        cid_s, cap = str(cid), get_settings().max_ws_sessions
        redis = get_redis()
        if redis is None:
            if cid_s not in self._owners and len(self._owners) >= cap:
                return False
            self._owners[cid_s] = conn_id
            return True
        now = time.time()
        return bool(await redis.eval(_REGISTER, 2, self._owner_key(cid_s), SESSIONS_KEY,
                                     conn_id, cid_s, now, now + SESSION_TTL, cap, SESSION_TTL))

    async def touch(self, cid: uuid.UUID, conn_id: str) -> bool:
        cid_s = str(cid)
        redis = get_redis()
        if redis is None:
            return self._owners.get(cid_s) == conn_id
        if await redis.get(self._owner_key(cid_s)) != conn_id:
            return False
        await redis.expire(self._owner_key(cid_s), SESSION_TTL)
        await redis.zadd(SESSIONS_KEY, {cid_s: time.time() + SESSION_TTL})
        return True

    async def is_owner(self, cid: uuid.UUID, conn_id: str) -> bool:
        redis = get_redis()
        if redis is None:
            return self._owners.get(str(cid)) == conn_id
        return await redis.get(self._owner_key(str(cid))) == conn_id

    async def unregister(self, cid: uuid.UUID, conn_id: str) -> bool:
        cid_s = str(cid)
        redis = get_redis()
        if redis is None:
            if self._owners.get(cid_s) == conn_id:
                del self._owners[cid_s]
                return True
            return False
        return bool(await redis.eval(_UNREGISTER, 2, self._owner_key(cid_s), SESSIONS_KEY, conn_id, cid_s))

    @staticmethod
    def _revoked_key(cid: str) -> str:
        return f"rec:ws:revoked:{cid}"

    async def revoke(self, cid: uuid.UUID) -> None:
        """Force any live socket for this candidate to close on its next message."""
        cid_s = str(cid)
        redis = get_redis()
        if redis is None:
            self._owners.pop(cid_s, None)
            self._revoked.add(cid_s)
            return
        await redis.set(self._revoked_key(cid_s), "1", ex=SESSION_TTL * 2)
        await redis.delete(self._owner_key(cid_s))
        await redis.zrem(SESSIONS_KEY, cid_s)

    async def was_revoked(self, cid: uuid.UUID) -> bool:
        redis = get_redis()
        if redis is None:
            return str(cid) in self._revoked
        return bool(await redis.exists(self._revoked_key(str(cid))))

    async def clear_revoked(self, cid: uuid.UUID) -> None:
        redis = get_redis()
        if redis is None:
            self._revoked.discard(str(cid))
            return
        await redis.delete(self._revoked_key(str(cid)))

    async def count(self) -> int:
        redis = get_redis()
        if redis is None:
            return len(self._owners)
        await redis.zremrangebyscore(SESSIONS_KEY, "-inf", time.time())
        return await redis.zcard(SESSIONS_KEY)

    @asynccontextmanager
    async def candidate_lock(self, cid: uuid.UUID, wait_seconds: float = 5.0):
        redis = get_redis()
        if redis is None:
            lock = self._local_locks.setdefault(str(cid), asyncio.Lock())
            try:
                await asyncio.wait_for(lock.acquire(), timeout=wait_seconds)
            except asyncio.TimeoutError:
                raise LockBusy(str(cid))
            try:
                yield
            finally:
                lock.release()
            return
        key, token = f"rec:lock:candidate:{cid}", uuid.uuid4().hex
        deadline = time.monotonic() + wait_seconds
        while not await redis.set(key, token, nx=True, px=LOCK_TTL_MS):
            if time.monotonic() >= deadline:
                raise LockBusy(str(cid))
            await asyncio.sleep(0.1)
        try:
            yield
        finally:
            await redis.eval(_RELEASE_IF_OWNER, 1, key, token)


sessions = SessionRegistry()
