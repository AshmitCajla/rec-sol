"""Phase 4: Gnani adapter against a fake built from the documented contract, voice-failure handling,
and per-component turn latency. None of this calls the real Gnani service."""
import asyncio
import base64
import json
import uuid
import pytest
import websockets
from sqlalchemy import text
from app.database import engine
from app.services import stt_service as stt_mod
from app.services.stt_service import stt_service, STTUnavailable, STTBusy, AudioRejected, split_wav
from app.services.tts_service import tts_service
from tests.conftest import register, create_interview, invited_candidate
from tests.fake_gnani import FakeGnani, make_wav

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def gnani(monkeypatch):
    fake = FakeGnani()
    monkeypatch.setattr(tts_service.settings, "gnani_tts_mode", "rest")  # this fake implements the REST endpoint
    for svc in (stt_service, tts_service):
        monkeypatch.setattr(svc.settings, "gnani_api_key", fake.key)
        monkeypatch.setattr(svc, "transport", fake.transport())
        svc.reset_client()
        svc.breaker.reset()
    monkeypatch.setattr(stt_mod, "RETRY_DELAY_SECONDS", 0)
    yield fake
    for svc in (stt_service, tts_service):
        svc.reset_client()
        svc.breaker.reset()


async def _rows(q, **p):
    async with engine.connect() as c:
        return [dict(r._mapping) for r in (await c.execute(text(q), p))]


async def test_stt_request_matches_documented_contract(gnani):
    gnani.transcripts = ["I used Kafka with idempotent consumers."]
    result = await stt_service.transcribe(make_wav(3), "audio/wav")
    assert result.text == "I used Kafka with idempotent consumers."
    assert result.chunks == 1 and result.audio_seconds == 3
    req = gnani.stt_requests[0]
    assert req["language_code"] == "en-IN" and req["model"] == "prisma-v3.0" and req["format"] == "transcribe"


async def test_long_answers_are_split_under_the_30s_limit_and_joined_in_order(gnani):
    gnani.transcripts = ["first part", "second part", "third part"]
    result = await stt_service.transcribe(make_wav(70), "audio/wav")
    assert result.text == "first part second part third part"
    assert result.chunks == 3
    assert all(r["seconds"] <= 30 for r in gnani.stt_requests)
    assert sum(r["seconds"] for r in gnani.stt_requests) == pytest.approx(70, abs=0.01)


async def test_stt_errors_never_become_text(gnani):
    gnani.fail_next = [429]  # retried once, then succeeds
    gnani.transcripts = ["ok"]
    assert (await stt_service.transcribe(make_wav(1), "audio/wav")).text == "ok"

    gnani.fail_next = [503, 503]
    with pytest.raises(STTUnavailable):
        await stt_service.transcribe(make_wav(1), "audio/wav")
    gnani.fail_next = [429, 429]
    with pytest.raises(STTBusy):
        await stt_service.transcribe(make_wav(1), "audio/wav")
    gnani.fail_next = [400]
    with pytest.raises(AudioRejected):
        await stt_service.transcribe(make_wav(1), "audio/wav")
    with pytest.raises(AudioRejected):  # browsers' WebM is not a Gnani format; the client must send WAV
        await stt_service.transcribe(b"\x1aE\xdf\xa3webm", "audio/webm")
    with pytest.raises(AudioRejected):
        await stt_service.transcribe(b"not a wav", "audio/wav")

    stt_service.settings.gnani_api_key = "wrong-key"
    with pytest.raises(STTUnavailable):
        await stt_service.transcribe(make_wav(1), "audio/wav")


async def test_split_wav_rejects_unsupported_audio():
    with pytest.raises(AudioRejected):
        split_wav(make_wav(601))
    chunks, seconds = split_wav(make_wav(56))
    assert len(chunks) == 2 and seconds == 56


async def test_tts_request_matches_documented_contract(gnani):
    audio = await tts_service.synthesize("Tell me about a system you designed.")
    assert audio[:4] == b"RIFF"
    body = gnani.tts_requests[0]
    assert body["model"] == "timbre-v3.0" and body["voice"] == "Sunaina" and body["language"] == "en-IN"
    assert body["audio_config"]["container"] == "wav" and body["audio_config"]["sample_rate"] == 24000

    assert len((await tts_service.synthesize("x" * 5000)) or b"") > 0  # trimmed under the 2048 limit
    gnani.fail_next = [500]
    assert await tts_service.synthesize("Hello there, how are you?") is None  # browser speaks instead


async def _ws(server, cid, token):
    ws = await websockets.connect(f"ws://{server}/ws/interview/{cid}")
    await ws.send(json.dumps({"type": "auth", "token": token}))
    return ws


async def _until(ws, *types, timeout=10):
    seen = []
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        seen.append(msg)
        if msg["type"] in types:
            return msg, seen


async def test_voice_turn_records_stt_llm_tts_and_end_to_end_latency(client, live_server, gnani):
    hr = await register(client)
    iv = await create_interview(client, hr, proctoring_mode="off")
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    ws = await _ws(live_server, cid, token)
    try:
        connected, _ = await _until(ws, "connected")
        assert connected["voice"]["stt"] is True and connected["voice"]["tts"] is True
        await ws.send(json.dumps({"type": "start_interview"}))
        first, _ = await _until(ws, "interviewer_message")
        assert first["audio_mode"] == "rest"
        audio, _ = await _until(ws, "interviewer_audio")  # Gnani TTS audio from the fake, after the text
        assert audio["speech_id"] == first["speech_id"] and audio["audio"]

        gnani.transcripts = ["I designed an event pipeline with Kafka and retries."]
        turn = str(uuid.uuid4())
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": turn, "mime": "audio/wav",
                                  "audio": base64.b64encode(make_wav(4)).decode()}))
        reply, seen = await _until(ws, "interviewer_message")
        order = [m["type"] for m in seen if m["type"] != "pong"]
        assert order == ["status", "transcription", "processing", "interviewer_message"]
        assert seen[0]["phase"] == "transcribing"
        assert reply["turn_id"] == turn
        await _until(ws, "interviewer_audio")
        await asyncio.sleep(0.2)
    finally:
        await ws.close()

    stored = await _rows("""SELECT m.content FROM messages m JOIN conversations c ON c.id = m.conversation_id
                            WHERE c.candidate_id = :c AND m.role = 'CANDIDATE' AND m.kind = 'answer'""", c=uuid.UUID(cid))
    assert [r["content"] for r in stored] == ["I designed an event pipeline with Kafka and retries."]
    [m] = await _rows("SELECT * FROM turn_metrics WHERE candidate_id = :c", c=uuid.UUID(cid))
    assert m["mode"] == "voice" and m["outcome"] == "ok" and m["turn_id"] == uuid.UUID(turn)
    assert m["stt_ms"] is not None and m["tts_ms"] is not None and m["llm_ms"] >= 0
    assert m["total_ms"] >= m["stt_ms"] and m["audio_seconds"] == 4 and m["stt_chunks"] == 1

    r = await client.get("/api/metrics")
    assert r.status_code == 200
    summary = r.json()["turn_latency_ms_24h"]
    assert summary["voice_turns"] == 1 and summary["stt_p50"] is not None and summary["total_p95"] is not None


async def test_stt_failure_offers_text_and_stores_nothing(client, live_server, gnani):
    hr = await register(client)
    iv = await create_interview(client, hr, proctoring_mode="off")
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    ws = await _ws(live_server, cid, token)
    try:
        await _until(ws, "connected")
        await ws.send(json.dumps({"type": "start_interview"}))
        await _until(ws, "interviewer_message")
        await _until(ws, "interviewer_audio")  # the voice is synthesised after the text

        gnani.fail_next = [503, 503]
        turn = str(uuid.uuid4())
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": turn, "mime": "audio/wav",
                                  "audio": base64.b64encode(make_wav(2)).decode()}))
        err, _ = await _until(ws, "error")
        assert err["code"] == "stt_unavailable" and err["fallback"] == "text" and err["turn_id"] == turn

        # Silence: an empty transcript is not an answer either.
        turn2 = str(uuid.uuid4())
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": turn2, "mime": "audio/wav",
                                  "audio": base64.b64encode(make_wav(2)).decode()}))
        err2, _ = await _until(ws, "error")
        assert err2["code"] == "empty_answer"

        # Malformed base64 is rejected, not transcribed.
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": str(uuid.uuid4()), "mime": "audio/wav",
                                  "audio": "@@not-base64@@"}))
        err3, _ = await _until(ws, "error")
        assert err3["code"] == "audio_invalid"

        # The interview continues in text with the same question.
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": str(uuid.uuid4()),
                                  "text": "Typed answer about queues and retries."}))
        await _until(ws, "interviewer_message")
        await _until(ws, "interviewer_audio")
        await asyncio.sleep(0.2)
    finally:
        await ws.close()

    stored = await _rows("""SELECT m.content FROM messages m JOIN conversations c ON c.id = m.conversation_id
                            WHERE c.candidate_id = :c AND m.role = 'CANDIDATE' AND m.kind = 'answer'""", c=uuid.UUID(cid))
    assert [r["content"] for r in stored] == ["Typed answer about queues and retries."]
    outcomes = sorted(r["outcome"] for r in await _rows(
        "SELECT outcome FROM turn_metrics WHERE candidate_id = :c", c=uuid.UUID(cid)))
    assert outcomes == ["audio_invalid", "empty_transcript", "ok", "stt_unavailable"]
    text_turn = (await _rows("SELECT * FROM turn_metrics WHERE candidate_id = :c AND outcome = 'ok'",
                             c=uuid.UUID(cid)))[0]
    assert text_turn["mode"] == "text" and text_turn["stt_ms"] is None


async def test_voice_unavailable_without_key(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr, proctoring_mode="off")
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    ws = await _ws(live_server, cid, token)
    try:
        connected, _ = await _until(ws, "connected")
        assert connected["voice"]["stt"] is False and connected["voice"]["tts"] is False
        await ws.send(json.dumps({"type": "start_interview"}))
        first, _ = await _until(ws, "interviewer_message")
        assert first["audio"] is None and first["audio_mode"] == "browser"  # the browser reads the question
        await ws.send(json.dumps({"type": "candidate_answer", "turn_id": str(uuid.uuid4()), "mime": "audio/wav",
                                  "audio": base64.b64encode(make_wav(1)).decode()}))
        err, _ = await _until(ws, "error")
        assert err["code"] == "stt_unavailable" and err["fallback"] == "text"
    finally:
        await ws.close()
