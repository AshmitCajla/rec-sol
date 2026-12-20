"""Background jobs worker (resume parsing + email): python -m app.workers.jobs_worker

Consumes the bounded Redis job queues with bounded concurrency and bounded retries. Postgres rows are the
source of truth: a periodic recovery sweep re-enqueues work that a lost Redis list or a crashed worker
dropped, so nothing waits forever.
"""
import asyncio
import logging
import signal
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, update, or_, and_
from app.config import get_settings
from app.database import async_session
from app.models import ResumeUpload, EmailMessage, AuditLog
from app.services.privacy import purge_expired
from app.redis_client import get_redis
from app.services.email_service import deliver
from app.services.jobs import QUEUES, enqueue
from app.services.resume_pipeline import process_resume_upload

logger = logging.getLogger("jobs_worker")
HANDLERS = {"resume": process_resume_upload, "email": deliver}
CONCURRENCY = {"resume": 4, "email": 8}
RETRY_DELAYS = [5, 30, 120]
SWEEP_EVERY = 60


async def run_job(queue: str, job_id: str, attempt: int = 0) -> None:
    try:
        await HANDLERS[queue](job_id)
    except Exception as e:
        if attempt >= len(RETRY_DELAYS):
            logger.error("%s job %s failed permanently: %s", queue, job_id, e)
            return
        delay = RETRY_DELAYS[attempt]
        logger.warning("%s job %s failed (%s); retry in %ss", queue, job_id, type(e).__name__, delay)
        await asyncio.sleep(delay)
        await run_job(queue, job_id, attempt + 1)


async def recovery_sweep() -> dict:
    """Re-enqueue stranded work. Stale 'sending' emails are marked failed (delivery unknown) rather than
    re-sent, so a crash never produces a duplicate email without a human deciding to resend."""
    now = datetime.now(timezone.utc)
    counts = {"resume": 0, "email": 0, "email_unknown": 0}
    async with async_session() as db:
        uploads = (await db.execute(select(ResumeUpload.id).where(or_(
            and_(ResumeUpload.status == "queued", ResumeUpload.updated_at < now - timedelta(minutes=2)),
            and_(ResumeUpload.status == "processing", ResumeUpload.updated_at < now - timedelta(minutes=10)),
        )))).scalars().all()
        stale_sending = (await db.execute(update(EmailMessage).where(
            EmailMessage.status == "sending", EmailMessage.created_at < now - timedelta(minutes=10))
            .values(status="failed", secret_link=None,
                    last_error="Worker stopped during hand-off; delivery unknown. Resend if needed.")
            .returning(EmailMessage.id))).scalars().all()
        emails = (await db.execute(select(EmailMessage.id).where(
            EmailMessage.status == "queued", EmailMessage.created_at < now - timedelta(minutes=2)))).scalars().all()
        await db.execute(update(ResumeUpload).where(ResumeUpload.id.in_(uploads), ResumeUpload.status == "processing")
                         .values(status="queued"))
        await db.commit()
    for uid in uploads:
        await enqueue("resume", str(uid))
    for eid in emails:
        await enqueue("email", str(eid))
    counts.update(resume=len(uploads), email=len(emails), email_unknown=len(stale_sending))
    if any(counts.values()):
        logger.info("recovery sweep: %s", counts)
    return counts


async def scheduled_cleanup(redis) -> dict | None:
    """Retention purge on a schedule (CLEANUP_INTERVAL_MINUTES): expired and abandoned recordings, orphaned
    objects and expired personal data. A Redis lock keeps two replicas from running it at the same time."""
    interval = max(1, get_settings().cleanup_interval_minutes) * 60
    if redis is not None and not await redis.set("rs:lock:retention", "1", nx=True, ex=max(60, interval - 30)):
        return None
    try:
        async with async_session() as db:
            counts = await purge_expired(db)
            db.add(AuditLog(action="retention_purge", target_type="system", meta={**counts.as_dict(),
                                                                                  "trigger": "schedule"}))
            await db.commit()
        logger.info("retention cleanup: %s", counts.as_dict())
        return counts.as_dict()
    except Exception as e:  # never kill the worker; the next run retries
        logger.error("retention cleanup failed: %s", type(e).__name__)
        return None


async def scheduled_reminders(redis) -> dict | None:
    """Automatic candidate reminders (app/services/reminders.py). One replica at a time; never raises."""
    from app.services.reminders import send_due_reminders
    interval = max(1, get_settings().reminder_interval_minutes) * 60
    if redis is not None and not await redis.set("rs:lock:reminders", "1", nx=True, ex=max(60, interval - 30)):
        return None
    try:
        async with async_session() as db:
            out = await send_due_reminders(db)
            await db.commit()
        for email_id in out["email_ids"]:
            await enqueue("email", email_id)
        if out["queued"]:
            logger.info("reminders queued: %s", out["by_kind"])
        return out
    except Exception as e:  # noqa: BLE001 - the next run retries; nothing was committed
        logger.error("reminder run failed: %s", type(e).__name__)
        return None


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    get_settings().validate_runtime()
    redis = get_redis()
    if redis is None:
        raise SystemExit("REDIS_URL is required for the jobs worker")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    sems = {q: asyncio.Semaphore(n) for q, n in CONCURRENCY.items()}
    tasks: set[asyncio.Task] = set()
    keys = {v: k for k, v in QUEUES.items()}
    last_sweep = 0.0
    last_cleanup = -1e9
    cleanup_every = max(1, get_settings().cleanup_interval_minutes) * 60
    last_reminders = -1e9
    reminders_every = max(1, get_settings().reminder_interval_minutes) * 60
    logger.info("jobs worker started")
    while not stop.is_set():
        if loop.time() - last_sweep > SWEEP_EVERY:
            last_sweep = loop.time()
            await recovery_sweep()
        if loop.time() - last_cleanup > cleanup_every:
            last_cleanup = loop.time()
            await scheduled_cleanup(redis)
        if loop.time() - last_reminders > reminders_every:
            last_reminders = loop.time()
            await scheduled_reminders(redis)
        # Only take work we have capacity for (backpressure on the worker side).
        ready = [QUEUES[q] for q, sem in sems.items() if not sem.locked()]
        if not ready:
            await asyncio.sleep(0.2)
            continue
        item = await redis.brpop(ready, timeout=2)
        if item is None:
            continue
        queue = keys[item[0]]

        async def guarded(q=queue, job=item[1]):
            async with sems[q]:
                await run_job(q, job)
        task = asyncio.create_task(guarded())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    logger.info("draining %d jobs", len(tasks))
    await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
