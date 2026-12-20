"""Phase 7: honest, accessible proctoring policy; recovery events; paused time excluded from the budget;
integrity signals never reach the evaluator."""
import uuid
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import text
from app.database import engine
from app.services.ai_interviewer import interview_engine, active_elapsed, MAX_EXCLUDED_PAUSE_SECONDS
from app.services.eval_queue import process_one
from app.services.llm_service import llm_gateway
from app.services.proctoring import policy, required_signals
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def _sql(q, **p):
    async with engine.begin() as conn:
        return await conn.execute(text(q), p)


async def _conv(cid):
    return (await _sql("SELECT * FROM conversations WHERE candidate_id = :c", c=uuid.UUID(cid))).mappings().one()


async def test_policy_per_mode_and_accommodation():
    strict, standard, off = policy("strict"), policy("standard"), policy("off")
    assert strict["required"] == ["camera", "screen"] and strict["blocks_copy_paste_in_page"] is True
    assert standard["required"] == ["camera"] and standard["blocks_copy_paste_in_page"] is False
    assert off["required"] == [] and off["monitored"] == [] and not off["pauses_on_signal_loss"]
    acc = policy("strict", accommodated=True)
    assert acc["required"] == [] and acc["blocks_copy_paste_in_page"] is False and acc["monitored"]
    assert required_signals("strict", True) == set()
    assert "The camera is not used" in acc["not_recorded"]
    # Disclosures: the recording covers exactly what the mode uses; browsers cannot see app switching.
    assert any("camera video" in x.lower() for x in strict["recorded"])
    assert any("shared screen" in x for x in strict["recorded"])
    # Like a video call, every mode records camera and audio; an accommodation waives the camera.
    assert off["records_camera"] and any("camera video" in x.lower() for x in off["recorded"])
    assert not any("screen" in x for x in off["recorded"]) and any("microphone" in x for x in off["recorded"])
    assert not acc["records_camera"] and not any("camera" in x.lower() for x in acc["recorded"])
    assert any("Alt+Tab" in x for x in strict["cannot_detect"])
    assert not any("event" in x for x in off["transmitted"])


async def test_entry_returns_policy_with_accommodation(client):
    hr = await register(client)
    iv = await create_interview(client, hr, proctoring_mode="strict")
    r = await client.post(f"/api/interviews/{iv['id']}/candidates/add", json={"name": "Lee", "email": "l@x.io"}, headers=hr)
    invite = r.json()["invite_link"].rsplit("/", 1)[-1]
    cid = r.json()["candidate_id"]
    entry = (await client.post(f"/api/candidates/by-invite/{invite}/session")).json()
    assert entry["proctoring_policy"]["required"] == ["camera", "screen"]
    r = await client.patch(f"/api/candidates/{cid}", headers=hr, json={"proctoring_accommodation": True})
    assert r.status_code == 200, r.text
    entry = (await client.post(f"/api/candidates/by-invite/{invite}/session")).json()
    assert entry["proctoring_policy"]["required"] == [] and entry["proctoring_policy"]["accommodated"] is True


async def test_recovery_events_are_accepted_and_deduplicated(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    h = {"Authorization": f"Bearer {token}"}
    for t in ("tab_hidden", "tab_visible", "camera_interrupted", "camera_restored", "fullscreen_restored"):
        assert (await client.post(f"/api/candidates/{cid}/violations", json={"type": t}, headers=h)).json()["status"] == "logged"
    assert (await client.post(f"/api/candidates/{cid}/violations", json={"type": "tab_hidden"}, headers=h)).json()["status"] == "deduplicated"
    assert (await client.post(f"/api/candidates/{cid}/violations", json={"type": "cheating"}, headers=h)).status_code == 400
    tl = (await client.get(f"/api/candidates/{cid}/timeline", headers=hr)).json()
    assert {"tab_visible", "camera_restored"} <= {e["type"] for e in tl["events"]}
    assert tl["policy"]["mode"] == "standard"


async def test_paused_time_does_not_count_against_the_budget(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    c = uuid.UUID(cid)
    await interview_engine.start(c)
    await _sql("UPDATE candidates SET started_at = now() - interval '5 minutes' WHERE id = :c", c=c)

    # Camera lost for 3 minutes, then restored.
    await interview_engine.set_pause(c, "missing:camera")
    await _sql("UPDATE conversations SET paused_at = now() - interval '3 minutes' WHERE candidate_id = :c", c=c)
    conv = await _conv(cid)
    assert conv["state"] == "PAUSED"
    await interview_engine.set_pause(c, None)
    conv = await _conv(cid)
    assert conv["paused_at"] is None and 175 <= conv["paused_seconds"] <= 185

    # Connection dropped for 2 minutes, then the candidate reconnects.
    await interview_engine.mark_disconnected(c)
    await _sql("UPDATE conversations SET paused_at = now() - interval '2 minutes' WHERE candidate_id = :c", c=c)
    await interview_engine.start(c)
    conv = await _conv(cid)
    assert conv["paused_at"] is None and 295 <= conv["paused_seconds"] <= 305

    class C:  # active time = 5 min wall - 5 min paused
        started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert active_elapsed(type("V", (), {"paused_seconds": conv["paused_seconds"], "paused_at": None})(), C, datetime.now(timezone.utc)) < 10

    tl = (await client.get(f"/api/candidates/{cid}/timeline", headers=hr)).json()
    assert 295 <= tl["paused_seconds"] <= 305


async def test_excluded_pause_time_is_capped():
    now = datetime.now(timezone.utc)

    class Cand:
        started_at = now - timedelta(minutes=40)

    class Conv:
        paused_seconds = 30 * 60
        paused_at = None
    assert active_elapsed(Conv, Cand, now) == pytest.approx(40 * 60 - MAX_EXCLUDED_PAUSE_SECONDS, abs=1)

    class Open:  # an open pause that started before the interview counts only from the start
        paused_seconds = 0
        paused_at = now - timedelta(hours=2)
    assert active_elapsed(Open, Cand, now) == pytest.approx(40 * 60 - MAX_EXCLUDED_PAUSE_SECONDS, abs=1)


async def test_integrity_events_never_reach_the_evaluator(client, monkeypatch):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    c = uuid.UUID(cid)
    await client.post(f"/api/candidates/{cid}/violations", json={"type": "tab_hidden", "details": "MARKER-EVENT-551"},
                      headers={"Authorization": f"Bearer {token}"})
    await interview_engine.start(c)
    await interview_engine.answer(c, "I would use idempotent consumers with a retry queue.", uuid.uuid4())
    await interview_engine.end(c)
    seen = []
    original = llm_gateway.call_structured

    async def spy(messages, schema, **kw):
        seen.append(str(messages))
        return await original(messages=messages, schema=schema, **kw)
    monkeypatch.setattr(llm_gateway, "call_structured", spy)
    await process_one(c)
    assert seen and not any("MARKER-EVENT-551" in s or "tab_hidden" in s for s in seen)
