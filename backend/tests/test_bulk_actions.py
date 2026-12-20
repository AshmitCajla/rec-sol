"""Bulk recruiter actions (decisions, reminders) and the evidence-backed comparison view."""
import uuid
import pytest
from sqlalchemy import select
from app.database import async_session
from app.models import AuditLog, Candidate, EmailMessage
from app.services.eval_queue import process_one
from tests.conftest import register, create_interview
from tests.test_phase5_evaluation import ANSWER, fixed_evaluator, interviewed, proposal

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _two_evaluated(client, hr, monkeypatch):
    iv = await create_interview(client, hr)
    first = iv["question_bank"][0]["competency"]
    a = await interviewed(client, hr, iv, [ANSWER], name="Asha")
    b = await interviewed(client, hr, iv, [ANSWER], name="Bilal")
    fixed_evaluator(monkeypatch, lambda: proposal({first: (4, ["make every consumer idempotent"])}))
    for cid in (a, b):
        await process_one(uuid.UUID(cid))
    return iv, a, b, first


async def test_bulk_decisions_are_reviews_with_reasons_and_reject_needs_confirmation(client, monkeypatch):
    hr = await register(client)
    iv, a, b, _ = await _two_evaluated(client, hr, monkeypatch)
    r = await client.post(f"/api/interviews/{iv['id']}/candidates/add", json={"name": "Nobody yet"}, headers=hr)
    not_interviewed = r.json()["candidate_id"]
    url = f"/api/interviews/{iv['id']}/decisions"
    body = {"candidate_ids": [a, b], "decision": "reject", "feedback": "Role filled internally"}
    assert (await client.post(url, json=body, headers=hr)).status_code == 422  # not confirmed
    r = await client.post(url, json={**body, "decision": "advance", "candidate_ids": [a, not_interviewed]}, headers=hr)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["updated"] == 1 and out["skipped"] == 1
    assert "No evaluation" in [x for x in out["results"] if x["candidate_id"] == not_interviewed][0]["reason"]
    r = await client.post(url, json={**body, "candidate_ids": [b], "confirm": True}, headers=hr)
    assert r.json()["updated"] == 1
    async with async_session() as db:
        stages = dict((await db.execute(select(Candidate.id, Candidate.stage).where(
            Candidate.id.in_([uuid.UUID(a), uuid.UUID(b)])))).all())
        audits = (await db.execute(select(AuditLog.action).where(AuditLog.target_id == uuid.UUID(iv["id"]),
                                                                AuditLog.action == "bulk_decision"))).scalars().all()
    assert stages[uuid.UUID(a)] == "advanced" and stages[uuid.UUID(b)] == "rejected" and len(audits) == 2
    ev = (await client.get(f"/api/candidates/{b}/evaluation", headers=hr)).json()
    reviews = (await client.get(f"/api/evaluations/{ev['id']}/reviews", headers=hr)).json()
    assert reviews[-1]["decision"] == "reject" and reviews[-1]["feedback"] == "Role filled internally"
    # Another organisation cannot touch these candidates.
    other = await register(client)
    r = await client.post(url, json={**body, "decision": "hold"}, headers=other)
    assert r.status_code == 404


async def test_comparison_shows_evidence_not_just_scores(client, monkeypatch):
    hr = await register(client)
    iv, a, b, first = await _two_evaluated(client, hr, monkeypatch)
    cmp = (await client.get(f"/api/interviews/{iv['id']}/comparison", headers=hr)).json()
    row = next(r for r in cmp["candidates"] if r["candidate_id"] == a)
    assert row["scores"][first]["evidence_quote"] == "make every consumer idempotent"
    assert row["missing_evidence"] and "weaknesses" in row and row["strengths"] == [first]


async def test_bulk_reminder_only_reaches_invited_candidates(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    invited = (await client.post(f"/api/interviews/{iv['id']}/candidates/add",
                                 json={"name": "Inv", "email": "inv@example.com"}, headers=hr)).json()["candidate_id"]
    async with async_session() as db:  # sent a while ago (outside the resend cooldown)
        from sqlalchemy import update
        from datetime import datetime, timedelta, timezone
        await db.execute(update(EmailMessage).where(EmailMessage.candidate_id == uuid.UUID(invited))
                         .values(created_at=datetime.now(timezone.utc) - timedelta(hours=1)))
        await db.commit()
    r = await client.post(f"/api/interviews/{iv['id']}/invitations",
                          json={"candidate_ids": [invited, str(uuid.uuid4())], "reminder": True}, headers=hr)
    assert r.status_code == 200, r.text
    assert r.json()["queued"] == 1 and r.json()["skipped"] == 1
    async with async_session() as db:
        kinds = (await db.execute(select(EmailMessage.kind).where(EmailMessage.candidate_id == uuid.UUID(invited)))).scalars().all()
        sent = (await db.execute(select(Candidate.reminders_sent).where(Candidate.id == uuid.UUID(invited)))).scalar_one()
    assert "reminder" in kinds and sent == 1
