"""Hiring campaigns: launch, close, analytics, candidate table, exports, summary reports, assessment plan.

A campaign is a job (`Interview`) with its candidates. All routes are scoped to the caller's organisation."""
import csv
import io
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, audit
from app.config import get_settings
from app.database import get_db
from app.models import CandidateStatus, Candidate, CampaignReport, EmailMessage, Interview, Organization, User
from app.ratelimit import rate_limit
from app.services import campaign as cs
from app.services import job_analysis
from app.services.blueprint import job_context
from app.services.jobs import enqueue, ensure_capacity
from app.services.spreadsheet import safe_cell

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


def _public(a: dict) -> dict:
    return {k: v for k, v in a.items() if not k.startswith("_")}


@router.get("")
async def list_campaigns(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    ivs = (await db.execute(select(Interview).where(Interview.org_id == user.org_id)
                            .order_by(Interview.created_at.desc()))).scalars().all()
    counts = {}
    if ivs:
        rows = (await db.execute(select(Candidate.interview_id, Candidate.stage, func.count()).where(
            Candidate.interview_id.in_([i.id for i in ivs]), Candidate.erased_at.is_(None))
            .group_by(Candidate.interview_id, Candidate.stage))).all()
        for iid, stage, n in rows:
            counts.setdefault(iid, {})[stage] = n
    out = []
    for iv in ivs:
        st = counts.get(iv.id, {})
        total = sum(st.values())
        done = sum(st.get(s, 0) for s in ("completed", "evaluated", "advanced", "hold", "rejected", "human_review"))
        out.append({"id": str(iv.id), "title": iv.title, "role": iv.role, "department": iv.department,
                    "location": iv.location, "status": iv.status.value if iv.status else None,
                    "campaign_status": iv.campaign_status, "blueprint_status": iv.blueprint_status,
                    "deadline_at": iv.deadline_at.isoformat() if iv.deadline_at else None,
                    "launched_at": iv.launched_at.isoformat() if iv.launched_at else None,
                    "created_at": iv.created_at.isoformat() if iv.created_at else None,
                    "candidates": total, "completed": done, "in_progress": st.get("in_progress", 0),
                    "awaiting_evaluation": st.get("completed", 0)})
    return out


@router.get("/ops/health")
async def operations_health(hours: int = 24, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    """Failures and backlogs for this organisation: interviews, speech, LLM latency, email, uploads, evaluation,
    retention deletion and imports."""
    from app.services.observability import failure_summary
    from app.services.jobs import depth
    out = await failure_summary(db, hours=min(max(hours, 1), 24 * 14), org_id=user.org_id)
    out["queues"] = {q: await depth(q) for q in ("email", "resume", "import", "campaign")}
    return out


@router.get("/{interview_id}/analytics")
async def campaign_analytics(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    a = await cs.analytics(db, iv)
    a["launch_problems"] = cs.launch_problems(iv) if iv.campaign_status == "draft" else []
    a["ready_to_invite"] = a["stages"].get("reviewed", 0)
    return _public(a)


SORT_KEYS = {"name", "score", "started_at", "completed_at", "duration_seconds", "stage", "invited_at",
             "experience_years"}


@router.get("/{interview_id}/candidates")
async def campaign_candidates(interview_id: uuid.UUID, q: str | None = None, status: str | None = None,
                              stage: str | None = None, recommendation: str | None = None,
                              sort: str = "name", order: str = "asc",
                              user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Every candidate with interview status, timing, AI assessment and recruiter decision. Filtering and sorting
    run on the server so exports and the table agree."""
    iv = await get_org_interview(interview_id, user, db)
    rows = await cs.candidate_rows(db, iv)
    if q and q.strip():
        term = q.strip().lower()
        rows = [r for r in rows if term in (r["name"] or "").lower() or term in (r["email"] or "").lower()
                or term in (r["college"] or "").lower() or term in (r["phone"] or "")]
    if status:
        rows = [r for r in rows if r["status"] in status.split(",")]
    if stage:
        rows = [r for r in rows if r["stage"] in stage.split(",")]
    if recommendation:
        rows = [r for r in rows if (r["recommendation"] or "none") in recommendation.split(",")]
    key = sort if sort in SORT_KEYS else "name"
    present = [r for r in rows if r.get(key) is not None]
    absent = [r for r in rows if r.get(key) is None]
    present.sort(key=lambda r: (r[key].lower() if isinstance(r[key], str) else r[key]), reverse=order == "desc")
    return {"competencies": list((iv.competency_weights or {}).keys()), "total": len(rows), "items": present + absent}


EXPORT_COLUMNS = [("Name", "name"), ("Email", "email"), ("Phone", "phone"), ("College", "college"),
                  ("Experience", "experience"), ("Resume on file", "has_resume"), ("Interview status", "status"),
                  ("Pipeline stage", "stage"), ("Invitation email", "email_status"), ("Invited at", "invited_at"),
                  ("Link opened at", "link_opened_at"), ("Started at", "started_at"), ("Completed at", "completed_at"),
                  ("Duration (min)", "duration_minutes"), ("AI overall score (1-5)", "score"),
                  ("Evidence coverage", "coverage"), ("AI recommendation", "recommendation"),
                  ("Recruiter override", "recruiter_override"), ("Recruiter decision", "decision")]


@router.get("/{interview_id}/export", dependencies=[Depends(rate_limit("campaign_export", 10))])
async def export_candidates(interview_id: uuid.UUID, request: Request, format: str = "csv",
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """CSV or XLSX. Cells are formula-injection safe. Each export is audited (it contains personal data)."""
    if format not in ("csv", "xlsx"):
        raise HTTPException(400, "format must be csv or xlsx")
    iv = await get_org_interview(interview_id, user, db)
    rows = [r for r in await cs.candidate_rows(db, iv) if not r["erased"]]
    comps = list((iv.competency_weights or {}).keys())
    header = [h for h, _ in EXPORT_COLUMNS] + [f"AI score: {c.replace('_', ' ')}" for c in comps]
    data = []
    for r in rows:
        r = {**r, "duration_minutes": round(r["duration_seconds"] / 60, 1) if r["duration_seconds"] else None,
             "has_resume": "yes" if r["has_resume"] else "no"}
        line = [r.get(k) for _, k in EXPORT_COLUMNS]
        line += [r["competency_scores"].get(c, {}).get("score") for c in comps]
        data.append(line)
    audit(db, user, "campaign_exported", "interview", iv.id, {"format": format, "rows": len(data)}, request)
    await db.commit()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    name = f"campaign-{str(iv.id)[:8]}-{stamp}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        for line in data:
            w.writerow([safe_cell("" if v is None else v) for v in line])
        return Response(("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers=headers)
    import openpyxl
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("Candidates")
    ws.append(header)
    for line in data:
        ws.append([v if isinstance(v, (int, float)) and not isinstance(v, bool) else safe_cell("" if v is None else v)
                   for v in line])
    out = io.BytesIO()
    wb.save(out)
    return Response(out.getvalue(), headers=headers,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.post("/{interview_id}/launch")
async def launch_campaign(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    """Start the campaign: every reviewed candidate with an email gets a personal invitation (background job).
    Candidates imported later are invited automatically while the campaign runs. Repeating the call is harmless."""
    iv = await get_org_interview(interview_id, user, db)
    problems = cs.launch_problems(iv)
    if problems:
        raise HTTPException(409, {"message": "The campaign cannot be launched yet", "errors": problems})
    eligible = (await db.execute(select(func.count()).select_from(Candidate).where(
        Candidate.interview_id == iv.id, Candidate.stage == "reviewed", Candidate.invited_at.is_(None),
        Candidate.email.is_not(None), Candidate.erased_at.is_(None)))).scalar()
    await ensure_capacity("email", eligible)
    first = iv.campaign_status != "launched"
    if first:
        iv.campaign_status, iv.launched_at, iv.launched_by = "launched", datetime.now(timezone.utc), user.id
    audit(db, user, "campaign_launched" if first else "campaign_invitations_resumed", "interview", iv.id,
          {"eligible": eligible}, request)
    await db.commit()
    await enqueue("campaign", str(iv.id))
    return {"status": "launched", "invitations_to_queue": eligible, "launched_at": iv.launched_at.isoformat()}


class CloseRequest(BaseModel):
    delete_recordings: bool = False
    reason: str = Field(default="", max_length=300)


@router.post("/{interview_id}/close")
async def close_campaign(interview_id: uuid.UUID, body: CloseRequest, request: Request,
                         user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Close the campaign to new interviews. Interviews already in progress can finish. Optionally delete every
    recording of the campaign now (the role is closed), instead of waiting for the retention period to end."""
    from app.services.recordings import delete_candidate_media
    iv = await get_org_interview(interview_id, user, db)
    iv.campaign_status, iv.closed_at = "closed", datetime.now(timezone.utc)
    if iv.blueprint_status != "draft":
        iv.blueprint_status = "completed"
    deleted = 0
    if body.delete_recordings:
        from app.models import RecordingSegment
        ids = (await db.execute(select(RecordingSegment.candidate_id).distinct().join(
            Candidate, Candidate.id == RecordingSegment.candidate_id).where(
            Candidate.interview_id == iv.id, RecordingSegment.deleted_at.is_(None)))).scalars().all()
        for cid in ids:
            res = await delete_candidate_media(db, cid, iv.org_id, "role_closed", user.id)
            deleted += res.segments
    audit(db, user, "campaign_closed", "interview", iv.id,
          {"delete_recordings": body.delete_recordings, "segments_deleted": deleted, "reason": body.reason[:300]},
          request)
    await db.commit()
    return {"status": "closed", "closed_at": iv.closed_at.isoformat(), "recording_segments_deleted": deleted}


@router.post("/{interview_id}/invitations/retry-failed")
async def retry_failed_invitations(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                                   db: AsyncSession = Depends(get_db)):
    """New link and email for every invited candidate whose latest invitation email failed."""
    iv = await get_org_interview(interview_id, user, db)
    problems = [p for p in cs.launch_problems(iv) if "blueprint" in p or "closed" in p or "archived" in p]
    if problems:
        raise HTTPException(409, {"message": "Invitations cannot be sent", "errors": problems})
    rows = await cs.candidate_rows(db, iv)
    ids = [uuid.UUID(r["id"]) for r in rows if r["email_status"] == "failed" and r["status"] == "pending"
           and r["stage"] in ("invited", "scheduled") and r["email"]]
    org = (await db.execute(select(Organization).where(Organization.id == iv.org_id))).scalar_one_or_none()
    email_ids = []
    for c in (await db.execute(select(Candidate).where(Candidate.id.in_(ids)).with_for_update())).scalars():
        msg = await cs.issue_invitation(db, c, iv, org, actor_id=user.id, reminder=True)
        email_ids.append(str(msg.id))
    audit(db, user, "campaign_invitations_retried", "interview", iv.id, {"count": len(email_ids)}, request)
    await db.commit()
    for eid in email_ids:
        await enqueue("email", eid)
    return {"queued": len(email_ids)}


@router.post("/{interview_id}/reminders", dependencies=[Depends(rate_limit("campaign_reminders", 5))])
async def send_reminders(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    """Remind invited candidates who have not started (new link; old link stops working). At most once per
    candidate per 24 hours."""
    iv = await get_org_interview(interview_id, user, db)
    if cs.launch_problems(iv):
        raise HTTPException(409, {"message": "Reminders cannot be sent", "errors": cs.launch_problems(iv)})
    cutoff = func.now() - func.make_interval(0, 0, 0, 1)
    recent = select(EmailMessage.candidate_id).where(EmailMessage.interview_id == iv.id,
                                                     EmailMessage.kind.in_(("invitation", "reminder")),
                                                     EmailMessage.created_at > cutoff)
    cands = (await db.execute(select(Candidate).where(
        Candidate.interview_id == iv.id, Candidate.stage.in_(("invited", "scheduled")),
        Candidate.status == CandidateStatus.PENDING, Candidate.email.is_not(None), Candidate.erased_at.is_(None),
        Candidate.id.not_in(recent)).with_for_update(skip_locked=True))).scalars().all()
    org = (await db.execute(select(Organization).where(Organization.id == iv.org_id))).scalar_one_or_none()
    email_ids = [str((await cs.issue_invitation(db, c, iv, org, actor_id=user.id, reminder=True)).id) for c in cands]
    audit(db, user, "campaign_reminders_sent", "interview", iv.id, {"count": len(email_ids)}, request)
    await db.commit()
    for eid in email_ids:
        await enqueue("email", eid)
    return {"queued": len(email_ids)}


# ---------- summary reports ----------

async def _report_out(db, r: CampaignReport) -> dict:
    mails = (await db.execute(select(EmailMessage).where(
        EmailMessage.id.in_([uuid.UUID(e) for e in r.email_ids or []])))).scalars().all() if r.email_ids else []
    return {"id": str(r.id), "trigger": r.trigger, "trigger_label": cs.TRIGGER_LABEL.get(r.trigger, r.trigger),
            "created_at": r.created_at.isoformat() if r.created_at else None, "snapshot": r.snapshot,
            "emails": [{"id": str(m.id), "to": m.to_email, "status": m.status, "error": m.last_error,
                        "sent_at": m.sent_at.isoformat() if m.sent_at else None, "attempts": m.attempts}
                       for m in mails]}


@router.get("/{interview_id}/reports")
async def list_reports(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    reports = (await db.execute(select(CampaignReport).where(CampaignReport.interview_id == iv.id)
                                .order_by(CampaignReport.created_at.desc()).limit(20))).scalars().all()
    return [await _report_out(db, r) for r in reports]


@router.get("/{interview_id}/reports/preview")
async def preview_report(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    """The summary as it would be emailed now (nothing is sent)."""
    from app.services import email_templates
    iv = await get_org_interview(interview_id, user, db)
    snap = cs.report_snapshot(iv, await cs.analytics(db, iv), "manual")
    subject, _, html = email_templates.campaign_report(snap)
    return {"subject": subject, "snapshot": snap,
            "html": html.replace("{link}", f"{get_settings().app_base_url}/dashboard/campaigns/{iv.id}")}


@router.post("/{interview_id}/reports", dependencies=[Depends(rate_limit("campaign_report", 5))])
async def send_report_now(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    await db.commit()
    report = await cs.send_report(iv.id, "manual", user)
    audit(db, user, "campaign_report_requested", "interview", iv.id, {"report_id": str(report.id)}, request)
    await db.commit()
    return await _report_out(db, report)


@router.post("/{interview_id}/reports/{report_id}/resend")
async def resend_report(interview_id: uuid.UUID, report_id: uuid.UUID, request: Request,
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Re-queue the report emails that failed (the ones already handed to the mail server are not sent again)."""
    iv = await get_org_interview(interview_id, user, db)
    r = (await db.execute(select(CampaignReport).where(CampaignReport.id == report_id,
                                                       CampaignReport.interview_id == iv.id))).scalar_one_or_none()
    if r is None:
        raise HTTPException(404, "Report not found")
    ids = [uuid.UUID(e) for e in r.email_ids or []]
    requeued = (await db.execute(update(EmailMessage).where(EmailMessage.id.in_(ids), EmailMessage.status == "failed")
                                 .values(status="queued", attempts=0, last_error=None,
                                         secret_link=f"{get_settings().app_base_url}/dashboard/campaigns/{iv.id}")
                                 .returning(EmailMessage.id))).scalars().all()
    audit(db, user, "campaign_report_resent", "interview", iv.id, {"report_id": str(r.id), "emails": len(requeued)},
          request)
    await db.commit()
    for eid in requeued:
        await enqueue("email", str(eid))
    return await _report_out(db, r)


# ---------- assessment plan ----------

@router.post("/{interview_id}/analysis/generate")
async def generate_analysis(interview_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    if not (iv.description or iv.required_skills):
        raise HTTPException(422, "Add a job description or required skills first")
    plan = await job_analysis.generate(iv, job_context(iv))
    iv.job_analysis = plan
    if not any((iv.competency_descriptions or {}).values()):
        iv.competency_descriptions = {c["name"]: c["what_good_looks_like"] for c in plan["competencies"]
                                      if c.get("what_good_looks_like")}
    audit(db, user, "job_analysis_generated", "interview", iv.id, {"source": plan.get("source")}, request)
    await db.commit()
    return plan


@router.put("/{interview_id}/analysis")
async def edit_analysis(interview_id: uuid.UUID, body: job_analysis.JobAnalysisEdit, request: Request,
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    clean = {k: job_analysis._clean_list(getattr(body, k), limit=30) for k in job_analysis.SECTIONS}
    comps = [{"name": c.name, "what_good_looks_like": c.what_good_looks_like.strip()} for c in body.competencies
             if c.name in (iv.competency_weights or {})]
    iv.job_analysis = {**(iv.job_analysis or {}), **clean, "competencies": comps, "edited_by_recruiter": True,
                       "edited_at": datetime.now(timezone.utc).isoformat()}
    descriptions = dict(iv.competency_descriptions or {})
    for c in comps:
        if c["what_good_looks_like"]:
            descriptions[c["name"]] = c["what_good_looks_like"]
    if descriptions != (iv.competency_descriptions or {}):
        iv.competency_descriptions = descriptions
        if iv.current_blueprint_version_id:
            iv.blueprint_has_draft_changes = True
    audit(db, user, "job_analysis_edited", "interview", iv.id, None, request)
    await db.commit()
    return iv.job_analysis
