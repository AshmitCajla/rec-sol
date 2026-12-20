"""Hands-free voice: PCM utterances over the interview WebSocket, the realtime STT stream adapter, TTS SSE and
the provider circuit breaker. Every provider here is a local fake built from Gnani's official client package;
nothing in this file shows how the live Gnani service behaves."""
import asyncio
import base64
import json
import uuid
import httpx
import pytest
from app.services import stt_service as stt_mod
from app.services.breaker import CircuitBreaker
from app.services.stt_service import stt_service, GnaniStream, STTUnavailable
from app.services.tts_service import tts_service
from tests.conftest import register, create_interview, invited_candidate
from tests.fake_gnani import FakeGnani, make_wav
from tests.test_interview_flow import Session

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def gnani(monkeypatch):
    fake = FakeGnani()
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


def pcm(seconds: float, rate: int = 16000) -> bytes:
    return make_wav(seconds, rate)[44:]


class FakeStreamWS:
    """Speaks the realtime STT protocol of gnani-vachana 0.12.0: connected, binary PCM, commit -> transcript."""

    def __init__(self, segments=None, fail=None):
        self.segments, self.fail = list(segments or []), fail
        self.sent_bytes, self.commits, self.closed = 0, 0, False
        self.headers = None
        self._q: asyncio.Queue = asyncio.Queue()
        self._q.put_nowait(json.dumps({"type": "connected"}))

    async def recv(self):
        return await self._q.get()

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.closed:
            raise StopAsyncIteration
        return await self._q.get()

    async def send(self, data):
        if isinstance(data, (bytes, bytearray)):
            assert len(data) <= 1024
            self.sent_bytes += len(data)
            return
        msg = json.loads(data)
        if msg["type"] == "commit":
            self.commits += 1
            if self.fail:
                await self._q.put(json.dumps({"type": "error", "message": self.fail}))
                return
            for text in self.segments or [""]:
                await self._q.put(json.dumps({"type": "transcript", "text": text, "is_final": True,
                                              "segment_id": uuid.uuid4().hex}))

    async def close(self):
        self.closed = True
        await self._q.put(json.dumps({"type": "session_end"}))


@pytest.fixture
def stream_ws(gnani, monkeypatch):
    created = []

    def factory(segments=None, fail=None):
        async def connect(url, headers):
            ws = FakeStreamWS(segments, fail)
            ws.headers, ws.url = headers, url
            created.append(ws)
            return ws
        monkeypatch.setattr(stt_service, "ws_connect", connect)
        return created
    yield factory
    monkeypatch.setattr(stt_service, "ws_connect", None)


async def test_stream_adapter_sends_pcm_and_joins_segments(stream_ws):
    created = stream_ws(["I used Kafka", "with idempotent consumers."])
    seen = []

    async def on_segment(t):
        seen.append(t)
    s = GnaniStream(stt_service, 16000, on_segment)
    await s.open()
    await s.send(pcm(1.0))
    result = await s.finish(timeout=2)
    await s.close()
    ws = created[0]
    assert ws.url.endswith("/stt/v3/stream") and ws.url.startswith("wss://")
    assert ws.headers["x-sample-rate"] == "16000" and ws.headers["x-api-key-id"]
    assert ws.sent_bytes == 32000 and ws.commits == 1
    assert result.text == "I used Kafka with idempotent consumers." and seen == ["I used Kafka", "with idempotent consumers."]


async def test_stream_error_never_becomes_text(stream_ws):
    stream_ws(fail="upstream exploded")
    s = GnaniStream(stt_service, 16000)
    await s.open()
    await s.send(pcm(0.5))
    with pytest.raises(STTUnavailable):
        await s.finish(timeout=2)
    await s.close()


async def test_tts_sse_streams_pcm_chunks(gnani, monkeypatch):
    chunk = base64.b64encode(make_wav(0.1, 22050)).decode()
    body = "".join(f"data: {json.dumps({'audio': chunk, 'chunk_index': i})}\n\n" for i in range(3))
    body += f"data: {json.dumps({'audio': '', 'is_final': True})}\n\n"
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.path == "/api/v1/tts/sse" and request.headers["X-API-Key-ID"] == gnani.key
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    monkeypatch.setattr(tts_service, "transport", httpx.MockTransport(handler))
    tts_service.reset_client()
    chunks = [c async for c in tts_service.stream("Hello there")]
    assert len(chunks) == 3 and all(len(c) == int(0.1 * 22050) * 2 for c in chunks)
    assert len(calls) == 1


async def test_tts_sse_failure_yields_nothing_and_opens_breaker(gnani, monkeypatch):
    monkeypatch.setattr(tts_service, "transport", httpx.MockTransport(lambda r: httpx.Response(503)))
    tts_service.reset_client()
    from app.config import get_settings
    for _ in range(get_settings().provider_breaker_failures):
        assert [c async for c in tts_service.stream("Hello")] == []
    assert tts_service.breaker.is_open and not tts_service.available


def test_circuit_breaker_opens_and_recovers(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "provider_breaker_failures", 2)
    monkeypatch.setattr(get_settings(), "provider_breaker_cooldown_seconds", 0.05)
    b = CircuitBreaker("x")
    b.failure()
    assert not b.is_open
    b.failure()
    assert b.is_open and b.state()["open"]
    import time
    time.sleep(0.06)
    assert not b.is_open  # cool-down over: the provider is tried again
    b.success()
    assert b.state()["failures"] == 0


async def _session(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    return cid, tok


async def _until(s, types, timeout=10):
    while True:
        m = await s.recv(timeout)
        if m["type"] in types:
            return m


async def test_hands_free_utterance_over_websocket_rest_fallback(client, live_server, gnani):
    """The browser streams PCM16 frames between utterance_start and utterance_end; no button press involved."""
    gnani.transcripts = ["I designed REST APIs with idempotency keys."]
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        await _until(s, {"interviewer_message"})
        turn = str(uuid.uuid4())
        await s.send(type="utterance_start", turn_id=turn, sample_rate=16000)
        audio = pcm(1.5)
        for i in range(0, len(audio), 3200):
            await s.ws.send(audio[i:i + 3200])
        await s.send(type="utterance_end", turn_id=turn)
        reply = await _until(s, {"interviewer_message", "error"})
        assert reply["type"] == "interviewer_message", reply
        assert reply["turn_id"] == turn
    assert gnani.stt_requests and gnani.stt_requests[0]["seconds"] == pytest.approx(1.5, abs=0.01)


async def test_hands_free_utterance_with_realtime_stream(client, live_server, gnani, stream_ws, monkeypatch):
    monkeypatch.setattr(stt_service.settings, "gnani_stt_mode", "stream")
    created = stream_ws(["My answer about database indexing."])
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        await _until(s, {"interviewer_message"})
        turn = str(uuid.uuid4())
        await s.send(type="utterance_start", turn_id=turn, sample_rate=16000)
        await asyncio.sleep(0.1)
        await s.ws.send(pcm(0.8))
        await s.send(type="utterance_end", turn_id=turn)
        reply = await _until(s, {"interviewer_message", "error"})
        assert reply["type"] == "interviewer_message", reply
    assert created and created[0].sent_bytes == 25600 and not gnani.stt_requests


async def test_short_noise_is_not_an_answer(client, live_server, gnani):
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        first = await _until(s, {"interviewer_message"})
        turn = str(uuid.uuid4())
        await s.send(type="utterance_start", turn_id=turn, sample_rate=16000)
        await s.ws.send(pcm(0.1))
        await s.send(type="utterance_end", turn_id=turn)
        m = await _until(s, {"interviewer_message", "error"})
        assert m["type"] == "error" and m["code"] == "empty_answer"
    assert not gnani.stt_requests


async def test_spoken_withdrawal_ends_interview(client, live_server, gnani):
    gnani.transcripts = ["I don't want to give this interview"]
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        await _until(s, {"interviewer_message"})
        turn = str(uuid.uuid4())
        await s.send(type="utterance_start", turn_id=turn, sample_rate=16000)
        await s.ws.send(pcm(1.0))
        await s.send(type="utterance_end", turn_id=turn)
        term = await _until(s, {"interview_terminated"})
        assert term["reason"] == "candidate_requested_exit"


async def test_tts_crash_still_tells_browser_to_speak_itself(client, live_server, gnani, monkeypatch):
    """An unexpected speech failure must not leave the browser waiting for audio (stuck in 'speaking')."""
    async def boom(text):
        raise RuntimeError("provider returned something unexpected")
    monkeypatch.setattr(tts_service, "synthesize", boom)
    monkeypatch.setattr(tts_service.settings, "gnani_tts_mode", "rest")
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        msg = await _until(s, {"interviewer_message"})
        assert msg["audio_mode"] == "rest"
        while True:  # the helper skips audio frames, so read the socket directly
            audio = json.loads(await asyncio.wait_for(s.ws.recv(), 10))
            if audio["type"] == "interviewer_audio":
                break
        assert audio["speech_id"] == msg["speech_id"] and audio["audio"] is None


async def test_tts_stream_crash_still_tells_browser_to_speak_itself(client, live_server, gnani, monkeypatch):
    """Streaming mode: a crash before any audio ends the speech with zero chunks so the browser reads the text."""
    async def boom(text):
        raise RuntimeError("stream broke")
        yield b""  # pragma: no cover - makes this an async generator
    monkeypatch.setattr(tts_service, "stream", boom)
    monkeypatch.setattr(tts_service.settings, "gnani_tts_mode", "sse")
    cid, tok = await _session(client)
    async with Session(live_server, cid, tok) as s:
        await s.send(type="start_interview")
        msg = await _until(s, {"interviewer_message"})
        assert msg["audio_mode"] == "stream"
        while True:
            audio = json.loads(await asyncio.wait_for(s.ws.recv(), 10))
            if audio["type"] == "interviewer_audio_end":
                break
        assert audio["speech_id"] == msg["speech_id"] and audio["chunks"] == 0


async def test_tts_sse_unreadable_chunk_is_skipped(gnani, monkeypatch):
    good = base64.b64encode(make_wav(0.1, 22050)).decode()
    body = f"data: {json.dumps({'audio': '%%not-base64%%'})}\n\n" + f"data: {json.dumps({'audio': good})}\n\n"
    body += f"data: {json.dumps({'audio': '', 'is_final': True})}\n\n"
    monkeypatch.setattr(tts_service, "transport",
                        httpx.MockTransport(lambda r: httpx.Response(200, text=body,
                                                                     headers={"content-type": "text/event-stream"})))
    tts_service.reset_client()
    assert len([c async for c in tts_service.stream("Hello")]) == 1
