"""Campaign settings and automatic candidate reminders (no real email: the test outbox only)."""
import uuid
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import select, update
from app.database import async_session
from app.models import Candidate, EmailMessage, AuditLog
from app.services.reminders import send_due_reminders
from tests.conftest import register, create_interview

pytestmark = pytest.mark.asyncio(loop_scope="session")
RULES = {"enabled": True, "first_after_hours": 24, "every_hours": 48, "max_reminders": 2,
         "deadline_hours_before": 24, "include_started": True}


async def _add(client, hr, iv_id, name="Neha", email=None):
    r = await client.post(f"/api/interviews/{iv_id}/candidates/add",
                          json={"name": name, "email": email or f"{uuid.uuid4().hex[:6]}@example.com"}, headers=hr)
    assert r.status_code == 200, r.text
    return r.json()["candidate_id"], r.json()["invite_link"].rsplit("/", 1)[-1]


async def _age(cid, **hours_ago):
    now = datetime.now(timezone.utc)
    async with async_session() as db:
        await db.execute(update(Candidate).where(Candidate.id == uuid.UUID(cid)).values(
            **{k: now - timedelta(hours=h) for k, h in hours_ago.items()}))
        await db.commit()


async def _run(now=None):
    async with async_session() as db:
        out = await send_due_reminders(db, now=now)
        await db.commit()
    return out


async def _reminders(cid):
    async with async_session() as db:
        return (await db.execute(select(EmailMessage).where(EmailMessage.candidate_id == uuid.UUID(cid),
                                                            EmailMessage.kind == "reminder"))).scalars().all()


async def test_campaign_settings_are_validated_and_saved(client):
    hr = await register(client)
    iv = await create_interview(client, hr, department="Platform", location="Bengaluru",
                                invite_expiry_days=5, reminder_rules=RULES)
    assert iv["department"] == "Platform" and iv["location"] == "Bengaluru" and iv["language"] == "en-IN"
    assert iv["invite_expiry_days"] == 5 and iv["reminder_rules"]["max_reminders"] == 2
    bad = await client.patch(f"/api/interviews/{iv['id']}", json={"language": "fr-FR"}, headers=hr)
    assert bad.status_code == 422  # only languages the speech providers were verified for
    past = await client.patch(f"/api/interviews/{iv['id']}",
                              json={"expires_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()}, headers=hr)
    assert past.status_code == 422
    too_many = await client.patch(f"/api/interviews/{iv['id']}", json={"reminder_rules": {**RULES, "max_reminders": 9}},
                                  headers=hr)
    assert too_many.status_code == 422
    deadline = datetime.now(timezone.utc) + timedelta(days=2)
    ok = await client.patch(f"/api/interviews/{iv['id']}", json={"expires_at": deadline.isoformat()}, headers=hr)
    assert ok.status_code == 200
    # The invitation expires with the campaign deadline, not 5 days later.
    cid, _ = await _add(client, hr, iv["id"])
    r = await client.post(f"/api/candidates/{cid}/invitations", json={"send_email": False}, headers=hr)
    assert r.status_code == 200, r.text
    assert abs(datetime.fromisoformat(r.json()["expires_at"]) - deadline) < timedelta(seconds=5)


async def test_reminders_follow_the_rules_and_never_duplicate(client):
    hr = await register(client)
    iv = await create_interview(client, hr, reminder_rules=RULES)
    cid, old_token = await _add(client, hr, iv["id"])
    await _age(cid, invited_at=2)
    assert (await _run())["queued"] == 0  # first reminder only after 24 h
    await _age(cid, invited_at=30)
    out = await _run()
    assert out["queued"] == 1 and out["by_kind"] == {"not_started": 1}
    assert (await _run())["queued"] == 0  # spaced 48 h apart: no duplicate
    [msg] = await _reminders(cid)
    assert msg.interview_id == uuid.UUID(iv["id"]) and msg.status == "queued" and "Reminder" in msg.subject
    # The old link stops working; the reminder carries a new one.
    assert (await client.get(f"/api/candidates/by-invite/{old_token}")).status_code in (401, 404, 410)
    await _age(cid, last_reminder_at=49)
    async with async_session() as db:  # the first reminder email was "sent" 49 h ago too (resend cooldown)
        await db.execute(update(EmailMessage).where(EmailMessage.candidate_id == uuid.UUID(cid))
                         .values(created_at=datetime.now(timezone.utc) - timedelta(hours=49)))
        await db.commit()
    assert (await _run())["queued"] == 1
    await _age(cid, last_reminder_at=100)
    assert (await _run())["queued"] == 0  # max_reminders = 2 reached
    async with async_session() as db:
        logs = (await db.execute(select(AuditLog).where(AuditLog.target_id == uuid.UUID(cid),
                                                        AuditLog.action == "candidate_reminder_sent"))).scalars().all()
    assert len(logs) == 2 and all(l.meta["automatic"] for l in logs)


async def test_no_reminders_when_closed_finished_withdrawn_or_disabled(client):
    hr = await register(client)
    iv = await create_interview(client, hr, reminder_rules=RULES)
    done, _ = await _add(client, hr, iv["id"], "Done")
    gone, _ = await _add(client, hr, iv["id"], "Gone")
    live, _ = await _add(client, hr, iv["id"], "Live")
    for cid in (done, gone, live):
        await _age(cid, invited_at=30)
    async with async_session() as db:
        await db.execute(update(Candidate).where(Candidate.id == uuid.UUID(done)).values(stage="completed"))
        await db.execute(update(Candidate).where(Candidate.id == uuid.UUID(gone)).values(stage="withdrawn"))
        await db.commit()
    off = await create_interview(client, hr, reminder_rules={**RULES, "enabled": False})
    quiet, _ = await _add(client, hr, off["id"], "Quiet")
    await _age(quiet, invited_at=30)
    closed = await client.patch(f"/api/interviews/{iv['id']}", json={"status": "archived"}, headers=hr)
    assert closed.status_code == 200
    assert (await _run())["queued"] == 0  # campaign closed: not even the live candidate
    await client.patch(f"/api/interviews/{iv['id']}", json={"status": "active"}, headers=hr)
    out = await _run()
    assert out["queued"] == 1, out
    assert len(await _reminders(live)) == 1
    assert not await _reminders(done) and not await _reminders(gone) and not await _reminders(quiet)


async def test_deadline_reminder_is_sent_once(client):
    hr = await register(client)
    iv = await create_interview(client, hr, reminder_rules={**RULES, "first_after_hours": 200})
    deadline = datetime.now(timezone.utc) + timedelta(hours=10)
    await client.patch(f"/api/interviews/{iv['id']}", json={"expires_at": deadline.isoformat()}, headers=hr)
    cid, _ = await _add(client, hr, iv["id"])
    await _age(cid, invited_at=2)
    out = await _run()
    assert out["by_kind"] == {"deadline": 1}
    await _age(cid, last_reminder_at=60)
    assert (await _run())["queued"] == 0  # only one deadline nudge; regular cadence not due (200 h)
    [msg] = await _reminders(cid)
    assert "deadline" in msg.body_text
