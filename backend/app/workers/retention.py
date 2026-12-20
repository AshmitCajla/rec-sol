"""Retention purge. Run daily from a scheduler (cron, Render cron job):

    python -m app.workers.retention            # apply
    python -m app.workers.retention --dry-run  # report only
"""
import argparse
import asyncio
import json
from app.database import async_session, engine
from app.models import AuditLog
from app.services.privacy import purge_expired


async def main(dry_run: bool) -> None:
    async with async_session() as db:
        counts = await purge_expired(db, dry_run=dry_run)
        if not dry_run:
            db.add(AuditLog(action="retention_purge", target_type="system", meta=counts.as_dict()))
            await db.commit()
    await engine.dispose()
    print(json.dumps({"dry_run": dry_run, **counts.as_dict()}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    asyncio.run(main(ap.parse_args().dry_run))
