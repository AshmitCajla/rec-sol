import uuid
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models import (
    Evaluation, EvaluationEvidence, RecruiterReview, Candidate, Interview, User, AuditLog,
)
from app.schemas import EvaluationOut, RecruiterReviewCreate, RecruiterReviewOut
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["evaluations"])


@router.get("/candidates/{candidate_id}/evaluation", response_model=EvaluationOut)
async def get_evaluation(
    candidate_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Evaluation)
        .where(Evaluation.candidate_id == candidate_id)
        .options(selectinload(Evaluation.evidence))
        .order_by(Evaluation.version.desc())
    )
    evaluation = result.scalars().first()
    if not evaluation:
        raise HTTPException(404, "Evaluation not found")

    iv = await db.execute(
        select(Interview).where(Interview.id == evaluation.interview_id, Interview.org_id == user.org_id)
    )
    if not iv.scalar_one_or_none():
        raise HTTPException(403, "Access denied")

    return evaluation


@router.get("/interviews/{interview_id}/evaluations", response_model=list[EvaluationOut])
async def list_evaluations(
    interview_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    iv = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    if not iv.scalar_one_or_none():
        raise HTTPException(404, "Interview not found")

    result = await db.execute(
        select(Evaluation)
        .where(Evaluation.interview_id == interview_id)
        .options(selectinload(Evaluation.evidence))
        .order_by(Evaluation.created_at.desc())
    )
    return result.scalars().all()


@router.post("/evaluations/{evaluation_id}/review", response_model=RecruiterReviewOut)
async def add_recruiter_review(
    evaluation_id: uuid.UUID,
    body: RecruiterReviewCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ev_result = await db.execute(
        select(Evaluation)
        .where(Evaluation.id == evaluation_id)
        .options(selectinload(Evaluation.interview))
    )
    evaluation = ev_result.scalar_one_or_none()
    if not evaluation:
        raise HTTPException(404, "Evaluation not found")
    if evaluation.interview.org_id != user.org_id:
        raise HTTPException(403, "Access denied")

    review = RecruiterReview(
        evaluation_id=evaluation_id,
        reviewer_id=user.id,
        override_recommendation=body.override_recommendation,
        feedback=body.feedback,
    )
    db.add(review)

    audit = AuditLog(
        org_id=user.org_id,
        user_id=user.id,
        action="recruiter_review_added",
        target_type="evaluation",
        target_id=evaluation_id,
        meta={"override": body.override_recommendation.value if body.override_recommendation else None},
    )
    db.add(audit)
    await db.flush()
    return review
