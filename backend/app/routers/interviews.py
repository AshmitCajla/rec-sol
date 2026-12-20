import secrets
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, hash_token, audit
from app.database import get_db
from app.models import Interview, Candidate, User, CandidateStatus, InterviewStatus, BlueprintVersion
from app.schemas import InterviewCreate, InterviewOut, InterviewUpdate
from app.services.blueprint import (
    DEFAULT_WEIGHTS, default_blueprint, generate_blueprint, validate_blueprint, publish_version, job_context,
)

router = APIRouter(prefix="/api/interviews", tags=["interviews"])

BLUEPRINT_FIELDS = {"question_bank", "competency_weights", "competency_descriptions", "required_coverage",
                    "time_budget_minutes"}


async def _counts(db: AsyncSession, interview_ids: list) -> dict:
    if not interview_ids:
        return {}
    rows = await db.execute(
        select(
            Candidate.interview_id,
            func.count().label("total"),
            func.count().filter(Candidate.status == CandidateStatus.COMPLETED).label("completed"),
        ).where(Candidate.interview_id.in_(interview_ids)).group_by(Candidate.interview_id)
    )
    return {r.interview_id: (r.total, r.completed) for r in rows}


async def _versions(db: AsyncSession, version_ids: list) -> dict:
    ids = [v for v in version_ids if v]
    if not ids:
        return {}
    rows = await db.execute(select(BlueprintVersion.id, BlueprintVersion.version).where(BlueprintVersion.id.in_(ids)))
    return dict(rows.all())


def _out(iv: Interview, counts: dict, versions: dict) -> InterviewOut:
    item = InterviewOut.model_validate(iv)
    item.candidate_count, item.completed_count = counts.get(iv.id, (0, 0))
    item.current_blueprint_version = versions.get(iv.current_blueprint_version_id)
    return item


async def _one(db: AsyncSession, iv: Interview) -> InterviewOut:
    return _out(iv, await _counts(db, [iv.id]), await _versions(db, [iv.current_blueprint_version_id]))


def _validation_errors(iv: Interview) -> list[str]:
    return validate_blueprint(iv.question_bank or [], iv.competency_weights or {},
                              iv.required_coverage if iv.required_coverage is not None else 0.6,
                              iv.competency_descriptions or {})


def _check_campaign_fields(iv: Interview) -> None:
    from datetime import datetime, timezone
    if (iv.min_years_experience is not None and iv.max_years_experience is not None
            and iv.max_years_experience < iv.min_years_experience):
        raise HTTPException(422, "Maximum experience must be at least the minimum experience")
    if iv.deadline_at is not None and iv.deadline_at.tzinfo is None:
        iv.deadline_at = iv.deadline_at.replace(tzinfo=timezone.utc)  # naive times are taken as UTC
    if iv.deadline_at is not None and (iv.campaign_status or "draft") == "draft" and iv.deadline_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "The campaign deadline must be in the future")


@router.post("", response_model=InterviewOut)
async def create_interview(body: InterviewCreate, request: Request,
                           user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    weights = {w.competency: w.weight for w in body.competency_weights} or dict(DEFAULT_WEIGHTS)
    focus = body.criteria or body.required_skills
    bank = [q.model_dump() for q in body.question_bank] or default_blueprint(body.role, focus)
    share_token = secrets.token_urlsafe(32)
    interview = Interview(
        org_id=user.org_id, created_by=user.id, title=body.title, role=body.role, company=body.company,
        criteria=body.criteria, question_bank=bank, competency_weights=weights,
        competency_descriptions=body.competency_descriptions, required_coverage=body.required_coverage,
        time_budget_minutes=body.time_budget_minutes, share_token_hash=hash_token(share_token),
        max_uses=body.max_uses, expires_at=body.expires_at, proctoring_mode=body.proctoring_mode,
        question_mode=body.question_mode,
        description=body.description, seniority=body.seniority, required_skills=body.required_skills,
        optional_skills=body.optional_skills, min_years_experience=body.min_years_experience,
        difficulty=body.difficulty, assessment_expectations=body.assessment_expectations,
        blueprint_status="draft",
        department=body.department, location=body.location, max_years_experience=body.max_years_experience,
        interview_language=body.interview_language, deadline_at=body.deadline_at,
        invite_ttl_days=body.invite_ttl_days, support_email=body.support_email,
        report_recipients=body.report_recipients,
    )
    _check_campaign_fields(interview)
    db.add(interview)
    await db.flush()
    await db.refresh(interview)
    audit(db, user, "interview_created", "interview", interview.id, None, request)
    out = _out(interview, {}, {})
    out.share_link = f"/interview/{share_token}"
    return out


@router.get("", response_model=list[InterviewOut])
async def list_interviews(status: InterviewStatus | None = None,
                          user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    q = select(Interview).where(Interview.org_id == user.org_id).order_by(Interview.created_at.desc())
    if status:
        q = q.where(Interview.status == status)
    interviews = (await db.execute(q)).scalars().all()
    counts = await _counts(db, [iv.id for iv in interviews])
    versions = await _versions(db, [iv.current_blueprint_version_id for iv in interviews])
    return [_out(iv, counts, versions) for iv in interviews]


@router.get("/{interview_id}", response_model=InterviewOut)
async def get_interview(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _one(db, await get_org_interview(interview_id, user, db))


@router.get("/{interview_id}/blueprint/validation")
async def blueprint_validation(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)):
    errors = _validation_errors(await get_org_interview(interview_id, user, db))
    return {"valid": not errors, "errors": errors}


@router.get("/{interview_id}/blueprint/preview")
async def blueprint_preview(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    """How the working copy will run: question order, timing against the budget, competency coverage."""
    iv = await get_org_interview(interview_id, user, db)
    bank, weights = iv.question_bank or [], iv.competency_weights or {}
    total_seconds = sum(int(q.get("max_time_seconds", 180)) for q in bank)
    budget = (iv.time_budget_minutes or 30) * 60
    per_comp = {c: {"weight": w, "description": (iv.competency_descriptions or {}).get(c, ""), "questions": 0,
                    "seconds": 0} for c, w in weights.items()}
    for q in bank:
        entry = per_comp.get(q.get("competency"))
        if entry:
            entry["questions"] += 1
            entry["seconds"] += int(q.get("max_time_seconds", 180))
    warnings = []
    if total_seconds > budget:
        warnings.append(f"Questions need about {round(total_seconds / 60)} min but the budget is "
                        f"{iv.time_budget_minutes} min; later questions may be skipped, lowering coverage.")
    return {
        "questions": [{"index": i, "question": q.get("question"), "competency": q.get("competency"),
                       "difficulty": q.get("difficulty"), "max_time_seconds": q.get("max_time_seconds", 180),
                       "weight": q.get("weight", 1.0)} for i, q in enumerate(bank)],
        "competencies": per_comp, "estimated_minutes": round(total_seconds / 60, 1),
        "time_budget_minutes": iv.time_budget_minutes, "required_coverage": iv.required_coverage,
        "max_followups_per_question": 2, "warnings": warnings, "errors": _validation_errors(iv),
    }


@router.get("/{interview_id}/blueprint/versions")
async def list_blueprint_versions(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                                  db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    rows = (await db.execute(
        select(BlueprintVersion, func.count(Candidate.id))
        .outerjoin(Candidate, Candidate.blueprint_version_id == BlueprintVersion.id)
        .where(BlueprintVersion.interview_id == iv.id)
        .group_by(BlueprintVersion.id).order_by(BlueprintVersion.version.desc())
    )).all()
    return [{"id": str(v.id), "version": v.version, "rubric_version": v.rubric_version,
             "approved_at": v.approved_at.isoformat() if v.approved_at else None,
             "questions": len(v.question_bank or []), "candidates": n,
             "current": v.id == iv.current_blueprint_version_id} for v, n in rows]


@router.get("/{interview_id}/blueprint/versions/{version}")
async def get_blueprint_version(interview_id: uuid.UUID, version: int, user: User = Depends(get_current_user),
                                db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    v = (await db.execute(select(BlueprintVersion).where(
        BlueprintVersion.interview_id == iv.id, BlueprintVersion.version == version))).scalar_one_or_none()
    if v is None:
        raise HTTPException(404, "Version not found")
    return {"version": v.version, "rubric_version": v.rubric_version, "question_bank": v.question_bank,
            "competency_weights": v.competency_weights, "competency_descriptions": v.competency_descriptions,
            "required_coverage": v.required_coverage, "time_budget_minutes": v.time_budget_minutes,
            "approved_at": v.approved_at.isoformat() if v.approved_at else None}


@router.patch("/{interview_id}", response_model=InterviewOut)
async def update_interview(interview_id: uuid.UUID, body: InterviewUpdate, request: Request,
                           user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    updates = body.model_dump(exclude_unset=True)
    touched_blueprint = BLUEPRINT_FIELDS & set(updates)
    if touched_blueprint:
        if interview.blueprint_status == "completed":
            raise HTTPException(409, "This assessment is closed. Reopen it by approving a new version.")
        if "question_bank" in updates:
            updates["question_bank"] = [q.model_dump() for q in body.question_bank or []]
        if "competency_weights" in updates:
            updates["competency_weights"] = {w.competency: w.weight for w in body.competency_weights or []}
    for k, v in updates.items():
        setattr(interview, k, v)
    _check_campaign_fields(interview)
    if touched_blueprint:
        # Edits never touch a published version: they become the next draft version. Candidates keep the
        # version they started on; new candidates get the current published version until this is approved.
        if interview.current_blueprint_version_id:
            interview.blueprint_has_draft_changes = True
        else:
            interview.blueprint_status = "draft"
    audit(db, user, "interview_updated", "interview", interview.id,
          {"fields": sorted(updates), "blueprint_draft": bool(touched_blueprint)}, request)
    await db.flush()
    return await _one(db, interview)


@router.post("/{interview_id}/blueprint/generate", response_model=InterviewOut)
async def generate_interview_blueprint(interview_id: uuid.UUID, request: Request,
                                       user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    if interview.blueprint_status == "completed":
        raise HTTPException(409, "This assessment is closed")
    # Regenerating replaces the working copy only; a published version is never changed.
    interview.question_bank = await generate_blueprint(
        interview.role, interview.criteria or interview.required_skills or [],
        interview.competency_weights or dict(DEFAULT_WEIGHTS), context=job_context(interview))
    if interview.current_blueprint_version_id:
        interview.blueprint_has_draft_changes = True
    audit(db, user, "blueprint_generated", "interview", interview.id, None, request)
    await db.flush()
    return await _one(db, interview)


@router.post("/{interview_id}/blueprint/approve", response_model=InterviewOut)
async def approve_blueprint(interview_id: uuid.UUID, request: Request,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    errors = _validation_errors(interview)
    if errors:
        raise HTTPException(422, {"message": "Blueprint is not valid", "errors": errors})
    if (interview.current_blueprint_version_id and not interview.blueprint_has_draft_changes
            and interview.blueprint_status != "completed"):
        return await _one(db, interview)  # nothing new to publish
    version = await publish_version(db, interview, user)
    audit(db, user, "blueprint_approved", "interview", interview.id,
          {"version": version.version, "questions": len(interview.question_bank or []),
           "rubric_version": version.rubric_version}, request)
    await db.flush()
    return await _one(db, interview)


@router.post("/{interview_id}/blueprint/complete", response_model=InterviewOut)
async def complete_assessment(interview_id: uuid.UUID, request: Request,
                              user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Close the assessment to new candidates. Interviews already in progress can finish."""
    interview = await get_org_interview(interview_id, user, db)
    if interview.blueprint_status == "draft":
        raise HTTPException(409, "A draft assessment cannot be completed")
    interview.blueprint_status = "completed"
    audit(db, user, "assessment_completed", "interview", interview.id, None, request)
    await db.flush()
    return await _one(db, interview)


@router.delete("/{interview_id}")
async def archive_interview(interview_id: uuid.UUID, request: Request,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    interview.status = InterviewStatus.ARCHIVED
    audit(db, user, "interview_archived", "interview", interview.id, None, request)
    return {"status": "archived"}


@router.post("/{interview_id}/regenerate-link")
async def regenerate_link(interview_id: uuid.UUID, request: Request,
                          user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    new_token = secrets.token_urlsafe(32)
    interview.share_token_hash = hash_token(new_token)
    audit(db, user, "share_link_regenerated", "interview", interview.id, None, request)
    return {"share_link": f"/interview/{new_token}"}
