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
from app.models import ResumeUpload, EmailMessage, AuditLog, CandidateImport, Interview
from app.services.privacy import purge_expired
from app.redis_client import get_redis
from app.services.email_service import deliver
from app.services.jobs import QUEUES, enqueue
from app.services.resume_pipeline import process_resume_upload
from app.services.candidate_import import run_import_job
from app.services.campaign import run_campaign_job, campaign_tick

logger = logging.getLogger("jobs_worker")
HANDLERS = {"resume": process_resume_upload, "email": deliver, "import": run_import_job, "campaign": run_campaign_job}
# Email concurrency is also capped globally by EMAIL_MAX_PER_MINUTE; campaign jobs only queue emails.
CONCURRENCY = {"resume": 4, "email": 8, "import": 2, "campaign": 2}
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
    counts = {"resume": 0, "email": 0, "email_unknown": 0, "imports": 0}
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
        # Imports: a worker that died mid-stage leaves 'parsing'/'validating_run'; put them back one step.
        stale = now - timedelta(minutes=10)
        await db.execute(update(CandidateImport).where(CandidateImport.status == "parsing",
                                                       CandidateImport.updated_at < stale).values(status="uploaded"))
        await db.execute(update(CandidateImport).where(CandidateImport.status == "validating_run",
                                                       CandidateImport.updated_at < stale).values(status="validating"))
        imports = (await db.execute(select(CandidateImport.id).where(
            CandidateImport.status.in_(("uploaded", "validating", "importing")),
            CandidateImport.updated_at < now - timedelta(minutes=2)))).scalars().all()
        campaigns = (await db.execute(select(Interview.id).where(Interview.campaign_status == "launched"))).scalars().all()
        await db.commit()
    for uid in uploads:
        await enqueue("resume", str(uid))
    for eid in emails:
        await enqueue("email", str(eid))
    for iid in imports:
        await enqueue("import", str(iid))
    for cid in campaigns:  # idempotent: only never-invited, reviewed candidates are picked up
        await enqueue("campaign", str(cid))
    counts.update(resume=len(uploads), email=len(emails), email_unknown=len(stale_sending), imports=len(imports))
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


async def scheduled_campaign_tick(redis) -> dict | None:
    """Invitation expiry, deadline closing and automatic campaign reports. One replica at a time."""
    if redis is not None and not await redis.set("rs:lock:campaign_tick", "1", nx=True,
                                                 ex=max(30, get_settings().campaign_tick_seconds - 5)):
        return None
    try:
        out = await campaign_tick()
        if any(out.values()):
            logger.info("campaign tick: %s", out)
        return out
    except Exception as e:  # never kill the worker
        logger.error("campaign tick failed: %s", type(e).__name__)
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
    last_tick = -1e9
    cleanup_every = max(1, get_settings().cleanup_interval_minutes) * 60
    logger.info("jobs worker started")
    while not stop.is_set():
        if loop.time() - last_sweep > SWEEP_EVERY:
            last_sweep = loop.time()
            await recovery_sweep()
        if loop.time() - last_tick > get_settings().campaign_tick_seconds:
            last_tick = loop.time()
            await scheduled_campaign_tick(redis)
        if loop.time() - last_cleanup > cleanup_every:
            last_cleanup = loop.time()
            await scheduled_cleanup(redis)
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
