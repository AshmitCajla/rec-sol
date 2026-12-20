"""Session recording lifecycle: chunk storage, segment metadata, playback assembly, deletion and retention.

Retention (STRICT): media expires RECORDING_RETENTION_DAYS (default 7, maximum 10) after the segment started;
an organisation can only shorten it. Expired media, partial/abandoned segments and failed-upload leftovers are
deleted permanently by purge_media() (scheduled hourly by the jobs worker, and by the retention CLI). Every
deletion is written to the audit log. Transcripts and evaluations follow their own, separate retention.
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, update, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import get_settings, MAX_RECORDING_RETENTION_DAYS
from app.models import RecordingChunk, RecordingSegment, AuditLog, Organization
from app.services.media_storage import (
    get_storage, seal, open_sealed, chunk_key, candidate_prefix, segment_prefix, MediaStorageError, storage_status,
)

logger = logging.getLogger(__name__)


def retention_days(org: Organization | None) -> int:
    """The org's chosen media retention, never longer than the deployment maximum (itself at most 10 days)."""
    cap = min(get_settings().recording_retention_days, MAX_RECORDING_RETENTION_DAYS)
    chosen = (org.settings or {}).get("recording_retention_days") if org is not None else None
    if isinstance(chosen, int) and 1 <= chosen <= cap:
        return chosen
    return cap


def _aad(candidate_id, kind: str, segment: int, seq: int) -> bytes:
    return f"{candidate_id}:{kind}:{segment}:{seq}".encode()


async def get_or_create_segment(db: AsyncSession, *, candidate_id, org: Organization, kind: str, segment: int,
                                mime: str, started_at: datetime) -> RecordingSegment:
    days = retention_days(org)
    await db.execute(insert(RecordingSegment).values(
        id=uuid.uuid4(), candidate_id=candidate_id, org_id=org.id, kind=kind, segment=segment, mime=mime,
        started_at=started_at, status="recording", retention_days=days,
        expires_at=started_at + timedelta(days=days),
    ).on_conflict_do_nothing(constraint="uq_recording_segment"))
    return (await db.execute(select(RecordingSegment).where(
        RecordingSegment.candidate_id == candidate_id, RecordingSegment.kind == kind,
        RecordingSegment.segment == segment).with_for_update())).scalar_one()


async def store_chunk(db: AsyncSession, seg: RecordingSegment, seq: int, data: bytes, mime: str) -> bool:
    """Store one chunk. Idempotent: a retried chunk is stored once. Returns False for a duplicate."""
    exists = (await db.execute(select(RecordingChunk.id).where(
        RecordingChunk.segment_id == seg.id, RecordingChunk.seq == seq))).scalar_one_or_none()
    if exists is not None:
        return False
    key = chunk_key(seg.org_id, seg.candidate_id, seg.kind, seg.segment, seq)
    await get_storage().put(key, seal(data, _aad(seg.candidate_id, seg.kind, seg.segment, seq)))
    inserted = (await db.execute(insert(RecordingChunk).values(
        id=uuid.uuid4(), candidate_id=seg.candidate_id, kind=seg.kind, segment=seg.segment, seq=seq, mime=mime,
        size=len(data), storage_key=key, segment_id=seg.id,
    ).on_conflict_do_nothing(constraint="uq_recording_chunk").returning(RecordingChunk.id))).scalar_one_or_none()
    if inserted is None:
        return False
    now = datetime.now(timezone.utc)
    seg.chunks = (seg.chunks or 0) + 1
    seg.bytes = (seg.bytes or 0) + len(data)
    seg.last_chunk_at = now
    return True


async def contiguous_chunks(db: AsyncSession, seg: RecordingSegment) -> list[RecordingChunk]:
    rows = (await db.execute(select(RecordingChunk).where(RecordingChunk.segment_id == seg.id)
                             .order_by(RecordingChunk.seq))).scalars().all()
    out = []
    for expected, c in enumerate(rows):
        if c.seq != expected:
            break
        out.append(c)
    return out


async def read_chunk(c: RecordingChunk) -> bytes:
    if c.data is not None:  # legacy row stored in Postgres
        return c.data
    blob = await get_storage().get(c.storage_key)
    return open_sealed(blob, _aad(c.candidate_id, c.kind, c.segment, c.seq))


def finalize_status(seg: RecordingSegment, final_seq: int | None) -> str:
    if final_seq is not None and seg.chunks == final_seq + 1:
        return "complete"
    return "partial"


@dataclass
class DeletionResult:
    segments: int = 0
    objects: int = 0
    chunk_rows: int = 0


async def delete_segments(db: AsyncSession, segments: list[RecordingSegment], reason: str) -> DeletionResult:
    result = DeletionResult()
    now = datetime.now(timezone.utc)
    storage = get_storage()
    for seg in segments:
        try:
            result.objects += await storage.delete_prefix(segment_prefix(seg.org_id, seg.candidate_id, seg.kind, seg.segment))
        except Exception:  # noqa: BLE001
            # Keep the row 'recording'/'partial' so the next run retries; never report media deleted when it is not.
            logger.exception("Could not delete media for segment %s; will retry", seg.id)
            continue
        result.chunk_rows += (await db.execute(delete(RecordingChunk).where(RecordingChunk.segment_id == seg.id))).rowcount or 0
        seg.status, seg.deleted_at, seg.deletion_reason = "deleted", now, reason
        seg.chunks, seg.bytes = 0, 0
        result.segments += 1
    return result


async def delete_candidate_media(db: AsyncSession, candidate_id, org_id, reason: str, user_id=None) -> DeletionResult:
    """Delete all recording media of one candidate now (consent withdrawn, withdrawal policy, erasure)."""
    segments = (await db.execute(select(RecordingSegment).where(
        RecordingSegment.candidate_id == candidate_id, RecordingSegment.deleted_at.is_(None)))).scalars().all()
    result = await delete_segments(db, list(segments), reason)
    # Legacy chunks (bytes in Postgres, no segment row) and any stray objects under the candidate prefix.
    result.chunk_rows += (await db.execute(delete(RecordingChunk).where(RecordingChunk.candidate_id == candidate_id))).rowcount or 0
    try:
        result.objects += await get_storage().delete_prefix(candidate_prefix(org_id, candidate_id))
    except Exception:  # noqa: BLE001
        logger.exception("Could not sweep media prefix for candidate %s", candidate_id)
    db.add(AuditLog(org_id=org_id, user_id=user_id, action="recording_media_deleted", target_type="candidate",
                    target_id=candidate_id, meta={"reason": reason, "segments": result.segments,
                                                  "objects": result.objects, "chunk_rows": result.chunk_rows}))
    return result


@dataclass
class MediaPurge:
    expired_segments: int = 0
    objects: int = 0
    chunk_rows: int = 0
    legacy_chunks: int = 0
    abandoned_closed: int = 0
    orphans: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


async def purge_media(db: AsyncSession, now: datetime | None = None, dry_run: bool = False) -> MediaPurge:
    s, now, out = get_settings(), now or datetime.now(timezone.utc), MediaPurge()

    # 1. Segments that stopped receiving chunks without being finalised (crash, closed tab): close as partial.
    stale = now - timedelta(minutes=s.recording_abandon_minutes)
    abandoned = (await db.execute(select(RecordingSegment).where(
        RecordingSegment.status == "recording",
        func.coalesce(RecordingSegment.last_chunk_at, RecordingSegment.started_at) < stale))).scalars().all()
    out.abandoned_closed = len(abandoned)
    if not dry_run:
        for seg in abandoned:
            seg.status, seg.ended_at = "partial", seg.last_chunk_at or seg.started_at

    # 2. Expired media, whatever its status (complete, partial, still 'recording').
    expired = (await db.execute(select(RecordingSegment).where(
        RecordingSegment.deleted_at.is_(None), RecordingSegment.expires_at <= now))).scalars().all()
    out.expired_segments = len(expired)
    if expired and not dry_run:
        by_org: dict = {}
        for seg in expired:
            by_org.setdefault((seg.org_id, seg.candidate_id), []).append(seg)
        for (org_id, candidate_id), segs in by_org.items():
            r = await delete_segments(db, segs, "retention_expired")
            out.objects += r.objects
            out.chunk_rows += r.chunk_rows
            db.add(AuditLog(org_id=org_id, action="recording_media_deleted", target_type="candidate",
                            target_id=candidate_id, meta={"reason": "retention_expired", "segments": r.segments,
                                                          "objects": r.objects}))

    # 3. Legacy chunks stored in Postgres (before object storage) older than the maximum retention.
    legacy_cutoff = now - timedelta(days=MAX_RECORDING_RETENTION_DAYS)
    q = (RecordingChunk.segment_id.is_(None)) & (RecordingChunk.created_at < legacy_cutoff)
    if dry_run:
        out.legacy_chunks = (await db.execute(select(func.count()).select_from(RecordingChunk).where(q))).scalar() or 0
    else:
        out.legacy_chunks = (await db.execute(delete(RecordingChunk).where(q))).rowcount or 0

    # 4. Objects with no live row (failed uploads, crashed writes) older than the maximum retention + 1 day.
    if not dry_run:
        try:
            out.orphans = await get_storage().sweep((MAX_RECORDING_RETENTION_DAYS + 1) * 86400)
        except Exception:  # noqa: BLE001
            logger.exception("Orphan media sweep failed; will retry next run")
    return out


async def org_retention_summary(db: AsyncSession, org: Organization) -> dict:
    row = (await db.execute(select(func.count(), func.coalesce(func.sum(RecordingSegment.bytes), 0),
                                   func.min(RecordingSegment.expires_at))
                            .where(RecordingSegment.org_id == org.id, RecordingSegment.deleted_at.is_(None)))).first()
    return {"retention_days": retention_days(org), "max_retention_days": min(get_settings().recording_retention_days,
                                                                            MAX_RECORDING_RETENTION_DAYS),
            "deployment_max_days": MAX_RECORDING_RETENTION_DAYS, "live_segments": row[0], "live_bytes": int(row[1]),
            "next_expiry": row[2].isoformat() if row[2] else None,
            "storage_backend": get_settings().media_storage_backend,
            "encrypted_at_rest": bool(get_settings().media_encryption_key) or get_settings().media_storage_backend == "s3",
            "on_withdrawal": get_settings().recording_on_withdrawal,
            "storage": await storage_status()}


__all__ = ["retention_days", "get_or_create_segment", "store_chunk", "contiguous_chunks", "read_chunk",
           "finalize_status", "delete_candidate_media", "purge_media", "org_retention_summary", "MediaStorageError"]
