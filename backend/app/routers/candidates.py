import asyncio
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update, func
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
)
from app.services.privacy import erase_candidate
from app.ratelimit import rate_limit, hit
from app.schemas import CandidateCreate, CandidateOut, CandidateProfileUpdate, MessageOut
from app.services.sessions import sessions
from app.services.resume_service import extract_text_from_pdf, parse_resume_text, ResumeError

router = APIRouter(prefix="/api", tags=["candidates"])

VIOLATION_TYPES = {
    "tab_hidden", "window_blur", "camera_off", "screen_share_stopped", "copy_attempt", "paste_attempt",
    "right_click", "dev_tools", "fullscreen_exit", "screen_surface_unverified",
}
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
    if interview.blueprint_status != "approved":
        raise HTTPException(400, "Interview is not open yet: the assessment blueprint has not been approved")


def _invite_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=get_settings().invite_ttl_days)


def _public_interview(interview: Interview) -> dict:
    return {
        "id": str(interview.id), "title": interview.title, "role": interview.role,
        "company": interview.company, "time_budget_minutes": interview.time_budget_minutes,
        "proctoring_mode": interview.proctoring_mode,
    }


async def _new_candidate(db: AsyncSession, interview_id, name: str, email: str, **extra) -> tuple[Candidate, str]:
    invite_token = secrets.token_urlsafe(32)
    candidate = Candidate(interview_id=interview_id, name=name, email=email or None,
                          invite_token_hash=hash_token(invite_token), invite_expires_at=_invite_expiry(),
                          session_epoch=0, **extra)
    db.add(candidate)
    await db.flush()
    db.add(Conversation(candidate_id=candidate.id))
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

    candidate, _ = await _new_candidate(db, interview.id, body.name.strip(), body.email.strip())
    return {"candidate_id": str(candidate.id), "session_token": create_candidate_token(candidate),
            "candidate_name": candidate.name, **_public_interview(interview)}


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
    if candidate.status in (CandidateStatus.COMPLETED, CandidateStatus.EXPIRED):
        raise HTTPException(400, "This interview has already been completed")
    if interview.status != InterviewStatus.ACTIVE:
        raise HTTPException(400, "Interview is not active")
    if interview.expires_at and interview.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Interview link has expired")
    return candidate, interview


@router.get("/candidates/by-invite/{invite_token}", dependencies=[Depends(rate_limit("invite_lookup", 30))])
async def get_candidate_by_invite(invite_token: str, db: AsyncSession = Depends(get_db)):
    candidate, interview = await _candidate_by_invite(db, invite_token)
    return {
        "candidate_name": candidate.name, "candidate_email": candidate.email or "",
        "has_resume": bool(candidate.resume_text), "resuming": candidate.status == CandidateStatus.IN_PROGRESS,
        **_public_interview(interview),
    }


@router.post("/candidates/by-invite/{invite_token}/session", dependencies=[Depends(rate_limit("invite_session", 20))])
async def start_invite_session(invite_token: str, db: AsyncSession = Depends(get_db)):
    candidate, interview = await _candidate_by_invite(db, invite_token)
    return {"candidate_id": str(candidate.id), "session_token": create_candidate_token(candidate),
            "candidate_name": candidate.name, "proctoring_accommodation": candidate.proctoring_accommodation,
            **_public_interview(interview)}


@router.post("/candidates/{candidate_id}/consent")
async def give_consent(candidate: Candidate = Depends(get_current_candidate), db: AsyncSession = Depends(get_db)):
    if candidate.consent_given_at is None:
        candidate.consent_given_at = datetime.now(timezone.utc)
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate.id))).scalar_one()
    if conv.state == ConversationState.CREATED:
        conv.state = ConversationState.CONSENT
    return {"status": "consent_recorded"}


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
    return {
        "state": conv.state.value, "paused_reason": conv.paused_reason,
        "messages": [{"role": m.role.value, "content": m.content, "kind": m.kind} for m in messages],
    }


# ---------- Recruiter-facing (org-scoped) ----------

@router.get("/interviews/{interview_id}/candidates", response_model=list[CandidateOut])
async def list_candidates(
    interview_id: uuid.UUID,
    batch_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await get_org_interview(interview_id, user, db)
    q = select(Candidate).where(Candidate.interview_id == interview_id)
    if batch_id:
        q = q.where(Candidate.batch_id == batch_id)
    result = await db.execute(q.order_by(Candidate.created_at.desc()).limit(min(max(limit, 1), 500)).offset(max(offset, 0)))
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
    elif verified is False:
        candidate.profile_verified_at = None
    audit(db, user, "candidate_profile_updated", "candidate", candidate.id,
          {"fields": sorted(changes), "verified": verified}, request)
    await db.flush()
    return candidate


@router.post("/candidates/{candidate_id}/invite")
async def regenerate_invite(candidate_id: uuid.UUID, request: Request,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    candidate = await get_org_candidate(candidate_id, user, db)
    if candidate.status == CandidateStatus.COMPLETED:
        raise HTTPException(400, "Candidate has already completed the interview")
    if candidate.erased_at is not None:
        raise HTTPException(400, "Candidate data has been erased")
    token = secrets.token_urlsafe(32)
    candidate.invite_token_hash = hash_token(token)
    candidate.invite_expires_at = _invite_expiry()
    # Old links and every session issued from them stop working immediately.
    candidate.session_epoch = (candidate.session_epoch or 0) + 1
    await sessions.revoke(candidate.id)
    audit(db, user, "candidate_invite_regenerated", "candidate", candidate.id,
          {"expires_at": candidate.invite_expires_at.isoformat()}, request)
    return {"invite_link": f"/interview/invite/{token}", "expires_at": candidate.invite_expires_at.isoformat()}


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
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    if len(files) > MAX_BULK_FILES:
        raise HTTPException(400, f"Maximum {MAX_BULK_FILES} files per upload")

    sem = asyncio.Semaphore(get_settings().resume_parse_concurrency)

    async def parse(file: UploadFile) -> dict:
        name = file.filename or "unknown"
        try:
            data = await file.read(5 * 1024 * 1024 + 1)
            text = await extract_text_from_pdf(data)
            async with sem:
                parsed, ai_parsed = await parse_resume_text(text)
            return {"filename": name, "ok": True, "text": text, "parsed": parsed, "ai_parsed": ai_parsed}
        except ResumeError as e:
            return {"filename": name, "ok": False, "error": str(e)}

    parsed_files = await asyncio.gather(*(parse(f) for f in files))

    batch = CandidateBatch(interview_id=interview.id, name=f"Upload {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC",
                           source="bulk_upload", created_by=user.id)
    db.add(batch)
    await db.flush()

    existing_emails = {e.lower() for e in (await db.execute(
        select(Candidate.email).where(Candidate.interview_id == interview.id, Candidate.email.is_not(None))
    )).scalars().all()}

    results = []
    for item in parsed_files:
        if not item["ok"]:
            results.append({"filename": item["filename"], "status": "error", "error": item["error"]})
            continue
        p = item["parsed"]
        if p.email and p.email.lower() in existing_emails:
            results.append({"filename": item["filename"], "status": "duplicate", "name": p.name, "email": p.email,
                            "error": "A candidate with this email already exists for this interview"})
            continue
        candidate, invite_token = await _new_candidate(
            db, interview.id, p.name, p.email, batch_id=batch.id, resume_text=item["text"],
            resume_skills=p.skills, resume_experience=p.experience,
        )
        if p.email:
            existing_emails.add(p.email.lower())
        results.append({
            "filename": item["filename"], "status": "success", "candidate_id": str(candidate.id),
            "name": p.name, "email": p.email, "skills": p.skills, "experience_years": p.years_of_experience,
            "ai_parsed": item["ai_parsed"], "needs_review": True,
            "invite_link": f"/interview/invite/{invite_token}",
        })

    audit(db, user, "resumes_bulk_uploaded", "candidate_batch", batch.id,
          {"files": len(files), "created": sum(r["status"] == "success" for r in results)}, request)
    return {"batch_id": str(batch.id), "uploaded": len(results), "results": results}


@router.post("/interviews/{interview_id}/candidates/add")
async def add_candidate_manually(
    interview_id: uuid.UUID, body: CandidateCreate, request: Request,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    candidate, invite_token = await _new_candidate(db, interview.id, body.name.strip(), body.email.strip(),
                                                   profile_verified_at=datetime.now(timezone.utc))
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
