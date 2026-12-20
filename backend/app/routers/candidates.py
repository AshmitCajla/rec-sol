import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import (
    get_current_user, get_current_candidate, get_org_candidate, get_org_interview,
    create_candidate_token, hash_token, audit,
)
from app.config import get_settings
from app.database import get_db
from app.models import (
    Interview, Candidate, CandidateBatch, Conversation, Message, User,
    CandidateStatus, ConversationState, InterviewStatus, ProctoringViolation, UserRole,
    ResumeUpload, EmailMessage,
)
from app.services.email_service import queue_email, recent_email_exists
from app.services import email_templates
from app.services.campaign import invite_expiry
from app.services.jobs import enqueue, ensure_capacity
from app.services.proctoring import EVENT_TYPES, policy as proctoring_policy
from app.services.pipeline import set_stage, STAGES
from app.services.conversation_state import advance_pre_start
from app.services.resume_pipeline import sniff, file_digest
from app.services.privacy import erase_candidate
from app.ratelimit import rate_limit, hit
from app.schemas import CandidateCreate, CandidateOut, CandidateProfileUpdate, MessageOut
from app.services.sessions import sessions
from app.services.resume_service import ResumeError

router = APIRouter(prefix="/api", tags=["candidates"])

VIOLATION_TYPES = EVENT_TYPES  # see app/services/proctoring.py
VIOLATION_DEDUPE_SECONDS = 5
MAX_BULK_FILES = 50


class ViolationCreate(BaseModel):
    type: str = Field(max_length=50)
    details: str | None = Field(default=None, max_length=500)


def _interview_open(interview: Interview) -> None:
    if interview.status != InterviewStatus.ACTIVE:
        raise HTTPException(400, "Interview is not active")
    if interview.expires_at and interview.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Interview link has expired")
    if interview.blueprint_status == "completed":
        raise HTTPException(400, "This assessment is closed to new candidates")
    if interview.current_blueprint_version_id is None or interview.blueprint_status == "draft":
        raise HTTPException(400, "Interview is not open yet: the assessment blueprint has not been approved")


def _invite_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=get_settings().invite_ttl_days)


def _public_interview(interview: Interview) -> dict:
    return {
        "id": str(interview.id), "title": interview.title, "role": interview.role,
        "company": interview.company, "time_budget_minutes": interview.time_budget_minutes,
        "proctoring_mode": interview.proctoring_mode,
        "proctoring_policy": proctoring_policy(interview.proctoring_mode),
    }


async def _conversation(db: AsyncSession, candidate_id) -> Conversation:
    return (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate_id))).scalar_one()


async def _new_candidate(db: AsyncSession, interview_id, name: str, email: str, **extra) -> tuple[Candidate, str]:
    invite_token = secrets.token_urlsafe(32)
    extra.setdefault("invite_expires_at", _invite_expiry())
    candidate = Candidate(interview_id=interview_id, name=name, email=email or None,
                          invite_token_hash=hash_token(invite_token), session_epoch=0, **extra)
    db.add(candidate)
    await db.flush()
    conv = Conversation(candidate_id=candidate.id, state=ConversationState.CREATED)
    if extra.get("invited_at"):
        advance_pre_start(conv, ConversationState.INVITED)
    db.add(conv)
    await db.flush()
    return candidate, invite_token


# ---------- Candidate-facing (public link / invite / candidate session token) ----------

@router.get("/interviews/by-token/{share_token}", dependencies=[Depends(rate_limit("share_lookup", 30))])
async def get_interview_by_token(share_token: str, db: AsyncSession = Depends(get_db)):
    interview = (await db.execute(
        select(Interview).where(Interview.share_token_hash == hash_token(share_token))
    )).scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    _interview_open(interview)
    return _public_interview(interview)


@router.post("/interviews/by-token/{share_token}/candidates",
             dependencies=[Depends(rate_limit("share_register", 10))])
async def register_via_share_link(share_token: str, body: CandidateCreate, db: AsyncSession = Depends(get_db)):
    interview = (await db.execute(
        select(Interview).where(Interview.share_token_hash == hash_token(share_token))
    )).scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    _interview_open(interview)

    claimed = (await db.execute(
        update(Interview)
        .where(Interview.id == interview.id,
               (Interview.max_uses == 0) | (Interview.uses_count < Interview.max_uses))
        .values(uses_count=Interview.uses_count + 1)
        .returning(Interview.id)
    )).scalar_one_or_none()
    if claimed is None:
        raise HTTPException(400, "This interview link has reached its maximum number of candidates")

    candidate, _ = await _new_candidate(db, interview.id, body.name.strip(), body.email.strip(),
                                        stage="invited", invited_at=datetime.now(timezone.utc))
    advance_pre_start(await _conversation(db, candidate.id), ConversationState.WAITING)
    return {"candidate_id": str(candidate.id), "session_token": create_candidate_token(candidate),
            "candidate_name": candidate.name, **_public_interview(interview),
            "consent_disclosure": await _disclosure_for(db, candidate, interview), "consent_given": False}


async def _candidate_by_invite(db: AsyncSession, invite_token: str) -> tuple[Candidate, Interview]:
    row = (await db.execute(
        select(Candidate, Interview).join(Interview, Interview.id == Candidate.interview_id)
        .where(Candidate.invite_token_hash == hash_token(invite_token))
    )).first()
    if not row:
        raise HTTPException(404, "Invite not found")
    candidate, interview = row
    if candidate.erased_at is not None:
        raise HTTPException(404, "Invite not found")
    if candidate.invite_expires_at and candidate.invite_expires_at < datetime.now(timezone.utc):
        raise HTTPException(410, "This invitation has expired. Please ask the recruiter for a new link.")
    if candidate.status == CandidateStatus.COMPLETED:
        raise HTTPException(400, "This interview has already been completed")
    if candidate.status == CandidateStatus.EXPIRED:
        raise HTTPException(410, "This invitation has expired. Please ask the recruiter for a new link.")
    if candidate.status == CandidateStatus.WITHDRAWN:
        raise HTTPException(410, "This interview was ended at your request and cannot be restarted. "
                                 "Please contact the recruiter if you would like another attempt.")
    if interview.status != InterviewStatus.ACTIVE:
        raise HTTPException(400, "Interview is not active")
    if interview.expires_at and interview.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Interview link has expired")
    return candidate, interview


@router.get("/candidates/by-invite/{invite_token}", dependencies=[Depends(rate_limit("invite_lookup", 30))])
async def get_candidate_by_invite(invite_token: str, db: AsyncSession = Depends(get_db)):
    candidate, interview = await _candidate_by_invite(db, invite_token)
    if candidate.link_opened_at is None:
        # Measured server-side when the personal link is actually opened (no tracking pixels).
        candidate.link_opened_at = datetime.now(timezone.utc)
    return {
        "candidate_name": candidate.name, "candidate_email": candidate.email or "",
        "has_resume": bool(candidate.resume_text), "resuming": candidate.status == CandidateStatus.IN_PROGRESS,
        **_public_interview(interview),
    }


@router.post("/candidates/by-invite/{invite_token}/session", dependencies=[Depends(rate_limit("invite_session", 20))])
async def start_invite_session(invite_token: str, db: AsyncSession = Depends(get_db)):
    candidate, interview = await _candidate_by_invite(db, invite_token)
    candidate.link_opened_at = candidate.link_opened_at or datetime.now(timezone.utc)
    conv = await _conversation(db, candidate.id)
    if conv.state in (ConversationState.WITHDRAWN, ConversationState.DECLINED):
        raise HTTPException(410, "This interview was ended at your request and cannot be restarted. "
                                 "Please contact the recruiter if you would like another attempt.")
    advance_pre_start(conv, ConversationState.WAITING)
    return {"candidate_id": str(candidate.id), "session_token": create_candidate_token(candidate),
            "candidate_name": candidate.name, "proctoring_accommodation": candidate.proctoring_accommodation,
            **_public_interview(interview),
            "proctoring_policy": proctoring_policy(interview.proctoring_mode, candidate.proctoring_accommodation),
            "consent_disclosure": await _disclosure_for(db, candidate, interview),
            "consent_given": candidate.consent_given_at is not None and candidate.consent_withdrawn_at is None}


async def _disclosure_for(db: AsyncSession, candidate: Candidate, interview: Interview) -> dict:
    from app.models import Organization
    from app.services.consent import disclosure
    org = (await db.execute(select(Organization).where(Organization.id == interview.org_id))).scalar_one_or_none()
    return disclosure(interview, candidate, org)


class ConsentDecision(BaseModel):
    decision: str = Field(default="granted", pattern="^(granted|declined)$")
    method: str = Field(default="button", pattern="^(button|typed|verbal)$")
    utterance: str | None = Field(default=None, max_length=1000)


@router.post("/candidates/{candidate_id}/consent")
async def give_consent(body: ConsentDecision | None = None, candidate: Candidate = Depends(get_current_candidate),
                       db: AsyncSession = Depends(get_db)):
    """Explicit consent decision (buttons or typed). Spoken consent arrives over the interview WebSocket.
    Silence is never consent; declining ends the attempt without recording anything."""
    from app.services.ai_interviewer import interview_engine
    body = body or ConsentDecision()
    await db.commit()  # release this request's snapshot before the engine locks the conversation
    result = await interview_engine.record_consent_decision(candidate.id, body.decision, body.method, body.utterance)
    if result.terminated:
        return {"status": "consent_declined", "state": result.state, "message": result.text}
    return {"status": "consent_recorded", "state": result.state}


@router.get("/candidates/{candidate_id}/consent")
async def consent_status(candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db)):
    interview = (await db.execute(select(Interview).where(Interview.id == candidate.interview_id))).scalar_one()
    return {"given_at": candidate.consent_given_at.isoformat() if candidate.consent_given_at else None,
            "withdrawn_at": candidate.consent_withdrawn_at.isoformat() if candidate.consent_withdrawn_at else None,
            "policy_version": candidate.consent_policy_version,
            "disclosure": await _disclosure_for(db, candidate, interview)}


@router.post("/candidates/{candidate_id}/violations")
async def log_violation(
    body: ViolationCreate,
    candidate: Candidate = Depends(get_current_candidate),
    db: AsyncSession = Depends(get_db),
):
    if body.type not in VIOLATION_TYPES:
        raise HTTPException(400, "Unknown event type")
    if not await hit(f"violation:{candidate.id}", 60, 60):
        raise HTTPException(429, "Too many events")
    # Server-side dedupe: one event per type per window regardless of client behaviour.
    if not await hit(f"violation_dedupe:{candidate.id}:{body.type}", 1, VIOLATION_DEDUPE_SECONDS):
        return {"status": "deduplicated"}
    db.add(ProctoringViolation(candidate_id=candidate.id, type=body.type, details=body.details))
    return {"status": "logged"}


@router.get("/candidates/{candidate_id}/conversation")
async def get_own_conversation(candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db)):
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate.id))).scalar_one()
    messages = (await db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.sequence_number)
    )).scalars().all()
    from app.services.conversation_state import public_phase
    return {
        "state": conv.state.value, "phase": public_phase(conv.state), "paused_reason": conv.paused_reason,
        "termination_reason": conv.termination_reason,
        "messages": [{"role": m.role.value, "content": m.content, "kind": m.kind,
                      "at": m.timestamp.isoformat() if m.timestamp else None} for m in messages],
    }


# ---------- Recruiter-facing (org-scoped) ----------

@router.get("/interviews/{interview_id}/candidates", response_model=list[CandidateOut])
async def list_candidates(
    interview_id: uuid.UUID,
    response: Response,
    batch_id: uuid.UUID | None = None,
    stage: str | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Filters: batch, pipeline stage (comma-separated), name/email search. Total count in X-Total-Count."""
    await get_org_interview(interview_id, user, db)
    query = select(Candidate).where(Candidate.interview_id == interview_id)
    if batch_id:
        query = query.where(Candidate.batch_id == batch_id)
    if stage:
        stages = [s for s in stage.split(",") if s in STAGES]
        if not stages:
            raise HTTPException(400, f"Unknown stage. Use one of: {', '.join(STAGES)}")
        query = query.where(Candidate.stage.in_(stages))
    if q and q.strip():
        term = f"%{q.strip()[:100].replace('%', '').replace('_', '')}%"
        query = query.where(or_(Candidate.name.ilike(term), Candidate.email.ilike(term)))
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar()
    response.headers["X-Total-Count"] = str(total)
    result = await db.execute(query.order_by(Candidate.created_at.desc())
                              .limit(min(max(limit, 1), 500)).offset(max(offset, 0)))
    return result.scalars().all()


@router.get("/interviews/{interview_id}/batches")
async def list_batches(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_interview(interview_id, user, db)
    rows = (await db.execute(
        select(CandidateBatch, func.count(Candidate.id))
        .outerjoin(Candidate, Candidate.batch_id == CandidateBatch.id)
        .where(CandidateBatch.interview_id == interview_id)
        .group_by(CandidateBatch.id).order_by(CandidateBatch.created_at.desc())
    )).all()
    return [{"id": str(b.id), "name": b.name, "source": b.source, "created_at": b.created_at.isoformat(),
             "candidate_count": n} for b, n in rows]


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
async def get_candidate(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await get_org_candidate(candidate_id, user, db)


@router.patch("/candidates/{candidate_id}", response_model=CandidateOut)
async def update_candidate(
    candidate_id: uuid.UUID, body: CandidateProfileUpdate, request: Request,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    candidate = await get_org_candidate(candidate_id, user, db)
    if candidate.erased_at is not None:
        raise HTTPException(400, "Candidate data has been erased")
    changes = body.model_dump(exclude_unset=True)
    verified = changes.pop("verified", None)
    for field, value in changes.items():
        setattr(candidate, field, value)
    if verified is True:
        candidate.profile_verified_at = datetime.now(timezone.utc)
        if candidate.stage == "needs_review":
            set_stage(candidate, "reviewed")
    elif verified is False:
        candidate.profile_verified_at = None
        if candidate.stage == "reviewed":
            set_stage(candidate, "needs_review")
    audit(db, user, "candidate_profile_updated", "candidate", candidate.id,
          {"fields": sorted(changes), "verified": verified}, request)
    await db.flush()
    return candidate


@router.post("/candidates/{candidate_id}/invite")
async def regenerate_invite(candidate_id: uuid.UUID, request: Request,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    candidate = await get_org_candidate(candidate_id, user, db)
    interview = await get_org_interview(candidate.interview_id, user, db)
    result = await _issue_invite(db, candidate, interview, user, request, send_email=False)
    return {"invite_link": result["invite_link"], "expires_at": result["expires_at"]}


INTEGRITY_STATES = {"active", "paused", "reconnecting", "completed", "failed"}


@router.get("/candidates/{candidate_id}/timeline")
async def integrity_timeline(candidate_id: uuid.UUID, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    """Proctoring events and interview state changes (start, pauses, disconnects, end) in time order.

    Browser signals can have innocent causes; this is context for a human, never a score input.
    """
    candidate = await get_org_candidate(candidate_id, user, db)
    mode = (await db.execute(select(Interview.proctoring_mode).where(Interview.id == candidate.interview_id))).scalar()
    events = [{"at": v.timestamp.isoformat() if v.timestamp else None, "kind": "proctoring", "type": v.type,
               "details": v.details}
              for v in (await db.execute(select(ProctoringViolation)
                                         .where(ProctoringViolation.candidate_id == candidate_id))).scalars()]
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate_id))).scalar_one_or_none()
    log = list(conv.state_log or []) if conv else []
    for entry in log:
        if entry.get("to") in INTEGRITY_STATES and entry.get("from") != entry.get("to"):
            events.append({"at": entry.get("at"), "kind": "state", "type": entry["to"],
                           "details": entry.get("reason")})
    events.sort(key=lambda e: e["at"] or "")
    paused = (conv.paused_seconds or 0) if conv else 0
    return {"events": events, "state_log_truncated": len(log) >= 50,
            "policy": proctoring_policy(mode or "standard", candidate.proctoring_accommodation),
            "accommodation_notes_present": bool(candidate.accommodation_notes), "paused_seconds": paused}


@router.get("/candidates/{candidate_id}/violations")
async def get_violations(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    violations = (await db.execute(
        select(ProctoringViolation).where(ProctoringViolation.candidate_id == candidate_id)
        .order_by(ProctoringViolation.timestamp)
    )).scalars().all()
    return [{"id": str(v.id), "type": v.type, "details": v.details,
             "timestamp": v.timestamp.isoformat() if v.timestamp else None} for v in violations]


@router.get("/candidates/{candidate_id}/transcript", response_model=list[MessageOut])
async def get_transcript(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate_id))).scalar_one()
    return (await db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.sequence_number)
    )).scalars().all()


@router.post("/interviews/{interview_id}/candidates/bulk",
             dependencies=[Depends(rate_limit("bulk_upload", 10))])
async def bulk_upload_candidates(
    interview_id: uuid.UUID, request: Request,
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Validate file types now, parse in the background. Poll GET /api/batches/{batch_id} for progress."""
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    if len(files) > MAX_BULK_FILES:
        raise HTTPException(400, f"Maximum {MAX_BULK_FILES} files per upload")
    await ensure_capacity("resume", len(files))

    batch = CandidateBatch(interview_id=interview.id, name=f"Upload {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC",
                           source="bulk_upload", created_by=user.id)
    db.add(batch)
    await db.flush()

    results, queued = [], []
    for f in files:
        name = (f.filename or "unknown")[:255]
        data = await f.read(5 * 1024 * 1024 + 1)
        try:
            file_type = sniff(data)
        except ResumeError as e:
            results.append({"filename": name, "status": "error", "error": str(e)})
            continue
        upload = ResumeUpload(batch_id=batch.id, interview_id=interview.id, filename=name, file_type=file_type,
                              file_sha256=file_digest(data), file_bytes=data, status="queued")
        db.add(upload)
        await db.flush()
        queued.append(str(upload.id))
        results.append({"filename": name, "status": "queued", "upload_id": str(upload.id), "file_type": file_type})

    audit(db, user, "resumes_bulk_uploaded", "candidate_batch", batch.id,
          {"files": len(files), "queued": len(queued)}, request)
    await db.commit()  # the worker must see the rows before it receives the ids
    for upload_id in queued:
        await enqueue("resume", upload_id)
    return {"batch_id": str(batch.id), "uploaded": len(results), "results": results}


def _upload_out(u: ResumeUpload) -> dict:
    return {"id": str(u.id), "filename": u.filename, "file_type": u.file_type, "status": u.status,
            "attempts": u.attempts, "error": u.error, "ocr_used": u.ocr_used, "ai_parsed": u.ai_parsed,
            "candidate_id": str(u.candidate_id) if u.candidate_id else None,
            "retryable": u.status == "failed" and u.file_bytes is not None}


@router.get("/batches/{batch_id}")
async def batch_progress(batch_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    batch = (await db.execute(
        select(CandidateBatch).join(Interview, Interview.id == CandidateBatch.interview_id)
        .where(CandidateBatch.id == batch_id, Interview.org_id == user.org_id))).scalar_one_or_none()
    if batch is None:
        raise HTTPException(404, "Batch not found")
    uploads = (await db.execute(select(ResumeUpload).where(ResumeUpload.batch_id == batch.id)
                                .order_by(ResumeUpload.created_at))).scalars().all()
    counts = {s: 0 for s in ("queued", "processing", "parsed", "duplicate", "failed")}
    for u in uploads:
        counts[u.status] = counts.get(u.status, 0) + 1
    done = counts["parsed"] + counts["duplicate"] + counts["failed"]
    return {"id": str(batch.id), "name": batch.name, "interview_id": str(batch.interview_id), "total": len(uploads),
            "done": done, "finished": done == len(uploads), "counts": counts,
            "uploads": [_upload_out(u) for u in uploads]}


@router.post("/resume-uploads/{upload_id}/retry")
async def retry_upload(upload_id: uuid.UUID, request: Request,
                       user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    upload = (await db.execute(
        select(ResumeUpload).join(Interview, Interview.id == ResumeUpload.interview_id)
        .where(ResumeUpload.id == upload_id, Interview.org_id == user.org_id))).scalar_one_or_none()
    if upload is None:
        raise HTTPException(404, "Upload not found")
    if upload.status != "failed" or upload.file_bytes is None:
        raise HTTPException(409, "Only failed uploads whose file is still stored can be retried; upload the file again")
    upload.status, upload.attempts, upload.error = "queued", 0, None
    audit(db, user, "resume_upload_retried", "resume_upload", upload.id, None, request)
    await db.commit()
    await enqueue("resume", str(upload.id))
    return _upload_out(upload)


@router.get("/candidates/{candidate_id}/resume")
async def resume_preview(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Extracted text and structured profile with per-field confidence and source snippets.
    The original file is not kept after parsing (see docs/DATA_PRIVACY.md)."""
    c = await get_org_candidate(candidate_id, user, db)
    upload = (await db.execute(select(ResumeUpload).where(ResumeUpload.candidate_id == c.id, ResumeUpload.status == "parsed")
                               .limit(1))).scalar_one_or_none()
    return {"text": c.resume_text, "profile": c.resume_profile or {}, "verified": c.profile_verified_at is not None,
            "file": {"filename": upload.filename, "file_type": upload.file_type, "ocr_used": upload.ocr_used}
            if upload else None}


# ---------- Invitations ----------

class InvitationRequest(BaseModel):
    send_email: bool = True
    scheduled_for: datetime | None = None
    reminder: bool = False


class BulkInvitationRequest(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    scheduled_for: datetime | None = None


INVITABLE = {"reviewed", "invited", "scheduled", "expired"}


async def _issue_invite(db, candidate: Candidate, interview: Interview, user: User, request: Request, *,
                        send_email: bool, scheduled_for: datetime | None = None, reminder: bool = False) -> dict:
    """New personal link (revoking older links and sessions), stage update and optional email."""
    if candidate.erased_at is not None:
        raise HTTPException(400, "Candidate data has been erased")
    if candidate.status == CandidateStatus.COMPLETED:
        raise HTTPException(400, "Candidate has already completed the interview")
    if candidate.stage == "needs_review":
        raise HTTPException(409, "Review and verify this candidate's profile before inviting them")
    if candidate.stage not in INVITABLE | {"in_progress"}:
        raise HTTPException(409, f"Cannot invite a candidate in stage '{candidate.stage}'")
    _interview_open(interview)
    if send_email:
        if not candidate.email:
            raise HTTPException(400, "This candidate has no email address; copy the link instead")
        if await recent_email_exists(db, candidate.id, ("invitation", "reminder")):
            raise HTTPException(429, "An invitation was sent to this candidate less than a minute ago")
    if reminder and candidate.stage not in ("invited", "scheduled"):
        raise HTTPException(409, "Reminders can only be sent to invited candidates")

    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    candidate.invite_token_hash = hash_token(token)
    candidate.invite_expires_at = invite_expiry(interview, now)
    if candidate.status == CandidateStatus.EXPIRED:
        candidate.status, candidate.expired_at = CandidateStatus.PENDING, None
    candidate.session_epoch = (candidate.session_epoch or 0) + 1
    await sessions.revoke(candidate.id)
    if candidate.stage != "in_progress":
        candidate.scheduled_for = scheduled_for
        set_stage(candidate, "scheduled" if scheduled_for else "invited")
        advance_pre_start(await _conversation(db, candidate.id), ConversationState.INVITED)
        candidate.invited_at = candidate.invited_at if reminder else now
    path = f"/interview/invite/{token}"
    email = None
    if send_email:
        from app.models import Organization
        from app.services.recordings import retention_days
        org = (await db.execute(select(Organization).where(Organization.id == interview.org_id))).scalar_one_or_none()
        subject, body, html = email_templates.invitation(
            candidate_name=candidate.name, role=interview.role, company=interview.company,
            minutes=interview.time_budget_minutes or 30, expires=candidate.invite_expires_at,
            deadline=interview.deadline_at,
            proctoring_mode="off" if candidate.proctoring_accommodation else interview.proctoring_mode,
            recording_enabled=get_settings().recording_enabled, retention_days=retention_days(org),
            support_email=interview.support_email, reminder=reminder, scheduled_for=candidate.scheduled_for)
        email = queue_email(db, org_id=interview.org_id, candidate_id=candidate.id, interview_id=interview.id,
                            kind="reminder" if reminder else "invitation", to_email=candidate.email,
                            subject=subject, body=body, html=html, link=f"{get_settings().app_base_url}{path}",
                            created_by=user.id,
                            idempotency_key=f"{'reminder' if reminder else 'invite'}:{candidate.id}:{candidate.session_epoch}")
        await db.flush()
    audit(db, user, "candidate_reminder_sent" if reminder else "candidate_invited", "candidate", candidate.id,
          {"email": bool(send_email), "expires_at": candidate.invite_expires_at.isoformat(),
           "scheduled_for": scheduled_for.isoformat() if scheduled_for else None}, request)
    return {"candidate_id": str(candidate.id), "invite_link": path, "expires_at": candidate.invite_expires_at.isoformat(),
            "stage": candidate.stage, "email_id": str(email.id) if email else None,
            "email_status": email.status if email else None}


@router.post("/candidates/{candidate_id}/invitations")
async def invite_candidate(candidate_id: uuid.UUID, body: InvitationRequest, request: Request,
                           user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    candidate = await get_org_candidate(candidate_id, user, db)
    interview = await get_org_interview(candidate.interview_id, user, db)
    result = await _issue_invite(db, candidate, interview, user, request, send_email=body.send_email,
                                 scheduled_for=body.scheduled_for, reminder=body.reminder)
    await db.commit()
    if result["email_id"]:
        await enqueue("email", result["email_id"])
    return result


@router.post("/interviews/{interview_id}/invitations")
async def bulk_invite(interview_id: uuid.UUID, body: BulkInvitationRequest, request: Request,
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Email personal invitations to many candidates. Each candidate is handled independently."""
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    await ensure_capacity("email", len(body.candidate_ids))
    candidates = {c.id: c for c in (await db.execute(select(Candidate).where(
        Candidate.id.in_(body.candidate_ids), Candidate.interview_id == interview.id))).scalars().all()}
    results, email_ids = [], []
    for cid in body.candidate_ids:
        c = candidates.get(cid)
        if c is None:
            results.append({"candidate_id": str(cid), "status": "skipped", "reason": "Not in this interview"})
            continue
        try:
            r = await _issue_invite(db, c, interview, user, request, send_email=True, scheduled_for=body.scheduled_for)
            results.append({**r, "status": "queued"})
            email_ids.append(r["email_id"])
        except HTTPException as e:
            results.append({"candidate_id": str(cid), "name": c.name, "status": "skipped", "reason": e.detail})
    await db.commit()
    for eid in email_ids:
        await enqueue("email", eid)
    return {"queued": len(email_ids), "skipped": len(results) - len(email_ids), "results": results}


@router.get("/candidates/{candidate_id}/emails")
async def candidate_emails(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await get_org_candidate(candidate_id, user, db)
    rows = (await db.execute(select(EmailMessage).where(EmailMessage.candidate_id == c.id)
                             .order_by(EmailMessage.created_at.desc()))).scalars().all()
    return [{"id": str(m.id), "kind": m.kind, "to": m.to_email, "status": m.status, "attempts": m.attempts,
             "error": m.last_error, "backend": m.backend, "created_at": m.created_at.isoformat() if m.created_at else None,
             "sent_at": m.sent_at.isoformat() if m.sent_at else None} for m in rows]


@router.post("/interviews/{interview_id}/candidates/add")
async def add_candidate_manually(
    interview_id: uuid.UUID, body: CandidateCreate, request: Request,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    candidate, invite_token = await _new_candidate(db, interview.id, body.name.strip(), body.email.strip(),
                                                   profile_verified_at=datetime.now(timezone.utc),
                                                   invite_expires_at=invite_expiry(interview),
                                                   stage="invited", invited_at=datetime.now(timezone.utc))
    audit(db, user, "candidate_added", "candidate", candidate.id,
          {"invite_expires_at": candidate.invite_expires_at.isoformat()}, request)
    return {"candidate_id": str(candidate.id), "name": candidate.name, "email": candidate.email,
            "invite_link": f"/interview/invite/{invite_token}",
            "invite_expires_at": candidate.invite_expires_at.isoformat()}


class ErasureRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.delete("/candidates/{candidate_id}/personal-data")
async def erase_candidate_data(
    candidate_id: uuid.UUID, body: ErasureRequest, request: Request,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Irreversibly erase a candidate's personal data (resume, transcript, evidence quotes, proctoring events).

    Scores, the hiring decision and the audit trail are kept without identifying text. Admins only.
    """
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "Only organisation admins can erase candidate data")
    candidate = await get_org_candidate(candidate_id, user, db)
    if candidate.erased_at is not None:
        return {"status": "already_erased", "erased_at": candidate.erased_at.isoformat()}
    removed = await erase_candidate(db, candidate)
    await sessions.revoke(candidate.id)
    # The audit entry holds no personal data: the reason is recruiter-written and counts only.
    audit(db, user, "candidate_personal_data_erased", "candidate", candidate.id,
          {"reason": body.reason, **removed}, request)
    return {"status": "erased", "erased_at": candidate.erased_at.isoformat(), "removed": removed}
