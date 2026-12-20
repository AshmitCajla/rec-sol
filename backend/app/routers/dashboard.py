"""Recruiter overview: what needs attention across the organisation's interviews, in one request."""
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.database import get_db
from app.models import (Candidate, Conversation, Evaluation, EvaluationEvidence, Interview, User, AuditLog,
                        InterviewStatus)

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

    now = datetime.now(timezone.utc)
    scheduled = (await db.execute(
        select(Candidate, Interview.title).join(Interview, Interview.id == Candidate.interview_id)
        .where(*live_candidates, Candidate.scheduled_for >= now, Candidate.started_at.is_(None))
        .order_by(Candidate.scheduled_for).limit(LIVE_LIMIT))).all()
    endings = dict((await db.execute(
        select(Conversation.termination_reason, func.count()).join(Candidate, Candidate.id == Conversation.candidate_id)
        .where(*live_candidates, Conversation.termination_reason.is_not(None))
        .group_by(Conversation.termination_reason))).all())
    evaluated_ids = set(by_candidate)
    finished = (await db.execute(select(Candidate.id).where(
        *live_candidates, Candidate.stage == "completed"))).scalars().all()
    pending_eval = sum(1 for cid in finished if cid not in evaluated_ids)
    recommendations: dict[str, int] = {}
    for rec, _, _ in by_candidate.values():
        if rec:
            recommendations[rec] = recommendations.get(rec, 0) + 1

    # Mean AI score per competency over the latest evaluations (assessed rows only: never a placeholder).
    comp_rows = (await db.execute(
        select(EvaluationEvidence.competency, func.avg(EvaluationEvidence.score), func.count())
        .join(Evaluation, Evaluation.id == EvaluationEvidence.evaluation_id)
        .join(latest, (Evaluation.candidate_id == latest.c.candidate_id) & (Evaluation.version == latest.c.v))
        .where(EvaluationEvidence.status == "assessed")
        .group_by(EvaluationEvidence.competency).order_by(func.count().desc()).limit(12))).all()
    activity = (await db.execute(
        select(AuditLog.action, AuditLog.target_type, AuditLog.target_id, AuditLog.created_at, User.name)
        .outerjoin(User, User.id == AuditLog.user_id)
        .where(AuditLog.org_id == user.org_id).order_by(AuditLog.created_at.desc()).limit(10))).all()
    active_jobs = (await db.execute(select(func.count()).select_from(Interview).where(
        Interview.org_id == user.org_id, Interview.status == InterviewStatus.ACTIVE))).scalar() or 0

    return {
        "active_jobs": active_jobs,
        "total_candidates": sum(stages.values()),
        "withdrawn": stages.get("withdrawn", 0),
        "endings": {k: v for k, v in endings.items()},
        "pending_evaluation": pending_eval,
        "recommendations": recommendations,
        "competency_averages": [{"competency": c, "avg_score": round(float(a), 2), "n": n}
                                for c, a, n in comp_rows if a is not None],
        "scheduled": [{**person(c, t), "scheduled_for": c.scheduled_for.isoformat()} for c, t in scheduled],
        "recent_activity": [{"action": a, "target_type": tt, "target_id": str(tid) if tid else None,
                             "at": at.isoformat() if at else None, "by": by} for a, tt, tid, at, by in activity],
        "stages": stages,
        "completed_last_7_days": completed_week,
        "awaiting_decision": [person(c, t) for c, t in awaiting],
        "awaiting_decision_total": stages.get("completed", 0) + stages.get("evaluated", 0),
        "live_now": [person(c, t) for c, t in live],
        "per_interview": per_interview,
    }


SORTS = {
    "created": Candidate.created_at, "name": func.lower(Candidate.name), "completed": Candidate.completed_at,
    "started": Candidate.started_at, "score": "score",
}


@router.get("/candidates")
async def list_candidates(
    response: Response,
    q: str | None = Query(None, max_length=100),
    stage: str | None = Query(None, max_length=20),
    interview_id: str | None = None,
    recommendation: str | None = Query(None, max_length=30),
    sort: str = Query("created", pattern="^(created|name|completed|started|score)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Every candidate in the organisation across jobs: search, filter, sort, paginate (X-Total-Count)."""
    latest = (select(Evaluation.candidate_id, func.max(Evaluation.version).label("v"))
              .group_by(Evaluation.candidate_id).subquery())
    ev = (select(Evaluation.candidate_id, Evaluation.overall_score, Evaluation.overall_recommendation,
                 Evaluation.coverage)
          .join(latest, (Evaluation.candidate_id == latest.c.candidate_id) & (Evaluation.version == latest.c.v))
          .subquery())
    where = [Interview.org_id == user.org_id, Candidate.erased_at.is_(None)]
    if q:
        like = f"%{q.strip().replace('%', '').replace('_', '')}%"
        where.append(or_(Candidate.name.ilike(like), Candidate.email.ilike(like), Interview.title.ilike(like)))
    if stage:
        where.append(Candidate.stage == stage)
    if interview_id:
        try:
            import uuid as _uuid
            where.append(Candidate.interview_id == _uuid.UUID(interview_id))
        except ValueError:
            where.append(False)
    if recommendation:
        where.append(ev.c.overall_recommendation == recommendation)
    base = (select(Candidate, Interview.title, ev.c.overall_score, ev.c.overall_recommendation, ev.c.coverage,
                   Conversation.termination_reason)
            .join(Interview, Interview.id == Candidate.interview_id)
            .outerjoin(ev, ev.c.candidate_id == Candidate.id)
            .outerjoin(Conversation, Conversation.candidate_id == Candidate.id)
            .where(*where))
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    col = ev.c.overall_score if SORTS[sort] == "score" else SORTS[sort]
    col = col.desc().nulls_last() if order == "desc" else col.asc().nulls_last()
    rows = (await db.execute(base.order_by(col, Candidate.id).limit(limit).offset(offset))).all()
    response.headers["X-Total-Count"] = str(total)
    return {"total": total, "limit": limit, "offset": offset, "items": [{
        "id": str(c.id), "name": c.name, "email": c.email, "interview_id": str(c.interview_id),
        "interview_title": title, "stage": c.stage, "created_at": c.created_at.isoformat() if c.created_at else None,
        "started_at": c.started_at.isoformat() if c.started_at else None,
        "completed_at": c.completed_at.isoformat() if c.completed_at else None,
        "scheduled_for": c.scheduled_for.isoformat() if c.scheduled_for else None,
        "score": score, "recommendation": rec.value if rec is not None else None, "coverage": cov,
        "termination_reason": reason,
    } for c, title, score, rec, cov, reason in rows]}
