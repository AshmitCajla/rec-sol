"""Recruiter overview: what needs attention across the organisation's interviews, in one request."""
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.database import get_db
from app.models import Candidate, Evaluation, Interview, User

router = APIRouter(prefix="/api", tags=["dashboard"])

AWAITING_LIMIT = 8
LIVE_LIMIT = 5


@router.get("/dashboard")
async def dashboard_summary(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    org_interviews = select(Interview.id).where(Interview.org_id == user.org_id)
    live_candidates = (Candidate.interview_id.in_(org_interviews), Candidate.erased_at.is_(None))

    stage_rows = (await db.execute(
        select(Candidate.interview_id, Candidate.stage, func.count())
        .where(*live_candidates).group_by(Candidate.interview_id, Candidate.stage))).all()
    stages: dict[str, int] = {}
    per_interview: dict[str, dict] = {}
    for iid, stage, n in stage_rows:
        stages[stage] = stages.get(stage, 0) + n
        per_interview.setdefault(str(iid), {"stages": {}, "recommendations": {}, "avg_score": None})["stages"][stage] = n

    # Latest evaluation per candidate.
    latest = (select(Evaluation.candidate_id, func.max(Evaluation.version).label("v"))
              .where(Evaluation.interview_id.in_(org_interviews)).group_by(Evaluation.candidate_id).subquery())
    evals = (await db.execute(
        select(Evaluation.interview_id, Evaluation.candidate_id, Evaluation.overall_recommendation,
               Evaluation.overall_score, Evaluation.coverage)
        .join(latest, (Evaluation.candidate_id == latest.c.candidate_id) & (Evaluation.version == latest.c.v)))).all()
    by_candidate = {}
    scores: dict[str, list[float]] = {}
    for iid, cid, rec, score, coverage in evals:
        rec = rec.value if rec is not None else None
        by_candidate[cid] = (rec, score, coverage)
        entry = per_interview.setdefault(str(iid), {"stages": {}, "recommendations": {}, "avg_score": None})
        if rec:
            entry["recommendations"][rec] = entry["recommendations"].get(rec, 0) + 1
        if score is not None:
            scores.setdefault(str(iid), []).append(score)
    for iid, values in scores.items():
        per_interview[iid]["avg_score"] = round(sum(values) / len(values), 2)

    def person(c: Candidate, title: str) -> dict:
        rec, score, coverage = by_candidate.get(c.id, (None, None, None))
        return {"id": str(c.id), "name": c.name, "interview_id": str(c.interview_id), "interview_title": title,
                "stage": c.stage, "started_at": c.started_at.isoformat() if c.started_at else None,
                "completed_at": c.completed_at.isoformat() if c.completed_at else None,
                "recommendation": rec, "score": score, "coverage": coverage}

    awaiting = (await db.execute(
        select(Candidate, Interview.title).join(Interview, Interview.id == Candidate.interview_id)
        .where(*live_candidates, Candidate.stage.in_(("completed", "evaluated")))
        .order_by(Candidate.completed_at.desc().nulls_last()).limit(AWAITING_LIMIT))).all()
    live = (await db.execute(
        select(Candidate, Interview.title).join(Interview, Interview.id == Candidate.interview_id)
        .where(*live_candidates, Candidate.stage == "in_progress")
        .order_by(Candidate.started_at.desc().nulls_last()).limit(LIVE_LIMIT))).all()

    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    completed_week = (await db.execute(
        select(func.count()).select_from(Candidate)
        .where(*live_candidates, Candidate.completed_at >= week_ago))).scalar() or 0

    return {
        "stages": stages,
        "completed_last_7_days": completed_week,
        "awaiting_decision": [person(c, t) for c, t in awaiting],
        "awaiting_decision_total": stages.get("completed", 0) + stages.get("evaluated", 0),
        "live_now": [person(c, t) for c, t in live],
        "per_interview": per_interview,
    }
