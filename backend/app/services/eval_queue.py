import asyncio
import json
import logging
import uuid
from app.redis_client import get_redis

logger = logging.getLogger(__name__)

QUEUE_KEY = "rec:eval:queue"
MAX_ATTEMPTS = 6
_background: set[asyncio.Task] = set()


async def enqueue_evaluation(candidate_id: uuid.UUID, attempt: int = 0) -> None:
    redis = get_redis()
    if redis is None:
        # Development fallback: run in-process. Production requires Redis + the worker.
        task = asyncio.create_task(run_with_retries(candidate_id))
        _background.add(task)
        task.add_done_callback(_background.discard)
        return
    if attempt == 0 and not await redis.set(f"rec:eval:pending:{candidate_id}", "1", nx=True, ex=3600):
        return
    await redis.lpush(QUEUE_KEY, json.dumps({"candidate_id": str(candidate_id), "attempt": attempt}))


async def process_one(candidate_id: uuid.UUID) -> None:
    from app.services.evaluation_service import evaluation_engine
    await evaluation_engine.generate_evaluation(candidate_id)
    redis = get_redis()
    if redis is not None:
        await redis.delete(f"rec:eval:pending:{candidate_id}")


async def run_with_retries(candidate_id: uuid.UUID) -> None:
    for attempt in range(MAX_ATTEMPTS):
        try:
            await process_one(candidate_id)
            return
        except Exception as e:
            logger.warning(f"Evaluation for {candidate_id} failed (attempt {attempt + 1}): {e}")
            await asyncio.sleep(min(2 ** attempt, 60))
    logger.error(f"Evaluation for {candidate_id} gave up after {MAX_ATTEMPTS} attempts")


async def queue_depth() -> int:
    redis = get_redis()
    return await redis.llen(QUEUE_KEY) if redis is not None else len(_background)
