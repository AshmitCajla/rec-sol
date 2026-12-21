import asyncio
import json
import uuid
import pytest
import websockets
from sqlalchemy import select, func
from app.database import async_session
from app.models import Message, AuditLog, Conversation
from app.redis_client import get_redis
from app.services.eval_queue import QUEUE_KEY, process_one
from app.services.limiter import DistributedLimiter, ProviderBusy
from app.services.ai_interviewer import interview_engine
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")

SKIP = {"pong", "processing", "transcription", "status", "interviewer_audio", "interviewer_audio_end", "interviewer_audio_chunk", "stt_segment", "setup_state"}


class Session:
    def __init__(self, server, cid, token):
        self.url, self.token = f"ws://{server}/ws/interview/{cid}", token

    async def __aenter__(self):
        self.ws = await websockets.connect(self.url)
        await self.ws.send(json.dumps({"type": "auth", "token": self.token}))
        self.connected = await self.recv()
        assert self.connected["type"] == "connected"
        return self

    async def __aexit__(self, *exc):
        await self.ws.close()

    async def send(self, **msg):
        await self.ws.send(json.dumps(msg))

    async def recv(self, timeout=10):
        while True:
            msg = json.loads(await asyncio.wait_for(self.ws.recv(), timeout))
            if msg["type"] not in SKIP:
                return msg

    async def answer(self, text, turn_id=None):
        turn_id = turn_id or str(uuid.uuid4())
        await self.send(type="candidate_answer", text=text, turn_id=turn_id)
        return await self.recv(), turn_id


async def message_count(cid):
    async with async_session() as db:
        conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == uuid.UUID(cid)))).scalar_one()
        return (await db.execute(select(func.count()).select_from(Message).where(Message.conversation_id == conv.id))).scalar()


async def test_full_hiring_workflow(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    bank = iv["question_bank"]

    async with Session(live_server, cid, token) as s:
        assert s.connected["required_signals"] == ["camera"]
        await s.send(type="proctoring_signal", camera=True, screen=False)
        assert (await s.recv())["type"] == "resumed"
        await s.send(type="start_interview")
        first = await s.recv()
        assert first["kind"] == "question" and first["competency"] == bank[0]["competency"]
        assert bank[0]["question"] in first["text"]

        seen = [first["competency"]]
        for i in range(len(bank)):
            reply, _ = await s.answer(f"For question {i} I would profile the system carefully and explain trade-offs number {i}.")
            if reply["kind"] == "closing":
                break
            seen.append(reply["competency"])
        assert reply["kind"] == "closing"
        assert (await s.recv())["type"] == "interview_complete"

    # Blueprint order is preserved: every competency asked, in order.
    assert seen == [q["competency"] for q in bank]

    payload = json.loads(await get_redis().rpop(QUEUE_KEY))
    assert payload["candidate_id"] == cid
    await process_one(uuid.UUID(cid))

    ev = (await client.get(f"/api/candidates/{cid}/evaluation", headers=hr)).json()
    assert ev["coverage"] == pytest.approx(1.0)
    assert all(e["status"] == "assessed" and e["evidence_quotes"] for e in ev["evidence"])
    assert ev["overall_score"] == pytest.approx(4.0)

    transcript = (await client.get(f"/api/candidates/{cid}/transcript", headers=hr)).json()
    assert all(m["competency"] for m in transcript if m["kind"] in ("question", "answer"))

    r = await client.post(f"/api/evaluations/{ev['id']}/review", json={"decision": "advance", "feedback": "Solid"}, headers=hr)
    assert r.status_code == 200 and r.json()["decision"] == "advance"
    comparison = (await client.get(f"/api/interviews/{iv['id']}/comparison", headers=hr)).json()
    assert comparison["candidates"][0]["decision"] == "advance"

    async with async_session() as db:
        actions = set((await db.execute(select(AuditLog.action))).scalars())
    assert {"interview_created", "blueprint_approved", "candidate_added", "recruiter_review_added"} <= actions


async def test_duplicate_turn_is_idempotent(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    async with Session(live_server, cid, token) as s:
        await s.send(type="start_interview")
        await s.recv()
        first, turn_id = await s.answer("My answer about debugging production latency issues.")
        before = await message_count(cid)
        again, _ = await s.answer("My answer about debugging production latency issues.", turn_id)
        assert again["replayed"] is True and again["text"] == first["text"]
        assert await message_count(cid) == before


async def test_reconnect_resumes_without_losing_progress(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    async with Session(live_server, cid, token) as s:
        await s.send(type="start_interview")
        await s.recv()
        q2, _ = await s.answer("Answer one about my background in backend systems.")
    await asyncio.sleep(0.2)
    before = await message_count(cid)
    async with Session(live_server, cid, token) as s:
        assert s.connected["state"] == "reconnecting"
        await s.send(type="start_interview")
        resumed = await s.recv()
        assert resumed["replayed"] and q2["text"] in resumed["text"]
        nxt, _ = await s.answer("Answer two about a hard debugging problem I solved.")
        assert nxt["kind"] == "question" and nxt["competency"] == iv["question_bank"][2]["competency"]
    assert await message_count(cid) == before + 2


async def test_signal_loss_pauses_session_and_accommodation_lifts_requirement(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr, proctoring_mode="strict")
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    async with Session(live_server, cid, token) as s:
        assert s.connected["required_signals"] == ["camera", "screen"]
        await s.send(type="start_interview")
        await s.recv()
        await s.send(type="proctoring_signal", camera=True, screen=False)
        paused = await s.recv()
        assert paused["type"] == "paused" and paused["missing"] == ["screen"]
        err, _ = await s.answer("This answer must not be accepted while paused.")
        assert err["type"] == "error" and err["code"] == "paused"
        await s.send(type="proctoring_signal", camera=True, screen=True)
        assert (await s.recv())["type"] == "resumed"
        ok, _ = await s.answer("Now my answer is accepted after resuming the session.")
        assert ok["type"] == "interviewer_message"

    cid2, token2, _ = await invited_candidate(client, hr, iv["id"], name="Accommodated")
    await client.patch(f"/api/candidates/{cid2}", json={"proctoring_accommodation": True,
                                                         "accommodation_notes": "screen reader"}, headers=hr)
    async with Session(live_server, cid2, token2) as s:
        assert s.connected["required_signals"] == []


async def test_second_connection_takes_over_session(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    async with Session(live_server, cid, token) as old:
        async with Session(live_server, cid, token) as new:
            await old.send(type="ping")
            assert (await old.recv())["type"] == "session_replaced"
            assert (await old.recv())["code"] == 4409
            await new.send(type="ping")
            assert json.loads(await new.ws.recv())["type"] == "pong"


async def test_consent_required_before_start(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"], consent=False)
    async with Session(live_server, cid, token) as s:
        await s.send(type="start_interview")
        err = await s.recv()
        assert err["type"] == "error" and err["code"] == "consent_required"


async def test_provider_saturation_returns_busy_and_retry_succeeds(client, live_server, monkeypatch):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    real_answer = interview_engine.answer
    calls = {"n": 0}

    async def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ProviderBusy("llm")
        return await real_answer(*args, **kwargs)

    monkeypatch.setattr(interview_engine, "answer", flaky)
    async with Session(live_server, cid, token) as s:
        await s.send(type="start_interview")
        await s.recv()
        busy, turn_id = await s.answer("An answer sent while providers are saturated.")
        assert busy["type"] == "busy" and busy["retry_after"] > 0
        ok, _ = await s.answer("An answer sent while providers are saturated.", turn_id)
        assert ok["type"] == "interviewer_message"


async def test_distributed_limiter_bounds_concurrency():
    limiter = DistributedLimiter("test", capacity=2)
    async with limiter.slot(1):
        async with limiter.slot(1):
            assert await limiter.in_use() == 2
            with pytest.raises(ProviderBusy):
                async with limiter.slot(0.3):
                    pass
    assert await limiter.in_use() == 0


async def test_blueprint_rules(client):
    hr = await register(client)
    iv = await create_interview(client, hr, approve=False)
    bank = [q for q in iv["question_bank"] if q["competency"] != "role_specific"]
    r = await client.patch(f"/api/interviews/{iv['id']}", json={"question_bank": bank}, headers=hr)
    assert r.status_code == 200
    r = await client.post(f"/api/interviews/{iv['id']}/blueprint/approve", headers=hr)
    assert r.status_code == 422 and "role_specific" in r.text

    approved = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, approved["id"])
    await interview_engine.start(uuid.UUID(cid))
    # Editing after a candidate started never changes the published version: it becomes a pending draft,
    # the started candidate stays pinned to v1 and v1's content is unchanged.
    r = await client.patch(f"/api/interviews/{approved['id']}", json={"question_bank": bank}, headers=hr)
    assert r.status_code == 200
    body = r.json()
    assert body["blueprint_has_draft_changes"] is True and body["current_blueprint_version"] == 1
    assert body["blueprint_status"] == "active"
    v1 = (await client.get(f"/api/interviews/{approved['id']}/blueprint/versions/1", headers=hr)).json()
    assert len(v1["question_bank"]) == len(approved["question_bank"])
    cand = (await client.get(f"/api/candidates/{cid}", headers=hr)).json()
    assert cand["blueprint_version_id"] == body["current_blueprint_version_id"]


async def test_hr_can_correct_and_verify_parsed_profile(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    r = await client.patch(f"/api/candidates/{cid}", json={"name": "Asha R. Rao", "resume_skills": ["Go", "Postgres"],
                                                            "verified": True}, headers=hr)
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Asha R. Rao" and body["profile_verified_at"] and body["resume_skills"] == ["Go", "Postgres"]


async def test_transient_redis_error_does_not_drop_session(client, live_server, monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError
    from app.services.sessions import sessions
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    real_touch, calls = sessions.touch, {"n": 0}

    async def flaky_touch(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RedisConnectionError("Connection reset by peer")
        return await real_touch(*a, **kw)

    monkeypatch.setattr(sessions, "touch", flaky_touch)
    async with Session(live_server, cid, token) as s:
        await s.send(type="start_interview")
        assert (await s.recv())["type"] == "interviewer_message"
        reply, _ = await s.answer("An answer sent while Redis is briefly unavailable.")
        assert reply["type"] == "interviewer_message"
