"""Campaign report reconciles with candidate records; summary email: manual send, cooldown, automatic once."""
import uuid
import pytest
from sqlalchemy import select
from app.database import async_session
from app.models import EmailMessage
from app.routers.reports import maybe_send_automatic_summary
from app.services.ai_interviewer import interview_engine
from app.services.eval_queue import process_one
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _finish(cid: str):
    c = uuid.UUID(cid)
    await interview_engine.start(c)
    await interview_engine.answer(c, "I designed idempotent APIs on PostgreSQL with retries and monitoring.", uuid.uuid4())
    await interview_engine.end(c)
    await process_one(c)


async def test_empty_job_has_no_fabricated_numbers(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    r = (await client.get(f"/api/interviews/{iv['id']}/report", headers=hr)).json()
    assert r["totals"]["candidates"] == 0 and r["score_distribution"] == [] and r["leaders"] == []
    assert r["rates"] == {"invite_to_start": None, "completion": None} and r["average_duration_minutes"] is None


async def test_report_reconciles_and_summary_emails(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    a, _, _ = await invited_candidate(client, hr, iv["id"], name="Done Person")
    b, _, _ = await invited_candidate(client, hr, iv["id"], name="Waiting Person")
    await _finish(a)

    r = (await client.get(f"/api/interviews/{iv['id']}/report", headers=hr)).json()
    t = r["totals"]
    cands = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()
    assert t["candidates"] == len(cands) == 2
    assert t["completed"] == sum(1 for c in cands if c["completed_at"]) == 1
    assert t["started"] == 1 and r["rates"]["completion"] == 1.0 and r["rates"]["invite_to_start"] == 0.5
    assert sum(b_["count"] for b_ in r["score_distribution"]) == 1
    assert [x["name"] for x in r["leaders"]] == ["Done Person"]

    # Not automatic while someone can still take the interview.
    assert await maybe_send_automatic_summary(uuid.UUID(iv["id"])) is False

    # Manual send, then the one-minute cooldown.
    s = await client.post(f"/api/interviews/{iv['id']}/report/email", headers=hr)
    assert s.status_code == 200 and s.json()["status"] == "queued"
    assert (await client.post(f"/api/interviews/{iv['id']}/report/email", headers=hr)).status_code == 429
    async with async_session() as db:
        msg = (await db.execute(select(EmailMessage).where(EmailMessage.id == uuid.UUID(s.json()["email_id"])))).scalar_one()
        assert "Done Person" in msg.body_text and "@" not in msg.body_text.split("Open the dashboard")[0].replace(msg.to_email, "")

    # Once the last candidate finishes, exactly one automatic summary goes out.
    await _finish(b)
    assert await maybe_send_automatic_summary(uuid.UUID(iv["id"])) in (True, False)  # may already have been sent
    assert await maybe_send_automatic_summary(uuid.UUID(iv["id"])) is False
    async with async_session() as db:
        auto = (await db.execute(select(EmailMessage).where(
            EmailMessage.interview_id == uuid.UUID(iv["id"]), EmailMessage.created_by.is_(None)))).scalars().all()
    assert len(auto) == 1

    statuses = (await client.get(f"/api/interviews/{iv['id']}/report/emails", headers=hr)).json()
    assert len(statuses) == 2
    other = await register(client)
    assert (await client.get(f"/api/interviews/{iv['id']}/report", headers=other)).status_code == 404
    assert (await client.post(f"/api/interviews/{iv['id']}/report/email", headers=other)).status_code == 404
