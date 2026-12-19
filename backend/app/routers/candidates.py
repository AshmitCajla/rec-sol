import uuid
import secrets
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models import (
    Interview, Candidate, Conversation, Message, User,
    CandidateStatus, ConversationState, ProctoringViolation,
)
from pydantic import BaseModel
from app.schemas import CandidateCreate, CandidateOut, ConversationOut, MessageOut
from app.auth import get_current_user, hash_token
from app.services.resume_service import parse_resume, extract_text_from_pdf


class ViolationCreate(BaseModel):
    type: str
    timestamp: str | None = None
    details: str | None = None

router = APIRouter(prefix="/api", tags=["candidates"])


@router.post("/interviews/{interview_id}/candidates", response_model=CandidateOut)
async def register_candidate(
    interview_id: uuid.UUID,
    body: CandidateCreate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Interview).where(Interview.id == interview_id))
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    if interview.status.value != "active":
        raise HTTPException(400, "Interview is not active")
    if interview.expires_at and interview.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Interview link has expired")

    access_token = secrets.token_urlsafe(32)
    candidate = Candidate(
        interview_id=interview_id,
        name=body.name,
        email=body.email,
        access_token_hash=hash_token(access_token),
    )
    db.add(candidate)
    await db.flush()

    conversation = Conversation(candidate_id=candidate.id)
    db.add(conversation)
    await db.flush()

    return {
        **CandidateOut.model_validate(candidate).model_dump(),
        "access_token": access_token,
    }


@router.post("/candidates/{candidate_id}/consent")
async def give_consent(candidate_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Candidate).where(Candidate.id == candidate_id))
    candidate = result.scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Candidate not found")
    candidate.consent_given_at = datetime.now(timezone.utc)

    conv_result = await db.execute(
        select(Conversation).where(Conversation.candidate_id == candidate_id)
    )
    conv = conv_result.scalar_one_or_none()
    if conv:
        conv.state = ConversationState.CONSENT
    return {"status": "consent_recorded"}


@router.get("/interviews/{interview_id}/candidates", response_model=list[CandidateOut])
async def list_candidates(
    interview_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: int = 100,
    offset: int = 0,
):
    iv_result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    if not iv_result.scalar_one_or_none():
        raise HTTPException(404, "Interview not found")

    limit = min(limit, 500)
    result = await db.execute(
        select(Candidate)
        .where(Candidate.interview_id == interview_id)
        .order_by(Candidate.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return result.scalars().all()


@router.post("/candidates/{candidate_id}/violations")
async def log_violation(
    candidate_id: uuid.UUID,
    body: ViolationCreate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Candidate).where(Candidate.id == candidate_id))
    if not result.scalar_one_or_none():
        raise HTTPException(404, "Candidate not found")
    violation = ProctoringViolation(
        candidate_id=candidate_id,
        type=body.type,
        details=body.details,
    )
    db.add(violation)
    return {"status": "violation_logged"}


@router.get("/candidates/{candidate_id}/violations")
async def get_violations(
    candidate_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ProctoringViolation)
        .where(ProctoringViolation.candidate_id == candidate_id)
        .order_by(ProctoringViolation.timestamp)
    )
    violations = result.scalars().all()
    return [
        {
            "id": str(v.id),
            "type": v.type,
            "details": v.details,
            "timestamp": v.timestamp.isoformat() if v.timestamp else None,
        }
        for v in violations
    ]


@router.get("/candidates/{candidate_id}/conversation", response_model=ConversationOut)
async def get_conversation(candidate_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Conversation)
        .where(Conversation.candidate_id == candidate_id)
        .options(selectinload(Conversation.messages))
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.get("/interviews/by-token/{share_token}")
async def get_interview_by_token(share_token: str, db: AsyncSession = Depends(get_db)):
    token_hash = hash_token(share_token)
    result = await db.execute(
        select(Interview).where(Interview.share_token_hash == token_hash)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    if interview.status.value != "active":
        raise HTTPException(400, "Interview is not active")
    if interview.expires_at and interview.expires_at < datetime.now(timezone.utc):
        raise HTTPException(400, "Interview link has expired")

    return {
        "id": str(interview.id),
        "title": interview.title,
        "role": interview.role,
        "company": interview.company,
        "time_budget_minutes": interview.time_budget_minutes,
    }


@router.get("/candidates/by-invite/{invite_token}")
async def get_candidate_by_invite(invite_token: str, db: AsyncSession = Depends(get_db)):
    token_hash = hash_token(invite_token)
    result = await db.execute(
        select(Candidate).where(Candidate.invite_token_hash == token_hash)
    )
    candidate = result.scalar_one_or_none()
    if not candidate:
        raise HTTPException(404, "Invite not found")
    if candidate.status != CandidateStatus.PENDING:
        raise HTTPException(400, "Interview already started or completed")

    interview_result = await db.execute(
        select(Interview).where(Interview.id == candidate.interview_id)
    )
    interview = interview_result.scalar_one()

    return {
        "candidate_id": str(candidate.id),
        "candidate_name": candidate.name,
        "candidate_email": candidate.email or "",
        "interview_id": str(interview.id),
        "title": interview.title,
        "role": interview.role,
        "company": interview.company,
        "time_budget_minutes": interview.time_budget_minutes,
        "has_resume": bool(candidate.resume_text),
    }


@router.post("/interviews/{interview_id}/candidates/bulk")
async def bulk_upload_candidates(
    interview_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    iv_result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = iv_result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")

    if len(files) > 50:
        raise HTTPException(400, "Maximum 50 files per upload")

    results = []
    for file in files:
        if not file.filename or not file.filename.lower().endswith(".pdf"):
            results.append({"filename": file.filename or "unknown", "status": "error", "error": "Only PDF files accepted"})
            continue

        try:
            pdf_bytes = await file.read()
            if len(pdf_bytes) > 5 * 1024 * 1024:
                results.append({"filename": file.filename, "status": "error", "error": "File too large (max 5MB)"})
                continue
            parsed = await parse_resume(pdf_bytes)
            resume_text = extract_text_from_pdf(pdf_bytes)

            invite_token = secrets.token_urlsafe(32)
            access_token = secrets.token_urlsafe(32)

            candidate = Candidate(
                interview_id=interview_id,
                name=parsed.name,
                email=parsed.email,
                access_token_hash=hash_token(access_token),
                invite_token_hash=hash_token(invite_token),
                resume_text=resume_text,
                resume_skills=parsed.skills,
                resume_experience=[exp if isinstance(exp, dict) else exp.model_dump() for exp in parsed.experience],
            )
            db.add(candidate)
            await db.flush()

            conversation = Conversation(candidate_id=candidate.id)
            db.add(conversation)
            await db.flush()

            results.append({
                "filename": file.filename,
                "status": "success",
                "candidate_id": str(candidate.id),
                "name": parsed.name,
                "email": parsed.email,
                "skills": parsed.skills,
                "experience_years": parsed.years_of_experience,
                "invite_link": f"/interview/invite/{invite_token}",
            })
        except Exception as e:
            results.append({"filename": file.filename or "unknown", "status": "error", "error": str(e)})

    return {"uploaded": len(results), "results": results}


@router.post("/interviews/{interview_id}/candidates/add")
async def add_candidate_manually(
    interview_id: uuid.UUID,
    body: CandidateCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    iv_result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    if not iv_result.scalar_one_or_none():
        raise HTTPException(404, "Interview not found")

    invite_token = secrets.token_urlsafe(32)
    access_token = secrets.token_urlsafe(32)

    candidate = Candidate(
        interview_id=interview_id,
        name=body.name,
        email=body.email,
        access_token_hash=hash_token(access_token),
        invite_token_hash=hash_token(invite_token),
    )
    db.add(candidate)
    await db.flush()

    conversation = Conversation(candidate_id=candidate.id)
    db.add(conversation)
    await db.flush()

    return {
        "candidate_id": str(candidate.id),
        "name": candidate.name,
        "email": candidate.email,
        "invite_link": f"/interview/invite/{invite_token}",
    }
