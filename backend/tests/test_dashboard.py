"""Recruiter overview counts, awaiting-decision list, and org isolation."""
import uuid
import pytest
from app.services.ai_interviewer import interview_engine
from app.services.eval_queue import process_one
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_dashboard_summary(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    done, _, _ = await invited_candidate(client, hr, iv["id"], name="Done Person")
    await invited_candidate(client, hr, iv["id"], name="Waiting Person")
    c = uuid.UUID(done)
    await interview_engine.start(c)
    await interview_engine.answer(c, "I designed idempotent APIs on PostgreSQL with retries and monitoring.", uuid.uuid4())
    await interview_engine.end(c)
    await process_one(c)

    d = (await client.get("/api/dashboard", headers=hr)).json()
    assert d["awaiting_decision_total"] == 1
    [row] = d["awaiting_decision"]
    assert row["name"] == "Done Person" and row["recommendation"] and row["interview_title"] == iv["title"]
    assert d["completed_last_7_days"] == 1
    assert sum(d["stages"].values()) == 2
    assert d["per_interview"][iv["id"]]["recommendations"]

    other = await register(client)  # another organisation sees nothing of this one
    d2 = (await client.get("/api/dashboard", headers=other)).json()
    assert d2["stages"] == {} and d2["awaiting_decision"] == [] and d2["per_interview"] == {}
    assert (await client.get("/api/dashboard")).status_code in (401, 403)
