"""Reusable interview templates (blueprint, competencies, duration, language, interview type, reminder rules).

A template is a copy, never a link: creating a job from it copies the payload into a new draft interview whose
blueprint the recruiter still approves; updating a template changes neither that job nor anything already
published or evaluated. Templates are scoped to the organisation.
"""
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, audit
from app.database import get_db
from app.models import InterviewTemplate, User
from app.schemas import InterviewCreate, InterviewOut

router = APIRouter(prefix="/api", tags=["templates"])

# What a template carries: everything about how the interview is run, nothing about a specific posting.
FIELDS = ("role", "criteria", "description", "seniority", "required_skills", "optional_skills",
          "min_years_experience", "difficulty", "assessment_expectations", "competency_descriptions",
          "required_coverage", "question_bank", "competency_weights", "time_budget_minutes", "proctoring_mode",
          "question_mode", "language", "department", "invite_expiry_days", "reminder_rules")


def _validated(payload: dict) -> dict:
    """Validate through the same schema as a new interview; returns the normalised payload."""
    try:
        body = InterviewCreate(title="template", **{k: v for k, v in payload.items() if k in FIELDS})
    except ValidationError as e:
        raise HTTPException(422, {"message": "Template is not valid", "errors": e.errors(include_url=False)})
    data = body.model_dump(mode="json")
    return {k: data[k] for k in FIELDS}


def _from_interview(iv) -> dict:
    weights = iv.competency_weights or {}
    return {
        "role": iv.role, "criteria": iv.criteria or [], "description": iv.description, "seniority": iv.seniority,
        "required_skills": iv.required_skills or [], "optional_skills": iv.optional_skills or [],
        "min_years_experience": iv.min_years_experience, "difficulty": iv.difficulty,
        "assessment_expectations": iv.assessment_expectations,
        "competency_descriptions": iv.competency_descriptions or {}, "required_coverage": iv.required_coverage,
        "question_bank": iv.question_bank or [],
        "competency_weights": [{"competency": c, "weight": w} for c, w in weights.items()],
        "time_budget_minutes": iv.time_budget_minutes, "proctoring_mode": iv.proctoring_mode,
        "question_mode": iv.question_mode, "language": iv.language or "en-IN", "department": iv.department,
        "invite_expiry_days": iv.invite_expiry_days, "reminder_rules": iv.reminder_rules or {},
    }


def _out(t: InterviewTemplate) -> dict:
    p = t.payload or {}
    return {"id": str(t.id), "name": t.name, "description": t.description, "version": t.version,
            "role": p.get("role"), "seniority": p.get("seniority"), "time_budget_minutes": p.get("time_budget_minutes"),
            "question_mode": p.get("question_mode"), "language": p.get("language"),
            "questions": len(p.get("question_bank") or []),
            "competencies": [w["competency"] for w in p.get("competency_weights") or []],
            "payload": p, "source_interview_id": str(t.source_interview_id) if t.source_interview_id else None,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None}


async def _org_template(db, template_id, user) -> InterviewTemplate:
    t = (await db.execute(select(InterviewTemplate).where(
        InterviewTemplate.id == template_id, InterviewTemplate.org_id == user.org_id,
        InterviewTemplate.archived_at.is_(None)))).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Template not found")
    return t


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    interview_id: uuid.UUID | None = None  # save an existing job's blueprint and settings
    payload: dict | None = None            # or give the fields directly


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    interview_id: uuid.UUID | None = None  # replace the content with this job's current blueprint and settings
    payload: dict | None = None            # or change some fields


class FromTemplate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    company: str = ""
    role: str | None = Field(default=None, min_length=1, max_length=255)
    location: str | None = Field(default=None, max_length=120)
    expires_at: datetime | None = None


@router.get("/templates")
async def list_templates(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(InterviewTemplate).where(
        InterviewTemplate.org_id == user.org_id, InterviewTemplate.archived_at.is_(None))
        .order_by(InterviewTemplate.name))).scalars().all()
    return [_out(t) for t in rows]


@router.post("/templates")
async def create_template(body: TemplateCreate, request: Request, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    if (body.interview_id is None) == (body.payload is None):
        raise HTTPException(422, "Give either interview_id or payload")
    source = await get_org_interview(body.interview_id, user, db) if body.interview_id else None
    payload = _validated(_from_interview(source) if source else body.payload)
    t = InterviewTemplate(org_id=user.org_id, created_by=user.id, name=body.name.strip(),
                          description=body.description, payload=payload,
                          source_interview_id=source.id if source else None)
    db.add(t)
    await db.flush()
    audit(db, user, "template_created", "template", t.id, {"from_interview": str(source.id) if source else None},
          request)
    await db.refresh(t)
    return _out(t)


@router.get("/templates/{template_id}")
async def get_template(template_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return _out(await _org_template(db, template_id, user))


@router.patch("/templates/{template_id}")
async def update_template(template_id: uuid.UUID, body: TemplateUpdate, request: Request,
                          user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    t = await _org_template(db, template_id, user)
    if body.interview_id is not None:
        t.payload = _validated(_from_interview(await get_org_interview(body.interview_id, user, db)))
    elif body.payload is not None:
        t.payload = _validated({**(t.payload or {}), **body.payload})
    if body.name is not None:
        t.name = body.name.strip()
    if "description" in body.model_fields_set:
        t.description = body.description
    if body.interview_id is not None or body.payload is not None:
        t.version = (t.version or 1) + 1
    t.updated_at = datetime.now(timezone.utc)
    audit(db, user, "template_updated", "template", t.id, {"version": t.version}, request)
    await db.flush()
    await db.refresh(t)
    return _out(t)


@router.post("/templates/{template_id}/duplicate")
async def duplicate_template(template_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    t = await _org_template(db, template_id, user)
    copy = InterviewTemplate(org_id=user.org_id, created_by=user.id, name=f"{t.name} (copy)"[:200],
                             description=t.description, payload=dict(t.payload or {}))
    db.add(copy)
    await db.flush()
    audit(db, user, "template_duplicated", "template", copy.id, {"from": str(t.id)}, request)
    await db.refresh(copy)
    return _out(copy)


@router.delete("/templates/{template_id}")
async def archive_template(template_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    """Archives (hides) the template. Interviews created from it are unaffected."""
    t = await _org_template(db, template_id, user)
    t.archived_at = datetime.now(timezone.utc)
    audit(db, user, "template_archived", "template", t.id, None, request)
    return {"status": "archived"}


@router.post("/templates/{template_id}/interviews", response_model=InterviewOut)
async def create_interview_from_template(template_id: uuid.UUID, body: FromTemplate, request: Request,
                                         user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """A new draft job with a copy of the template. Its blueprint still has to be reviewed and approved."""
    from app.routers.interviews import create_interview
    t = await _org_template(db, template_id, user)
    data = {**_validated(t.payload or {}), "title": body.title, "company": body.company}
    if body.role:
        data["role"] = body.role
    if body.expires_at is not None:
        if body.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(422, "The campaign deadline must be in the future")
        data["expires_at"] = body.expires_at
    if body.location:
        data["location"] = body.location
    out = await create_interview(InterviewCreate(**data), request, user, db)
    audit(db, user, "interview_created_from_template", "interview", out.id,
          {"template": str(t.id), "template_version": t.version}, request)
    return out
