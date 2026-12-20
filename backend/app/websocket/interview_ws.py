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
from app.services.conversation_state import InvalidStateTransition
from app.services.eval_queue import enqueue_evaluation
from app.services.email_service import notify_completion
from app.services.llm_service import ProviderBusy, LLMUnavailable, llm_timings
from app.services.voice_metrics import record_turn
from app.services.sessions import sessions, LockBusy
from app.services.stt_service import stt_service, STTUnavailable, AudioRejected
from app.services.tts_service import tts_service

logger = logging.getLogger(__name__)
router = APIRouter()

AUTH_TIMEOUT = 10
IDLE_TIMEOUT = 75  # clients ping every 20s
MAX_AUDIO_B64 = 14 * 1024 * 1024  # ~10MB of audio
MAX_TEXT_CHARS = 8000


def required_signals(mode: str, accommodated: bool) -> set[str]:
    if accommodated or mode == "off":
        return set()
    return {"camera", "screen"} if mode == "strict" else {"camera"}


def _ms(since: float) -> int:
    return int((time.monotonic() - since) * 1000)


async def _send_turn(ws: WebSocket, result: TurnResult, turn_id: str | None = None) -> int | None:
    """Returns the TTS time in ms, or None when the browser will speak the turn itself."""
    started = time.monotonic()
    audio = await tts_service.synthesize(result.text)
    tts_ms = _ms(started) if audio else None
    await ws.send_json({
        "type": "interviewer_message", "text": result.text, "state": result.state, "kind": result.kind,
        "competency": result.competency, "turn_id": turn_id, "replayed": result.replayed,
        "audio": base64.b64encode(audio).decode() if audio else None,
    })
    if result.completed:
        await ws.send_json({"type": "interview_complete"})
    return tts_ms


async def _on_completed(cid: uuid.UUID) -> None:
    await enqueue_evaluation(cid)
    try:
        await notify_completion(cid)
    except Exception:
        # A notification problem must never affect the candidate's interview; it is logged for operators.
        logger.exception("Completion notice for %s could not be queued", cid)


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
    except (ValueError, asyncio.TimeoutError, HTTPException, WebSocketDisconnect, json.JSONDecodeError):
        await websocket.close(code=4401, reason="Unauthorized")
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
        await websocket.close(code=1013, reason="Busy, retry shortly")
        return
    if row is None:
        await websocket.close(code=4404, reason="Candidate not found")
        return
    candidate, conv, interview = row
    try:
        check_candidate_session(candidate, claims)
    except HTTPException:
        await websocket.close(code=4401, reason="Session revoked")
        return
    # A fresh, valid token supersedes any earlier revocation marker for this candidate.
    await sessions.clear_revoked(cid)
    required = required_signals(interview.proctoring_mode, candidate.proctoring_accommodation)

    conn_id = uuid.uuid4().hex
    if not await sessions.register(cid, conn_id):
        await websocket.send_json({"type": "error", "code": "capacity", "message": "Server is at capacity, please retry shortly."})
        await websocket.close(code=1013, reason="At capacity")
        return

    await websocket.send_json({
        "type": "connected", "state": conv.state.value, "paused_reason": conv.paused_reason,
        "required_signals": sorted(required), "voice": {"stt": stt_service.available, "tts": tts_service.available},
    })

    try:
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                await websocket.close(code=4408, reason="Idle timeout")
                break
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            msg_type = data.get("type")

            try:
                owner = await sessions.touch(cid, conn_id)
            except (RedisError, OSError):
                # Coordination store hiccup: keep the interview alive; ownership is re-checked next message.
                logger.warning(f"Session touch failed for {cid}; continuing")
                owner = True
            if not owner and await sessions.was_revoked(cid):
                await websocket.close(code=4401, reason="Session revoked")
                break
            if not owner:
                await websocket.send_json({"type": "session_replaced"})
                await websocket.close(code=4409, reason="Session opened elsewhere")
                break

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue

            try:
                if msg_type == "proctoring_signal":
                    missing = sorted(s for s in required if not data.get(s, False))
                    state = await interview_engine.set_pause(cid, f"missing:{','.join(missing)}" if missing else None)
                    await websocket.send_json({"type": "paused" if missing else "resumed", "missing": missing, "state": state})
                    continue

                if msg_type == "speaking_done":
                    await interview_engine.acknowledge_spoken(cid)
                    continue

                if msg_type == "start_interview":
                    async with sessions.candidate_lock(cid):
                        result = await interview_engine.start(cid)
                    await _send_turn(websocket, result)

                elif msg_type == "candidate_answer":
                    try:
                        turn_id = uuid.UUID(str(data.get("turn_id")))
                    except ValueError:
                        await websocket.send_json({"type": "error", "code": "bad_turn", "message": "turn_id must be a UUID"})
                        continue
                    received = time.monotonic()
                    text = (data.get("text") or "").strip()[:MAX_TEXT_CHARS]
                    audio_b64 = data.get("audio")
                    stt, stt_ms = None, None
                    if audio_b64 and not text:
                        if len(audio_b64) > MAX_AUDIO_B64:
                            await websocket.send_json({"type": "error", "code": "audio_too_large", "turn_id": str(turn_id),
                                                       "message": "Recording is too long.", "fallback": "text"})
                            continue
                        await websocket.send_json({"type": "status", "phase": "transcribing", "turn_id": str(turn_id)})
                        stt_started = time.monotonic()
                        try:
                            try:
                                audio = base64.b64decode(audio_b64, validate=True)
                            except (binascii.Error, ValueError):
                                raise AudioRejected("The recording could not be read. Please try again or answer in text.")
                            stt = await stt_service.transcribe(audio, data.get("mime", ""))
                        except STTUnavailable as e:
                            # Never turned into an answer: the candidate is told, and offered text input.
                            await record_turn(cid, turn_id, mode="voice", stt_ms=_ms(stt_started), llm_ms=0,
                                              total_ms=_ms(received), outcome=e.code)
                            await websocket.send_json({"type": "error", "code": e.code, "turn_id": str(turn_id),
                                                       "message": str(e), "fallback": "text"})
                            continue
                        stt_ms = _ms(stt_started)
                        text = stt.text[:MAX_TEXT_CHARS]
                        if not text:
                            await record_turn(cid, turn_id, mode="voice", stt_ms=stt_ms, llm_ms=0, total_ms=_ms(received),
                                              audio_seconds=stt.audio_seconds, stt_chunks=stt.chunks,
                                              outcome="empty_transcript")
                            await websocket.send_json({"type": "error", "code": "empty_answer", "turn_id": str(turn_id),
                                                       "message": "We couldn't hear an answer in that recording. "
                                                                  "Please try again or type your answer."})
                            continue
                        await websocket.send_json({"type": "transcription", "text": text, "turn_id": str(turn_id)})
                    if not text:
                        await websocket.send_json({"type": "error", "code": "empty_answer", "turn_id": str(turn_id),
                                                   "message": "We didn't catch an answer. Please try again."})
                        continue

                    await websocket.send_json({"type": "processing", "turn_id": str(turn_id)})
                    timings: list[float] = []
                    token = llm_timings.set(timings)
                    try:
                        async with sessions.candidate_lock(cid):
                            result = await interview_engine.answer(cid, text, turn_id)
                    finally:
                        llm_timings.reset(token)
                    tts_ms = await _send_turn(websocket, result, str(turn_id))
                    total_ms = _ms(received)
                    if result.completed and not result.replayed:
                        await _on_completed(cid)
                    if not result.replayed:
                        await record_turn(cid, turn_id, mode="voice" if stt else "text", stt_ms=stt_ms,
                                          llm_ms=int(sum(timings) * 1000), tts_ms=tts_ms, total_ms=total_ms,
                                          audio_seconds=stt.audio_seconds if stt else None,
                                          stt_chunks=stt.chunks if stt else None)

                elif msg_type == "end_interview":
                    async with sessions.candidate_lock(cid):
                        result = await interview_engine.end(cid)
                    await _send_turn(websocket, result)
                    await _on_completed(cid)

            except ProviderBusy:
                await websocket.send_json({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 3,
                                           "message": "High demand right now. Retrying your answer automatically..."})
            except LLMUnavailable:
                await websocket.send_json({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 10,
                                           "message": "The interviewer is temporarily unavailable. Retrying..."})
            except LockBusy:
                await websocket.send_json({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                           "message": "Still processing your previous answer..."})
            except InvalidStateTransition as e:
                await websocket.send_json({"type": "error", "code": e.code, "message": str(e), "turn_id": data.get("turn_id")})
            except InterviewError as e:
                await websocket.send_json({"type": "error", "code": e.code, "message": str(e), "turn_id": data.get("turn_id")})
            except (PoolTimeout, OperationalError, InterfaceError):
                logger.warning(f"Database saturated while handling {msg_type} for {cid}")
                await websocket.send_json({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                           "message": "High demand right now. Retrying automatically..."})
            except (RedisError, OSError) as e:
                # Turn writes are idempotent by turn_id, so the client can safely resend.
                logger.warning(f"Transient coordination error for {cid}: {type(e).__name__}")
                await websocket.send_json({"type": "busy", "turn_id": data.get("turn_id"), "for": msg_type, "retry_after": 2,
                                           "message": "Temporary hiccup. Retrying automatically..."})

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception(f"WebSocket error for {cid}")
    finally:
        if await sessions.unregister(cid, conn_id):
            try:
                await interview_engine.mark_disconnected(cid)
            except Exception:
                logger.exception(f"Failed to mark {cid} disconnected")
