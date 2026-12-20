"""Transactional email via an outbox table and the background worker.

Statuses: queued -> sending -> accepted | captured | failed.
- accepted: the SMTP server took the message. That is NOT proof of inbox delivery; bounces arrive later and
  are not tracked yet.
- captured: development backends (file/console). Nothing was sent to anyone.
The live invite link is kept only until hand-off (`secret_link`), then cleared; the stored body has a {link}
placeholder, so the outbox never holds working credentials afterwards.
"""
import asyncio
from html import escape
import logging
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage as MimeMessage
from email.utils import make_msgid
from pathlib import Path
from sqlalchemy import select, update, func
from app.config import get_settings
from app.database import async_session
from app.models import EmailMessage

logger = logging.getLogger(__name__)
MAX_EMAIL_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60


class EmailDeliveryError(Exception):
    pass


def invitation_email(candidate_name: str, role: str, company: str | None, minutes: int, expires: datetime,
                     scheduled_for: datetime | None, reminder: bool) -> tuple[str, str]:
    at = f" at {company}" if company else ""
    subject = (f"Reminder: your interview for {role}{at}" if reminder else f"Your interview for {role}{at}")
    when = (f"It is scheduled for {scheduled_for:%d %b %Y, %H:%M} UTC. " if scheduled_for else "")
    body = (
        f"Hello {candidate_name},\n\n"
        f"{'This is a reminder that you' if reminder else 'You'} have been invited to a structured technical "
        f"interview for the {role} role{at}. {when}It takes about {minutes} minutes and is conducted by an AI "
        f"interviewer; a recruiter reviews every result and makes the decision.\n\n"
        f"Start here: {{link}}\n\n"
        f"This link is personal to you and expires on {expires:%d %b %Y}. "
        f"{'Earlier links no longer work. ' if reminder else ''}"
        f"Before you start you will see exactly what the browser will access, and you can ask the recruiter "
        f"for accessibility adjustments.\n"
    )
    return subject, body


def completion_email(recruiter_name: str, candidate_name: str, interview_title: str) -> tuple[str, str]:
    return (f"Interview completed: {candidate_name} ({interview_title})",
            f"Hello {recruiter_name},\n\n{candidate_name} has completed the interview for {interview_title}. "
            f"The evaluation is being prepared and will appear on the review page.\n\nReview: {{link}}\n")


def withdrawal_email(recruiter_name: str, candidate_name: str, interview_title: str, reason: str) -> tuple[str, str]:
    why = {"consent_declined": "declined the recording and processing consent, so the interview did not start",
           "consent_withdrawn": "withdrew consent during the interview, so it was ended and the recording was deleted",
           }.get(reason, "chose to end the interview before it finished")
    return (f"Candidate withdrew: {candidate_name} ({interview_title})",
            f"Hello {recruiter_name},\n\n{candidate_name} {why}. This was the candidate's own decision; "
            f"please do not treat it as a negative signal on its own.\n\nDetails: {{link}}\n")


async def recent_email_exists(db, candidate_id, kinds: tuple[str, ...]) -> bool:
    cutoff = func.now() - func.make_interval(0, 0, 0, 0, 0, 0, RESEND_COOLDOWN_SECONDS)
    return (await db.execute(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.candidate_id == candidate_id, EmailMessage.kind.in_(kinds),
        EmailMessage.created_at > cutoff))).scalar() > 0


def queue_email(db, *, org_id, to_email: str, subject: str, body: str, kind: str, link: str | None,
                candidate_id=None, created_by=None, html: str | None = None, interview_id=None,
                idempotency_key: str | None = None) -> EmailMessage:
    msg = EmailMessage(org_id=org_id, candidate_id=candidate_id, kind=kind, to_email=to_email, subject=subject,
                       body_text=body, secret_link=link, status="queued", created_by=created_by, body_html=html,
                       interview_id=interview_id, idempotency_key=idempotency_key)
    db.add(msg)
    return msg


# ---------- backends ----------

def _mime(msg: EmailMessage, body: str, message_id: str, html: str | None = None) -> MimeMessage:
    m = MimeMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = get_settings().email_from, msg.to_email, msg.subject, message_id
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    return m


class EmailRateLimited(Exception):
    """Global send rate reached; the job is retried later (the row stays queued)."""


def _send_smtp(mime: MimeMessage) -> None:
    s = get_settings()
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        if s.smtp_starttls:
            smtp.starttls()
        if s.smtp_username:
            smtp.login(s.smtp_username, s.smtp_password)
        refused = smtp.send_message(mime)
        if refused:
            raise EmailDeliveryError(f"Recipient refused: {', '.join(refused)}")


def _write_file(mime: MimeMessage, email_id) -> None:
    outbox = Path(get_settings().email_outbox_dir)
    outbox.mkdir(parents=True, exist_ok=True)
    (outbox / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{email_id}.eml").write_bytes(bytes(mime))


async def deliver(email_id: str) -> None:
    """Idempotent hand-off of one outbox row. Raises on transient failure so the worker retries."""
    s = get_settings()
    from app.ratelimit import hit
    if s.email_max_per_minute > 0 and not await hit("email_send", s.email_max_per_minute, 60):
        raise EmailRateLimited(email_id)  # provider safeguard: retried by the worker / recovery sweep
    async with async_session() as db:
        claimed = (await db.execute(
            update(EmailMessage).where(EmailMessage.id == email_id, EmailMessage.status == "queued")
            .values(status="sending", attempts=EmailMessage.attempts + 1).returning(EmailMessage.id)
        )).scalar_one_or_none()
        await db.commit()
        if claimed is None:
            return
        msg = (await db.execute(select(EmailMessage).where(EmailMessage.id == email_id))).scalar_one()

    message_id = make_msgid(domain="recsol.local")
    link = msg.secret_link or "(link unavailable: ask the recruiter for a new one)"
    body = msg.body_text.replace("{link}", link)
    html = msg.body_html.replace("{link}", escape(link, quote=True)) if msg.body_html else None
    mime = _mime(msg, body, message_id, html)
    backend = s.email_backend
    try:
        if backend == "smtp":
            await asyncio.to_thread(_send_smtp, mime)
            status = "accepted"
        elif backend == "file":
            await asyncio.to_thread(_write_file, mime, msg.id)
            status = "captured"
        else:
            logger.info("[console email] to=%s subject=%s (body withheld from logs)", msg.to_email, msg.subject)
            status = "captured"
    except (smtplib.SMTPException, OSError, EmailDeliveryError) as e:
        error = f"{type(e).__name__}: {str(e)[:300]}"
        async with async_session() as db:
            row = (await db.execute(select(EmailMessage).where(EmailMessage.id == email_id))).scalar_one()
            row.last_error, row.backend = error, backend
            permanent = isinstance(e, (smtplib.SMTPRecipientsRefused, EmailDeliveryError))
            if permanent or row.attempts >= MAX_EMAIL_ATTEMPTS:
                row.status, row.secret_link = "failed", None
            else:
                row.status = "queued"
            await db.commit()
            retry = row.status == "queued"
        logger.warning("email %s failed: %s", email_id, error)
        if retry:
            raise
        return

    async with async_session() as db:
        await db.execute(update(EmailMessage).where(EmailMessage.id == email_id).values(
            status=status, backend=backend, provider_message_id=message_id, sent_at=func.now(),
            secret_link=None, last_error=None))
        await db.commit()


async def notify_withdrawal(candidate_id, reason: str) -> None:
    """Tell the recruiter that a candidate voluntarily withdrew. Once per candidate."""
    from app.models import Candidate, Interview, User
    from app.services.jobs import enqueue
    async with async_session() as db:
        row = (await db.execute(
            select(Candidate, Interview, User).join(Interview, Interview.id == Candidate.interview_id)
            .join(User, User.id == Interview.created_by).where(Candidate.id == candidate_id))).first()
        if row is None:
            return
        candidate, interview, recruiter = row
        already = (await db.execute(select(func.count()).select_from(EmailMessage).where(
            EmailMessage.candidate_id == candidate.id, EmailMessage.kind == "withdrawal_notice"))).scalar()
        if already:
            return
        subject, body = withdrawal_email(recruiter.name, candidate.name, interview.title, reason)
        link = f"{get_settings().app_base_url}/dashboard/candidates/{candidate.id}"
        msg = queue_email(db, org_id=interview.org_id, candidate_id=candidate.id, kind="withdrawal_notice",
                          to_email=recruiter.email, subject=subject, body=body, link=link)
        await db.flush()
        email_id = str(msg.id)
        await db.commit()
    await enqueue("email", email_id)


async def notify_completion(candidate_id) -> None:
    """Tell the recruiter who created the interview that a candidate finished. Once per candidate."""
    from app.models import Candidate, Interview, User
    from app.services.jobs import enqueue
    async with async_session() as db:
        row = (await db.execute(
            select(Candidate, Interview, User).join(Interview, Interview.id == Candidate.interview_id)
            .join(User, User.id == Interview.created_by).where(Candidate.id == candidate_id))).first()
        if row is None:
            return
        candidate, interview, recruiter = row
        already = (await db.execute(select(func.count()).select_from(EmailMessage).where(
            EmailMessage.candidate_id == candidate.id, EmailMessage.kind == "completion_notice"))).scalar()
        if already:
            return
        subject, body = completion_email(recruiter.name, candidate.name, interview.title)
        link = f"{get_settings().app_base_url}/dashboard/candidates/{candidate.id}"
        msg = queue_email(db, org_id=interview.org_id, candidate_id=candidate.id, kind="completion_notice",
                          to_email=recruiter.email, subject=subject, body=body, link=link)
        await db.flush()
        email_id = str(msg.id)
        await db.commit()
    await enqueue("email", email_id)
