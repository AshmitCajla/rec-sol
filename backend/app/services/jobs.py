"""Bounded background job queues (Redis lists), with Postgres rows as the source of truth.

Each job is just an id; the handler re-reads state from the database and is idempotent, so a job that is
delivered twice, or re-enqueued by the recovery sweep after a Redis loss or worker crash, is harmless.
Without Redis (development only) jobs run as in-process tasks.
"""
import asyncio
import logging
from typing import Awaitable, Callable
from fastapi import HTTPException
from app.redis_client import get_redis

logger = logging.getLogger(__name__)

QUEUES = {"resume": "rec:jobs:resume", "email": "rec:jobs:email", "import": "rec:jobs:import",
          "campaign": "rec:jobs:campaign"}
MAX_QUEUE_LENGTH = 20_000
_background: set[asyncio.Task] = set()
_local_handlers: dict[str, Callable[[str], Awaitable[None]]] = {}


def register_local_handler(queue: str, handler: Callable[[str], Awaitable[None]]) -> None:
    _local_handlers[queue] = handler


async def enqueue(queue: str, job_id: str) -> None:
    redis = get_redis()
    if redis is None:
        handler = _local_handlers.get(queue)
        if handler is None:
            raise RuntimeError(f"No local handler for queue {queue}")
        task = asyncio.create_task(handler(job_id))
        _background.add(task)
        task.add_done_callback(_background.discard)
        return
    await redis.lpush(QUEUES[queue], job_id)


async def ensure_capacity(queue: str, incoming: int) -> None:
    """Backpressure: refuse new work rather than letting a queue grow without bound."""
    redis = get_redis()
    depth = await redis.llen(QUEUES[queue]) if redis is not None else len(_background)
    if depth + incoming > MAX_QUEUE_LENGTH:
        raise HTTPException(503, "The system is busy processing earlier work. Please try again in a few minutes.",
                            headers={"Retry-After": "120"})


async def depth(queue: str) -> int:
    redis = get_redis()
    return await redis.llen(QUEUES[queue]) if redis is not None else 0
