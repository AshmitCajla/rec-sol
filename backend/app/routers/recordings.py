"""Session recordings.

Candidate browser: uploads encrypted-at-rest WebM/MP4 chunks every few seconds while the interview runs, and
finalises each segment when it stops. Uploads are refused before consent, after consent is withdrawn and after a
withdrawal. Recruiters (same organisation only) list segments and get a short-lived signed playback URL; the URL
streams the decrypted media with HTTP Range support so the player can seek. No recording URL is ever public.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
import jwt
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_candidate, get_current_user, get_org_candidate, audit
from app.config import get_settings
from app.services.media_storage import recording_active
from app.database import get_db, async_session
from app.models import Candidate, Conversation, ConversationState, Interview, Organization, RecordingSegment, User
from app.ratelimit import hit
from app.services.recordings import (
    get_or_create_segment, store_chunk, contiguous_chunks, read_chunk, finalize_status, MediaStorageError,
)

router = APIRouter(prefix="/api", tags=["recordings"])

KINDS = ("session", "screen")
_MIME = re.compile(r"^(video|audio)/webm(;\s*codecs=[\w.,\s]+)?$|^(video|audio)/mp4(;\s*codecs=[\w.,\s\"]+)?$")
FINAL_FLUSH_GRACE = timedelta(minutes=2)
_MEDIA_TOKEN_TYPE = "media"


def _looks_like_media(mime: str, data: bytes) -> bool:
    if "webm" in mime:
        return data[:4] == b"\x1a\x45\xdf\xa3"
    return data[4:8] == b"ftyp"


async def _upload_allowed(db: AsyncSession, candidate: Candidate) -> Conversation:
    if candidate.consent_given_at is None or candidate.erased_at is not None:
        raise HTTPException(403, "Recording requires consent")
    if candidate.consent_withdrawn_at is not None:
        raise HTTPException(403, "Consent to recording was withdrawn")
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate.id))).scalar_one()
    now = datetime.now(timezone.utc)
    # The browser flushes its last few seconds when the interview stops. When the disclosed policy keeps the
    # recording of a candidate who left early, accept that final flush for a short grace period.
    flushing = (conv.state == ConversationState.WITHDRAWN and conv.termination_reason == "candidate_requested_exit"
                and get_settings().recording_on_withdrawal == "retain" and conv.terminated_at is not None
                and now - conv.terminated_at <= FINAL_FLUSH_GRACE)
    if conv.state in (ConversationState.WITHDRAWN, ConversationState.DECLINED, ConversationState.FAILED) and not flushing:
        raise HTTPException(409, "This interview has ended")
    if conv.state == ConversationState.COMPLETED and candidate.completed_at and \
            now - candidate.completed_at > FINAL_FLUSH_GRACE:
        raise HTTPException(409, "This interview has ended")
    return conv


class SegmentDone(BaseModel):
    final_seq: int | None = Field(default=None, ge=-1, lt=100_000)


@router.post("/candidates/{candidate_id}/recordings/{kind}/{segment}/complete")
async def complete_segment(kind: str, segment: int, body: SegmentDone,
                           candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db)):
    seg = (await db.execute(select(RecordingSegment).where(
        RecordingSegment.candidate_id == candidate.id, RecordingSegment.kind == kind,
        RecordingSegment.segment == segment).with_for_update())).scalar_one_or_none()
    if seg is None:
        return {"status": "unknown"}
    if seg.status in ("recording", "partial"):
        seg.status = finalize_status(seg, body.final_seq)
        seg.ended_at = seg.last_chunk_at or datetime.now(timezone.utc)
    return {"status": seg.status}


@router.post("/candidates/{candidate_id}/recordings/{kind}/{segment}/{seq}")
async def upload_chunk(
    kind: str, segment: int, seq: int, request: Request,
    candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db),
):
    s = get_settings()
    if not recording_active():
        raise HTTPException(404, "Recording is disabled")
    if kind not in KINDS or not 0 <= segment < 2**62 or not 0 <= seq < 100_000:
        raise HTTPException(400, "Invalid recording chunk")
    await _upload_allowed(db, candidate)
    mime = (request.headers.get("content-type") or "").strip()
    if not _MIME.match(mime):
        raise HTTPException(415, "Recordings must be WebM or MP4")
    # Read with a cap: a chunked upload has no Content-Length, so the body-size middleware cannot stop it.
    buf = bytearray()
    async for part in request.stream():
        buf.extend(part)
        if len(buf) > s.recording_max_chunk_bytes:
            raise HTTPException(413, "Chunk too large")
    data = bytes(buf)
    if not data:
        raise HTTPException(400, "Empty chunk")
    if seq == 0 and not _looks_like_media(mime, data):
        raise HTTPException(415, "The first chunk is not a WebM/MP4 stream")
    if not await hit(f"recording:{candidate.id}", 240, 60):
        raise HTTPException(429, "Too many chunks")

    now = datetime.now(timezone.utc)
    started_at = now
    try:
        # Client start time, already corrected to the server clock by the browser (see useSessionRecorder).
        client_ms = int(request.headers.get("x-segment-started-at") or 0)
        if client_ms and abs(client_ms / 1000 - now.timestamp()) < 6 * 3600:
            started_at = datetime.fromtimestamp(client_ms / 1000, timezone.utc)
    except ValueError:
        pass
    org = (await db.execute(select(Organization).join(Interview, Interview.org_id == Organization.id)
                            .where(Interview.id == candidate.interview_id))).scalar_one()
    seg = await get_or_create_segment(db, candidate_id=candidate.id, org=org, kind=kind, segment=segment, mime=mime,
                                      started_at=started_at)
    if seg.status == "deleted":
        raise HTTPException(409, "This recording was deleted")
    total = sum((await db.execute(select(RecordingSegment.bytes).where(
        RecordingSegment.candidate_id == candidate.id))).scalars().all())
    if total + len(data) > s.recording_max_candidate_mb * 1024 * 1024:
        raise HTTPException(413, "Recording storage limit reached for this interview")
    try:
        stored = await store_chunk(db, seg, seq, data, mime)
    except MediaStorageError:
        raise HTTPException(503, "Recording storage is unavailable; the chunk will be retried")
    return {"status": "stored" if stored else "duplicate", "segment_id": str(seg.id)}


def _segment_out(seg: RecordingSegment) -> dict:
    duration = None
    end = seg.ended_at or seg.last_chunk_at
    if end and seg.started_at:
        duration = max(0.0, (end - seg.started_at).total_seconds())
    return {"id": str(seg.id), "kind": seg.kind, "segment": str(seg.segment), "mime": seg.mime,
            "status": seg.status, "chunks": seg.chunks, "bytes": int(seg.bytes or 0),
            "started_at": seg.started_at.isoformat() if seg.started_at else None,
            "ended_at": end.isoformat() if end else None, "duration_seconds": duration,
            "retention_days": seg.retention_days, "expires_at": seg.expires_at.isoformat(),
            "deleted_at": seg.deleted_at.isoformat() if seg.deleted_at else None,
            "deletion_reason": seg.deletion_reason, "complete": seg.status == "complete"}


@router.get("/candidates/{candidate_id}/recordings")
async def list_recordings(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    rows = (await db.execute(select(RecordingSegment).where(RecordingSegment.candidate_id == candidate_id)
                             .order_by(RecordingSegment.started_at))).scalars().all()
    return [_segment_out(r) for r in rows]


def _sign(seg: RecordingSegment, user: User) -> tuple[str, datetime]:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(seconds=s.media_url_ttl_seconds)
    token = jwt.encode({"type": _MEDIA_TOKEN_TYPE, "sub": str(seg.id), "org": str(seg.org_id), "uid": str(user.id),
                        "exp": exp}, s.jwt_secret_key + ":media", algorithm=s.jwt_algorithm)
    return token, exp


@router.post("/candidates/{candidate_id}/recordings/{segment_id}/playback")
async def playback_url(candidate_id: uuid.UUID, segment_id: uuid.UUID, request: Request,
                       user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """A signed, short-lived URL for one segment. Tenant-scoped: the segment must belong to the user's org."""
    await get_org_candidate(candidate_id, user, db)
    seg = (await db.execute(select(RecordingSegment).where(
        RecordingSegment.id == segment_id, RecordingSegment.candidate_id == candidate_id,
        RecordingSegment.org_id == user.org_id))).scalar_one_or_none()
    if seg is None or seg.deleted_at is not None:
        raise HTTPException(404, "Recording not found or deleted")
    token, exp = _sign(seg, user)
    audit(db, user, "recording_playback_issued", "recording_segment", seg.id, {"candidate_id": str(candidate_id)}, request)
    return {"url": f"/api/media/{token}", "expires_at": exp.isoformat(), "mime": seg.mime.split(";")[0]}


_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


@router.get("/media/{token}")
async def stream_media(token: str, request: Request):
    s = get_settings()
    try:
        claims = jwt.decode(token, s.jwt_secret_key + ":media", algorithms=[s.jwt_algorithm])
        if claims.get("type") != _MEDIA_TOKEN_TYPE:
            raise jwt.InvalidTokenError("wrong type")
        seg_id = uuid.UUID(claims["sub"])
        org_id = uuid.UUID(claims["org"])
        user_id = uuid.UUID(claims["uid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(403, "This playback link is invalid or has expired")
    async with async_session() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if user is None or not user.is_active or user.org_id != org_id:
            raise HTTPException(403, "This playback link is no longer valid")
        seg = (await db.execute(select(RecordingSegment).where(
            RecordingSegment.id == seg_id, RecordingSegment.org_id == org_id))).scalar_one_or_none()
        if seg is None or seg.deleted_at is not None:
            raise HTTPException(404, "Recording not found or deleted")
        chunks = await contiguous_chunks(db, seg)
        mime = seg.mime.split(";")[0]
        db.expunge_all()
    if not chunks:
        raise HTTPException(404, "Recording has no media yet")
    total = sum(c.size for c in chunks)
    start, end = 0, total - 1
    status = 200
    rng = request.headers.get("range")
    if rng:
        m = _RANGE.match(rng.strip())
        if not m or (not m.group(1) and not m.group(2)):
            raise HTTPException(416, "Invalid range", headers={"Content-Range": f"bytes */{total}"})
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
        else:
            start = max(0, total - int(m.group(2)))
        if start >= total or start > end:
            raise HTTPException(416, "Range not satisfiable", headers={"Content-Range": f"bytes */{total}"})
        status = 206

    async def body():
        offset = 0
        for c in chunks:
            c_start, c_end = offset, offset + c.size - 1
            offset += c.size
            if c_end < start or c_start > end:
                continue
            data = await read_chunk(c)
            yield data[max(0, start - c_start): min(c.size, end - c_start + 1)]

    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1),
               "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
               "Content-Disposition": "inline"}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return StreamingResponse(body(), status_code=status, media_type=mime, headers=headers)


