import secrets
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, hash_token, audit
from app.database import get_db
from app.models import Interview, Candidate, User, CandidateStatus, InterviewStatus
from app.schemas import InterviewCreate, InterviewOut, InterviewUpdate
from app.services.blueprint import DEFAULT_WEIGHTS, default_blueprint, generate_blueprint, validate_blueprint

router = APIRouter(prefix="/api/interviews", tags=["interviews"])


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


def _out(iv: Interview, counts: dict) -> InterviewOut:
    item = InterviewOut.model_validate(iv)
    item.candidate_count, item.completed_count = counts.get(iv.id, (0, 0))
    return item


@router.post("", response_model=InterviewOut)
async def create_interview(body: InterviewCreate, request: Request,
                           user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    weights = {w.competency: w.weight for w in body.competency_weights} or dict(DEFAULT_WEIGHTS)
    bank = [q.model_dump() for q in body.question_bank] or default_blueprint(body.role, body.criteria)
    share_token = secrets.token_urlsafe(32)
    interview = Interview(
        org_id=user.org_id, created_by=user.id, title=body.title, role=body.role, company=body.company,
        criteria=body.criteria, question_bank=bank, competency_weights=weights,
        time_budget_minutes=body.time_budget_minutes, share_token_hash=hash_token(share_token),
        max_uses=body.max_uses, expires_at=body.expires_at, proctoring_mode=body.proctoring_mode,
        blueprint_status="draft",
    )
    db.add(interview)
    await db.flush()
    await db.refresh(interview)
    audit(db, user, "interview_created", "interview", interview.id, None, request)
    out = _out(interview, {})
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
    return [_out(iv, counts) for iv in interviews]


@router.get("/{interview_id}", response_model=InterviewOut)
async def get_interview(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    return _out(interview, await _counts(db, [interview.id]))


@router.get("/{interview_id}/blueprint/validation")
async def blueprint_validation(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    errors = validate_blueprint(interview.question_bank or [], interview.competency_weights or {})
    return {"valid": not errors, "errors": errors}


async def _started_count(db: AsyncSession, interview_id) -> int:
    return (await db.execute(
        select(func.count()).select_from(Candidate)
        .where(Candidate.interview_id == interview_id, Candidate.started_at.is_not(None))
    )).scalar() or 0


@router.patch("/{interview_id}", response_model=InterviewOut)
async def update_interview(interview_id: uuid.UUID, body: InterviewUpdate, request: Request,
                           user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    updates = body.model_dump(exclude_unset=True)
    blueprint_fields = {"question_bank", "competency_weights"} & set(updates)
    if blueprint_fields:
        if interview.blueprint_status == "approved" and await _started_count(db, interview.id):
            raise HTTPException(409, "Blueprint cannot change after candidates have started; create a new interview instead")
        if "question_bank" in updates:
            updates["question_bank"] = [q.model_dump() for q in body.question_bank or []]
        if "competency_weights" in updates:
            updates["competency_weights"] = {w.competency: w.weight for w in body.competency_weights or []}
        interview.blueprint_status = "draft"
        interview.blueprint_approved_at = None
        interview.blueprint_approved_by = None
    for k, v in updates.items():
        setattr(interview, k, v)
    audit(db, user, "interview_updated", "interview", interview.id, {"fields": sorted(updates)}, request)
    await db.flush()
    return _out(interview, await _counts(db, [interview.id]))


@router.post("/{interview_id}/blueprint/generate", response_model=InterviewOut)
async def generate_interview_blueprint(interview_id: uuid.UUID, request: Request,
                                       user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    if interview.blueprint_status == "approved":
        raise HTTPException(409, "Blueprint is already approved")
    interview.question_bank = await generate_blueprint(
        interview.role, interview.criteria or [], interview.competency_weights or dict(DEFAULT_WEIGHTS))
    audit(db, user, "blueprint_generated", "interview", interview.id, None, request)
    await db.flush()
    return _out(interview, await _counts(db, [interview.id]))


@router.post("/{interview_id}/blueprint/approve", response_model=InterviewOut)
async def approve_blueprint(interview_id: uuid.UUID, request: Request,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    errors = validate_blueprint(interview.question_bank or [], interview.competency_weights or {})
    if errors:
        raise HTTPException(422, {"message": "Blueprint is not valid", "errors": errors})
    interview.blueprint_status = "approved"
    interview.blueprint_approved_at = datetime.now(timezone.utc)
    interview.blueprint_approved_by = user.id
    interview.rubric_version = f"{interview.id.hex[:8]}-{int(interview.blueprint_approved_at.timestamp())}"
    audit(db, user, "blueprint_approved", "interview", interview.id,
          {"questions": len(interview.question_bank), "rubric_version": interview.rubric_version}, request)
    await db.flush()
    return _out(interview, await _counts(db, [interview.id]))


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
