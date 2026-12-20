import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from pydantic import BaseModel, Field
from app.auth import get_current_user, get_org_candidate, get_org_interview, audit
from app.database import get_db
from app.models import (
    Evaluation, RecruiterReview, Candidate, Interview, User, CandidateStatus, AssessmentOverride, BlueprintVersion,
)
from app.schemas import EvaluationOut, RecruiterReviewCreate, RecruiterReviewOut, OverrideCreate, OverrideOut
from app.services.assessment import validate_override, adjusted_view, OverrideRejected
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
    return await _with_overrides(db, evaluation)


async def _overrides(db: AsyncSession, evaluation_ids: list) -> dict:
    rows = (await db.execute(select(AssessmentOverride).where(AssessmentOverride.evaluation_id.in_(evaluation_ids))
                             .order_by(AssessmentOverride.created_at))).scalars().all()
    out: dict = {}
    for o in rows:
        out.setdefault(o.evaluation_id, []).append(o)
    return out


async def _with_overrides(db: AsyncSession, evaluation: Evaluation) -> EvaluationOut:
    overrides = (await _overrides(db, [evaluation.id])).get(evaluation.id, [])
    out = EvaluationOut.model_validate(evaluation)
    out.overrides = [OverrideOut.model_validate(o) for o in overrides]
    out.adjusted = adjusted_view(evaluation, overrides) if overrides else None
    return out


async def _org_evaluation(db: AsyncSession, evaluation_id: uuid.UUID, user: User) -> Evaluation:
    evaluation = (await db.execute(
        select(Evaluation).join(Interview, Interview.id == Evaluation.interview_id)
        .where(Evaluation.id == evaluation_id, Interview.org_id == user.org_id)
        .options(selectinload(Evaluation.evidence))
    )).scalar_one_or_none()
    if not evaluation:
        raise HTTPException(404, "Evaluation not found")
    return evaluation


@router.post("/evaluations/{evaluation_id}/overrides", response_model=EvaluationOut)
async def override_assessment(evaluation_id: uuid.UUID, body: OverrideCreate, request: Request,
                              user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Override one competency score or the overall recommendation, with a reason. Audited; AI rows unchanged."""
    evaluation = await _org_evaluation(db, evaluation_id, user)
    rec = body.recommendation.value if body.recommendation else None
    try:
        ai = validate_override(evaluation, body.competency, body.score, rec, body.reason)
    except OverrideRejected as e:
        raise HTTPException(409 if "never asked" in str(e) else 422, str(e))
    override = AssessmentOverride(evaluation_id=evaluation.id, reviewer_id=user.id, competency=body.competency,
                                  override_score=body.score, override_recommendation=rec,
                                  reason=body.reason.strip(), **ai)
    db.add(override)
    audit(db, user, "assessment_overridden", "evaluation", evaluation.id, {
        "competency": body.competency, "before": ai,
        "after": {"score": body.score} if body.competency else {"recommendation": rec},
        "reason": body.reason.strip()[:1000],
    }, request)
    await db.flush()
    return await _with_overrides(db, evaluation)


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


STRENGTH_MIN_SCORE = 4
WEAKNESS_MAX_SCORE = 2


def _first_quote(quotes) -> str | None:
    """The first verified quote (the candidate's own words), shortened, so a score is never shown without it."""
    for q in quotes or []:
        text = q.get("quote") if isinstance(q, dict) else q
        if isinstance(text, str) and text.strip():
            text = text.strip()
            return text if len(text) <= 180 else text[:177] + "..."
    return None


@router.get("/interviews/{interview_id}/comparison")
async def compare_candidates(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Latest evaluation per candidate, aligned on the same competencies and blueprint version.

    No ranking: rows are alphabetical. Candidates measured against different blueprint versions are flagged
    per row and in a warning, because their scores are not directly comparable.
    """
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
    versions = dict((await db.execute(
        select(BlueprintVersion.id, BlueprintVersion.version).where(BlueprintVersion.interview_id == interview_id)
    )).all())
    overrides = await _overrides(db, [ev.id for ev in latest.values()])
    current_version = interview.current_blueprint_version_id

    rows = []
    for cid, ev in latest.items():
        last_review = max(ev.reviews, key=lambda r: r.created_at, default=None)
        adjusted = adjusted_view(ev, overrides.get(ev.id, [])) if overrides.get(ev.id) else None
        scores = {}
        for e in ev.evidence:
            adj = adjusted["competencies"][e.competency] if adjusted else None
            scores[e.competency] = {
                "score": e.score, "status": e.status, "confidence": e.confidence.value,
                "verified_quotes": len(e.evidence_quotes or []), "attempts": e.attempts,
                "missing_concepts": list(e.missing_concepts or [])[:5],
                "evidence_quote": _first_quote(e.evidence_quotes),
                "adjusted_score": adj["score"] if adj and adj["overridden"] else None,
            }
        if ev.blueprint_version_id is not None:
            same_version = ev.blueprint_version_id == current_version
        else:  # legacy evaluation without a pinned version: fall back to the rubric version label
            same_version = ev.rubric_version == interview.rubric_version
        rows.append({
            "candidate_id": str(cid), "name": names.get(cid, ""), "evaluation_id": str(ev.id),
            "overall_score": ev.overall_score, "coverage": ev.coverage,
            "assessment_complete": ev.coverage is not None and ev.coverage >= 0.999,
            "recommendation": ev.overall_recommendation.value if ev.overall_recommendation else None,
            "adjusted_overall_score": adjusted["overall_score"] if adjusted else None,
            "recruiter_recommendation": adjusted["recommendation"] if adjusted else None,
            "decision": last_review.decision if last_review else None,
            "blueprint_version": versions.get(ev.blueprint_version_id),
            "rubric_version": ev.rubric_version, "prompt_version": ev.prompt_version,
            "current_rubric": same_version,
            "flags": list(ev.flags or []),
            "strengths": [e.competency for e in ev.evidence
                          if e.status == "assessed" and (e.score or 0) >= STRENGTH_MIN_SCORE],
            "missing_evidence": [e.competency for e in ev.evidence if e.status != "assessed"],
            "weaknesses": [e.competency for e in ev.evidence
                           if e.status == "assessed" and e.score is not None and e.score <= WEAKNESS_MAX_SCORE],
            "scores": scores,
        })
    rows.sort(key=lambda r: r["name"].lower())

    warnings = []
    used = {r["blueprint_version"] or r["rubric_version"] for r in rows}
    if len(used) > 1 or any(not r["current_rubric"] for r in rows):
        warnings.append({
            "code": "mixed_rubric_versions",
            "message": "These candidates were not all measured against the current blueprint version. "
                       "Scores are only directly comparable between candidates on the same version.",
            "versions": sorted(f"v{v}" if isinstance(v, int) else (v or "unknown") for v in used),
        })
    if any(not r["assessment_complete"] for r in rows):
        warnings.append({
            "code": "partial_coverage",
            "message": "Some overall scores cover only part of the blueprint. Compare coverage before comparing scores.",
        })
    competencies = dict(interview.competency_weights or {})
    for r in rows:
        for comp in r["scores"]:
            competencies.setdefault(comp, None)
    return {"competencies": competencies, "rubric_version": interview.rubric_version,
            "blueprint_version": versions.get(current_version), "candidates": rows, "warnings": warnings}


@router.post("/evaluations/{evaluation_id}/review", response_model=RecruiterReviewOut)
async def add_recruiter_review(evaluation_id: uuid.UUID, body: RecruiterReviewCreate, request: Request,
                               user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    evaluation = await _org_evaluation(db, evaluation_id, user)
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


class BulkDecision(BaseModel):
    candidate_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    decision: str = Field(pattern="^(advance|hold|reject)$")
    feedback: str = Field(min_length=1, max_length=10000)  # the reason, kept on every candidate's review
    confirm: bool = False  # rejecting is a decision about people: the client must confirm it explicitly


@router.post("/interviews/{interview_id}/decisions")
async def bulk_decision(interview_id: uuid.UUID, body: BulkDecision, request: Request,
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Shortlist (advance), hold or reject many candidates at once, each exactly as a single review would.

    Only candidates with an evaluation can be decided (the decision is recorded as a recruiter review on their
    latest evaluation, with the reason). Each candidate is handled independently; skipped ones say why.
    """
    if body.decision == "reject" and not body.confirm:
        raise HTTPException(422, "Rejecting candidates must be confirmed (confirm: true)")
    interview = await get_org_interview(interview_id, user, db)
    candidates = {c.id: c for c in (await db.execute(select(Candidate).where(
        Candidate.id.in_(body.candidate_ids), Candidate.interview_id == interview.id))).scalars().all()}
    latest: dict = {}
    for ev in (await db.execute(select(Evaluation).where(Evaluation.candidate_id.in_(list(candidates)))
                                .order_by(Evaluation.candidate_id, Evaluation.version.desc()))).scalars().all():
        latest.setdefault(ev.candidate_id, ev)
    results = []
    for cid in body.candidate_ids:
        c = candidates.get(cid)
        if c is None:
            results.append({"candidate_id": str(cid), "status": "skipped", "reason": "Not in this interview"})
            continue
        ev = latest.get(cid)
        if ev is None:
            results.append({"candidate_id": str(cid), "name": c.name, "status": "skipped",
                            "reason": "No evaluation yet: review the interview before deciding"})
            continue
        try:
            async with db.begin_nested():
                if c.stage == "completed":
                    set_stage(c, "evaluated")
                set_stage(c, DECISION_TO_STAGE[body.decision])
                db.add(RecruiterReview(evaluation_id=ev.id, reviewer_id=user.id, decision=body.decision,
                                       feedback=body.feedback))
                audit(db, user, "recruiter_review_added", "evaluation", ev.id,
                      {"decision": body.decision, "bulk": True,
                       "ai_recommendation": ev.overall_recommendation.value if ev.overall_recommendation else None},
                      request)
            results.append({"candidate_id": str(cid), "name": c.name, "status": "updated", "stage": c.stage})
        except HTTPException as e:
            results.append({"candidate_id": str(cid), "name": c.name, "status": "skipped", "reason": e.detail})
    updated = sum(r["status"] == "updated" for r in results)
    audit(db, user, "bulk_decision", "interview", interview.id,
          {"decision": body.decision, "updated": updated, "skipped": len(results) - updated}, request)
    await db.flush()
    return {"updated": updated, "skipped": len(results) - updated, "results": results}


@router.get("/evaluations/{evaluation_id}/reviews", response_model=list[RecruiterReviewOut])
async def list_reviews(evaluation_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return (await db.execute(
        select(RecruiterReview).join(Evaluation, Evaluation.id == RecruiterReview.evaluation_id)
        .join(Interview, Interview.id == Evaluation.interview_id)
        .where(RecruiterReview.evaluation_id == evaluation_id, Interview.org_id == user.org_id)
        .order_by(RecruiterReview.created_at)
    )).scalars().all()
