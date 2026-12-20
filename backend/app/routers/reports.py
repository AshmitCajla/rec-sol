"""Campaign report (analytics) and the recruiter summary email for one job."""
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, audit
from app.config import get_settings
from app.database import async_session, get_db
from app.models import Candidate, EmailMessage, Interview, User
from app.services import campaign_report
from app.services.email_service import queue_email
from app.services.jobs import enqueue

router = APIRouter(prefix="/api", tags=["reports"])
RESEND_COOLDOWN_SECONDS = 60
OPEN_STAGES = ("invited", "scheduled", "in_progress")


@router.get("/interviews/{interview_id}/report")
async def get_report(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    return await campaign_report.build(db, interview)


def _link(interview_id) -> str:
    return f"{get_settings().app_base_url}/dashboard/interviews/{interview_id}"


@router.post("/interviews/{interview_id}/report/email")
async def send_summary(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """Manual send (or resend) of the summary to the signed-in recruiter."""
    interview = await get_org_interview(interview_id, user, db)
    recent = (await db.execute(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.interview_id == interview.id, EmailMessage.kind == "campaign_summary",
        EmailMessage.to_email == user.email,
        EmailMessage.created_at > func.now() - func.make_interval(0, 0, 0, 0, 0, 0, RESEND_COOLDOWN_SECONDS)))).scalar()
    if recent:
        raise HTTPException(429, "A summary was sent to you less than a minute ago")
    report = await campaign_report.build(db, interview)
    subject, body = campaign_report.summary_email(report, user.name)
    msg = queue_email(db, org_id=interview.org_id, interview_id=interview.id, kind="campaign_summary",
                      to_email=user.email, subject=subject, body=body, link=_link(interview.id), created_by=user.id)
    await db.flush()
    email_id = str(msg.id)
    audit(db, user, "campaign_summary_queued", "interview", interview.id, {"email_id": email_id, "manual": True}, request)
    await db.commit()
    await enqueue("email", email_id)
    return {"email_id": email_id, "status": "queued", "to": user.email}


@router.get("/interviews/{interview_id}/report/emails")
async def summary_emails(interview_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    rows = (await db.execute(select(EmailMessage).where(
        EmailMessage.interview_id == interview.id, EmailMessage.kind == "campaign_summary")
        .order_by(EmailMessage.created_at.desc()).limit(20))).scalars().all()
    return [{"id": str(m.id), "to": m.to_email, "status": m.status, "error": m.last_error,
             "created_at": m.created_at.isoformat() if m.created_at else None,
             "sent_at": m.sent_at.isoformat() if m.sent_at else None} for m in rows]


async def maybe_send_summary_for_candidate(candidate_id) -> bool:
    """Called after a candidate finishes or withdraws. Never raises into the interview path."""
    try:
        async with async_session() as db:
            iid = (await db.execute(select(Candidate.interview_id).where(Candidate.id == candidate_id))).scalar_one_or_none()
        return bool(iid) and await maybe_send_automatic_summary(iid)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("Campaign summary check failed for candidate %s", candidate_id)
        return False


async def maybe_send_automatic_summary(interview_id) -> bool:
    """Once every invited candidate has finished, withdrawn or expired, email the job's creator one summary.
    Sent at most once automatically per job; recruiters can resend manually."""
    async with async_session() as db:
        interview = (await db.execute(select(Interview).where(Interview.id == interview_id))).scalar_one_or_none()
        if interview is None:
            return False
        invited = (await db.execute(select(func.count()).select_from(Candidate).where(
            Candidate.interview_id == interview.id, Candidate.invited_at.is_not(None)))).scalar()
        still_open = (await db.execute(select(func.count()).select_from(Candidate).where(
            Candidate.interview_id == interview.id, Candidate.stage.in_(OPEN_STAGES), Candidate.erased_at.is_(None),
            (Candidate.invite_expires_at.is_(None)) | (Candidate.invite_expires_at > func.now())
            | (Candidate.started_at.is_not(None))))).scalar()
        if not invited or still_open:
            return False
        already = (await db.execute(select(func.count()).select_from(EmailMessage).where(
            EmailMessage.interview_id == interview.id, EmailMessage.kind == "campaign_summary",
            EmailMessage.created_by.is_(None)))).scalar()
        recruiter = (await db.execute(select(User).where(User.id == interview.created_by))).scalar_one_or_none()
        if already or recruiter is None:
            return False
        report = await campaign_report.build(db, interview)
        subject, body = campaign_report.summary_email(report, recruiter.name)
        msg = queue_email(db, org_id=interview.org_id, interview_id=interview.id, kind="campaign_summary",
                          to_email=recruiter.email, subject=subject, body=body, link=_link(interview.id))
        await db.flush()
        email_id = str(msg.id)
        await db.commit()
    await enqueue("email", email_id)
    return True
