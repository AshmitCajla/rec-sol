"""Spreadsheet candidate import: upload -> read + detect columns -> recruiter mapping -> validate -> preview ->
confirm -> create candidates (+ attach resumes) in the background.

Every stage runs in the jobs worker (queue "import"); the handler looks at the import's status to decide what to
do and claims the work with a conditional UPDATE, so a re-delivered job is a no-op. Rows are never silently
dropped: each gets a status and reasons. Existing candidates are never overwritten; a duplicate is reported and
skipped.
"""
from __future__ import annotations

import io
import logging
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath
from sqlalchemy import select, update, func, delete
from app.database import async_session
from app.models import (
    Candidate, CandidateBatch, CandidateImport, CandidateImportRow, Conversation, ImportAttachment, Interview,
    ResumeUpload,
)
from app.services import spreadsheet as sh
from app.services.resume_pipeline import sniff, file_digest
from app.services.resume_service import ResumeError

logger = logging.getLogger(__name__)

MAX_ATTACHMENTS = 1000
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED = 300 * 1024 * 1024
COMMIT_CHUNK = 200
PREVIEW_SAMPLE_ROWS = 8


class AttachmentError(ValueError):
    pass


# ---------- attachments ----------

def expand_attachments(files: list[tuple[str, bytes]]) -> tuple[list[tuple[str, str, bytes]], list[str]]:
    """Loose PDF/DOCX files and ZIPs of them -> [(filename, file_type, bytes)], plus human-readable problems.

    ZIPs are read defensively: entry count, per-file and total uncompressed size are capped before reading, path
    components are discarded (no extraction to disk), and OS metadata entries are ignored.
    """
    out: list[tuple[str, str, bytes]] = []
    problems: list[str] = []

    def add(name: str, data: bytes):
        base = PurePosixPath(name.replace("\\", "/")).name[:255]
        if len(data) > MAX_ATTACHMENT_BYTES:
            problems.append(f"{base}: larger than 5 MB, skipped")
            return
        try:
            out.append((base, sniff(data), data))
        except ResumeError:
            problems.append(f"{base}: not a PDF or Word (.docx) file, skipped")

    for name, data in files:
        if data[:4] == b"PK\x03\x04" and name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    infos = [i for i in z.infolist() if not i.is_dir()
                             and not i.filename.startswith("__MACOSX/")
                             and not PurePosixPath(i.filename).name.startswith(".")]
                    if len(infos) > MAX_ATTACHMENTS:
                        raise AttachmentError(f"{name}: more than {MAX_ATTACHMENTS} files in the ZIP")
                    if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED:
                        raise AttachmentError(f"{name}: the ZIP expands to more than 300 MB")
                    for info in infos:
                        if info.file_size > MAX_ATTACHMENT_BYTES:
                            problems.append(f"{PurePosixPath(info.filename).name}: larger than 5 MB, skipped")
                            continue
                        with z.open(info) as fh:
                            add(info.filename, fh.read(MAX_ATTACHMENT_BYTES + 1))
            except zipfile.BadZipFile:
                problems.append(f"{name}: damaged ZIP file, skipped")
        else:
            add(name, data)
        if len(out) > MAX_ATTACHMENTS:
            raise AttachmentError(f"More than {MAX_ATTACHMENTS} resume files")
    return out, problems


async def store_attachments(db, imp: CandidateImport, files: list[tuple[str, str, bytes]]) -> tuple[int, list[str]]:
    """Insert attachments; a file name already present in this import is reported, not overwritten."""
    existing = set((await db.execute(select(ImportAttachment.filename_key)
                                     .where(ImportAttachment.import_id == imp.id))).scalars())
    added, problems = 0, []
    for name, ftype, data in files:
        key = name.lower()
        if key in existing:
            problems.append(f"{name}: a file with this name was already uploaded, skipped")
            continue
        existing.add(key)
        db.add(ImportAttachment(import_id=imp.id, filename=name, filename_key=key, file_type=ftype,
                                file_sha256=file_digest(data), file_bytes=data))
        added += 1
    return added, problems


# ---------- job handler ----------

async def run_import_job(import_id: str) -> None:
    async with async_session() as db:
        status = (await db.execute(select(CandidateImport.status).where(CandidateImport.id == import_id))).scalar()
    if status == "uploaded":
        await _parse(import_id)
    elif status == "validating":
        await _validate(import_id)
    elif status == "importing":
        await _commit(import_id)


async def _claim(db, import_id: str, frm: str, to: str) -> CandidateImport | None:
    claimed = (await db.execute(
        update(CandidateImport).where(CandidateImport.id == import_id, CandidateImport.status == frm)
        .values(status=to, attempts=CandidateImport.attempts + 1, updated_at=func.now())
        .returning(CandidateImport.id))).scalar_one_or_none()
    await db.commit()
    if claimed is None:
        return None
    return (await db.execute(select(CandidateImport).where(CandidateImport.id == import_id))).scalar_one()


async def _fail(import_id: str, message: str) -> None:
    async with async_session() as db:
        await db.execute(update(CandidateImport).where(CandidateImport.id == import_id)
                         .values(status="failed", error=message[:1000], file_bytes=None,
                                 file_deleted_at=func.now(), updated_at=func.now()))
        await db.commit()


def _read(imp: CandidateImport) -> sh.Sheet:
    if imp.file_bytes is None:
        raise sh.SheetError("The uploaded file is no longer stored; upload it again")
    return sh.read_sheet(imp.filename, imp.file_bytes)


async def _parse(import_id: str) -> None:
    async with async_session() as db:
        imp = await _claim(db, import_id, "uploaded", "parsing")
        if imp is None:
            return
        try:
            sheet = _read(imp)
        except sh.SheetError as e:
            await _fail(import_id, str(e))
            return
        header_idx = sh.find_header_row(sheet.rows)
        headers = [h or f"Column {i + 1}" for i, h in enumerate(sheet.rows[header_idx])]
        width = max(len(r) for r in sheet.rows)
        headers += [f"Column {i + 1}" for i in range(len(headers), width)]
        data_rows = [r for r in sheet.rows[header_idx + 1:] if any(c.strip() for c in r)]
        detected = sh.detect_mapping(headers, data_rows[:50])
        imp.sheet_name, imp.header_row, imp.headers = sheet.sheet_name, header_idx, headers
        imp.detected_mapping, imp.mapping = detected, detected
        imp.total_rows = len(data_rows)
        imp.warnings = list(imp.warnings or []) + sheet.warnings + ([] if data_rows else ["The sheet has a header row but no candidates"])
        imp.counts = {"rows": len(data_rows), "sample": [r[:len(headers)] for r in data_rows[:PREVIEW_SAMPLE_ROWS]]}
        imp.status = "mapping"
        await db.commit()


async def _validate(import_id: str) -> None:
    async with async_session() as db:
        imp = await _claim(db, import_id, "validating", "validating_run")
        if imp is None:
            return
        try:
            sheet = _read(imp)
        except sh.SheetError as e:
            await _fail(import_id, str(e))
            return
        mapping = {k: int(v) for k, v in (imp.mapping or {}).items()}
        existing = (await db.execute(select(Candidate.email, Candidate.phone).where(
            Candidate.interview_id == imp.interview_id, Candidate.erased_at.is_(None)))).all()
        emails = {e.lower() for e, _ in existing if e}
        phones = {p for _, p in existing if p}
        att_keys = set((await db.execute(select(ImportAttachment.filename_key)
                                         .where(ImportAttachment.import_id == imp.id))).scalars())
        header_idx = imp.header_row or 0
        results = sh.validate_rows(sheet.rows, header_idx, mapping, emails, phones, att_keys)
        await db.execute(delete(CandidateImportRow).where(CandidateImportRow.import_id == imp.id))
        for r in results:
            db.add(CandidateImportRow(import_id=imp.id, row_number=r.row_number, values=r.values, status=r.status,
                                      errors=r.errors, warnings=r.warnings, duplicate_of=r.duplicate_of,
                                      resume_ref=r.resume_ref))
        # Which attachments were claimed by a row (the rest are reported as unmatched).
        claimed = {}
        for r in results:
            key = sh.resume_key(r.resume_ref or "")
            if key and key in att_keys and key not in claimed and r.status in ("valid", "warning"):
                claimed[key] = r.row_number
        await db.execute(update(ImportAttachment).where(ImportAttachment.import_id == imp.id)
                         .values(matched_row=None))
        for key, row in claimed.items():
            await db.execute(update(ImportAttachment).where(ImportAttachment.import_id == imp.id,
                                                            ImportAttachment.filename_key == key)
                             .values(matched_row=row))
        counts = {s: 0 for s in ("valid", "warning", "invalid", "duplicate")}
        for r in results:
            counts[r.status] += 1
        imp.counts = {**(imp.counts or {}), **counts, "rows": len(results), "importable": counts["valid"] + counts["warning"],
                      "resumes_matched": len(claimed), "attachments": len(att_keys),
                      "resumes_unmatched": len(att_keys) - len(claimed),
                      "missing_resume": sum(1 for r in results if r.status in ("valid", "warning")
                                            and not (sh.resume_key(r.resume_ref or "") in claimed))}
        imp.total_rows = len(results)
        imp.status = "ready"
        await db.commit()


async def _commit(import_id: str) -> None:
    """Create candidates for importable rows, in chunks. Safe to re-run: rows already imported are skipped."""
    from app.services.jobs import enqueue
    async with async_session() as db:
        imp = (await db.execute(select(CandidateImport).where(CandidateImport.id == import_id))).scalar_one_or_none()
        if imp is None or imp.status != "importing":
            return
        if imp.batch_id is None:
            batch = CandidateBatch(interview_id=imp.interview_id, name=f"Import: {imp.filename}"[:255],
                                   source="spreadsheet", created_by=imp.created_by)
            db.add(batch)
            await db.flush()
            imp.batch_id = batch.id
            await db.commit()
        batch_id, confirmed_at = imp.batch_id, imp.confirmed_at or datetime.now(timezone.utc)

    resume_jobs: list[str] = []
    while True:
        async with async_session() as db:
            rows = (await db.execute(select(CandidateImportRow).where(
                CandidateImportRow.import_id == import_id, CandidateImportRow.status.in_(("valid", "warning")))
                .order_by(CandidateImportRow.row_number).limit(COMMIT_CHUNK).with_for_update(skip_locked=True)
            )).scalars().all()
            if not rows:
                break
            emails = {r.values.get("email") for r in rows}
            taken = {e.lower() for e in (await db.execute(select(Candidate.email).where(
                Candidate.interview_id == imp.interview_id, func.lower(Candidate.email).in_(emails),
                Candidate.erased_at.is_(None)))).scalars() if e}
            atts = {a.filename_key: a for a in (await db.execute(select(ImportAttachment).where(
                ImportAttachment.import_id == import_id, ImportAttachment.matched_row.in_([r.row_number for r in rows]))
            )).scalars()}
            for r in rows:
                v = r.values
                if v["email"] in taken:  # created by someone else since validation
                    r.status, r.duplicate_of = "duplicate", "an existing candidate in this campaign (same email)"
                    continue
                c = Candidate(interview_id=imp.interview_id, batch_id=batch_id, import_id=imp.id, name=v["name"],
                              email=v["email"], phone=v.get("phone"), college=v.get("college"),
                              experience_label=v.get("experience"), experience_years=v.get("experience_years"),
                              source="spreadsheet", stage="reviewed", profile_verified_at=confirmed_at,
                              invite_expires_at=None, session_epoch=0,
                              resume_profile={"import": {k: v.get(k) for k in ("location", "current_company", "notes")
                                                         if v.get(k)}})
                db.add(c)
                await db.flush()
                db.add(Conversation(candidate_id=c.id))
                taken.add(v["email"])
                r.candidate_id, r.status = c.id, "imported"
                att = atts.get(sh.resume_key(r.resume_ref or "") or "")
                if att is not None and att.file_bytes is not None:
                    up = ResumeUpload(batch_id=batch_id, interview_id=imp.interview_id, filename=att.filename,
                                      file_type=att.file_type, file_sha256=att.file_sha256, file_bytes=att.file_bytes,
                                      status="queued", candidate_id=c.id)
                    db.add(up)
                    await db.flush()
                    r.resume_upload_id = up.id
                    att.file_bytes = None  # moved to the resume pipeline (deleted again after parsing)
                    resume_jobs.append(str(up.id))
            await db.commit()

    async with async_session() as db:
        counts_rows = (await db.execute(select(CandidateImportRow.status, func.count()).where(
            CandidateImportRow.import_id == import_id).group_by(CandidateImportRow.status))).all()
        imp = (await db.execute(select(CandidateImport).where(CandidateImport.id == import_id))).scalar_one()
        by = dict(counts_rows)
        imp.counts = {**(imp.counts or {}), "imported": by.get("imported", 0), "duplicate": by.get("duplicate", 0),
                      "invalid": by.get("invalid", 0), "skipped": by.get("invalid", 0) + by.get("duplicate", 0)}
        imp.status, imp.completed_at = "imported", datetime.now(timezone.utc)
        imp.file_bytes, imp.file_deleted_at = None, datetime.now(timezone.utc)
        # Unmatched attachments are never used: delete their bytes now.
        await db.execute(update(ImportAttachment).where(ImportAttachment.import_id == import_id)
                         .values(file_bytes=None))
        launched = (await db.execute(select(Interview.campaign_status).where(
            Interview.id == imp.interview_id))).scalar() == "launched"
        await db.commit()
    for job in resume_jobs:
        await enqueue("resume", job)
    if launched:
        # Candidates added to a running campaign are invited like everyone else.
        await enqueue("campaign", str(imp.interview_id))


def import_out(imp: CandidateImport) -> dict:
    return {"id": str(imp.id), "interview_id": str(imp.interview_id), "filename": imp.filename,
            "file_type": imp.file_type, "status": "validating" if imp.status == "validating_run" else imp.status,
            "sheet_name": imp.sheet_name, "header_row": (imp.header_row or 0) + 1, "headers": imp.headers,
            "detected_mapping": imp.detected_mapping, "mapping": imp.mapping,
            "mapping_problems": sh.mapping_problems({k: int(v) for k, v in (imp.mapping or {}).items()},
                                                    len(imp.headers or [])) if imp.headers else [],
            "total_rows": imp.total_rows, "counts": imp.counts or {}, "warnings": imp.warnings or [],
            "error": imp.error, "file_stored": imp.file_bytes is not None,
            "created_at": imp.created_at.isoformat() if imp.created_at else None,
            "completed_at": imp.completed_at.isoformat() if imp.completed_at else None,
            "fields": list(sh.FIELDS)}
