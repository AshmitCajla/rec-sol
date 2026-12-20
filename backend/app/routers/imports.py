"""Spreadsheet candidate imports (CSV / XLSX / XLS) with optional resume files (PDF, DOCX or a ZIP of them).

Flow: POST upload -> (background) columns detected -> recruiter checks/edits the mapping -> (background) every row
validated -> preview with row-level reasons -> confirm -> (background) candidates created and resumes parsed.
"""
import csv
import io
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user, get_org_interview, audit
from app.database import get_db
from app.models import CandidateImport, CandidateImportRow, ImportAttachment, Interview, InterviewStatus, User
from app.ratelimit import rate_limit
from app.services import candidate_import as ci
from app.services import spreadsheet as sh
from app.services.jobs import enqueue
from app.services.resume_pipeline import file_digest

router = APIRouter(prefix="/api", tags=["imports"])

MAX_UPLOAD_FILES = 200


async def _read_upload(f: UploadFile, limit: int) -> bytes:
    data = await f.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"{f.filename}: file is too large")
    return data


async def _org_import(db: AsyncSession, import_id: uuid.UUID, user: User) -> CandidateImport:
    imp = (await db.execute(select(CandidateImport).where(CandidateImport.id == import_id,
                                                          CandidateImport.org_id == user.org_id))
           ).scalar_one_or_none()
    if imp is None:
        raise HTTPException(404, "Import not found")
    return imp


@router.get("/imports/template.csv")
async def import_template():
    body = ("Candidate Name,Email,Phone,Resume/CV,Experience,College\n"
            "Asha Rao,asha.rao@example.com,+91 98765 43210,asha_rao.pdf,2 years,Example Institute of Technology\n"
            "Ben Ito,ben.ito@example.com,+1 415 555 0100,ben_ito.docx,Fresher,Example University\n")
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="candidates-template.csv"'})


@router.post("/campaigns/{interview_id}/imports", dependencies=[Depends(rate_limit("candidate_import", 20))])
async def create_import(interview_id: uuid.UUID, request: Request, file: UploadFile = File(...),
                        resumes: list[UploadFile] = File(default=[]),
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    if iv.status != InterviewStatus.ACTIVE or iv.campaign_status == "closed":
        raise HTTPException(409, "This campaign is closed to new candidates")
    if len(resumes) > MAX_UPLOAD_FILES:
        raise HTTPException(400, f"Upload at most {MAX_UPLOAD_FILES} resume files at once (or one ZIP)")
    data = await _read_upload(file, sh.MAX_SHEET_BYTES)
    try:
        file_type = sh.sniff_sheet(file.filename or "", data)
    except sh.SheetError as e:
        raise HTTPException(422, str(e))
    imp = CandidateImport(org_id=user.org_id, interview_id=iv.id, created_by=user.id,
                          filename=(file.filename or "candidates")[:255], file_type=file_type,
                          file_sha256=file_digest(data), file_bytes=data, status="uploaded")
    db.add(imp)
    await db.flush()
    problems = await _attach(db, imp, resumes)
    imp.warnings = problems
    audit(db, user, "candidate_import_uploaded", "candidate_import", imp.id,
          {"file_type": file_type, "bytes": len(data), "resume_files": len(resumes)}, request)
    await db.commit()
    await enqueue("import", str(imp.id))
    return ci.import_out(imp)


async def _attach(db, imp: CandidateImport, files: list[UploadFile]) -> list[str]:
    if not files:
        return []
    raw = [((f.filename or "file")[:255], await _read_upload(f, 200 * 1024 * 1024 if (f.filename or "").lower()
                                                            .endswith(".zip") else ci.MAX_ATTACHMENT_BYTES + 1))
           for f in files]
    try:
        expanded, problems = ci.expand_attachments(raw)
    except ci.AttachmentError as e:
        raise HTTPException(422, str(e))
    _, dup = await ci.store_attachments(db, imp, expanded)
    return problems + dup


@router.get("/campaigns/{interview_id}/imports")
async def list_imports(interview_id: uuid.UUID, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    iv = await get_org_interview(interview_id, user, db)
    imps = (await db.execute(select(CandidateImport).where(CandidateImport.interview_id == iv.id)
                             .order_by(CandidateImport.created_at.desc()).limit(50))).scalars().all()
    return [ci.import_out(i) for i in imps]


@router.get("/imports/{import_id}")
async def get_import(import_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    out = ci.import_out(imp)
    out["attachments"] = [{"filename": a.filename, "matched_row": a.matched_row, "file_type": a.file_type}
                          for a in (await db.execute(select(ImportAttachment).where(
                              ImportAttachment.import_id == imp.id).order_by(ImportAttachment.filename))).scalars()]
    return out


class MappingBody(BaseModel):
    mapping: dict[str, int]


@router.put("/imports/{import_id}/mapping")
async def set_mapping(import_id: uuid.UUID, body: MappingBody, request: Request,
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    if imp.status not in ("mapping", "ready"):
        raise HTTPException(409, f"The mapping cannot be changed while the import is {imp.status}")
    mapping = {k: v for k, v in body.mapping.items() if v is not None and v >= 0}
    problems = sh.mapping_problems(mapping, len(imp.headers or []))
    if problems:
        raise HTTPException(422, {"message": "Check the column mapping", "errors": problems})
    imp.mapping, imp.status = mapping, "validating"
    audit(db, user, "candidate_import_mapped", "candidate_import", imp.id, {"fields": sorted(mapping)}, request)
    await db.commit()
    await enqueue("import", str(imp.id))
    return ci.import_out(imp)


@router.post("/imports/{import_id}/attachments")
async def add_attachments(import_id: uuid.UUID, request: Request, resumes: list[UploadFile] = File(...),
                          user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    if imp.status not in ("mapping", "ready"):
        raise HTTPException(409, "Resumes can be added before the import is confirmed")
    if len(resumes) > MAX_UPLOAD_FILES:
        raise HTTPException(400, f"Upload at most {MAX_UPLOAD_FILES} files at once (or one ZIP)")
    problems = await _attach(db, imp, resumes)
    imp.warnings = list(imp.warnings or []) + problems
    revalidate = imp.status == "ready"
    if revalidate:
        imp.status = "validating"
    audit(db, user, "candidate_import_resumes_added", "candidate_import", imp.id, {"files": len(resumes)}, request)
    await db.commit()
    if revalidate:
        await enqueue("import", str(imp.id))
    return ci.import_out(imp)


@router.get("/imports/{import_id}/rows")
async def import_rows(import_id: uuid.UUID, status: str | None = None, limit: int = 100, offset: int = 0,
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    q = select(CandidateImportRow).where(CandidateImportRow.import_id == imp.id)
    if status:
        q = q.where(CandidateImportRow.status.in_(status.split(",")))
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar()
    rows = (await db.execute(q.order_by(CandidateImportRow.row_number).limit(min(max(limit, 1), 500))
                             .offset(max(offset, 0)))).scalars().all()
    return {"total": total, "items": [{
        "row": r.row_number, "status": r.status, "values": r.values, "errors": r.errors, "warnings": r.warnings,
        "duplicate_of": r.duplicate_of, "resume_ref": r.resume_ref,
        "candidate_id": str(r.candidate_id) if r.candidate_id else None} for r in rows]}


@router.get("/imports/{import_id}/report.csv")
async def import_report(import_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    """Row-level report: every row, its outcome and the reasons. Formula-safe."""
    imp = await _org_import(db, import_id, user)
    rows = (await db.execute(select(CandidateImportRow).where(CandidateImportRow.import_id == imp.id)
                             .order_by(CandidateImportRow.row_number))).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Row", "Outcome", "Name", "Email", "Phone", "Problems", "Warnings", "Duplicate of"])
    for r in rows:
        v = r.values or {}
        w.writerow([sh.safe_cell(x) for x in (r.row_number, r.status, v.get("name"), v.get("email"), v.get("phone"),
                                              "; ".join(r.errors or []), "; ".join(r.warnings or []),
                                              r.duplicate_of or "")])
    audit(db, user, "candidate_import_report_downloaded", "candidate_import", imp.id, None, request)
    await db.commit()
    return Response(("\ufeff" + buf.getvalue()).encode(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="import-{str(imp.id)[:8]}-report.csv"',
                             "Cache-Control": "no-store"})


@router.post("/imports/{import_id}/confirm")
async def confirm_import(import_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    if imp.status != "ready":
        raise HTTPException(409, "Only a validated import can be confirmed")
    if not (imp.counts or {}).get("importable"):
        raise HTTPException(422, "No rows can be imported. Fix the file or the mapping and upload it again")
    iv = (await db.execute(select(Interview).where(Interview.id == imp.interview_id))).scalar_one()
    if iv.campaign_status == "closed":
        raise HTTPException(409, "This campaign is closed to new candidates")
    imp.status, imp.confirmed_at = "importing", datetime.now(timezone.utc)
    audit(db, user, "candidate_import_confirmed", "candidate_import", imp.id,
          {"importable": imp.counts.get("importable")}, request)
    await db.commit()
    await enqueue("import", str(imp.id))
    return ci.import_out(imp)


@router.post("/imports/{import_id}/cancel")
async def cancel_import(import_id: uuid.UUID, request: Request, user: User = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    imp = await _org_import(db, import_id, user)
    if imp.status in ("importing", "imported"):
        raise HTTPException(409, "This import has already been confirmed")
    imp.status, imp.file_bytes, imp.file_deleted_at = "cancelled", None, datetime.now(timezone.utc)
    await db.execute(ImportAttachment.__table__.update().where(ImportAttachment.import_id == imp.id)
                     .values(file_bytes=None))
    audit(db, user, "candidate_import_cancelled", "candidate_import", imp.id, None, request)
    await db.commit()
    return ci.import_out(imp)
