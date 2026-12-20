"""Candidate review: first-round report, recruiter decisions (with AI-override reasons), notes, invitation and
interview events, and the recording access history."""
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_candidate, get_org_interview, audit
from app.database import get_db
from app.models import (
    AssessmentOverride, AuditLog, CandidateDecision, CandidateNote, Conversation, EmailMessage, Evaluation, User,
    RecordingSegment,
)
from app.services.pipeline import DECISION_TO_STAGE, set_stage
from app.services.report import build_report

router = APIRouter(prefix="/api/candidates", tags=["review"])

DECIDABLE = {"completed", "evaluated", "withdrawn", "expired", "advanced", "hold", "rejected", "human_review"}
POSITIVE_AI = {"strong_advance", "advance"}
NEGATIVE_AI = {"reject", "borderline", "insufficient_data"}


@router.get("/{candidate_id}/report")
async def candidate_report(candidate_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    c = await get_org_candidate(candidate_id, user, db)
    iv = await get_org_interview(c.interview_id, user, db)
    return await build_report(db, c, iv)


class DecisionBody(BaseModel):
    decision: str = Field(pattern="^(shortlist|reject|hold|human_review)$")
    reason: str = Field(default="", max_length=2000)


async def _ai_recommendation(db, candidate_id) -> tuple[str | None, str | None]:
    """(AI recommendation, recruiter-adjusted recommendation) from the latest evaluation."""
    ev = (await db.execute(select(Evaluation).where(Evaluation.candidate_id == candidate_id)
                           .order_by(Evaluation.version.desc()).limit(1))).scalar_one_or_none()
    if ev is None:
        return None, None
    ov = (await db.execute(select(AssessmentOverride.override_recommendation).where(
        AssessmentOverride.evaluation_id == ev.id, AssessmentOverride.competency.is_(None))
        .order_by(AssessmentOverride.created_at.desc()).limit(1))).scalar_one_or_none()
    return (ev.overall_recommendation.value if ev.overall_recommendation else None), ov


@router.post("/{candidate_id}/decisions")
async def decide(candidate_id: uuid.UUID, body: DecisionBody, request: Request,
                 user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Shortlist, reject, hold or request human review. A decision that goes against the AI recommendation needs a
    reason, which is stored with the AI recommendation it overrode. The AI output itself is never changed."""
    c = await get_org_candidate(candidate_id, user, db)
    if c.erased_at is not None:
        raise HTTPException(400, "Candidate data has been erased")
    if c.stage not in DECIDABLE:
        raise HTTPException(409, "Decisions can be recorded once the interview has ended")
    ai, adjusted = await _ai_recommendation(db, c.id)
    basis = ai
    overrides = bool(basis) and ((body.decision == "shortlist" and basis in NEGATIVE_AI)
                                 or (body.decision == "reject" and basis in POSITIVE_AI))
    reason = body.reason.strip()
    if overrides and len(reason) < 10:
        raise HTTPException(422, "This decision goes against the AI recommendation. Give a reason (at least 10 "
                                 "characters); it is kept in the decision history.")
    if body.decision == "reject" and not reason and ai is None:
        raise HTTPException(422, "Give a reason for rejecting a candidate without an AI assessment")
    frm = c.stage
    if c.stage == "completed":
        set_stage(c, "evaluated")
    set_stage(c, DECISION_TO_STAGE[body.decision])
    d = CandidateDecision(candidate_id=c.id, decided_by=user.id, decision=body.decision, from_stage=frm,
                          to_stage=c.stage, ai_recommendation=ai, overrides_ai=overrides, reason=reason or None)
    db.add(d)
    audit(db, user, "candidate_decision", "candidate", c.id,
          {"decision": body.decision, "from": frm, "to": c.stage, "ai_recommendation": ai,
           "recruiter_adjusted": adjusted, "overrides_ai": overrides}, request)
    await db.commit()
    return {"id": str(d.id), "decision": d.decision, "stage": c.stage, "overrides_ai": overrides,
            "ai_recommendation": ai}


@router.get("/{candidate_id}/decisions")
async def decision_history(candidate_id: uuid.UUID, user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    c = await get_org_candidate(candidate_id, user, db)
    rows = (await db.execute(select(CandidateDecision, User.name).join(User, User.id == CandidateDecision.decided_by)
                             .where(CandidateDecision.candidate_id == c.id)
                             .order_by(CandidateDecision.created_at.desc()))).all()
    return [{"id": str(d.id), "decision": d.decision, "from_stage": d.from_stage, "to_stage": d.to_stage,
             "ai_recommendation": d.ai_recommendation, "overrides_ai": d.overrides_ai, "reason": d.reason,
             "by": name, "at": d.created_at.isoformat() if d.created_at else None} for d, name in rows]


class NoteBody(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.post("/{candidate_id}/notes")
async def add_note(candidate_id: uuid.UUID, body: NoteBody, request: Request,
                   user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    c = await get_org_candidate(candidate_id, user, db)
    if c.erased_at is not None:
        raise HTTPException(400, "Candidate data has been erased")
    n = CandidateNote(candidate_id=c.id, author_id=user.id, body=body.body.strip())
    db.add(n)
    audit(db, user, "candidate_note_added", "candidate", c.id, None, request)
    await db.commit()
    return {"id": str(n.id), "body": n.body, "by": user.name, "at": n.created_at.isoformat() if n.created_at else None}


@router.get("/{candidate_id}/notes")
async def list_notes(candidate_id: uuid.UUID, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    c = await get_org_candidate(candidate_id, user, db)
    rows = (await db.execute(select(CandidateNote, User.name).join(User, User.id == CandidateNote.author_id)
                             .where(CandidateNote.candidate_id == c.id)
                             .order_by(CandidateNote.created_at.desc()))).all()
    return [{"id": str(n.id), "body": n.body, "by": name, "at": n.created_at.isoformat() if n.created_at else None}
            for n, name in rows]


@router.get("/{candidate_id}/events")
async def candidate_events(candidate_id: uuid.UUID, user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    """Invitation and interview lifecycle in time order: invited, email status, link opened, started, completed,
    withdrawn, expired. Email 'accepted' means the mail server took it; it is not proof of delivery."""
    c = await get_org_candidate(candidate_id, user, db)
    ev = []

    def add(at, kind, detail=None):
        if at is not None:
            ev.append({"at": at.isoformat(), "kind": kind, "detail": detail})
    add(c.created_at, "created", f"source: {c.source}")
    add(c.invited_at, "invitation_created")
    for m in (await db.execute(select(EmailMessage).where(EmailMessage.candidate_id == c.id)
                               .order_by(EmailMessage.created_at))).scalars():
        add(m.created_at, f"{m.kind}_queued")
        if m.status in ("accepted", "captured"):
            add(m.sent_at, f"{m.kind}_{m.status}",
                "handed to the mail server (delivery not confirmed)" if m.status == "accepted"
                else "development mail backend: not actually sent")
        elif m.status == "failed":
            add(m.sent_at or m.created_at, f"{m.kind}_failed", m.last_error)
    add(c.link_opened_at, "link_opened")
    add(c.consent_given_at, "consent_given")
    add(c.started_at, "interview_started")
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == c.id))).scalar_one_or_none()
    if c.status.value == "completed":
        add(c.completed_at, "interview_completed")
    elif c.status.value == "withdrawn":
        add((conv.terminated_at if conv else None) or c.completed_at, "interview_withdrawn",
            conv.termination_reason if conv else None)
    add(c.expired_at, "invitation_expired")
    ev.sort(key=lambda e: e["at"])
    return ev


@router.get("/{candidate_id}/access-log")
async def access_log(candidate_id: uuid.UUID, user: User = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    """Who opened this candidate's recordings and when, and every deletion of their media."""
    c = await get_org_candidate(candidate_id, user, db)
    seg_ids = (await db.execute(select(RecordingSegment.id).where(RecordingSegment.candidate_id == c.id))).scalars().all()
    q = select(AuditLog, User.name).outerjoin(User, User.id == AuditLog.user_id).where(
        AuditLog.org_id == user.org_id,
        or_(and_(AuditLog.target_type == "recording_segment", AuditLog.target_id.in_(seg_ids or [uuid.uuid4()])),
            and_(AuditLog.target_type == "candidate", AuditLog.target_id == c.id,
                 AuditLog.action.in_(("recording_media_deleted", "candidate_personal_data_erased")))))
    rows = (await db.execute(q.order_by(AuditLog.created_at.desc()).limit(200))).all()
    return [{"at": a.created_at.isoformat() if a.created_at else None, "action": a.action,
             "by": name or "system", "detail": {k: v for k, v in (a.meta or {}).items() if k != "candidate_id"}}
            for a, name in rows]
