"""Evaluation worker: python -m app.workers.evaluation_worker

Consumes the Redis evaluation queue with bounded concurrency. Run one or more instances
separately from the web processes so long evaluations never block interview turns.
"""
import asyncio
import json
import logging
import signal
import uuid
from app.config import get_settings
from app.redis_client import get_redis
from app.services.eval_queue import QUEUE_KEY, MAX_ATTEMPTS, enqueue_evaluation, process_one

logger = logging.getLogger("evaluation_worker")
CONCURRENCY = 4


async def handle(payload: dict, sem: asyncio.Semaphore) -> None:
    async with sem:
        cid, attempt = uuid.UUID(payload["candidate_id"]), payload.get("attempt", 0)
        try:
            await process_one(cid)
            logger.info(f"evaluated {cid}")
        except Exception as e:
            if attempt + 1 >= MAX_ATTEMPTS:
                logger.error(f"giving up on {cid}: {e}")
                await get_redis().delete(f"rec:eval:pending:{cid}")
                return
            delay = min(2 ** attempt, 60)
            logger.warning(f"evaluation {cid} failed ({e}); retry {attempt + 1} in {delay}s")
            await asyncio.sleep(delay)
            await enqueue_evaluation(cid, attempt + 1)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    get_settings().validate_runtime()
    redis = get_redis()
    if redis is None:
        raise SystemExit("REDIS_URL is required for the evaluation worker")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    sem = asyncio.Semaphore(CONCURRENCY)
    tasks: set[asyncio.Task] = set()
    logger.info("evaluation worker started")
    while not stop.is_set():
        item = await redis.brpop(QUEUE_KEY, timeout=2)
        if item is None:
            continue
        task = asyncio.create_task(handle(json.loads(item[1]), sem))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
