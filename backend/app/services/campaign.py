"""Hiring campaign automation: launch (bulk invitations), invitation expiry, deadline closing, campaign analytics
and the recruiter summary report.

A campaign is a job opening (`Interview`) plus its candidates. Every number here is computed from database rows at
request time; nothing is estimated or padded. Email status words follow the outbox: queued -> sending -> accepted
(the mail server took it, which is NOT proof of delivery) | captured (development backend, nothing sent) | failed.
"""
from __future__ import annotations

import logging
import secrets
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func, update, and_, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.auth import hash_token
from app.config import get_settings
from app.database import async_session
from app.models import (
    AuditLog, CampaignReport, Candidate, CandidateStatus, Conversation, ConversationState, EmailMessage, Evaluation,
    EvaluationEvidence, Interview, Organization, User,
)
from app.services import email_templates
from app.services.conversation_state import advance_pre_start
from app.services.email_service import queue_email
from app.services.pipeline import set_stage
from app.services.recordings import retention_days

logger = logging.getLogger(__name__)

LAUNCH_CHUNK = 100
SENT_STATUSES = ("accepted", "captured")
TERMINAL_STAGES_FOR_REPORT = ("completed", "evaluated", "withdrawn", "expired", "advanced", "hold", "rejected",
                              "human_review")
REC_LABEL = {"strong_advance": "Strong advance", "advance": "Advance", "borderline": "Borderline",
             "reject": "Do not advance", "insufficient_data": "Insufficient evidence"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def invite_expiry(interview: Interview, at: datetime | None = None) -> datetime:
    """Per-campaign TTL, never later than the campaign deadline."""
    at = at or now()
    exp = at + timedelta(days=interview.invite_ttl_days or get_settings().invite_ttl_days)
    if interview.deadline_at is not None and interview.deadline_at < exp:
        exp = interview.deadline_at
    return exp


def launch_problems(interview: Interview) -> list[str]:
    problems = []
    if interview.status is not None and interview.status.value != "active":
        problems.append("The job is archived")
    if interview.current_blueprint_version_id is None or interview.blueprint_status == "draft":
        problems.append("Approve the interview blueprint first")
    if interview.blueprint_status == "completed" or interview.campaign_status == "closed":
        problems.append("The campaign is closed")
    if interview.deadline_at is not None and interview.deadline_at <= now():
        problems.append("The deadline has passed; set a later deadline")
    return problems


async def issue_invitation(db, candidate: Candidate, interview: Interview, org: Organization | None, *,
                           actor_id=None, reminder: bool = False) -> EmailMessage:
    """New personal link for one candidate and its queued email (text + HTML). Caller commits and enqueues.

    The idempotency key ties the email to this exact link generation (session_epoch), so a retried launch can
    never queue the same invitation twice.
    """
    token = secrets.token_urlsafe(32)
    at = now()
    candidate.invite_token_hash = hash_token(token)
    candidate.invite_expires_at = invite_expiry(interview, at)
    candidate.session_epoch = (candidate.session_epoch or 0) + 1
    if candidate.status == CandidateStatus.EXPIRED:
        candidate.status, candidate.expired_at = CandidateStatus.PENDING, None
    if candidate.stage != "in_progress":
        set_stage(candidate, "invited", strict=False)
        conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate.id))).scalar_one()
        advance_pre_start(conv, ConversationState.INVITED)
        if not reminder:
            candidate.invited_at = at
    s = get_settings()
    subject, text, html = email_templates.invitation(
        candidate_name=candidate.name, role=interview.role, company=interview.company,
        minutes=interview.time_budget_minutes or 30, expires=candidate.invite_expires_at, deadline=interview.deadline_at,
        proctoring_mode=interview.proctoring_mode if not candidate.proctoring_accommodation else "off",
        recording_enabled=s.recording_enabled, retention_days=retention_days(org), support_email=interview.support_email,
        reminder=reminder, scheduled_for=candidate.scheduled_for)
    msg = queue_email(db, org_id=interview.org_id, candidate_id=candidate.id, interview_id=interview.id,
                      kind="reminder" if reminder else "invitation", to_email=candidate.email, subject=subject,
                      body=text, html=html, link=f"{s.app_base_url}/interview/invite/{token}", created_by=actor_id,
                      idempotency_key=f"{'reminder' if reminder else 'invite'}:{candidate.id}:{candidate.session_epoch}")
    await db.flush()
    return msg


async def run_campaign_job(interview_id: str) -> None:
    """Invite every eligible candidate of a launched campaign, in chunks. Idempotent and safe to run concurrently:
    rows are locked with SKIP LOCKED and only candidates that were never invited are picked."""
    from app.services.jobs import enqueue
    total = 0
    while True:
        email_ids: list[str] = []
        async with async_session() as db:
            iv = (await db.execute(select(Interview).where(Interview.id == interview_id))).scalar_one_or_none()
            if iv is None or iv.campaign_status != "launched" or launch_problems(iv):
                return
            org = (await db.execute(select(Organization).where(Organization.id == iv.org_id))).scalar_one_or_none()
            batch = (await db.execute(select(Candidate).where(
                Candidate.interview_id == iv.id, Candidate.stage == "reviewed", Candidate.invited_at.is_(None),
                Candidate.email.is_not(None), Candidate.erased_at.is_(None))
                .order_by(Candidate.created_at).limit(LAUNCH_CHUNK).with_for_update(skip_locked=True))).scalars().all()
            if not batch:
                break
            for c in batch:
                msg = await issue_invitation(db, c, iv, org, actor_id=iv.launched_by)
                email_ids.append(str(msg.id))
            db.add(AuditLog(org_id=iv.org_id, user_id=iv.launched_by, action="campaign_invitations_queued",
                            target_type="interview", target_id=iv.id, meta={"count": len(batch)}))
            await db.commit()
        for eid in email_ids:
            await enqueue("email", eid)
        total += len(email_ids)
    if total:
        logger.info("campaign %s: %d invitations queued", interview_id, total)


# ---------- periodic tick: expiry, deadlines, automatic reports ----------

async def expire_invitations(db, at: datetime | None = None) -> int:
    at = at or now()
    # The personal link ran out, or the campaign deadline passed (a deadline moved earlier also ends links).
    past_deadline = select(Interview.id).where(Interview.deadline_at.is_not(None), Interview.deadline_at < at)
    rows = (await db.execute(select(Candidate).where(
        Candidate.stage.in_(("invited", "scheduled")), Candidate.status == CandidateStatus.PENDING,
        or_(and_(Candidate.invite_expires_at.is_not(None), Candidate.invite_expires_at < at),
            Candidate.interview_id.in_(past_deadline)),
        Candidate.erased_at.is_(None)).with_for_update(skip_locked=True).limit(2000))).scalars().all()
    for c in rows:
        set_stage(c, "expired", strict=False)
        c.status, c.expired_at = CandidateStatus.EXPIRED, at
        c.invite_token_hash = None  # the link is dead; a re-invite issues a new one
    return len(rows)


async def campaign_tick(at: datetime | None = None) -> dict:
    """Expire invitations, close campaigns past their deadline and send automatic summary reports (once)."""
    at = at or now()
    out = {"expired": 0, "closed": 0, "reports": 0}
    async with async_session() as db:
        out["expired"] = await expire_invitations(db, at)
        closed = (await db.execute(update(Interview).where(
            Interview.campaign_status == "launched", Interview.deadline_at.is_not(None), Interview.deadline_at < at)
            .values(campaign_status="closed", closed_at=at).returning(Interview.id))).scalars().all()
        for iid in closed:
            db.add(AuditLog(action="campaign_closed", target_type="interview", target_id=iid,
                            meta={"reason": "deadline"}))
        out["closed"] = len(closed)
        await db.commit()
    if get_settings().campaign_auto_report:
        async with async_session() as db:
            candidates = (await db.execute(select(Interview.id, Interview.campaign_status).where(
                Interview.campaign_status.in_(("launched", "closed")), Interview.launched_at.is_not(None),
                ~select(CampaignReport.id).where(CampaignReport.interview_id == Interview.id,
                                                 CampaignReport.trigger != "manual").exists()))).all()
        for iid, status in candidates:
            trigger = await _auto_report_trigger(iid, status)
            if trigger and await send_report(iid, trigger) is not None:
                out["reports"] += 1
    return out


async def _auto_report_trigger(interview_id, campaign_status: str) -> str | None:
    """'deadline' once a closed campaign has no interview in progress or awaiting evaluation (or 6 h passed);
    'all_finished' when every invited candidate has a final state and evaluations are done."""
    async with async_session() as db:
        stages = dict((await db.execute(select(Candidate.stage, func.count()).where(
            Candidate.interview_id == interview_id, Candidate.erased_at.is_(None)).group_by(Candidate.stage))).all())
        closed_at = (await db.execute(select(Interview.closed_at).where(Interview.id == interview_id))).scalar()
    busy = stages.get("in_progress", 0) + stages.get("completed", 0)  # completed = awaiting evaluation
    if campaign_status == "closed":
        if busy == 0 or (closed_at and now() - closed_at > timedelta(hours=6)):
            return "deadline"
        return None
    invited_total = sum(n for st, n in stages.items() if st not in ("needs_review", "reviewed"))
    waiting = stages.get("invited", 0) + stages.get("scheduled", 0) + busy
    if invited_total > 0 and waiting == 0 and stages.get("reviewed", 0) == 0:
        return "all_finished"
    return None


TRIGGER_LABEL = {"deadline": "The campaign deadline passed", "all_finished": "Every invited candidate has finished",
                 "manual": "Requested from the dashboard"}


async def send_report(interview_id, trigger: str, user: User | None = None) -> CampaignReport | None:
    """Build the snapshot, store it and queue one email per recipient. Automatic reports are unique per campaign
    (enforced by a partial unique index), so two workers can never both send one."""
    from app.services.jobs import enqueue
    s = get_settings()
    async with async_session() as db:
        iv = (await db.execute(select(Interview).where(Interview.id == interview_id))).scalar_one()
        owner = (await db.execute(select(User).where(User.id == iv.created_by))).scalar_one()
        snap = await analytics(db, iv)
        snapshot = report_snapshot(iv, snap, trigger)
        report_id = None
        values = dict(interview_id=iv.id, org_id=iv.org_id, trigger=trigger,
                      requested_by=user.id if user else None, snapshot=snapshot, email_ids=[])
        if trigger == "manual":
            report = CampaignReport(**values)
            db.add(report)
            await db.flush()
            report_id = report.id
        else:
            report_id = (await db.execute(pg_insert(CampaignReport).values(**values).on_conflict_do_nothing()
                                          .returning(CampaignReport.id))).scalar_one_or_none()
            if report_id is None:
                await db.rollback()
                return None
        recipients = [owner.email] + [r for r in (iv.report_recipients or []) if r != owner.email]
        if user is not None and user.email not in recipients:
            recipients.append(user.email)
        subject, text, html = email_templates.campaign_report(snapshot)
        ids = []
        for to in recipients:
            msg = queue_email(db, org_id=iv.org_id, interview_id=iv.id, kind="campaign_report", to_email=to,
                              subject=subject, body=text, html=html,
                              link=f"{s.app_base_url}/dashboard/campaigns/{iv.id}",
                              created_by=user.id if user else None,
                              idempotency_key=f"report:{report_id}:{to}")
            await db.flush()
            ids.append(str(msg.id))
        await db.execute(update(CampaignReport).where(CampaignReport.id == report_id).values(email_ids=ids))
        db.add(AuditLog(org_id=iv.org_id, user_id=user.id if user else None, action="campaign_report_queued",
                        target_type="interview", target_id=iv.id,
                        meta={"trigger": trigger, "recipients": len(ids), "report_id": str(report_id)}))
        await db.commit()
        report = (await db.execute(select(CampaignReport).where(CampaignReport.id == report_id))).scalar_one()
    for eid in ids:
        await enqueue("email", eid)
    return report


def report_snapshot(iv: Interview, a: dict, trigger: str) -> dict:
    """Aggregates and candidate names only. No emails, phones or transcript text leave the dashboard."""
    t = a["totals"]
    rows = a["_rows"]
    scored = sorted([r for r in rows if r["score"] is not None], key=lambda r: -r["score"])
    top = [{"name": r["name"], "score": r["score"], "coverage": r["coverage"],
            "recommendation": REC_LABEL.get(r["recommendation"], r["recommendation"] or "n/a")} for r in scored[:5]]
    review = []
    for r in rows:
        reason = None
        if r["stage"] == "human_review":
            reason = "a recruiter asked for human review"
        elif r["recommendation"] == "borderline":
            reason = "borderline AI assessment"
        elif r["recommendation"] == "insufficient_data" and r["stage"] in ("evaluated", "completed"):
            reason = "not enough interview evidence to assess"
        elif r["flags"]:
            reason = "evaluation flagged for a human check"
        elif r["recommendation"] in ("strong_advance", "advance") and r["decision"] is None:
            reason = "AI suggests advancing; awaiting a recruiter decision"
        if reason:
            review.append({"name": r["name"], "reason": reason})
    gaps = []
    for comp in a["competencies"]:
        if comp["assessed"] >= 1 and comp["gap"] > 0:
            gaps.append({"label": comp["label"], "detail": f"{comp['gap']} of {comp['assessed']} assessed candidates "
                                                           f"scored 2 or below (average {comp['average']:.1f})"})
    for concept in a["missing_concepts"][:5]:
        gaps.append({"label": concept["concept"], "detail": f"missing in {concept['count']} candidates' answers"})
    return {
        "job_title": iv.title, "campaign_ref": str(iv.id)[:8], "trigger": trigger,
        "trigger_label": TRIGGER_LABEL.get(trigger, trigger), "generated_at": now().isoformat(),
        "totals": {k: t[k] for k in ("candidates", "invitations_sent", "invitations_failed", "completed", "pending",
                                     "withdrawn", "expired", "awaiting_evaluation", "shortlisted", "rejected")},
        "rates": a["rates"], "average_duration_minutes": a["duration"]["average_minutes"],
        "evaluated": a["evaluated"], "score_distribution": a["score_distribution"],
        "top_candidates": top, "needs_human_review": review[:10], "skill_gaps": gaps[:8],
    }


# ---------- analytics ----------

def _label(comp: str) -> str:
    return comp.replace("_", " ").capitalize()


async def latest_evaluations(db, interview_id) -> dict:
    latest = (select(Evaluation.candidate_id, func.max(Evaluation.version).label("v"))
              .where(Evaluation.interview_id == interview_id).group_by(Evaluation.candidate_id).subquery())
    evals = (await db.execute(select(Evaluation).join(
        latest, and_(Evaluation.candidate_id == latest.c.candidate_id, Evaluation.version == latest.c.v)))).scalars().all()
    return {e.candidate_id: e for e in evals}


async def candidate_rows(db, iv: Interview) -> list[dict]:
    """One row per candidate with everything the campaign table and analytics need."""
    from app.models import CandidateDecision, AssessmentOverride
    candidates = (await db.execute(select(Candidate).where(Candidate.interview_id == iv.id)
                                   .order_by(Candidate.created_at))).scalars().all()
    convs = {c.candidate_id: c for c in (await db.execute(select(Conversation).where(
        Conversation.candidate_id.in_([c.id for c in candidates])))).scalars()} if candidates else {}
    evals = await latest_evaluations(db, iv.id)
    evidence: dict = defaultdict(list)
    if evals:
        for ev in (await db.execute(select(EvaluationEvidence).where(
                EvaluationEvidence.evaluation_id.in_([e.id for e in evals.values()])))).scalars():
            evidence[ev.evaluation_id].append(ev)
    overrides = {}
    if evals:
        for o in (await db.execute(select(AssessmentOverride).where(
                AssessmentOverride.evaluation_id.in_([e.id for e in evals.values()]),
                AssessmentOverride.competency.is_(None)).order_by(AssessmentOverride.created_at))).scalars():
            overrides[o.evaluation_id] = o.override_recommendation
    emails = {}
    for m in (await db.execute(select(EmailMessage.candidate_id, EmailMessage.status, EmailMessage.last_error,
                                      EmailMessage.sent_at).where(
            EmailMessage.interview_id == iv.id, EmailMessage.kind.in_(("invitation", "reminder")))
            .order_by(EmailMessage.created_at))).all():
        emails[m.candidate_id] = m  # last one wins
    decisions = {}
    if candidates:
        for d in (await db.execute(select(CandidateDecision).where(
                CandidateDecision.candidate_id.in_([c.id for c in candidates])).order_by(CandidateDecision.created_at))
                ).scalars():
            decisions[d.candidate_id] = d
    rows = []
    for c in candidates:
        conv = convs.get(c.id)
        ev = evals.get(c.id)
        duration = None
        if c.started_at and c.completed_at and c.status == CandidateStatus.COMPLETED:
            duration = max(0.0, (c.completed_at - c.started_at).total_seconds() - (conv.paused_seconds or 0 if conv else 0))
        comp_scores = {}
        if ev is not None:
            for e in evidence.get(ev.id, []):
                comp_scores[e.competency] = {"score": e.score, "status": e.status, "missing": e.missing_concepts or []}
        mail = emails.get(c.id)
        dec = decisions.get(c.id)
        rows.append({
            "id": str(c.id), "name": c.name, "email": c.email, "phone": c.phone, "college": c.college,
            "experience": c.experience_label, "experience_years": c.experience_years,
            "has_resume": bool(c.resume_text), "source": c.source, "stage": c.stage, "status": c.status.value,
            "erased": c.erased_at is not None,
            "invited_at": c.invited_at.isoformat() if c.invited_at else None,
            "link_opened_at": c.link_opened_at.isoformat() if c.link_opened_at else None,
            "started_at": c.started_at.isoformat() if c.started_at else None,
            "completed_at": c.completed_at.isoformat() if c.completed_at else None,
            "expired_at": c.expired_at.isoformat() if c.expired_at else None,
            "invite_expires_at": c.invite_expires_at.isoformat() if c.invite_expires_at else None,
            "termination_reason": conv.termination_reason if conv else None,
            "duration_seconds": round(duration) if duration is not None else None,
            "email_status": mail.status if mail else None, "email_error": mail.last_error if mail else None,
            "evaluation_id": str(ev.id) if ev else None,
            "score": ev.overall_score if ev else None, "coverage": ev.coverage if ev else None,
            "recommendation": ev.overall_recommendation.value if ev and ev.overall_recommendation else None,
            "recruiter_override": overrides.get(ev.id) if ev else None,
            "flags": list(ev.flags or []) if ev else [],
            "competency_scores": comp_scores,
            "decision": dec.decision if dec else None,
            "decision_overrides_ai": dec.overrides_ai if dec else False,
            "decided_at": dec.created_at.isoformat() if dec and dec.created_at else None,
        })
    return rows


SCORE_BUCKETS = [(1.0, 2.0, "1.0 - 1.9"), (2.0, 3.0, "2.0 - 2.9"), (3.0, 4.0, "3.0 - 3.9"), (4.0, 5.01, "4.0 - 5.0")]


async def analytics(db, iv: Interview) -> dict:
    rows = await candidate_rows(db, iv)
    live = [r for r in rows if not r["erased"]]
    stage = Counter(r["stage"] for r in live)
    invited = [r for r in live if r["invited_at"]]
    sent = [r for r in invited if r["email_status"] in SENT_STATUSES]
    failed = [r for r in invited if r["email_status"] == "failed"]
    started = [r for r in live if r["started_at"]]
    completed = [r for r in live if r["status"] == "completed"]
    withdrawn = [r for r in live if r["status"] == "withdrawn"]
    expired = [r for r in live if r["status"] == "expired"]
    in_progress = [r for r in live if r["status"] == "in_progress"]
    not_started = [r for r in invited if r["status"] == "pending"]
    evaluated = [r for r in live if r["evaluation_id"]]
    scored = [r for r in evaluated if r["score"] is not None]
    durations = [r["duration_seconds"] for r in completed if r["duration_seconds"] is not None]
    totals = {
        "candidates": len(live), "valid": sum(1 for r in live if r["email"]),
        "invited": len(invited), "invitations_sent": len(sent), "invitations_failed": len(failed),
        "invitations_queued": sum(1 for r in invited if r["email_status"] in ("queued", "sending")),
        "link_opened": sum(1 for r in invited if r["link_opened_at"]),
        "not_started": len(not_started), "in_progress": len(in_progress), "completed": len(completed),
        "withdrawn": len(withdrawn), "expired": len(expired),
        "pending": len(not_started) + len(in_progress),
        "awaiting_evaluation": stage.get("completed", 0),
        "evaluated": len(evaluated),
        "shortlisted": stage.get("advanced", 0), "rejected": stage.get("rejected", 0), "on_hold": stage.get("hold", 0),
        "manual_review": stage.get("human_review", 0),
        "awaiting_decision": stage.get("evaluated", 0),
        "not_invited": stage.get("reviewed", 0) + stage.get("needs_review", 0),
    }
    rate = (lambda a, b: round(a / b, 4) if b else None)
    rates = {"completion_rate": rate(len(completed), len(invited)),
             "invitation_to_start": rate(len(started), len(invited)),
             "start_to_completion": rate(len(completed), len(started)),
             "link_open_rate": rate(totals["link_opened"], len(invited))}
    dist = [{"label": label, "min": lo, "count": sum(1 for r in scored if lo <= r["score"] < hi)}
            for lo, hi, label in SCORE_BUCKETS]
    comps = []
    weights = iv.competency_weights or {}
    missing = Counter()
    for comp in weights:
        vals = [r["competency_scores"][comp]["score"] for r in evaluated
                if comp in r["competency_scores"] and r["competency_scores"][comp]["score"] is not None]
        not_assessed = sum(1 for r in evaluated if r["competency_scores"].get(comp, {}).get("status") != "assessed")
        comps.append({"competency": comp, "label": _label(comp), "weight": weights[comp], "assessed": len(vals),
                      "not_assessed": not_assessed,
                      "average": round(sum(vals) / len(vals), 2) if vals else None,
                      "gap": sum(1 for v in vals if v <= 2), "adequate": sum(1 for v in vals if v == 3),
                      "strong": sum(1 for v in vals if v >= 4)})
    for r in evaluated:
        seen = set()
        for cs in r["competency_scores"].values():
            for concept in cs["missing"] or []:
                key = str(concept).strip().lower()[:80]
                if key and key not in seen:
                    seen.add(key)
                    missing[key] += 1
    funnel = [{"key": "imported", "label": "Imported", "count": len(live)},
              {"key": "invited", "label": "Invited", "count": len(invited)},
              {"key": "email_sent", "label": "Email handed to mail server", "count": len(sent)},
              {"key": "opened", "label": "Opened link", "count": totals["link_opened"]},
              {"key": "started", "label": "Started", "count": len(started)},
              {"key": "completed", "label": "Completed", "count": len(completed)},
              {"key": "evaluated", "label": "Evaluated", "count": len(evaluated)},
              {"key": "shortlisted", "label": "Shortlisted", "count": totals["shortlisted"]}]
    by_day: dict[str, dict] = defaultdict(lambda: {"started": 0, "completed": 0, "withdrawn": 0})
    for r in live:
        if r["started_at"]:
            by_day[r["started_at"][:10]]["started"] += 1
        if r["completed_at"] and r["status"] == "completed":
            by_day[r["completed_at"][:10]]["completed"] += 1
        if r["status"] == "withdrawn" and (r["completed_at"] or r["started_at"]):
            by_day[(r["completed_at"] or r["started_at"])[:10]]["withdrawn"] += 1
    timeline = [{"date": d, **v} for d, v in sorted(by_day.items())]
    comparison = [{"id": r["id"], "name": r["name"], "score": r["score"], "recommendation": r["recommendation"],
                   "scores": {c: r["competency_scores"].get(c, {}).get("score") for c in weights}}
                  for r in sorted(scored, key=lambda r: -r["score"])[:12]]
    return {
        "campaign_status": iv.campaign_status, "launched_at": iv.launched_at.isoformat() if iv.launched_at else None,
        "deadline_at": iv.deadline_at.isoformat() if iv.deadline_at else None,
        "totals": totals, "rates": rates, "evaluated": len(evaluated), "small_sample": len(evaluated) < 5,
        "duration": {"count": len(durations),
                     "average_minutes": round(sum(durations) / len(durations) / 60, 1) if durations else None,
                     "median_minutes": round(sorted(durations)[len(durations) // 2] / 60, 1) if durations else None},
        "score_distribution": dist, "competencies": comps,
        "missing_concepts": [{"concept": k, "count": n} for k, n in missing.most_common(10)],
        "funnel": funnel, "timeline": timeline, "comparison": comparison,
        "stages": dict(stage), "_rows": rows,
    }


async def stuck_reports(db) -> int:
    """Email rows of reports that failed; surfaced on the dashboard (resend is manual)."""
    return (await db.execute(select(func.count()).select_from(EmailMessage).where(
        EmailMessage.kind == "campaign_report", EmailMessage.status == "failed"))).scalar() or 0


__all__ = ["issue_invitation", "run_campaign_job", "campaign_tick", "send_report", "analytics", "candidate_rows",
           "launch_problems", "invite_expiry", "expire_invitations"]
