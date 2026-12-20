"""Automatic candidate reminders, per campaign rules (Interview.reminder_rules, see schemas.ReminderRules).

Who is reminded: candidates with an email whose interview is open (active, before its deadline, published), who
were invited but have not started, or (optionally) started but never finished, and whose personal link is still
valid. Never after completion, withdrawal, rejection, erasure or campaign closure. At most max_reminders per
candidate (manual reminders count too), spaced every_hours apart, plus one "deadline approaching" nudge.

Each reminder claims the candidate row atomically (reminders_sent compare-and-set), so two workers cannot send the
same reminder twice. A reminder carries a new personal link (only hashes are stored, so the old one cannot be
re-sent); the email says earlier links stop working. Delivery goes through the email outbox (queued -> accepted /
failed), and every reminder is in the audit log.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError
from sqlalchemy import select, update, or_
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import hash_token
from app.config import get_settings
from app.models import Candidate, Interview, InterviewStatus, CandidateStatus, AuditLog
from app.schemas import ReminderRules
from app.services.sessions import sessions
from app.services.email_service import invitation_email, queue_email, recent_email_exists

logger = logging.getLogger(__name__)
NOT_STARTED = ("invited", "scheduled")
# An interview takes at most 2 hours; a session idle for longer than this is not live, so a new link is safe.
STARTED_IDLE_HOURS = 3


def rules_of(interview: Interview) -> ReminderRules | None:
    try:
        rules = ReminderRules(**(interview.reminder_rules or {}))
    except ValidationError:
        logger.warning("Invalid reminder rules on interview %s; reminders skipped", interview.id)
        return None
    return rules if rules.enabled and rules.max_reminders > 0 else None


def due_kind(c: Candidate, iv: Interview, rules: ReminderRules, now: datetime) -> str | None:
    """Which reminder (if any) is due now: deadline | not_started | started."""
    if (c.reminders_sent or 0) >= rules.max_reminders:
        return None
    last = c.last_reminder_at
    spaced = last is None or now - last >= timedelta(hours=rules.every_hours)
    started = c.stage == "in_progress"
    if started and not rules.include_started:
        return None
    if (rules.deadline_hours_before and iv.expires_at and c.deadline_reminded_at is None
            and iv.expires_at - now <= timedelta(hours=rules.deadline_hours_before)
            and (last is None or now - last >= timedelta(hours=1))):
        if not started or (c.started_at and now - c.started_at >= timedelta(hours=STARTED_IDLE_HOURS)):
            return "deadline"
    if not spaced:
        return None
    if not started:
        since = c.invited_at or c.created_at
        if c.reminders_sent == 0 and (since is None or now - since < timedelta(hours=rules.first_after_hours)):
            return None
        return "not_started"
    if c.started_at and now - c.started_at >= timedelta(hours=max(STARTED_IDLE_HOURS, rules.first_after_hours)):
        return "started"
    return None


NOTES = {
    "not_started": "",
    "started": "You started this interview but did not finish it; you can continue where you left off. ",
    "deadline": "The deadline for this interview is approaching, so please complete it soon. ",
}


async def send_due_reminders(db: AsyncSession, now: datetime | None = None) -> dict:
    """Queue every reminder that is due. Returns counts and the queued email ids (enqueue them after commit)."""
    from app.routers.candidates import _invite_expiry  # campaign expiry, capped at the deadline
    now = now or datetime.now(timezone.utc)
    rows = (await db.execute(
        select(Candidate, Interview).join(Interview, Interview.id == Candidate.interview_id).where(
            Interview.status == InterviewStatus.ACTIVE,
            Interview.blueprint_status.notin_(("draft", "completed")),
            or_(Interview.expires_at.is_(None), Interview.expires_at > now),
            Interview.reminder_rules["enabled"].astext == "true",
            Candidate.erased_at.is_(None), Candidate.email.isnot(None),
            Candidate.status != CandidateStatus.COMPLETED,
            Candidate.stage.in_(NOT_STARTED + ("in_progress",)),
            Candidate.invite_expires_at > now,
        ))).all()
    out = {"checked": len(rows), "queued": 0, "by_kind": {}, "email_ids": []}
    for c, iv in rows:
        rules = rules_of(iv)
        kind = rules and due_kind(c, iv, rules, now)
        if not kind or await recent_email_exists(db, c.id, ("invitation", "reminder")):
            continue
        claimed = (await db.execute(
            update(Candidate).where(Candidate.id == c.id, Candidate.reminders_sent == (c.reminders_sent or 0))
            .values(reminders_sent=Candidate.reminders_sent + 1, last_reminder_at=now,
                    **({"deadline_reminded_at": now} if kind == "deadline" else {}))
            .returning(Candidate.id).execution_options(synchronize_session=False))).scalar_one_or_none()
        if claimed is None:
            continue  # another worker took it
        token = secrets.token_urlsafe(32)
        expires = _invite_expiry(iv)
        await db.execute(update(Candidate).where(Candidate.id == c.id).values(
            invite_token_hash=hash_token(token), invite_expires_at=expires,
            session_epoch=Candidate.session_epoch + 1).execution_options(synchronize_session=False))
        await sessions.revoke(c.id)
        subject, body = invitation_email(c.name, iv.role, iv.company, iv.time_budget_minutes, expires,
                                         c.scheduled_for, True, NOTES[kind])
        msg = queue_email(db, org_id=iv.org_id, candidate_id=c.id, interview_id=iv.id, kind="reminder",
                          to_email=c.email, subject=subject, body=body,
                          link=f"{get_settings().app_base_url}/interview/invite/{token}")
        db.add(AuditLog(org_id=iv.org_id, action="candidate_reminder_sent", target_type="candidate", target_id=c.id,
                        meta={"automatic": True, "kind": kind, "number": (c.reminders_sent or 0) + 1}))
        await db.flush()
        out["queued"] += 1
        out["by_kind"][kind] = out["by_kind"].get(kind, 0) + 1
        out["email_ids"].append(str(msg.id))
    return out
