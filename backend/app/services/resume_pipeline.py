"""Background resume processing: sniff -> extract text (PDF, DOCX, OCR for scans) -> parse -> trace -> candidate.

Every extracted field carries a confidence and, where it can be found, the exact source snippet from the
resume, so HR can see what was read versus inferred. Nothing uncertain is silently accepted: candidates
created here always start in the 'needs_review' stage.
"""
import asyncio
import hashlib
import io
import logging
import os
import re
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree
import fitz  # PyMuPDF
from sqlalchemy import select, update, func
from app.config import get_settings
from app.database import async_session
from app.models import ResumeUpload, Candidate, Conversation
from app.services.resume_service import MAX_PDF_BYTES, MAX_PAGES, ResumeError, parse_resume_text

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = MAX_PDF_BYTES
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024  # zip-bomb guard on the decompressed document
TESSDATA_CANDIDATES = ["/opt/homebrew/share/tessdata", "/usr/local/share/tessdata",
                       "/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tesseract-ocr/4.00/tessdata",
                       "/usr/share/tessdata"]
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# ---------- file handling ----------

def sniff(data: bytes) -> str:
    """Identify by content, never by filename or declared MIME type."""
    if len(data) > MAX_FILE_BYTES:
        raise ResumeError("File too large (max 5MB)")
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
    raise ResumeError("Unsupported file: upload a PDF or Word (.docx) resume")


def tessdata_path() -> str | None:
    s = get_settings()
    if not s.ocr_enabled:
        return None
    for path in [s.ocr_tessdata, os.environ.get("TESSDATA_PREFIX", "")] + TESSDATA_CANDIDATES:
        if path and os.path.isfile(os.path.join(path, "eng.traineddata")):
            return path
    return None


def _pdf_text(data: bytes) -> tuple[str, bool]:
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.page_count > MAX_PAGES:
            raise ResumeError(f"Resume has more than {MAX_PAGES} pages")
        text = "\n".join(page.get_text() for page in doc).strip()
        if len(text) >= 40:
            return text, False
        tessdata = tessdata_path()
        if tessdata is None:
            raise ResumeError("This looks like a scanned PDF and OCR is not available on this server")
        ocr = []
        for page in doc:
            tp = page.get_textpage_ocr(full=True, dpi=200, language="eng", tessdata=tessdata)
            ocr.append(page.get_text(textpage=tp))
        text = "\n".join(ocr).strip()
        if not text:
            raise ResumeError("No readable text found, even with OCR")
        return text, True


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise ResumeError("Word document is too large")
        root = ElementTree.fromstring(z.read(info))
    paragraphs = []
    for p in root.iter(f"{W_NS}p"):
        parts = []
        for node in p.iter():
            if node.tag == f"{W_NS}t" and node.text:
                parts.append(node.text)
            elif node.tag in (f"{W_NS}tab",):
                parts.append("\t")
            elif node.tag in (f"{W_NS}br", f"{W_NS}cr"):
                parts.append("\n")
        line = "".join(parts).strip()
        if line:
            paragraphs.append(line)
    text = "\n".join(paragraphs).strip()
    if not text:
        raise ResumeError("No text found in Word document")
    return text


async def extract_text(data: bytes, file_type: str) -> tuple[str, bool]:
    """Returns (text, ocr_used). Raises ResumeError for content problems (not retried)."""
    try:
        if file_type == "pdf":
            return await asyncio.to_thread(_pdf_text, data)
        return await asyncio.to_thread(_docx_text, data), False
    except ResumeError:
        raise
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError):
        raise ResumeError("Could not read Word document")
    except Exception as e:
        logger.warning("Resume extraction failed: %s", type(e).__name__)
        raise ResumeError("Could not read file")


# ---------- traceability ----------

def _snippet(text: str, value: str, radius: int = 40) -> str | None:
    value = (value or "").strip()
    if len(value) < 2:
        return None
    m = re.search(re.escape(value), text, re.IGNORECASE)
    if m is None:
        # tolerate whitespace/line-break differences
        pattern = r"\s+".join(re.escape(w) for w in value.split())
        m = re.search(pattern, text, re.IGNORECASE) if pattern else None
    if m is None:
        return None
    start, end = max(0, m.start() - radius), min(len(text), m.end() + radius)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def _field(value, text: str, ai_parsed: bool) -> dict:
    source = _snippet(text, value) if isinstance(value, str) else None
    if not value:
        return {"value": value, "confidence": "missing", "source": None}
    if source is not None:
        confidence = "high" if ai_parsed else "medium"
    else:
        confidence = "low"  # not found verbatim in the resume: inferred, needs a human check
    return {"value": value, "confidence": confidence, "source": source}


def build_profile(parsed, text: str, ai_parsed: bool) -> dict:
    fields = {
        "name": _field(parsed.name if parsed.name != "Unknown" else "", text, ai_parsed),
        "email": _field(parsed.email, text, ai_parsed),
        "phone": _field(parsed.phone, text, ai_parsed),
        "years_of_experience": {"value": parsed.years_of_experience, "confidence": "low" if ai_parsed else "missing",
                                "source": None},  # always an estimate
    }
    skills = [{**_field(s, text, ai_parsed), "value": s} for s in parsed.skills]
    projects = []
    for p in parsed.projects:
        name = str(p.get("name", ""))[:200]
        projects.append({
            "name": name, "description": str(p.get("description", ""))[:1000],
            "technologies": [str(t)[:60] for t in (p.get("technologies") or []) if t][:20]
            if isinstance(p.get("technologies"), list) else [],
            "contribution": str(p.get("contribution", ""))[:500],
            "source": _snippet(text, name), "confidence": "high" if _snippet(text, name) and ai_parsed else "low",
        })
    flags = [f"{k} not found verbatim in the resume" for k, f in fields.items()
             if f["confidence"] == "low" and k != "years_of_experience"]
    flags += [f"skill '{s['value']}' not found verbatim" for s in skills if s["confidence"] == "low"]
    if not fields["email"]["value"]:
        flags.append("no email address found; invitations cannot be emailed")
    if not ai_parsed:
        flags.append("AI extraction unavailable; only basic fields were read")
    return {
        "fields": fields, "skills": skills, "experience": parsed.experience, "education": parsed.education,
        "projects": projects, "achievements": parsed.achievements, "summary": parsed.summary,
        "ai_parsed": ai_parsed, "flags": flags, "extracted_at": datetime.now(timezone.utc).isoformat(),
    }


def extraction_quality(text: str, ocr_used: bool, ai_parsed: bool) -> dict:
    """How far the extracted text can be trusted. Short text usually means a scanned or image-only resume."""
    chars = len(text or "")
    words = len((text or "").split())
    if chars < 300:
        level, note = "low", "very little text was found; the file may be scanned or mostly images"
    elif ocr_used:
        level, note = "medium", "text was read with OCR from images; spelling may be wrong"
    elif chars < 1200:
        level, note = "medium", "short resume; some sections may be missing"
    else:
        level, note = "high", "text layer read directly from the file"
    if not ai_parsed and level == "high":
        level = "medium"
        note += "; structured fields were read without AI and need a check"
    return {"confidence": level, "characters": chars, "words": words, "ocr_used": ocr_used, "note": note}


# ---------- job handler ----------

def file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def process_resume_upload(upload_id: str) -> None:
    """Idempotent: re-delivery of a finished upload is a no-op."""
    s = get_settings()
    async with async_session() as db:
        claimed = (await db.execute(
            update(ResumeUpload)
            .where(ResumeUpload.id == upload_id, ResumeUpload.status.in_(["queued", "processing"]),
                   ResumeUpload.attempts < s.resume_max_attempts)
            .values(status="processing", attempts=ResumeUpload.attempts + 1, updated_at=func.now())
            .returning(ResumeUpload.id)
        )).scalar_one_or_none()
        await db.commit()
        if claimed is None:
            return
        upload = (await db.execute(select(ResumeUpload).where(ResumeUpload.id == upload_id))).scalar_one()
        data, file_type, interview_id = upload.file_bytes, upload.file_type, upload.interview_id

    try:
        if data is None:
            raise ResumeError("File content is no longer available; please upload it again")
        text, ocr_used = await extract_text(data, file_type)
        parsed, ai_parsed = await parse_resume_text(text)
    except ResumeError as e:
        await _finish(upload_id, status="failed", error=str(e))
        return
    except Exception as e:  # unexpected: leave queued for retry until attempts run out
        logger.exception("resume %s failed unexpectedly", upload_id)
        await _retry_or_fail(upload_id, f"Unexpected error: {type(e).__name__}")
        raise

    profile = build_profile(parsed, text, ai_parsed)
    async with async_session() as db:
        upload = (await db.execute(select(ResumeUpload).where(ResumeUpload.id == upload_id).with_for_update())).scalar_one()
        if upload.status != "processing":
            return
        duplicate = None
        if parsed.email:
            duplicate = (await db.execute(select(Candidate.id).where(
                Candidate.interview_id == interview_id, func.lower(Candidate.email) == parsed.email.lower(),
                Candidate.erased_at.is_(None)).limit(1))).scalar_one_or_none()
        if duplicate is None:
            duplicate = (await db.execute(select(ResumeUpload.candidate_id).where(
                ResumeUpload.interview_id == interview_id, ResumeUpload.file_sha256 == upload.file_sha256,
                ResumeUpload.candidate_id.is_not(None), ResumeUpload.id != upload.id).limit(1))).scalar_one_or_none()
        upload.ocr_used, upload.ai_parsed, upload.file_bytes = ocr_used, ai_parsed, None
        profile["extraction"] = extraction_quality(text, ocr_used, ai_parsed)
        if upload.candidate_id is not None:
            # Resume attached to a candidate created from a spreadsheet row. The sheet's name, email and phone
            # stay authoritative; the resume adds text and a profile, and disagreements are flagged, not applied.
            candidate = (await db.execute(select(Candidate).where(Candidate.id == upload.candidate_id))).scalar_one()
            if candidate.erased_at is None:
                if parsed.email and candidate.email and parsed.email.lower() != candidate.email.lower():
                    profile["flags"].append("the email in the resume differs from the spreadsheet; the spreadsheet "
                                            "email is used")
                profile["import"] = (candidate.resume_profile or {}).get("import", {})
                candidate.resume_text, candidate.resume_skills = text, parsed.skills
                candidate.resume_experience, candidate.resume_profile = parsed.experience, profile
            upload.status, upload.error = "parsed", None
            await db.commit()
            return
        if duplicate is not None:
            upload.status, upload.candidate_id = "duplicate", duplicate
            upload.error = "A candidate with this email or file already exists for this job"
        else:
            candidate = Candidate(
                interview_id=interview_id, batch_id=upload.batch_id, name=parsed.name, email=parsed.email or None,
                resume_text=text, resume_skills=parsed.skills, resume_experience=parsed.experience,
                resume_profile=profile, stage="needs_review", session_epoch=0,
            )
            db.add(candidate)
            await db.flush()
            db.add(Conversation(candidate_id=candidate.id))
            upload.status, upload.candidate_id, upload.error = "parsed", candidate.id, None
        await db.commit()


async def _finish(upload_id: str, status: str, error: str | None) -> None:
    async with async_session() as db:
        await db.execute(update(ResumeUpload).where(ResumeUpload.id == upload_id)
                         .values(status=status, error=error, file_bytes=None, updated_at=func.now()))
        await db.commit()


async def _retry_or_fail(upload_id: str, error: str) -> None:
    s = get_settings()
    async with async_session() as db:
        upload = (await db.execute(select(ResumeUpload).where(ResumeUpload.id == upload_id))).scalar_one()
        if upload.attempts >= s.resume_max_attempts:
            # File kept so a recruiter can retry; purged by the retention job after 7 days.
            upload.status, upload.error = "failed", f"{error} (gave up after {upload.attempts} attempts)"
        else:
            upload.status, upload.error = "queued", error
        await db.commit()
