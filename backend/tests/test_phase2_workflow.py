"""Phase 2: job definition, versioned blueprints, background resume pipeline, candidate pipeline, invitations.

Email delivery here uses the 'file' backend (local outbox) and a stubbed smtplib; no real mail is sent.
"""
import email.policy  # noqa: F401
import io
import smtplib
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
import fitz
import pytest
from sqlalchemy import text
from app.config import get_settings
from app.database import engine
from app.services.ai_interviewer import interview_engine
from app.services.email_service import deliver
from app.services.eval_queue import process_one
from app.services.pipeline import set_stage, InvalidTransition
from app.services.resume_pipeline import process_resume_upload, tessdata_path
from app.workers.jobs_worker import recovery_sweep
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")

JOB = {"title": "Platform Engineer", "role": "Platform Engineer", "company": "Acme",
       "description": "Own our event pipeline.", "seniority": "senior", "required_skills": ["Kafka", "Go"],
       "optional_skills": ["Kubernetes"], "min_years_experience": 5, "difficulty": "hard",
       "assessment_expectations": "Explains delivery guarantees and failure handling."}


async def _sql(q, **p):
    async with engine.begin() as conn:
        return await conn.execute(text(q), p)


def _pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 16
    return doc.tobytes()


def _scanned_pdf(lines: list[str]) -> bytes:
    src = fitz.open(stream=_pdf(lines), filetype="pdf")
    pix = src[0].get_pixmap(dpi=200)
    out = fitz.open()
    page = out.new_page(width=pix.width, height=pix.height)
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    return out.tobytes(deflate=True)


def _docx(lines: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


RESUME_A = ["Asha Rao", "asha.rao@example.test", "+91 98765 43210",
            "Skills: Python, Kafka, PostgreSQL", "Project: Event pipeline on Kafka with exactly-once sinks"]
RESUME_B = ["Ben Ito", "ben@example.test", "Skills: Go, Redis"]


async def _upload(client, hr, iv_id, files):
    r = await client.post(f"/api/interviews/{iv_id}/candidates/bulk", files=files, headers=hr)
    assert r.status_code == 200, r.text
    body = r.json()
    for item in body["results"]:
        if item["status"] == "queued":
            await process_resume_upload(item["upload_id"])
    return body


# ---------- job definition and blueprint ----------

async def test_job_fields_persist_and_validate(client):
    hr = await register(client)
    r = await client.post("/api/interviews", json=JOB, headers=hr)
    assert r.status_code == 200
    iv = r.json()
    for k in ("description", "seniority", "required_skills", "optional_skills", "min_years_experience",
              "difficulty", "assessment_expectations"):
        assert iv[k] == JOB[k], k
    assert iv["blueprint_status"] == "draft" and iv["current_blueprint_version"] is None
    assert (await client.post("/api/interviews", json={**JOB, "seniority": "guru"}, headers=hr)).status_code == 422
    assert (await client.post("/api/interviews", json={**JOB, "title": ""}, headers=hr)).status_code == 422
    r = await client.patch(f"/api/interviews/{iv['id']}", json={"required_skills": ["Kafka"], "difficulty": "easy"}, headers=hr)
    assert r.json()["required_skills"] == ["Kafka"] and r.json()["difficulty"] == "easy"


async def test_blueprint_editor_fields_preview_and_validation(client):
    hr = await register(client)
    iv = await create_interview(client, hr, approve=False, time_budget_minutes=5)
    bank = iv["question_bank"]
    bank[0] = {**bank[0], "weight": 2.5, "expected_answer": "Names a concrete project", "difficulty": 2,
               "expected_concepts": ["ownership"], "evaluation_rubric": "Specific and structured"}
    r = await client.patch(f"/api/interviews/{iv['id']}", json={
        "question_bank": bank, "required_coverage": 0.8,
        "competency_descriptions": {"communication": "Explains clearly"}}, headers=hr)
    assert r.status_code == 200
    saved = r.json()
    assert saved["question_bank"][0]["weight"] == 2.5 and saved["question_bank"][0]["expected_answer"]
    assert saved["required_coverage"] == 0.8 and saved["competency_descriptions"]["communication"]
    assert saved["competency_weights"]["communication"] > 0  # weights returned as stored

    preview = (await client.get(f"/api/interviews/{iv['id']}/blueprint/preview", headers=hr)).json()
    assert len(preview["questions"]) == len(bank) and preview["errors"] == []
    assert preview["warnings"] and "budget" in preview["warnings"][0]  # 5 questions cannot fit 5 minutes
    assert preview["competencies"]["communication"]["description"] == "Explains clearly"

    bad = {**bank[1], "weight": 0}
    assert (await client.patch(f"/api/interviews/{iv['id']}", json={"question_bank": [bank[0], bad]}, headers=hr)).status_code == 422
    await client.patch(f"/api/interviews/{iv['id']}", json={"competency_descriptions": {"astrology": "x"}}, headers=hr)
    r = await client.post(f"/api/interviews/{iv['id']}/blueprint/approve", headers=hr)
    assert r.status_code == 422 and "astrology" in r.text


async def test_versions_pin_candidates_and_lifecycle(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    assert iv["blueprint_status"] == "approved" and iv["current_blueprint_version"] == 1
    again = await client.post(f"/api/interviews/{iv['id']}/blueprint/approve", headers=hr)
    assert again.json()["current_blueprint_version"] == 1  # no-op without changes

    early, _, _ = await invited_candidate(client, hr, iv["id"], name="Early")
    await interview_engine.start(uuid.UUID(early))
    assert (await client.get(f"/api/interviews/{iv['id']}", headers=hr)).json()["blueprint_status"] == "active"

    bank = iv["question_bank"]
    bank[1] = {**bank[1], "question": "VERSION TWO question about incident response"}
    await client.patch(f"/api/interviews/{iv['id']}", json={"question_bank": bank}, headers=hr)
    v2 = (await client.post(f"/api/interviews/{iv['id']}/blueprint/approve", headers=hr)).json()
    assert v2["current_blueprint_version"] == 2 and v2["blueprint_status"] == "active"

    # The early candidate keeps v1's second question; a new candidate gets v2's.
    turn = await interview_engine.answer(uuid.UUID(early), "I mostly built internal APIs and dashboards.", uuid.uuid4())
    if turn.kind == "question":
        assert "VERSION TWO" not in turn.text
    late, _, _ = await invited_candidate(client, hr, iv["id"], name="Late")
    await interview_engine.start(uuid.UUID(late))
    versions = (await client.get(f"/api/interviews/{iv['id']}/blueprint/versions", headers=hr)).json()
    assert [(v["version"], v["candidates"], v["current"]) for v in versions] == [(2, 1, True), (1, 1, False)]

    # The evaluation records the rubric of the version the candidate actually took.
    await interview_engine.end(uuid.UUID(early))
    await process_one(uuid.UUID(early))
    ev = (await client.get(f"/api/candidates/{early}/evaluation", headers=hr)).json()
    assert ev["rubric_version"].endswith("-v1")
    cmp_ = (await client.get(f"/api/interviews/{iv['id']}/comparison", headers=hr)).json()
    assert cmp_["warnings"] and cmp_["warnings"][0]["code"] == "mixed_rubric_versions"

    # Completing the assessment closes it to new candidates.
    assert (await client.post(f"/api/interviews/{iv['id']}/blueprint/complete", headers=hr)).json()["blueprint_status"] == "completed"
    r = await client.post(f"/api/interviews/{iv['id']}/candidates/add", json={"name": "Too late"}, headers=hr)
    assert r.status_code == 400 and "closed" in r.text
    r = await client.patch(f"/api/interviews/{iv['id']}", json={"question_bank": bank}, headers=hr)
    assert r.status_code == 409


# ---------- resume pipeline ----------

async def test_background_upload_pdf_docx_duplicates_and_progress(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    files = [("files", ("asha.pdf", _pdf(RESUME_A), "application/pdf")),
             ("files", ("ben.docx", _docx(RESUME_B), "application/octet-stream")),
             ("files", ("asha-again.pdf", _pdf(RESUME_A), "application/pdf")),
             ("files", ("notes.txt", b"just text", "application/pdf"))]
    body = await _upload(client, hr, iv["id"], files)
    assert [r["status"] for r in body["results"]] == ["queued", "queued", "queued", "error"]
    assert body["results"][1]["file_type"] == "docx"

    progress = (await client.get(f"/api/batches/{body['batch_id']}", headers=hr)).json()
    assert progress["finished"] and progress["counts"] == {"queued": 0, "processing": 0, "parsed": 2, "duplicate": 1, "failed": 0}
    assert (await _sql("SELECT count(*) FROM resume_uploads WHERE file_bytes IS NOT NULL")).scalar() == 0  # bytes deleted

    cands = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()
    asha = next(c for c in cands if c["name"] == "Asha Rao")
    assert asha["stage"] == "needs_review" and asha["profile_verified_at"] is None
    preview = (await client.get(f"/api/candidates/{asha['id']}/resume", headers=hr)).json()
    f = preview["profile"]["fields"]
    assert f["email"]["value"] == "asha.rao@example.test" and f["email"]["confidence"] == "high"
    assert "asha.rao@example.test" in f["email"]["source"]
    assert f["phone"]["value"] and preview["profile"]["projects"][0]["name"].startswith("Event pipeline")
    assert {s["value"] for s in preview["profile"]["skills"]} == {"Python", "Kafka", "PostgreSQL"}
    assert preview["file"]["file_type"] == "pdf" and preview["file"]["ocr_used"] is False

    # Re-delivering a finished job is a no-op (no duplicate candidate).
    await process_resume_upload(body["results"][0]["upload_id"])
    assert len((await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()) == 2


@pytest.mark.skipif(tessdata_path() is None, reason="Tesseract language data not installed")
async def test_scanned_pdf_is_read_with_ocr(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    body = await _upload(client, hr, iv["id"], [("files", ("scan.pdf", _scanned_pdf(RESUME_B), "application/pdf"))])
    progress = (await client.get(f"/api/batches/{body['batch_id']}", headers=hr)).json()
    upload = progress["uploads"][0]
    assert upload["status"] == "parsed" and upload["ocr_used"] is True
    cand = (await client.get(f"/api/candidates/{upload['candidate_id']}", headers=hr)).json()
    assert "ben@example.test" in (cand["email"] or "")


async def test_failed_upload_reason_retry_and_recovery(client, monkeypatch):
    hr = await register(client)
    iv = await create_interview(client, hr)
    monkeypatch.setattr(get_settings(), "ocr_enabled", False)
    body = await _upload(client, hr, iv["id"], [("files", ("scan.pdf", _scanned_pdf(RESUME_B), "application/pdf"))])
    up = (await client.get(f"/api/batches/{body['batch_id']}", headers=hr)).json()["uploads"][0]
    assert up["status"] == "failed" and "OCR is not available" in up["error"] and up["retryable"] is False

    # Unexpected failures keep the file for a retry; recovery re-queues work stranded in 'processing'.
    upload_id = (await _upload(client, hr, iv["id"], [("files", ("a.pdf", _pdf(RESUME_A), "application/pdf"))]))["results"][0]["upload_id"]
    await _sql("UPDATE resume_uploads SET status = 'failed', candidate_id = NULL, file_bytes = :b WHERE id = :i",
               b=_pdf(["Cara Diaz", "cara@example.test", "Skills: Java, Redis, PostgreSQL"]), i=upload_id)
    r = await client.post(f"/api/resume-uploads/{upload_id}/retry", headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    await _sql("UPDATE resume_uploads SET status = 'processing', updated_at = now() - interval '1 hour' WHERE id = :i", i=upload_id)
    counts = await recovery_sweep()
    assert counts["resume"] >= 1
    await process_resume_upload(upload_id)
    assert (await _sql("SELECT status FROM resume_uploads WHERE id = :i", i=upload_id)).scalar() == "parsed"


# ---------- pipeline, search, invitations ----------

async def test_pipeline_transitions_are_validated():
    class C:
        id, stage = "x", "needs_review"
    c = C()
    with pytest.raises(InvalidTransition):
        set_stage(c, "invited")
    set_stage(c, "reviewed")
    set_stage(c, "invited")
    with pytest.raises(InvalidTransition):
        set_stage(c, "evaluated")
    assert set_stage(c, "completed", strict=False) is False and c.stage == "invited"


async def test_search_filters_and_total(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    await _upload(client, hr, iv["id"], [("files", ("a.pdf", _pdf(RESUME_A), "application/pdf")),
                                         ("files", ("b.pdf", _pdf(RESUME_B), "application/pdf"))])
    await invited_candidate(client, hr, iv["id"], name="Manual Person")
    url = f"/api/interviews/{iv['id']}/candidates"
    r = await client.get(url, params={"stage": "needs_review"}, headers=hr)
    assert r.headers["x-total-count"] == "2" and {c["name"] for c in r.json()} == {"Asha Rao", "Ben Ito"}
    r = await client.get(url, params={"q": "ben@"}, headers=hr)
    assert [c["name"] for c in r.json()] == ["Ben Ito"]
    r = await client.get(url, params={"limit": 1, "offset": 1}, headers=hr)
    assert r.headers["x-total-count"] == "3" and len(r.json()) == 1
    assert (await client.get(url, params={"stage": "bogus"}, headers=hr)).status_code == 400


async def test_invitation_email_flow(client, tmp_path, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "email_backend", "file")
    monkeypatch.setattr(s, "email_outbox_dir", str(tmp_path))
    hr = await register(client)
    iv = await create_interview(client, hr)
    await _upload(client, hr, iv["id"], [("files", ("a.pdf", _pdf(RESUME_A), "application/pdf"))])
    cid = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()[0]["id"]
    url = f"/api/candidates/{cid}/invitations"

    assert (await client.post(url, json={}, headers=hr)).status_code == 409  # must be reviewed first
    await client.patch(f"/api/candidates/{cid}", json={"verified": True}, headers=hr)
    when = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    r = await client.post(url, json={"scheduled_for": when}, headers=hr)
    assert r.status_code == 200 and r.json()["stage"] == "scheduled" and r.json()["email_status"] == "queued"
    emails = (await client.get(f"/api/candidates/{cid}/emails", headers=hr)).json()
    assert [e["status"] for e in emails] == ["queued"]  # never shown as delivered before hand-off

    await deliver(emails[0]["id"])
    emails = (await client.get(f"/api/candidates/{cid}/emails", headers=hr)).json()
    assert emails[0]["status"] == "captured" and emails[0]["backend"] == "file"
    import email as email_lib
    mime = email_lib.message_from_bytes(next(tmp_path.glob("*.eml")).read_bytes(), policy=email_lib.policy.default)
    eml = f"{mime['To']}\n{mime.get_body(('plain',)).get_content()}"
    link = r.json()["invite_link"]
    assert link in eml and "asha.rao@example.test" in eml
    assert (await _sql("SELECT secret_link FROM email_messages")).scalar() is None
    assert (await client.post(f"/api/candidates/by-invite/{link.rsplit('/', 1)[-1]}/session")).status_code == 200

    assert (await client.post(url, json={"reminder": True}, headers=hr)).status_code == 429  # within cooldown
    await _sql("UPDATE email_messages SET created_at = now() - interval '5 minutes'")
    r = await client.post(url, json={"reminder": True}, headers=hr)
    assert r.status_code == 200
    # The reminder's new link replaces the old one.
    assert (await client.post(f"/api/candidates/by-invite/{link.rsplit('/', 1)[-1]}/session")).status_code == 404


async def test_bulk_invite_skips_unreviewed_and_emailless(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    await _upload(client, hr, iv["id"], [("files", ("a.pdf", _pdf(RESUME_A), "application/pdf")),
                                         ("files", ("b.pdf", _pdf(["No Email Person", "Skills: Go, Redis, PostgreSQL, distributed systems"]), "application/pdf"))])
    cands = {c["name"]: c["id"] for c in (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()}
    await client.patch(f"/api/candidates/{cands['No Email Person']}", json={"verified": True}, headers=hr)
    r = await client.post(f"/api/interviews/{iv['id']}/invitations",
                          json={"candidate_ids": list(cands.values()) + [str(uuid.uuid4())]}, headers=hr)
    reasons = {x.get("name", x["candidate_id"]): x.get("reason") for x in r.json()["results"]}
    assert r.json()["queued"] == 0
    assert "Review" in reasons["Asha Rao"] and "no email" in reasons["No Email Person"]


async def test_smtp_failures_retry_then_fail_and_success_is_accepted(client, monkeypatch):
    """Simulated SMTP (smtplib stubbed): proves status handling, not real delivery."""
    s = get_settings()
    monkeypatch.setattr(s, "email_backend", "smtp")
    monkeypatch.setattr(s, "smtp_host", "smtp.invalid")
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    await _sql("UPDATE email_messages SET created_at = now() - interval '5 minutes'")
    sent = []

    class Down:
        def __init__(self, *a, **k):
            raise smtplib.SMTPServerDisconnected("down")

    class Up:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m); return {}

    monkeypatch.setattr(smtplib, "SMTP", Down)
    eid = (await client.post(f"/api/candidates/{cid}/invitations", json={}, headers=hr)).json()["email_id"]
    for _ in range(5):
        try:
            await deliver(eid)
        except smtplib.SMTPServerDisconnected:
            await _sql("SELECT 1")
    row = (await client.get(f"/api/candidates/{cid}/emails", headers=hr)).json()[0]
    assert row["status"] == "failed" and row["attempts"] == 5 and "down" in row["error"]

    await _sql("UPDATE email_messages SET created_at = now() - interval '5 minutes'")
    monkeypatch.setattr(smtplib, "SMTP", Up)
    eid = (await client.post(f"/api/candidates/{cid}/invitations", json={}, headers=hr)).json()["email_id"]
    await deliver(eid)
    statuses = [e["status"] for e in (await client.get(f"/api/candidates/{cid}/emails", headers=hr)).json()]
    assert statuses == ["accepted", "failed"] and len(sent) == 1


async def test_completion_notifies_recruiter_once(client):
    from app.services.email_service import notify_completion
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    await interview_engine.start(uuid.UUID(cid))
    await interview_engine.end(uuid.UUID(cid))
    await notify_completion(uuid.UUID(cid))
    await notify_completion(uuid.UUID(cid))
    rows = (await _sql("SELECT kind, to_email FROM email_messages WHERE kind = 'completion_notice'")).all()
    assert len(rows) == 1 and rows[0][1].startswith("hr-")
    assert (await client.get(f"/api/candidates/{cid}", headers=hr)).json()["stage"] == "completed"


async def test_decisions_move_pipeline(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    await interview_engine.start(uuid.UUID(cid))
    await interview_engine.end(uuid.UUID(cid))
    await process_one(uuid.UUID(cid))
    cand = (await client.get(f"/api/candidates/{cid}", headers=hr)).json()
    assert cand["stage"] == "evaluated"
    ev = (await client.get(f"/api/candidates/{cid}/evaluation", headers=hr)).json()
    for decision, stage in [("hold", "hold"), ("advance", "advanced"), ("reject", "rejected")]:
        await client.post(f"/api/evaluations/{ev['id']}/review", json={"decision": decision, "feedback": "x"}, headers=hr)
        assert (await client.get(f"/api/candidates/{cid}", headers=hr)).json()["stage"] == stage


async def test_phase2_endpoints_are_tenant_isolated(client):
    hr_a, hr_b = await register(client, org="A"), await register(client, org="B")
    iv = await create_interview(client, hr_a)
    body = await _upload(client, hr_a, iv["id"], [("files", ("a.pdf", _pdf(RESUME_A), "application/pdf"))])
    cid = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr_a)).json()[0]["id"]
    upload_id = body["results"][0]["upload_id"]
    for method, path, payload in [
        ("get", f"/api/batches/{body['batch_id']}", None), ("post", f"/api/resume-uploads/{upload_id}/retry", None),
        ("get", f"/api/candidates/{cid}/resume", None), ("post", f"/api/candidates/{cid}/invitations", {}),
        ("get", f"/api/candidates/{cid}/emails", None), ("get", f"/api/interviews/{iv['id']}/blueprint/versions", None),
        ("get", f"/api/interviews/{iv['id']}/blueprint/versions/1", None),
        ("get", f"/api/interviews/{iv['id']}/blueprint/preview", None),
        ("post", f"/api/interviews/{iv['id']}/blueprint/complete", None),
        ("post", f"/api/interviews/{iv['id']}/invitations", {"candidate_ids": [cid]}),
        ("post", f"/api/interviews/{iv['id']}/candidates/bulk", None),
    ]:
        kwargs = {"json": payload} if payload is not None else {}
        if path.endswith("/bulk"):
            kwargs = {"files": [("files", ("x.pdf", _pdf(RESUME_B), "application/pdf"))]}
        r = await client.request(method, path, headers=hr_b, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code)


async def test_erasure_also_clears_uploads_and_emails(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    await _upload(client, hr, iv["id"], [("files", ("asha.pdf", _pdf(RESUME_A), "application/pdf"))])
    cid = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()[0]["id"]
    await client.patch(f"/api/candidates/{cid}", json={"verified": True}, headers=hr)
    await client.post(f"/api/candidates/{cid}/invitations", json={}, headers=hr)
    await client.request("delete", f"/api/candidates/{cid}/personal-data", json={"reason": "requested"}, headers=hr)
    dump = str((await _sql("SELECT u.filename, e.to_email, e.body_text, c.resume_profile FROM resume_uploads u "
                           "JOIN email_messages e ON e.candidate_id = u.candidate_id JOIN candidates c ON c.id = u.candidate_id")).all())
    assert "asha" not in dump.lower()
