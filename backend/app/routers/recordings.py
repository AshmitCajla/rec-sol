"""Session recordings: the candidate's browser uploads WebM chunks while the interview runs; recruiters list and
play them on the review page. Disclosed on the consent screen (see app/services/proctoring.py)."""
import re
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_candidate, get_current_user, get_org_candidate
from app.config import get_settings
from app.database import get_db
from app.models import Candidate, RecordingChunk, User
from app.ratelimit import hit

router = APIRouter(prefix="/api", tags=["recordings"])

KINDS = ("session", "screen")
_MIME = re.compile(r"^(video|audio)/webm(;\s*codecs=[\w.,\s]+)?$|^(video|audio)/mp4(;\s*codecs=[\w.,\s\"]+)?$")


@router.post("/candidates/{candidate_id}/recordings/{kind}/{segment}/{seq}")
async def upload_chunk(
    kind: str, segment: int, seq: int, request: Request,
    candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db),
):
    s = get_settings()
    if not s.recording_enabled:
        raise HTTPException(404, "Recording is disabled")
    if kind not in KINDS or segment < 0 or not 0 <= seq < 100_000:
        raise HTTPException(400, "Invalid recording chunk")
    if candidate.consent_given_at is None or candidate.erased_at is not None:
        raise HTTPException(403, "Recording requires consent")
    mime = (request.headers.get("content-type") or "").strip()
    if not _MIME.match(mime):
        raise HTTPException(415, "Recordings must be WebM or MP4")
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty chunk")
    if len(data) > s.recording_max_chunk_bytes:
        raise HTTPException(413, "Chunk too large")
    if not await hit(f"recording:{candidate.id}", 120, 60):
        raise HTTPException(429, "Too many chunks")
    used = (await db.execute(select(func.coalesce(func.sum(RecordingChunk.size), 0))
                             .where(RecordingChunk.candidate_id == candidate.id))).scalar()
    if used + len(data) > s.recording_max_candidate_mb * 1024 * 1024:
        raise HTTPException(413, "Recording storage limit reached for this interview")
    # Idempotent: a chunk retried after a network error is stored once.
    await db.execute(insert(RecordingChunk).values(
        id=uuid.uuid4(), candidate_id=candidate.id, kind=kind, segment=segment, seq=seq, mime=mime,
        size=len(data), data=data).on_conflict_do_nothing(constraint="uq_recording_chunk"))
    return {"status": "stored"}


@router.get("/candidates/{candidate_id}/recordings")
async def list_recordings(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    rows = (await db.execute(
        select(RecordingChunk.kind, RecordingChunk.segment, func.min(RecordingChunk.mime), func.count(),
               func.sum(RecordingChunk.size), func.min(RecordingChunk.created_at), func.max(RecordingChunk.created_at),
               func.max(RecordingChunk.seq))
        .where(RecordingChunk.candidate_id == candidate_id)
        .group_by(RecordingChunk.kind, RecordingChunk.segment)
        .order_by(func.min(RecordingChunk.created_at)))).all()
    return [{"kind": k, "segment": str(seg), "mime": mime, "chunks": n, "bytes": int(size),
             "started_at": first.isoformat(), "ended_at": last.isoformat(),
             # A gap means a chunk never arrived (network loss); playback stops at the gap.
             "complete": n == max_seq + 1}
            for k, seg, mime, n, size, first, last, max_seq in rows]


@router.get("/candidates/{candidate_id}/recordings/{kind}/{segment}")
async def get_recording(candidate_id: uuid.UUID, kind: str, segment: int,
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    chunks = (await db.execute(
        select(RecordingChunk.seq, RecordingChunk.mime, RecordingChunk.data)
        .where(RecordingChunk.candidate_id == candidate_id, RecordingChunk.kind == kind,
               RecordingChunk.segment == segment)
        .order_by(RecordingChunk.seq))).all()
    if not chunks:
        raise HTTPException(404, "Recording not found")
    # Chunks of one MediaRecorder run join into one playable file, up to the first missing chunk.
    parts = []
    for expected, (seq, _, data) in enumerate(chunks):
        if seq != expected:
            break
        parts.append(data)
    return Response(b"".join(parts), media_type=chunks[0][1].split(";")[0],
                    headers={"Cache-Control": "private, no-store"})
