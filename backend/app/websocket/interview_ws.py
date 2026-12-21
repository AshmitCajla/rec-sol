"""Interview WebSocket: consent dialogue, hands-free voice turns, withdrawal, proctoring signals.

Protocol (client -> server, JSON text frames unless noted):
  auth {token}                         first frame, within 10 s
  start_session                        consent pending: the AI reads the disclosure; consented: start/resume
  consent_decision {decision}          buttons: granted | declined
  setup_status {ready}                 device setup progress (consented -> proctoring_setup -> ready)
  start_interview                      begin or resume the interview
  utterance_start {turn_id, sample_rate}  then BINARY frames of 16-bit mono PCM, then
  utterance_end {turn_id} | utterance_cancel {turn_id}
  candidate_answer {turn_id, text | audio(base64 WAV), correction?}   typed answers (and the legacy voice path)
  withdraw {reason?}                   "Leave interview" button: ends the attempt immediately
  end_interview                        legacy alias of withdraw
  speaking_done | tts_interrupted      the interviewer's audio finished, or the candidate talked over it
  proctoring_signal {camera, screen, fullscreen}, ping

Server -> client: connected, interviewer_message {speech_id, text, kind, audio_mode}, interviewer_audio
{speech_id, audio}, interviewer_audio_chunk {speech_id, pcm, sample_rate, index}, interviewer_audio_end,
transcription, stt_segment, processing, busy, error, paused, resumed, consent_recorded, interview_terminated,
interview_complete, session_replaced, closing {code, reason} (sent just before the server closes), pong.

Turns run in a background task so the socket keeps listening: a withdrawal (button or spoken) cancels any
question being prepared or spoken and ends the attempt. One turn is processed at a time per candidate.
"""
import asyncio
import base64
import binascii
import json
import time
import logging
import uuid
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException
from redis.exceptions import RedisError
from sqlalchemy.exc import TimeoutError as PoolTimeout, OperationalError, InterfaceError
from sqlalchemy import select
from app.auth import candidate_claims, check_candidate_session
from app.database import async_session
from app.models import Candidate, Conversation, Interview
from app.services.ai_interviewer import interview_engine, InterviewError, TurnResult
from app.services.conversation_state import InvalidStateTransition, public_phase, is_terminal
from app.services.eval_queue import enqueue_evaluation
from app.services.email_service import notify_completion
from app.services import intent as intents
from app.services.llm_service import ProviderBusy, LLMUnavailable, llm_timings, llm_reasoning_effort
from app.services.voice_metrics import record_turn
from app.services.proctoring import required_signals
from app.services.sessions import sessions, LockBusy
from app.services.stt_service import stt_service, STTUnavailable, AudioRejected, GnaniStream
from app.services.tts_service import tts_service

logger = logging.getLogger(__name__)
router = APIRouter()

AUTH_TIMEOUT = 10
IDLE_TIMEOUT = 75  # clients ping every 20s
MAX_AUDIO_B64 = 14 * 1024 * 1024  # ~10MB of audio
MAX_TEXT_CHARS = 8000
MAX_UTTERANCE_SECONDS = 180
_BACKGROUND: set[asyncio.Task] = set()
WORK_MESSAGES = {"start_session", "start_interview", "candidate_answer", "consent_decision"}


def _ms(since: float) -> int:
    return int((time.monotonic() - since) * 1000)


class Utterance:
    """Audio for one candidate utterance, streamed from the browser while they speak."""

    def __init__(self, turn_id: uuid.UUID, rate: int):
        self.turn_id, self.rate = turn_id, rate
        self.pcm = bytearray()
        self.stream: GnaniStream | None = None
        self.started = time.monotonic()

    @property
    def max_bytes(self) -> int:
        return MAX_UTTERANCE_SECONDS * self.rate * 2


class Session:
    def __init__(self, ws: WebSocket, cid: uuid.UUID, required: set[str]):
        self.ws, self.cid, self.required = ws, cid, required
        self.send_lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.task_kind: str | None = None
        self.utterance: Utterance | None = None
        self.consent_given = False
        self.terminated = False
        self.closed = False
        self.speech_task: asyncio.Task | None = None

    async def cancel_speech(self) -> None:
        t, self.speech_task = self.speech_task, None
        if t is not None and not t.done():
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def wait_idle(self, seconds: float) -> bool:
        """Give a turn that has already replied a moment to finish its bookkeeping."""
        if self.busy:
            await asyncio.wait({self.task}, timeout=seconds)
        return not self.busy

    async def send(self, msg: dict) -> None:
        if self.closed:
            return
        async with self.send_lock:
            try:
                await self.ws.send_json(msg)
            except (RuntimeError, WebSocketDisconnect):
                self.closed = True

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    async def cancel_task(self) -> None:
        if self.busy:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.task = None

    def run(self, kind: str, coro) -> None:
        self.task_kind = kind
        self.task = asyncio.create_task(coro)


async def _speak(sess: Session, result: TurnResult, turn_id: str | None = None, after=None) -> None:
    """Send the interviewer's words immediately; their voice follows from a separate task, so the next turn or a
    withdrawal never waits for speech synthesis and can cancel it. `after(tts_ms)` runs when the voice is sent."""
    await sess.cancel_speech()
    speech_id = uuid.uuid4().hex
    mode = "browser"
    if result.text and tts_service.available:
        mode = "stream" if tts_service.mode == "sse" else "rest"
    await sess.send({
        "type": "interviewer_message", "speech_id": speech_id, "text": result.text, "state": result.state,
        "phase": result.phase, "kind": result.kind, "competency": result.competency, "turn_id": turn_id,
        "replayed": result.replayed, "action": result.action, "audio_mode": mode, "audio": None,
        "disclosure": result.extra.get("disclosure") if result.extra else None,
    })
    if result.completed:
        await sess.send({"type": "interview_complete"})
    if result.terminated:
        sess.terminated = True
        await sess.send({"type": "interview_terminated", "state": result.state, "phase": result.phase,
                         "reason": result.termination_reason})

    async def voice():
        tts_ms = None
        index = 0
        try:
            if mode == "rest":
                started = time.monotonic()
                audio = await tts_service.synthesize(result.text)
                tts_ms = _ms(started) if audio else None
                await sess.send({"type": "interviewer_audio", "speech_id": speech_id,
                                 "audio": base64.b64encode(audio).decode() if audio else None})
            elif mode == "stream":
                started = time.monotonic()
                async for pcm in tts_service.stream(result.text):
                    await sess.send({"type": "interviewer_audio_chunk", "speech_id": speech_id, "index": index,
                                     "sample_rate": tts_service.settings.gnani_tts_sample_rate,
                                     "pcm": base64.b64encode(pcm).decode()})
                    index += 1
                tts_ms = _ms(started) if index else None
                await sess.send({"type": "interviewer_audio_end", "speech_id": speech_id, "chunks": index})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            # Never leave the browser waiting for audio that will not come (it would stay in "speaking" and the
            # microphone would treat the candidate as talking over the interviewer). With nothing played yet the
            # browser reads the text itself; after a partial stream it finishes what it has.
            logger.exception("Interviewer speech failed for %s", sess.cid)
            if mode == "rest":
                await sess.send({"type": "interviewer_audio", "speech_id": speech_id, "audio": None})
            else:
                await sess.send({"type": "interviewer_audio_end", "speech_id": speech_id, "chunks": index})
        finally:
            if after is not None:
                try:
                    await after(tts_ms)
                except Exception:  # noqa: BLE001
                    logger.exception("Post-speech bookkeeping failed for %s", sess.cid)

    if mode == "browser":
        if after is not None:
            await after(None)
        return
    sess.speech_task = asyncio.create_task(voice())


async def _on_completed(cid: uuid.UUID) -> None:
    await enqueue_evaluation(cid)
    try:
        await notify_completion(cid)
    except Exception:
        # A notification problem must never affect the candidate's interview; it is logged for operators.
        logger.exception("Completion notice for %s could not be queued", cid)
    from app.routers.reports import maybe_send_summary_for_candidate
    await maybe_send_summary_for_candidate(cid)


async def _handle_text_turn(sess: Session, text: str, turn_id: uuid.UUID, *, received: float, stt=None,
                            stt_ms: int | None = None) -> None:
    cid = sess.cid
    await sess.cancel_speech()  # the candidate spoke: any interviewer audio still being prepared is stale
    if not sess.consent_given:
        result = await interview_engine.consent_reply(cid, text, method="verbal" if stt else "typed")
        if result.action == "consent_granted":
            sess.consent_given = True
            await sess.send({"type": "consent_recorded", "state": result.state, "phase": result.phase})
        await _speak(sess, result, str(turn_id))
        return
    await sess.send({"type": "processing", "turn_id": str(turn_id)})
    timings: list[float] = []
    token = llm_timings.set(timings)
    effort_token = llm_reasoning_effort.set(tts_service.settings.interview_reasoning_effort or None)
    try:
        async with sessions.candidate_lock(cid):
            result = await interview_engine.answer(cid, text, turn_id)
    finally:
        llm_reasoning_effort.reset(effort_token)
        llm_timings.reset(token)
    total_ms = _ms(received)

    async def after(tts_ms):
        if not result.replayed:
            await record_turn(cid, turn_id, mode="voice" if stt else "text", stt_ms=stt_ms,
                              llm_ms=int(sum(timings) * 1000), tts_ms=tts_ms, total_ms=total_ms + (tts_ms or 0),
                              audio_seconds=stt.audio_seconds if stt else None, stt_chunks=stt.chunks if stt else None)
    if result.completed and not result.replayed:
        await asyncio.shield(_on_completed(cid))  # queued before the candidate can close the page
    await _speak(sess, result, str(turn_id), after=after)


async def _guarded(sess: Session, msg_type: str, turn_id, coro) -> None:
    """Run one unit of work and translate failures into messages the candidate can act on."""
    try:
        await coro
    except asyncio.CancelledError:
        raise
    except ProviderBusy:
        await sess.send({"type": "busy", "turn_id": turn_id, "for": msg_type, "retry_after": 3,
                         "message": "High demand right now. Retrying your answer automatically..."})
    except LLMUnavailable:
        await sess.send({"type": "busy", "turn_id": turn_id, "for": msg_type, "retry_after": 10,
                         "message": "The interviewer is temporarily unavailable. Retrying..."})
    except LockBusy:
        await sess.send({"type": "busy", "turn_id": turn_id, "for": msg_type, "retry_after": 2,
                         "message": "Still processing your previous answer..."})
    except (InvalidStateTransition, InterviewError) as e:
        await sess.send({"type": "error", "code": e.code, "message": str(e), "turn_id": turn_id})
    except (PoolTimeout, OperationalError, InterfaceError):
        logger.warning(f"Database saturated while handling {msg_type} for {sess.cid}")
        await sess.send({"type": "busy", "turn_id": turn_id, "for": msg_type, "retry_after": 2,
                         "message": "High demand right now. Retrying automatically..."})
    except (RedisError, OSError) as e:
        # Turn writes are idempotent by turn_id, so the client can safely resend.
        logger.warning(f"Transient coordination error for {sess.cid}: {type(e).__name__}")
        await sess.send({"type": "busy", "turn_id": turn_id, "for": msg_type, "retry_after": 2,
                         "message": "Temporary hiccup. Retrying automatically..."})
    except Exception:  # noqa: BLE001
        logger.exception("Unexpected error handling %s for %s", msg_type, sess.cid)
        await sess.send({"type": "error", "code": "internal", "turn_id": turn_id, "fallback": "retry",
                         "message": "Something went wrong on our side. Your progress is saved; please try again."})


async def _withdraw(sess: Session, reason: str, utterance: str | None = None, turn_id: uuid.UUID | None = None,
                    method: str = "button") -> None:
    """The candidate wants to stop: cancel whatever is being prepared or spoken, then end the attempt."""
    await sess.cancel_task()
    await sess.cancel_speech()
    await _close_utterance(sess)
    await sess.send({"type": "stop_audio"})
    async with sessions.candidate_lock(sess.cid, wait_seconds=10):
        result = await interview_engine.withdraw(sess.cid, reason, utterance=utterance, turn_id=turn_id,
                                                 method=method, intent="button" if method == "button" else None)
    await _speak(sess, result, str(turn_id) if turn_id else None)


async def _close_utterance(sess: Session) -> None:
    u, sess.utterance = sess.utterance, None
    if u and u.stream:
        await u.stream.close()


async def _transcribe(sess: Session, u: Utterance) -> tuple[object | None, int]:
    started = time.monotonic()
    try:
        if u.stream is not None:
            stt = await u.stream.finish()
        else:
            if len(u.pcm) < u.rate * 2 * 0.25:  # under 250 ms: nothing to transcribe
                return None, _ms(started)
            stt = await stt_service.transcribe_pcm(bytes(u.pcm), u.rate)
    finally:
        if u.stream is not None:
            await u.stream.close()
    return stt, _ms(started)


async def _voice_turn(sess: Session, u: Utterance, received: float) -> None:
    cid, turn_id = sess.cid, u.turn_id
    await sess.send({"type": "status", "phase": "transcribing", "turn_id": str(turn_id)})
    try:
        stt, stt_ms = await _transcribe(sess, u)
    except STTUnavailable as e:
        # Never turned into an answer: the candidate is told and keeps talking or types instead.
        await record_turn(cid, turn_id, mode="voice", stt_ms=0, llm_ms=0, total_ms=_ms(received), outcome=e.code)
        await sess.send({"type": "error", "code": e.code, "turn_id": str(turn_id), "message": str(e),
                         "fallback": "text" if not isinstance(e, AudioRejected) else "retry"})
        return
    text = (stt.text if stt else "")[:MAX_TEXT_CHARS].strip()
    if not text:
        if stt is not None:
            await record_turn(cid, turn_id, mode="voice", stt_ms=stt_ms, llm_ms=0, total_ms=_ms(received),
                              audio_seconds=stt.audio_seconds, stt_chunks=stt.chunks, outcome="empty_transcript")
        await sess.send({"type": "error", "code": "empty_answer", "turn_id": str(turn_id), "fallback": "retry",
                         "message": "Sorry, I didn't catch that. Please say it again."})
        return
    await sess.send({"type": "transcription", "text": text, "turn_id": str(turn_id), "final": True})
    await _handle_text_turn(sess, text, turn_id, received=received, stt=stt, stt_ms=stt_ms)


async def _late_utterance(sess: Session, u: Utterance) -> None:
    """Speech that arrived while a turn was still being prepared: only a request to stop is acted on."""
    try:
        stt, _ = await _transcribe(sess, u)
    except STTUnavailable:
        return
    text = (stt.text if stt else "").strip()
    if not text:
        return
    it = intents.classify(text)
    if it.name in ("withdraw", "withdraw_consent"):
        await sess.send({"type": "transcription", "text": text, "turn_id": str(u.turn_id), "final": True})
        await _withdraw(sess, "consent_withdrawn" if it.name == "withdraw_consent" else "candidate_requested_exit",
                        utterance=text, turn_id=u.turn_id, method="voice")
    else:
        await sess.send({"type": "notice", "turn_id": str(u.turn_id), "dropped_text": text,
                         "message": "I'm still preparing my reply to your previous answer. Please hold on a moment."})


async def _close(ws: WebSocket, code: int, reason: str, sess: Session | None = None) -> None:
    """Close with a reason the browser will actually see: some proxies (seen on Render) drop the close frame, so the
    same code goes out first as an ordinary message."""
    msg = {"type": "closing", "code": code, "reason": reason}
    try:
        await (sess.send(msg) if sess is not None else ws.send_json(msg))
        await ws.close(code=code, reason=reason)
    except (RuntimeError, WebSocketDisconnect):
        pass  # the client has already gone


@router.websocket("/ws/interview/{candidate_id}")
async def interview_websocket(websocket: WebSocket, candidate_id: str):
    await websocket.accept()
    try:
        cid = uuid.UUID(candidate_id)
        first = json.loads(await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT))
        if first.get("type") != "auth":
            raise HTTPException(401)
        claims = candidate_claims(str(first.get("token", "")))
        if claims["sub"] != cid:
            raise HTTPException(403)
    except (ValueError, asyncio.TimeoutError, HTTPException, WebSocketDisconnect, json.JSONDecodeError, KeyError):
        await _close(websocket, 4401, "Unauthorized")
        return

    try:
        async with async_session() as db:
            row = (await db.execute(
                select(Candidate, Conversation, Interview)
                .join(Conversation, Conversation.candidate_id == Candidate.id)
                .join(Interview, Interview.id == Candidate.interview_id)
                .where(Candidate.id == cid)
            )).first()
    except (PoolTimeout, OperationalError, InterfaceError):
        # Database saturated: ask the client to reconnect with backoff instead of failing the interview.
        await _close(websocket, 1013, "Busy, retry shortly")
        return
    if row is None:
        await _close(websocket, 4404, "Candidate not found")
        return
    candidate, conv, interview = row
    try:
        check_candidate_session(candidate, claims)
    except HTTPException:
        await _close(websocket, 4401, "Session revoked")
        return
    # A fresh, valid token supersedes any earlier revocation marker for this candidate.
    await sessions.clear_revoked(cid)
    sess = Session(websocket, cid, required_signals(interview.proctoring_mode, candidate.proctoring_accommodation))
    sess.consent_given = candidate.consent_given_at is not None and candidate.consent_withdrawn_at is None
    sess.terminated = is_terminal(conv.state)

    conn_id = uuid.uuid4().hex
    if not await sessions.register(cid, conn_id):
        await websocket.send_json({"type": "error", "code": "capacity", "message": "Server is at capacity, please retry shortly."})
        await _close(websocket, 1013, "At capacity")
        return

    await sess.send({
        "type": "connected", "state": conv.state.value, "phase": public_phase(conv.state),
        "paused_reason": conv.paused_reason, "termination_reason": conv.termination_reason,
        "consent_given": sess.consent_given, "server_time": int(time.time() * 1000),
        "required_signals": sorted(sess.required),
        "voice": {"stt": stt_service.available, "tts": tts_service.available, "stt_mode": stt_service.mode,
                  "tts_mode": tts_service.mode, "input": "pcm16", "sample_rate": 16000},
    })

    try:
        while True:
            try:
                msg = await asyncio.wait_for(websocket.receive(), timeout=IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                await _close(websocket, 4408, "Idle timeout", sess)
                break
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                u = sess.utterance
                if u is not None:
                    data = msg["bytes"]
                    if len(u.pcm) + len(data) <= u.max_bytes:
                        u.pcm.extend(data)
                        if u.stream is not None:
                            try:
                                await u.stream.send(data)
                            except Exception:  # noqa: BLE001 - fall back to REST for this utterance
                                await u.stream.close()
                                u.stream = None
                continue
            try:
                data = json.loads(msg.get("text") or "")
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            msg_type = data.get("type")

            try:
                owner = await sessions.touch(cid, conn_id)
            except (RedisError, OSError):
                # Coordination store hiccup: keep the interview alive; ownership is re-checked next message.
                logger.warning(f"Session touch failed for {cid}; continuing")
                owner = True
            if not owner and await sessions.was_revoked(cid):
                await _close(websocket, 4401, "Session revoked", sess)
                break
            if not owner:
                await sess.send({"type": "session_replaced"})
                await _close(websocket, 4409, "Session opened elsewhere", sess)
                break

            if msg_type == "ping":
                await sess.send({"type": "pong", "server_time": int(time.time() * 1000)})
                continue

            try:
                if msg_type in ("withdraw", "end_interview"):
                    reason = data.get("reason") if data.get("reason") in ("consent_withdrawn", "consent_declined") \
                        else "candidate_requested_exit"
                    await _withdraw(sess, reason, method="button")
                    continue

                if sess.terminated:
                    if msg_type in WORK_MESSAGES or msg_type == "utterance_end":
                        async with async_session() as db:
                            c = (await db.execute(select(Conversation).where(Conversation.candidate_id == cid))).scalar_one()
                        await sess.send({"type": "interview_terminated", "state": c.state.value,
                                         "phase": public_phase(c.state), "reason": c.termination_reason})
                    continue

                if msg_type == "proctoring_signal":
                    missing = sorted(s for s in sess.required if not data.get(s, False))
                    state = await interview_engine.set_pause(cid, f"missing:{','.join(missing)}" if missing else None)
                    await sess.send({"type": "paused" if missing else "resumed", "missing": missing, "state": state})
                    continue

                if msg_type in ("speaking_done", "tts_interrupted"):
                    await interview_engine.acknowledge_spoken(cid)
                    continue

                if msg_type == "setup_status":
                    state = await interview_engine.mark_setup(cid, bool(data.get("ready")))
                    await sess.send({"type": "setup_state", "state": state})
                    continue

                if msg_type == "utterance_start":
                    try:
                        turn_id = uuid.UUID(str(data.get("turn_id")))
                    except ValueError:
                        await sess.send({"type": "error", "code": "bad_turn", "message": "turn_id must be a UUID"})
                        continue
                    if not stt_service.available:
                        await sess.send({"type": "error", "code": "stt_unavailable", "turn_id": str(turn_id),
                                         "fallback": "text", "message": "Voice answers are not available right now. "
                                                                        "Please type your answer."})
                        continue
                    await _close_utterance(sess)
                    rate = int(data.get("sample_rate") or 16000)
                    u = Utterance(turn_id, rate if rate in (8000, 16000, 44100, 48000) else 16000)
                    if stt_service.mode == "stream" and not sess.busy:
                        async def on_segment(text, _tid=str(turn_id)):
                            await sess.send({"type": "stt_segment", "turn_id": _tid, "text": text})
                        stream = GnaniStream(stt_service, u.rate, on_segment)
                        try:
                            await stream.open()
                            u.stream = stream
                        except STTUnavailable:
                            u.stream = None  # REST fallback for this utterance
                    sess.utterance = u
                    continue

                if msg_type == "utterance_cancel":
                    await _close_utterance(sess)
                    continue

                if msg_type == "utterance_end":
                    u = sess.utterance
                    sess.utterance = None
                    if u is None or str(u.turn_id) != str(data.get("turn_id")):
                        continue
                    received = time.monotonic()
                    if sess.busy and not await sess.wait_idle(0.5):
                        t = asyncio.create_task(_late_utterance(sess, u))
                        _BACKGROUND.add(t)
                        t.add_done_callback(_BACKGROUND.discard)
                        continue
                    sess.run("voice", _guarded(sess, "candidate_answer", str(u.turn_id), _voice_turn(sess, u, received)))
                    continue

                if msg_type in WORK_MESSAGES and sess.busy and not await sess.wait_idle(1.5):
                    await sess.send({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                     "message": "Still processing your previous answer..."})
                    continue

                if msg_type == "start_session":
                    async def start_session():
                        if not sess.consent_given:
                            result = await interview_engine.consent_prompt(cid)
                            if result.action == "consent_already":
                                sess.consent_given = True
                                await sess.send({"type": "consent_recorded", "state": result.state,
                                                 "phase": public_phase_of(result.state)})
                                return
                            await _speak(sess, result)
                            return
                        await sess.send({"type": "consent_recorded", "state": None, "phase": "consented"})
                    sess.run("start_session", _guarded(sess, msg_type, None, start_session()))
                    continue

                if msg_type == "consent_decision":
                    decision = "declined" if data.get("decision") == "declined" else "granted"

                    async def decide(decision=decision):
                        result = await interview_engine.record_consent_decision(cid, decision, method="button")
                        if result.terminated:
                            await _speak(sess, result)
                        else:
                            sess.consent_given = True
                            await sess.send({"type": "consent_recorded", "state": result.state,
                                             "phase": public_phase_of(result.state)})
                    sess.run("consent", _guarded(sess, msg_type, None, decide()))
                    continue

                if msg_type == "start_interview":
                    async def start():
                        async with sessions.candidate_lock(cid):
                            result = await interview_engine.start(cid)
                        await _speak(sess, result)
                    sess.run("start", _guarded(sess, msg_type, None, start()))
                    continue

                if msg_type == "candidate_answer":
                    try:
                        turn_id = uuid.UUID(str(data.get("turn_id")))
                    except ValueError:
                        await sess.send({"type": "error", "code": "bad_turn", "message": "turn_id must be a UUID"})
                        continue
                    received = time.monotonic()
                    text = (data.get("text") or "").strip()[:MAX_TEXT_CHARS]
                    if text and data.get("correction"):
                        text = f"Correction: {text}"[:MAX_TEXT_CHARS]
                    audio_b64 = data.get("audio")
                    if audio_b64 and not text:
                        if len(audio_b64) > MAX_AUDIO_B64:
                            await sess.send({"type": "error", "code": "audio_too_large", "turn_id": str(turn_id),
                                             "message": "Recording is too long.", "fallback": "text"})
                            continue

                        async def legacy_voice(turn_id=turn_id, audio_b64=audio_b64, received=received, mime=data.get("mime", "")):
                            await sess.send({"type": "status", "phase": "transcribing", "turn_id": str(turn_id)})
                            stt_started = time.monotonic()
                            try:
                                try:
                                    audio = base64.b64decode(audio_b64, validate=True)
                                except (binascii.Error, ValueError):
                                    raise AudioRejected("The recording could not be read. Please try again or answer in text.")
                                stt = await stt_service.transcribe(audio, mime)
                            except STTUnavailable as e:
                                await record_turn(cid, turn_id, mode="voice", stt_ms=_ms(stt_started), llm_ms=0,
                                                  total_ms=_ms(received), outcome=e.code)
                                await sess.send({"type": "error", "code": e.code, "turn_id": str(turn_id),
                                                 "message": str(e), "fallback": "text"})
                                return
                            stt_ms = _ms(stt_started)
                            t = stt.text[:MAX_TEXT_CHARS]
                            if not t:
                                await record_turn(cid, turn_id, mode="voice", stt_ms=stt_ms, llm_ms=0, total_ms=_ms(received),
                                                  audio_seconds=stt.audio_seconds, stt_chunks=stt.chunks,
                                                  outcome="empty_transcript")
                                await sess.send({"type": "error", "code": "empty_answer", "turn_id": str(turn_id),
                                                 "message": "We couldn't hear an answer in that recording. "
                                                            "Please try again or type your answer."})
                                return
                            await sess.send({"type": "transcription", "text": t, "turn_id": str(turn_id)})
                            await _handle_text_turn(sess, t, turn_id, received=received, stt=stt, stt_ms=stt_ms)
                        sess.run("voice", _guarded(sess, msg_type, str(turn_id), legacy_voice()))
                        continue
                    if not text:
                        await sess.send({"type": "error", "code": "empty_answer", "turn_id": str(turn_id),
                                         "message": "We didn't catch an answer. Please try again."})
                        continue
                    # A typed "I want to stop" while a turn is being prepared still stops everything.
                    if sess.busy and intents.classify(text).name in ("withdraw", "withdraw_consent"):
                        await _withdraw(sess, "candidate_requested_exit", utterance=text, turn_id=turn_id, method="typed")
                        continue
                    sess.run("text", _guarded(sess, msg_type, str(turn_id),
                                              _handle_text_turn(sess, text, turn_id, received=received)))
                    continue

            except LockBusy:
                await sess.send({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                 "message": "Still processing your previous answer..."})
            except (InvalidStateTransition, InterviewError) as e:
                await sess.send({"type": "error", "code": e.code, "message": str(e), "turn_id": data.get("turn_id")})
            except (PoolTimeout, OperationalError, InterfaceError):
                logger.warning(f"Database saturated while handling {msg_type} for {cid}")
                await sess.send({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                 "message": "High demand right now. Retrying automatically..."})
            except (RedisError, OSError) as e:
                logger.warning(f"Transient coordination error for {cid}: {type(e).__name__}")
                await sess.send({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                 "message": "Temporary hiccup. Retrying automatically..."})

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception(f"WebSocket error for {cid}")
    finally:
        sess.closed = True
        await sess.cancel_task()
        await sess.cancel_speech()
        await _close_utterance(sess)
        if await sessions.unregister(cid, conn_id):
            try:
                await interview_engine.mark_disconnected(cid)
            except Exception:
                logger.exception(f"Failed to mark {cid} disconnected")


def public_phase_of(state_value: str | None) -> str:
    from app.models import ConversationState
    try:
        return public_phase(ConversationState(state_value)) if state_value else "consented"
    except ValueError:
        return "consented"
