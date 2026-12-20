"""Hiring campaigns: spreadsheet import, launch and invitations, tracking and expiry, analytics, decisions, reports,
exports, retention and tenant isolation.

Email uses the 'file' backend (nothing is sent anywhere); the LLM is the deterministic mock. These tests prove the
wiring and rules, not provider behaviour.
"""
import csv
import email as email_lib
import email.policy
import io
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import openpyxl
import pytest
from sqlalchemy import text

from app.config import get_settings
from app.database import engine
from app.services import spreadsheet as sh
from app.services.ai_interviewer import interview_engine
from app.services.campaign import campaign_tick, run_campaign_job, analytics
from app.services.candidate_import import run_import_job
from app.services.email_service import deliver
from app.services.eval_queue import process_one
from app.services.privacy import purge_expired
from app.services.resume_pipeline import process_resume_upload
from app.database import async_session
from app.models import Interview
from tests.conftest import register, create_interview
from tests.test_phase2_workflow import _pdf, _docx

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _sql(q, **p):
    async with engine.begin() as conn:
        return await conn.execute(text(q), p)


def _xlsx(rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Applicants"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr("__MACOSX/._junk", b"x")
    return buf.getvalue()


SHEET = [
    ["Campus drive 2026", None, None, None, None, None],  # title row above the header
    [None, None, None, None, None, None],
    ["Full Name", "E-mail ID", "Mobile No", "CV", "Total Exp", "University"],
    ["Asha Rao", "asha@example.test", "+91 98765 43210", "asha.pdf", "2 years", "College A"],
    ["Ben Ito", "BEN@example.test", 9876543211, "resumes/ben.docx", "Fresher", "College B"],
    ["Bad Email", "not-an-email", "12", "", "lots", "College C"],
    ["", "", "", "", "", ""],
    ["Asha Again", "asha@example.test", "", "", "", ""],  # duplicate of row 4 (same email)
    ["Cara Link", "cara@example.test", "", "https://drive.example/cv", "18 months", ""],
    ["@Dan Evil", "dan@example.test", "", "missing.pdf", "3", ""],
]


# ---------- pure ----------

async def test_spreadsheet_detection_and_validation():
    rows = [[sh._cell(c) for c in r] for r in SHEET]
    h = sh.find_header_row(rows)
    assert h == 2
    mapping = sh.detect_mapping(rows[h], rows[h + 1:])
    assert mapping == {"name": 0, "email": 1, "phone": 2, "resume": 3, "experience": 4, "college": 5}
    res = {r.row_number: r for r in sh.validate_rows(rows, h, mapping, set(), set(), {"asha.pdf", "ben.docx"})}
    assert res[4].status == "valid" and res[4].values["phone"] == "+919876543210"
    assert res[5].values["email"] == "ben@example.test" and res[5].values["experience_years"] == 0
    assert res[5].values["phone"] == "9876543211"  # numeric cell read without ".0"
    assert res[6].status == "invalid" and any("not a valid address" in e for e in res[6].errors)
    assert any("digits" in w for w in res[6].warnings) and any("lots" in w for w in res[6].warnings)
    assert 7 not in res  # blank spacer row is not a candidate
    assert res[8].status == "duplicate" and res[8].duplicate_of == "row 4 (same email)"
    assert res[9].status == "warning" and any("web link" in w for w in res[9].warnings)
    assert res[9].values["experience_years"] == 1.5
    assert res[10].status == "warning" and any("was not among" in w for w in res[10].warnings)
    # Existing candidates are never overwritten: reported as duplicates.
    again = sh.validate_rows(rows, h, mapping, {"asha@example.test"}, set(), set())
    assert next(r for r in again if r.row_number == 4).status == "duplicate"
    assert sh.safe_cell("=1+1") == "'=1+1" and sh.safe_cell("Asha") == "Asha"
    assert sh.mapping_problems({"name": 0}, 3) == ["Map a column to Email: invitations are sent by email"]


async def test_csv_variants_and_bad_files():
    data = "\ufeffNombre;Email;Teléfono\nAna;ana@example.test;+34 600 000 000\n".encode("utf-8")
    sheet = sh.read_sheet("c.csv", data)
    assert sheet.rows[0][1] == "Email" and sheet.rows[1][2] == "+34 600 000 000"
    m = sh.detect_mapping(sheet.rows[0], sheet.rows[1:])
    assert m["email"] == 1 and m["phone"] == 2  # detected from values when the header is unknown
    with pytest.raises(sh.SheetError):
        sh.read_sheet("x.xlsx", b"PK\x03\x04garbage")
    with pytest.raises(sh.SheetError):
        sh.read_sheet("x.bin", b"\x00\x01\x02\x03" * 10)
    with pytest.raises(sh.SheetError):
        sh.read_sheet("x.csv", b"")
    assert sh.parse_experience("1 yr 6 months") == (1.5, None)
    assert sh.parse_experience("3-5 years")[0] == 3.0
    assert sh.normalise_phone("call me")[1] == "contains letters"


# ---------- end to end ----------

async def _campaign(client, hr, **fields):
    deadline = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    iv = await create_interview(client, hr, department="Engineering", location="Remote", min_years_experience=0,
                                max_years_experience=3, deadline_at=deadline, invite_ttl_days=3,
                                support_email="talent@example.test", **fields)
    return iv


async def _import(client, hr, iv_id, sheet_bytes, resumes=None, name="candidates.xlsx"):
    files = [("file", (name, sheet_bytes, "application/octet-stream"))]
    for fname, data in (resumes or {}).items():
        files.append(("resumes", (fname, data, "application/octet-stream")))
    r = await client.post(f"/api/campaigns/{iv_id}/imports", files=files, headers=hr)
    assert r.status_code == 200, r.text
    imp = r.json()
    await run_import_job(imp["id"])
    return (await client.get(f"/api/imports/{imp['id']}", headers=hr)).json()


async def test_import_preview_confirm_and_resumes(client):
    hr = await register(client)
    iv = await _campaign(client, hr)
    resumes = {"resumes.zip": _zip({"cv/asha.pdf": _pdf(["Asha Rao", "asha.other@example.test", "Skills: Python, Kafka"]),
                                    "ben.docx": _docx(["Ben Ito", "Skills: Go"]), "notes.txt": b"hello"})}
    imp = await _import(client, hr, iv["id"], _xlsx(SHEET), resumes)
    assert imp["status"] == "mapping" and imp["header_row"] == 3 and imp["sheet_name"] == "Applicants"
    assert imp["mapping_problems"] == [] and imp["mapping"]["email"] == 1
    assert any("notes.txt" in w for w in imp["warnings"])
    assert sorted(a["filename"] for a in imp["attachments"]) == ["asha.pdf", "ben.docx"]

    # Confirming before validation is refused; a bad mapping is refused with reasons.
    assert (await client.post(f"/api/imports/{imp['id']}/confirm", headers=hr)).status_code == 409
    bad = await client.put(f"/api/imports/{imp['id']}/mapping", json={"mapping": {"name": 0, "phone": 0}}, headers=hr)
    assert bad.status_code == 422
    r = await client.put(f"/api/imports/{imp['id']}/mapping", json={"mapping": imp["mapping"]}, headers=hr)
    assert r.status_code == 200 and r.json()["status"] == "validating"
    await run_import_job(imp["id"])
    imp = (await client.get(f"/api/imports/{imp['id']}", headers=hr)).json()
    c = imp["counts"]
    assert imp["status"] == "ready"
    assert (c["valid"], c["warning"], c["invalid"], c["duplicate"], c["importable"]) == (2, 2, 1, 1, 4)
    assert c["resumes_matched"] == 2 and c["missing_resume"] == 2
    rows = (await client.get(f"/api/imports/{imp['id']}/rows?status=invalid", headers=hr)).json()
    assert rows["total"] == 1 and rows["items"][0]["row"] == 6

    report = await client.get(f"/api/imports/{imp['id']}/report.csv", headers=hr)
    lines = list(csv.reader(io.StringIO(report.content.decode("utf-8-sig"))))
    assert lines[0][0] == "Row" and len(lines) == 7  # header + every non-blank row, none dropped
    assert any(row[2] == "'@Dan Evil" for row in lines)  # formula neutralised in the report

    r = await client.post(f"/api/imports/{imp['id']}/confirm", headers=hr)
    assert r.status_code == 200
    await run_import_job(imp["id"])
    imp = (await client.get(f"/api/imports/{imp['id']}", headers=hr)).json()
    assert imp["status"] == "imported" and imp["counts"]["imported"] == 4 and imp["file_stored"] is False
    assert (await _sql("SELECT count(*) FROM import_attachments WHERE file_bytes IS NOT NULL")).scalar() == 0

    cands = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()
    by_email = {x["email"]: x for x in cands}
    assert set(by_email) == {"asha@example.test", "ben@example.test", "cara@example.test", "dan@example.test"}
    asha = by_email["asha@example.test"]
    assert asha["stage"] == "reviewed" and asha["source"] == "spreadsheet" and asha["phone"] == "+919876543210"
    assert asha["experience_years"] == 2.0 and asha["college"] == "College A"

    uploads = (await _sql("SELECT id FROM resume_uploads WHERE status = 'queued'")).scalars().all()
    assert len(uploads) == 2
    for u in uploads:
        await process_resume_upload(str(u))
    prof = (await client.get(f"/api/candidates/{asha['id']}/resume", headers=hr)).json()
    assert "Kafka" in prof["text"] and prof["profile"]["extraction"]["confidence"] in ("low", "medium", "high")
    assert any("differs from the spreadsheet" in f for f in prof["profile"]["flags"])
    # The sheet's identity fields stay authoritative.
    assert (await client.get(f"/api/candidates/{asha['id']}", headers=hr)).json()["email"] == "asha@example.test"

    # Importing the same file again creates nothing new and overwrites nothing.
    again = await _import(client, hr, iv["id"], _xlsx(SHEET))
    await client.put(f"/api/imports/{again['id']}/mapping", json={"mapping": again["mapping"]}, headers=hr)
    await run_import_job(again["id"])
    again = (await client.get(f"/api/imports/{again['id']}", headers=hr)).json()
    assert again["counts"]["importable"] == 0 and again["counts"]["duplicate"] == 5
    assert (await client.post(f"/api/imports/{again['id']}/confirm", headers=hr)).status_code == 422


async def _reviewed_candidates(client, hr, iv_id, n=3):
    rows = [["Name", "Email"]] + [[f"Person {i}", f"p{i}@example.test"] for i in range(n)]
    imp = await _import(client, hr, iv_id, _xlsx(rows))
    await client.put(f"/api/imports/{imp['id']}/mapping", json={"mapping": imp["mapping"]}, headers=hr)
    await run_import_job(imp["id"])
    await client.post(f"/api/imports/{imp['id']}/confirm", headers=hr)
    await run_import_job(imp["id"])
    return (await client.get(f"/api/interviews/{iv_id}/candidates", headers=hr)).json()


async def test_launch_invites_once_with_html_and_tracks(client, tmp_path, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "email_backend", "file")
    monkeypatch.setattr(s, "email_outbox_dir", str(tmp_path))
    hr = await register(client)
    draft = await create_interview(client, hr, approve=False)
    r = await client.post(f"/api/campaigns/{draft['id']}/launch", headers=hr)
    assert r.status_code == 409 and "Approve the interview blueprint first" in r.text

    iv = await _campaign(client, hr, proctoring_mode="strict")
    cands = await _reviewed_candidates(client, hr, iv["id"], 3)
    r = await client.post(f"/api/campaigns/{iv['id']}/launch", headers=hr)
    assert r.status_code == 200 and r.json()["invitations_to_queue"] == 3
    await run_campaign_job(iv["id"])
    await run_campaign_job(iv["id"])  # retried/duplicated job: no second invitation
    assert (await client.post(f"/api/campaigns/{iv['id']}/launch", headers=hr)).status_code == 200
    await run_campaign_job(iv["id"])
    emails = (await _sql("SELECT id, status, body_html, idempotency_key FROM email_messages "
                         "WHERE kind = 'invitation'")).all()
    assert len(emails) == 3 and all(e.status == "queued" for e in emails)

    a = (await client.get(f"/api/campaigns/{iv['id']}/analytics", headers=hr)).json()
    assert a["totals"]["invited"] == 3 and a["totals"]["invitations_sent"] == 0  # queued is not sent
    assert a["totals"]["invitations_queued"] == 3

    for e in emails:
        await deliver(str(e.id))
    files = sorted(tmp_path.glob("*.eml"))
    assert len(files) == 3
    mime = email_lib.message_from_bytes(files[0].read_bytes(), policy=email_lib.policy.default)
    html = mime.get_body(("html",)).get_content()
    plain = mime.get_body(("plain",)).get_content()
    assert "/interview/invite/" in html and "{link}" not in html
    assert "screen" in html.lower() and "deleted automatically after 7 days" in html
    assert "talent@example.test" in plain and "Complete it by" in plain
    token = plain.split("/interview/invite/")[1].split()[0]
    assert (await _sql("SELECT count(*) FROM email_messages WHERE secret_link IS NOT NULL")).scalar() == 0

    a = (await client.get(f"/api/campaigns/{iv['id']}/analytics", headers=hr)).json()
    assert a["totals"]["invitations_sent"] == 3  # 'captured' by the dev backend; labelled as such in the UI
    assert (await client.get(f"/api/candidates/by-invite/{token}")).status_code == 200
    opened = [c for c in (await client.get(f"/api/campaigns/{iv['id']}/candidates", headers=hr)).json()["items"]
              if c["link_opened_at"]]
    assert len(opened) == 1
    events = (await client.get(f"/api/candidates/{opened[0]['id']}/events", headers=hr)).json()
    kinds = [e["kind"] for e in events]
    assert "invitation_queued" in kinds and "invitation_captured" in kinds and "link_opened" in kinds
    # Invitation expiry never outlives the campaign TTL (3 days here).
    exp = datetime.fromisoformat(opened[0]["invite_expires_at"])
    assert exp <= datetime.now(timezone.utc) + timedelta(days=3, minutes=1)
    assert cands  # silence unused


async def test_failed_email_is_reported_and_retried_with_new_link(client, monkeypatch):
    import smtplib
    s = get_settings()
    monkeypatch.setattr(s, "email_backend", "smtp")
    monkeypatch.setattr(s, "smtp_host", "smtp.invalid")

    class Refusing:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, m): raise smtplib.SMTPRecipientsRefused({"x": (550, b"no such user")})
    monkeypatch.setattr(smtplib, "SMTP", Refusing)
    hr = await register(client)
    iv = await _campaign(client, hr)
    await _reviewed_candidates(client, hr, iv["id"], 1)
    await client.post(f"/api/campaigns/{iv['id']}/launch", headers=hr)
    await run_campaign_job(iv["id"])
    eid = (await _sql("SELECT id FROM email_messages")).scalar()
    await deliver(str(eid))
    a = (await client.get(f"/api/campaigns/{iv['id']}/analytics", headers=hr)).json()
    assert a["totals"]["invitations_failed"] == 1 and a["totals"]["invitations_sent"] == 0
    r = await client.post(f"/api/campaigns/{iv['id']}/invitations/retry-failed", headers=hr)
    assert r.json()["queued"] == 1
    assert (await _sql("SELECT count(DISTINCT idempotency_key) FROM email_messages")).scalar() == 2


async def test_expiry_reinvite_and_automatic_report_once(client, tmp_path, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "email_backend", "file")
    monkeypatch.setattr(s, "email_outbox_dir", str(tmp_path))
    hr = await register(client)
    iv = await _campaign(client, hr)
    await _reviewed_candidates(client, hr, iv["id"], 2)
    await client.post(f"/api/campaigns/{iv['id']}/launch", headers=hr)
    await run_campaign_job(iv["id"])
    for (eid,) in (await _sql("SELECT id FROM email_messages")).all():
        await deliver(str(eid))
    first_token = None
    for f in tmp_path.glob("*.eml"):
        m = email_lib.message_from_bytes(f.read_bytes(), policy=email_lib.policy.default)
        first_token = m.get_body(("plain",)).get_content().split("/interview/invite/")[1].split()[0]
    await _sql("UPDATE candidates SET invite_expires_at = now() - interval '1 minute'")
    out = await campaign_tick()
    assert out["expired"] == 2
    assert (await client.get(f"/api/candidates/by-invite/{first_token}")).status_code == 404  # link is dead
    a = (await client.get(f"/api/campaigns/{iv['id']}/analytics", headers=hr)).json()
    assert a["totals"]["expired"] == 2 and a["totals"]["pending"] == 0
    # Everyone invited has a final state -> one automatic summary, never two.
    assert out["reports"] == 1
    assert (await campaign_tick())["reports"] == 0
    reports = (await client.get(f"/api/campaigns/{iv['id']}/reports", headers=hr)).json()
    assert len(reports) == 1 and reports[0]["trigger"] == "all_finished"
    snap = reports[0]["snapshot"]
    assert snap["totals"]["expired"] == 2 and "p0@example.test" not in str(snap)  # no contact details
    # A manual summary can be sent again and again.
    assert (await client.post(f"/api/campaigns/{iv['id']}/reports", headers=hr)).status_code == 200
    assert len((await client.get(f"/api/campaigns/{iv['id']}/reports", headers=hr)).json()) == 2

    # Re-inviting an expired candidate issues a fresh link and returns them to the pipeline.
    cid = (await client.get(f"/api/campaigns/{iv['id']}/candidates", headers=hr)).json()["items"][0]["id"]
    await _sql("UPDATE email_messages SET created_at = now() - interval '5 minutes'")  # past the resend cooldown
    r = await client.post(f"/api/candidates/{cid}/invitations", json={}, headers=hr)
    assert r.status_code == 200 and r.json()["stage"] == "invited"
    token = r.json()["invite_link"].rsplit("/", 1)[-1]
    assert (await client.get(f"/api/candidates/by-invite/{token}")).status_code == 200


async def test_deadline_closes_campaign(client):
    hr = await register(client)
    iv = await _campaign(client, hr)
    await _reviewed_candidates(client, hr, iv["id"], 1)
    await client.post(f"/api/campaigns/{iv['id']}/launch", headers=hr)
    await run_campaign_job(iv["id"])
    await _sql("UPDATE interviews SET deadline_at = now() - interval '1 minute'")
    out = await campaign_tick()
    assert out["closed"] == 1
    got = (await client.get(f"/api/interviews/{iv['id']}", headers=hr)).json()
    assert got["campaign_status"] == "closed"
    # Not started before the deadline: the invitation ends with it.
    assert out["expired"] == 1 and out["reports"] == 1


async def _completed(client, hr, iv, answers):
    """Invite through the campaign, take the interview with typed answers, evaluate (mock LLM)."""
    from tests.conftest import invited_candidate
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    c = uuid.UUID(cid)
    await interview_engine.start(c)
    for a in answers:
        await interview_engine.answer(c, a, uuid.uuid4())
    await interview_engine.end(c)
    await process_one(c)
    return cid


async def test_report_decisions_notes_and_analytics_reconcile(client):
    hr = await register(client)
    iv = await _campaign(client, hr)
    answered = await _completed(client, hr, iv, [
        "I led a backend team building REST APIs with idempotent handlers and retries on Postgres."])
    silent = await _completed(client, hr, iv, [])

    rep = (await client.get(f"/api/candidates/{answered}/report", headers=hr)).json()
    assert rep["evaluation"] is not None and rep["competencies"]
    for comp in rep["competencies"]:
        if comp["status"] == "assessed" and comp["score"] is not None:
            assert comp["evidence"], "every score must carry transcript evidence"
    assert rep["important_questions"] and rep["important_questions"][0]["answers"]
    empty = (await client.get(f"/api/candidates/{silent}/report", headers=hr)).json()
    assert empty["strengths"] == [] and all(c["score"] is None for c in empty["competencies"])
    assert len(empty["missing_evidence"]) == len(empty["competencies"])  # nothing fabricated

    ev = (await client.get(f"/api/candidates/{answered}/evaluation", headers=hr)).json()
    rec = ev["overall_recommendation"]
    decision = "reject" if rec in ("advance", "strong_advance") else "shortlist"
    r = await client.post(f"/api/candidates/{answered}/decisions", json={"decision": decision}, headers=hr)
    if rec in ("advance", "strong_advance", "reject", "borderline", "insufficient_data"):
        assert r.status_code == 422 and "against the AI recommendation" in r.text
        r = await client.post(f"/api/candidates/{answered}/decisions",
                              json={"decision": decision, "reason": "Discussed with the hiring manager"}, headers=hr)
    assert r.status_code == 200 and r.json()["overrides_ai"] is True
    r = await client.post(f"/api/candidates/{silent}/decisions", json={"decision": "human_review"}, headers=hr)
    assert r.status_code == 200 and r.json()["stage"] == "human_review"
    hist = (await client.get(f"/api/candidates/{answered}/decisions", headers=hr)).json()
    assert hist[0]["overrides_ai"] and hist[0]["ai_recommendation"] == rec and hist[0]["reason"]
    # The AI evaluation itself is untouched by the human decision.
    assert (await client.get(f"/api/candidates/{answered}/evaluation", headers=hr)).json()["overall_recommendation"] == rec
    assert (await client.post(f"/api/candidates/{answered}/notes", json={"body": "Strong on retries"},
                              headers=hr)).status_code == 200
    assert (await client.get(f"/api/candidates/{answered}/notes", headers=hr)).json()[0]["body"] == "Strong on retries"

    a = (await client.get(f"/api/campaigns/{iv['id']}/analytics", headers=hr)).json()
    t = a["totals"]
    rows = (await client.get(f"/api/campaigns/{iv['id']}/candidates", headers=hr)).json()["items"]
    assert t["completed"] == sum(1 for r in rows if r["status"] == "completed") == 2
    assert t["manual_review"] == 1 and t["shortlisted"] + t["rejected"] == 1
    assert sum(b["count"] for b in a["score_distribution"]) == sum(1 for r in rows if r["score"] is not None)
    assert a["small_sample"] is True and a["duration"]["count"] == 2
    assert sum(d["completed"] for d in a["timeline"]) == 2


async def test_export_is_formula_safe_and_audited(client):
    hr = await register(client)
    iv = await _campaign(client, hr)
    imp = await _import(client, hr, iv["id"], b"Name,Email\n=cmd|' /C calc'!A0,evil@example.test\n", name="c.csv")
    await client.put(f"/api/imports/{imp['id']}/mapping", json={"mapping": imp["mapping"]}, headers=hr)
    await run_import_job(imp["id"])
    await client.post(f"/api/imports/{imp['id']}/confirm", headers=hr)
    await run_import_job(imp["id"])
    r = await client.get(f"/api/campaigns/{iv['id']}/export?format=csv", headers=hr)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "'=cmd" in r.content.decode("utf-8-sig")
    r = await client.get(f"/api/campaigns/{iv['id']}/export?format=xlsx", headers=hr)
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(2, 1).value.startswith("'=") and ws.cell(1, 1).value == "Name"
    assert (await _sql("SELECT count(*) FROM audit_logs WHERE action = 'campaign_exported'")).scalar() == 2


async def test_campaign_routes_are_tenant_isolated(client):
    hr = await register(client)
    other = await register(client, org="Other")
    iv = await _campaign(client, hr)
    imp = await _import(client, hr, iv["id"], _xlsx([["Name", "Email"], ["A", "a@example.test"]]))
    cid = (await _completed(client, hr, iv, []))
    for method, url in [("get", f"/api/campaigns/{iv['id']}/analytics"), ("get", f"/api/campaigns/{iv['id']}/candidates"),
                        ("get", f"/api/campaigns/{iv['id']}/export"), ("post", f"/api/campaigns/{iv['id']}/launch"),
                        ("post", f"/api/campaigns/{iv['id']}/reports"), ("get", f"/api/imports/{imp['id']}"),
                        ("post", f"/api/imports/{imp['id']}/confirm"), ("get", f"/api/candidates/{cid}/report"),
                        ("get", f"/api/candidates/{cid}/access-log"), ("get", f"/api/candidates/{cid}/notes")]:
        r = await getattr(client, method)(url, headers=other)
        assert r.status_code == 404, (url, r.status_code)
    r = await client.post(f"/api/candidates/{cid}/decisions", json={"decision": "hold"}, headers=other)
    assert r.status_code == 404
    assert (await client.get("/api/campaigns", headers=other)).json() == []
    assert (await client.get("/api/campaigns/ops/health", headers=hr)).json()["window_hours"] == 24


async def test_close_role_deletes_recordings_and_import_retention(client):
    hr = await register(client)
    iv = await _campaign(client, hr)
    cid = await _completed(client, hr, iv, [])
    now = datetime.now(timezone.utc)
    org = (await _sql("SELECT org_id FROM interviews WHERE id = :i", i=iv["id"])).scalar()
    await _sql("INSERT INTO recording_segments (id, candidate_id, org_id, kind, segment, mime, started_at, status, "
               "chunks, bytes, retention_days, expires_at) VALUES (:id, :c, :o, 'session', 1, 'video/webm', :n, "
               "'complete', 0, 0, 7, :e)", id=uuid.uuid4(), c=cid, o=org, n=now, e=now + timedelta(days=7))
    r = await client.post(f"/api/campaigns/{iv['id']}/close", json={"delete_recordings": True}, headers=hr)
    assert r.status_code == 200 and r.json()["recording_segments_deleted"] == 1
    assert (await _sql("SELECT deletion_reason FROM recording_segments")).scalar() == "role_closed"
    log = (await client.get(f"/api/candidates/{cid}/access-log", headers=hr)).json()
    assert log[0]["action"] == "recording_media_deleted" and log[0]["detail"]["reason"] == "role_closed"
    # Closed campaigns take no new imports.
    r = await client.post(f"/api/campaigns/{iv['id']}/imports",
                          files=[("file", ("c.csv", b"Name,Email\nA,a@example.test\n", "text/csv"))], headers=hr)
    assert r.status_code == 409

    iv2 = await _campaign(client, hr)
    imp = await _import(client, hr, iv2["id"], _xlsx([["Name", "Email"], ["A", "a@example.test"]]))
    assert imp["file_stored"] is True
    await _sql("UPDATE candidate_imports SET updated_at = now() - interval '3 days'")
    async with async_session() as db:
        counts = await purge_expired(db)
        await db.commit()
    assert counts.import_files == 1
    imp = (await client.get(f"/api/imports/{imp['id']}", headers=hr)).json()
    assert imp["file_stored"] is False and imp["status"] == "expired"


async def test_assessment_plan_falls_back_to_job_fields_and_is_editable(client):
    hr = await register(client)
    iv = await _campaign(client, hr, description="Build APIs in Go and Postgres.", required_skills=["Go", "Postgres"])
    plan = (await client.post(f"/api/campaigns/{iv['id']}/analysis/generate", headers=hr)).json()
    assert plan["source"] == "job_fields"  # mock LLM: no invented content, only what the recruiter entered
    assert "Go" in plan["knowledge_areas"] and plan["claims_to_verify"]
    comp = plan["competencies"][0]["name"]
    edited = {**{k: plan[k] for k in ("knowledge_areas", "problem_solving", "communication",
                                      "experience_expectations", "claims_to_verify")},
              "competencies": [{"name": comp, "what_good_looks_like": "Explains trade-offs with examples"},
                               {"name": "not_a_competency", "what_good_looks_like": "x"}]}
    r = await client.put(f"/api/campaigns/{iv['id']}/analysis", json=edited, headers=hr)
    assert r.status_code == 200 and [c["name"] for c in r.json()["competencies"]] == [comp]
    got = (await client.get(f"/api/interviews/{iv['id']}", headers=hr)).json()
    assert got["competency_descriptions"][comp] == "Explains trade-offs with examples"
    assert got["blueprint_has_draft_changes"] is True and got["job_analysis"]["edited_by_recruiter"] is True
    async with async_session() as db:
        row = (await db.execute(Interview.__table__.select().where(Interview.id == uuid.UUID(iv["id"])))).first()
        assert row is not None
    assert analytics is not None
