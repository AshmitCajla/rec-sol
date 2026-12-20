import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.auth import get_current_user, get_org_candidate, get_org_interview, audit
from app.database import get_db
from app.models import Evaluation, RecruiterReview, Candidate, Interview, User, CandidateStatus
from app.schemas import EvaluationOut, RecruiterReviewCreate, RecruiterReviewOut
from app.services.eval_queue import enqueue_evaluation
from app.services.pipeline import set_stage, DECISION_TO_STAGE

router = APIRouter(prefix="/api", tags=["evaluations"])


@router.get("/candidates/{candidate_id}/evaluation", response_model=EvaluationOut)
async def get_evaluation(candidate_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_candidate(candidate_id, user, db)
    evaluation = (await db.execute(
        select(Evaluation).where(Evaluation.candidate_id == candidate_id)
        .options(selectinload(Evaluation.evidence)).order_by(Evaluation.version.desc()).limit(1)
    )).scalar_one_or_none()
    if not evaluation:
        raise HTTPException(404, "Evaluation not found")
    return evaluation


@router.post("/candidates/{candidate_id}/evaluate", status_code=202)
async def request_evaluation(candidate_id: uuid.UUID, request: Request,
                             user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    candidate = await get_org_candidate(candidate_id, user, db)
    if candidate.status != CandidateStatus.COMPLETED:
        raise HTTPException(400, "Interview is not completed")
    audit(db, user, "evaluation_requested", "candidate", candidate.id, None, request)
    await enqueue_evaluation(candidate.id)
    return {"status": "queued"}


@router.get("/interviews/{interview_id}/evaluations", response_model=list[EvaluationOut])
async def list_evaluations(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await get_org_interview(interview_id, user, db)
    return (await db.execute(
        select(Evaluation).where(Evaluation.interview_id == interview_id)
        .options(selectinload(Evaluation.evidence)).order_by(Evaluation.created_at.desc())
    )).scalars().all()


@router.get("/interviews/{interview_id}/comparison")
async def compare_candidates(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Latest evaluation per candidate, aligned on the blueprint's competencies."""
    interview = await get_org_interview(interview_id, user, db)
    evaluations = (await db.execute(
        select(Evaluation).where(Evaluation.interview_id == interview_id)
        .options(selectinload(Evaluation.evidence), selectinload(Evaluation.reviews))
        .order_by(Evaluation.candidate_id, Evaluation.version.desc())
    )).scalars().all()
    latest: dict = {}
    for ev in evaluations:
        latest.setdefault(ev.candidate_id, ev)
    names = dict((await db.execute(
        select(Candidate.id, Candidate.name).where(Candidate.interview_id == interview_id)
    )).all())
    rows = []
    for cid, ev in latest.items():
        last_review = max(ev.reviews, key=lambda r: r.created_at, default=None)
        rows.append({
            "candidate_id": str(cid), "name": names.get(cid, ""), "evaluation_id": str(ev.id),
            "overall_score": ev.overall_score, "coverage": ev.coverage,
            "recommendation": ev.overall_recommendation.value if ev.overall_recommendation else None,
            "decision": last_review.decision if last_review else None,
            "rubric_version": ev.rubric_version, "prompt_version": ev.prompt_version,
            "current_rubric": ev.rubric_version == interview.rubric_version,
            "scores": {e.competency: {"score": e.score, "status": e.status, "confidence": e.confidence.value}
                       for e in ev.evidence},
        })
    # No ranking: rows are listed alphabetically; the recruiter decides how to weigh the evidence.
    rows.sort(key=lambda r: r["name"].lower())
    warnings = []
    versions = {r["rubric_version"] for r in rows}
    if len(versions) > 1 or any(not r["current_rubric"] for r in rows):
        warnings.append({
            "code": "mixed_rubric_versions",
            "message": "Some candidates were evaluated against a different blueprint version. "
                       "Scores are only directly comparable within the same version.",
            "versions": sorted(v or "unknown" for v in versions),
        })
    return {"competencies": interview.competency_weights, "rubric_version": interview.rubric_version,
            "candidates": rows, "warnings": warnings}


@router.post("/evaluations/{evaluation_id}/review", response_model=RecruiterReviewOut)
async def add_recruiter_review(evaluation_id: uuid.UUID, body: RecruiterReviewCreate, request: Request,
                               user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    evaluation = (await db.execute(
        select(Evaluation).join(Interview, Interview.id == Evaluation.interview_id)
        .where(Evaluation.id == evaluation_id, Interview.org_id == user.org_id)
    )).scalar_one_or_none()
    if not evaluation:
        raise HTTPException(404, "Evaluation not found")
    if body.decision:
        candidate = (await db.execute(select(Candidate).where(Candidate.id == evaluation.candidate_id))).scalar_one()
        if candidate.stage == "completed":
            set_stage(candidate, "evaluated")
        set_stage(candidate, DECISION_TO_STAGE[body.decision])
    review = RecruiterReview(evaluation_id=evaluation_id, reviewer_id=user.id, decision=body.decision,
                             override_recommendation=body.override_recommendation, feedback=body.feedback)
    db.add(review)
    audit(db, user, "recruiter_review_added", "evaluation", evaluation_id, {
        "decision": body.decision,
        "override": body.override_recommendation.value if body.override_recommendation else None,
        "ai_recommendation": evaluation.overall_recommendation.value if evaluation.overall_recommendation else None,
    }, request)
    await db.flush()
    await db.refresh(review)
    return review


@router.get("/evaluations/{evaluation_id}/reviews", response_model=list[RecruiterReviewOut])
async def list_reviews(evaluation_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return (await db.execute(
        select(RecruiterReview).join(Evaluation, Evaluation.id == RecruiterReview.evaluation_id)
        .join(Interview, Interview.id == Evaluation.interview_id)
        .where(RecruiterReview.evaluation_id == evaluation_id, Interview.org_id == user.org_id)
        .order_by(RecruiterReview.created_at)
    )).scalars().all()
