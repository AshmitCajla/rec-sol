"""Candidate spreadsheet import (preview, then commit) and candidate CSV export, per job."""
import csv
import io
import json
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, audit
from app.database import get_db
from app.models import Candidate, CandidateBatch, Evaluation, User
from app.routers.candidates import _new_candidate, _interview_open
from app.services import candidate_import as ci

router = APIRouter(prefix="/api", tags=["imports"])


async def _parse(file: UploadFile, mapping: str | None):
    data = await file.read(ci.MAX_FILE_BYTES + 1)
    try:
        headers, body = ci.read_table(data, file.filename or "")
    except ci.ImportError_ as e:
        raise HTTPException(422, str(e))
    try:
        raw = json.loads(mapping) if mapping else None
    except json.JSONDecodeError:
        raise HTTPException(400, "Invalid column mapping")
    return headers, body, ci.clean_mapping(raw if isinstance(raw, dict) else None, headers)


async def _existing_emails(db: AsyncSession, interview_id) -> set[str]:
    rows = (await db.execute(select(func.lower(Candidate.email)).where(
        Candidate.interview_id == interview_id, Candidate.email.is_not(None), Candidate.erased_at.is_(None)))).scalars()
    return set(rows)


@router.post("/interviews/{interview_id}/imports/preview")
async def preview_import(interview_id: uuid.UUID, file: UploadFile = File(...), mapping: str | None = Form(None),
                         user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    interview = await get_org_interview(interview_id, user, db)
    headers, body, used = await _parse(file, mapping)
    rows = ci.validate(headers, body, used, await _existing_emails(db, interview.id))
    return {"headers": headers, "fields": list(ci.FIELDS), "suggested_mapping": ci.suggest_mapping(headers),
            "mapping": used, "counts": ci.counts(rows), "rows": [r.as_dict() for r in rows]}


@router.post("/interviews/{interview_id}/imports/commit")
async def commit_import(interview_id: uuid.UUID, request: Request, file: UploadFile = File(...),
                        mapping: str | None = Form(None), include_warnings: bool = Form(True),
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Creates candidates for valid rows (and rows with warnings, unless excluded). Duplicates and invalid rows are
    reported, never written; existing candidates are never modified."""
    interview = await get_org_interview(interview_id, user, db)
    _interview_open(interview)
    headers, body, used = await _parse(file, mapping)
    if used.get("name") is None and used.get("first_name") is None:
        raise HTTPException(422, "Map a column to the candidate's name before importing")
    rows = ci.validate(headers, body, used, await _existing_emails(db, interview.id))
    accept = {"valid", "warning"} if include_warnings else {"valid"}
    batch = CandidateBatch(interview_id=interview.id, source="spreadsheet", created_by=user.id,
                           name=f"{(file.filename or 'Spreadsheet')[:200]} ({datetime.now(timezone.utc):%d %b %H:%M})")
    db.add(batch)
    await db.flush()
    created, skipped = [], []
    now = datetime.now(timezone.utc)
    for r in rows:
        if r.status not in accept:
            skipped.append({"row": r.row, "name": r.values["name"], "status": r.status, "reasons": r.issues})
            continue
        v = r.values
        profile = {"source": "spreadsheet", "contact": {k: v[k] for k in ("phone", "location", "linkedin") if v[k]},
                   **({"experience_years": v["experience_years"]} if v["experience_years"] is not None else {}),
                   **({"experience_text": v["experience"]} if v["experience"] else {}),
                   **({"college": v["college"]} if v["college"] else {}),
                   **({"current_company": v["current_company"]} if v["current_company"] else {}),
                   **({"resume_link": v["resume"]} if v["resume"] else {}),
                   **({"imported_fields": r.extra} if r.extra else {})}
        c, _ = await _new_candidate(db, interview.id, v["name"][:255], v["email"], batch_id=batch.id,
                                    stage="reviewed", profile_verified_at=now, resume_profile=profile)
        created.append({"row": r.row, "candidate_id": str(c.id), "name": c.name})
    audit(db, user, "candidates_imported", "interview", interview.id,
          {"batch_id": str(batch.id), "created": len(created), "skipped": len(skipped), **ci.counts(rows)}, request)
    await db.commit()
    return {"batch_id": str(batch.id), "created": len(created), "skipped": skipped, "counts": ci.counts(rows),
            "candidates": created}


def _safe(v) -> str:
    """Neutralise spreadsheet formula injection in exported cells."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/interviews/{interview_id}/candidates/export")
async def export_candidates(interview_id: uuid.UUID, request: Request, ids: str | None = None,
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """CSV of the job's candidates; `ids` (comma-separated) limits it to a selection."""
    interview = await get_org_interview(interview_id, user, db)
    latest = (select(Evaluation.candidate_id, func.max(Evaluation.version).label("v"))
              .where(Evaluation.interview_id == interview.id).group_by(Evaluation.candidate_id).subquery())
    evals = {e.candidate_id: e for e in (await db.execute(
        select(Evaluation).join(latest, (Evaluation.candidate_id == latest.c.candidate_id)
                                & (Evaluation.version == latest.c.v)))).scalars()}
    q = select(Candidate).where(Candidate.interview_id == interview.id)
    if ids:
        try:
            wanted = [uuid.UUID(x) for x in ids.split(",")[:1000] if x.strip()]
        except ValueError:
            raise HTTPException(422, "ids must be candidate ids")
        q = q.where(Candidate.id.in_(wanted))
    cands = (await db.execute(q.order_by(Candidate.created_at))).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Email", "Phone", "Experience (years)", "College", "Stage", "Invited", "Started", "Completed",
                "Duration (min)", "AI recommendation", "Overall score", "Coverage"])
    for c in cands:
        p = c.resume_profile or {}
        e = evals.get(c.id)
        dur = round((c.completed_at - c.started_at).total_seconds() / 60, 1) if c.started_at and c.completed_at else ""
        w.writerow([_safe(x) for x in (
            c.name, c.email or "", (p.get("contact") or {}).get("phone", ""), p.get("experience_years", ""),
            p.get("college", ""), c.stage, c.invited_at.isoformat() if c.invited_at else "",
            c.started_at.isoformat() if c.started_at else "", c.completed_at.isoformat() if c.completed_at else "",
            dur, e.overall_recommendation.value if e and e.overall_recommendation else "",
            e.overall_score if e and e.overall_score is not None else "",
            round(e.coverage, 2) if e and e.coverage is not None else "")])
    audit(db, user, "candidates_exported", "interview", interview.id, {"rows": len(cands)}, request)
    await db.commit()
    fname = "".join(ch if ch.isalnum() else "-" for ch in interview.title)[:60] or "candidates"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{fname}-candidates.csv"',
                                      "Cache-Control": "private, no-store"})
