"""Per-job campaign report: funnel, invitation delivery, completion, durations, score distribution, competency
averages and the leading candidates. Every number is computed from stored rows, so it reconciles with the
candidate list. Empty data gives zeros and empty lists, never placeholder values.

The same report drives the analytics panel and the recruiter summary email. The email carries names, scores and
recommendations only: no candidate emails, phones or transcript text.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import Candidate, EmailMessage, Evaluation, EvaluationEvidence, Interview

INVITED_STAGES = {"invited", "scheduled", "in_progress", "completed", "evaluated", "advanced", "hold", "rejected",
                  "withdrawn"}
FINISHED_STAGES = {"completed", "evaluated", "advanced", "hold", "rejected"}
BUCKETS = [(1.0, 2.0, "1–2"), (2.0, 3.0, "2–3"), (3.0, 4.0, "3–4"), (4.0, 5.01, "4–5")]


async def build(db: AsyncSession, interview: Interview) -> dict:
    now = datetime.now(timezone.utc)
    cands = (await db.execute(select(Candidate).where(
        Candidate.interview_id == interview.id, Candidate.erased_at.is_(None)))).scalars().all()
    ids = [c.id for c in cands]
    stages = Counter(c.stage for c in cands)

    invited = sum(1 for c in cands if c.stage in INVITED_STAGES or c.invited_at)
    started = sum(1 for c in cands if c.started_at)
    finished = [c for c in cands if c.stage in FINISHED_STAGES and c.completed_at]
    expired = sum(1 for c in cands if c.stage in ("invited", "scheduled") and not c.started_at
                  and c.invite_expires_at and c.invite_expires_at < now)
    pending = sum(1 for c in cands if c.stage in ("invited", "scheduled") and not c.started_at) - expired
    durations = [(c.completed_at - c.started_at).total_seconds() / 60 for c in finished if c.started_at]

    # Invitation emails: 'accepted' means the mail server took it, not that it reached the inbox.
    email_rows = (await db.execute(
        select(EmailMessage.status, func.count()).where(EmailMessage.candidate_id.in_(ids),
                                                        EmailMessage.kind.in_(("invitation", "reminder")))
        .group_by(EmailMessage.status))).all() if ids else []
    emails = {status: n for status, n in email_rows}

    latest = (select(Evaluation.candidate_id, func.max(Evaluation.version).label("v"))
              .where(Evaluation.interview_id == interview.id).group_by(Evaluation.candidate_id).subquery())
    evals = (await db.execute(select(Evaluation).join(
        latest, (Evaluation.candidate_id == latest.c.candidate_id) & (Evaluation.version == latest.c.v)))).scalars().all()
    by_cand = {c.id: c for c in cands}
    evals = [e for e in evals if e.candidate_id in by_cand]
    scored = [e for e in evals if e.overall_score is not None]

    dist = [{"range": label, "count": sum(1 for e in scored if lo <= e.overall_score < hi)} for lo, hi, label in BUCKETS]
    recs = Counter(e.overall_recommendation.value for e in evals if e.overall_recommendation)

    comp: dict[str, list[int]] = defaultdict(list)
    not_assessed: Counter = Counter()
    if evals:
        for ev in (await db.execute(select(EvaluationEvidence).where(
                EvaluationEvidence.evaluation_id.in_([e.id for e in evals])))).scalars():
            if ev.status == "assessed" and ev.score is not None:
                comp[ev.competency].append(ev.score)
            else:
                not_assessed[ev.competency] += 1
    competencies = sorted(
        ({"competency": k, "average": round(sum(v) / len(v), 2), "assessed": len(v), "not_assessed": not_assessed[k]}
         for k, v in comp.items()), key=lambda x: x["average"])
    for k, n in not_assessed.items():
        if k not in comp:
            competencies.append({"competency": k, "average": None, "assessed": 0, "not_assessed": n})

    leaders = sorted(scored, key=lambda e: (-e.overall_score, -(e.coverage or 0)))[:5]
    by_day: Counter = Counter(c.completed_at.date().isoformat() for c in finished)

    return {
        "interview": {"id": str(interview.id), "title": interview.title, "role": interview.role},
        "generated_at": now.isoformat(),
        "totals": {
            "candidates": len(cands), "invited": invited, "started": started, "completed": len(finished),
            "in_progress": stages.get("in_progress", 0), "pending": max(pending, 0), "expired": expired,
            "withdrawn": stages.get("withdrawn", 0), "evaluations_pending": sum(
                1 for c in finished if c.id not in {e.candidate_id for e in evals}),
            "shortlisted": stages.get("advanced", 0), "on_hold": stages.get("hold", 0),
            "rejected": stages.get("rejected", 0),
            "needs_review": sum(1 for e in evals if e.overall_recommendation and e.overall_recommendation.value
                                in ("borderline", "insufficient_data") and by_cand[e.candidate_id].stage
                                not in ("advanced", "hold", "rejected")),
        },
        "rates": {
            "invite_to_start": round(started / invited, 3) if invited else None,
            "completion": round(len(finished) / started, 3) if started else None,
        },
        "invitation_emails": {"queued": emails.get("queued", 0) + emails.get("sending", 0),
                              "accepted_by_mail_server": emails.get("accepted", 0),
                              "captured_not_sent": emails.get("captured", 0), "failed": emails.get("failed", 0)},
        "average_duration_minutes": round(sum(durations) / len(durations), 1) if durations else None,
        "score_distribution": dist if scored else [],
        "recommendations": dict(recs),
        "competencies": competencies,
        "completions_by_day": [{"date": d, "count": n} for d, n in sorted(by_day.items())],
        "leaders": [{"candidate_id": str(e.candidate_id), "name": by_cand[e.candidate_id].name,
                     "score": e.overall_score, "recommendation": e.overall_recommendation.value
                     if e.overall_recommendation else None, "coverage": e.coverage} for e in leaders],
    }


def summary_email(report: dict, recruiter_name: str) -> tuple[str, str]:
    t, r = report["totals"], report["rates"]
    pct = lambda x: f"{round(x * 100)}%" if x is not None else "n/a"  # noqa: E731
    lines = [
        f"Hello {recruiter_name},", "",
        f"Campaign summary for {report['interview']['title']} ({report['interview']['role']}).", "",
        f"Candidates: {t['candidates']}",
        f"Invited: {t['invited']} (invitation emails accepted by the mail server: "
        f"{report['invitation_emails']['accepted_by_mail_server']}, failed: {report['invitation_emails']['failed']})",
        f"Completed interviews: {t['completed']}   In progress: {t['in_progress']}   Not started: {t['pending']}",
        f"Withdrawn: {t['withdrawn']}   Expired invitations: {t['expired']}",
        f"Invitation-to-start: {pct(r['invite_to_start'])}   Completion: {pct(r['completion'])}",
        f"Average duration: {report['average_duration_minutes'] or 'n/a'} min", "",
    ]
    if report["score_distribution"]:
        lines.append("Score distribution (overall, 1–5): " + ", ".join(
            f"{b['range']}: {b['count']}" for b in report["score_distribution"]))
    gaps = [c for c in report["competencies"] if c["average"] is not None][:3]
    if gaps:
        lines.append("Weakest competencies on average: " + ", ".join(f"{c['competency'].replace('_', ' ')} ({c['average']})" for c in gaps))
    if report["leaders"]:
        lines += ["", "Highest AI-assessed candidates (decision support only; review the evidence before deciding):"]
        lines += [f"  {i + 1}. {x['name']}: {x['score']}/5, {x['recommendation'] or 'n/a'}" for i, x in enumerate(report["leaders"])]
    if t["needs_review"] or t["evaluations_pending"]:
        lines += ["", f"Needs your attention: {t['needs_review']} borderline or low-evidence assessments, "
                      f"{t['evaluations_pending']} evaluations still pending."]
    lines += ["", "Open the dashboard: {link}", ""]
    return f"Campaign summary: {report['interview']['title']}", "\n".join(lines)
