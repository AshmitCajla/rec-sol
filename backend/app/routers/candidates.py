import uuid
import secrets
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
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
):
    iv_result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    if not iv_result.scalar_one_or_none():
        raise HTTPException(404, "Interview not found")

    result = await db.execute(
        select(Candidate).where(Candidate.interview_id == interview_id).order_by(Candidate.created_at.desc())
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
