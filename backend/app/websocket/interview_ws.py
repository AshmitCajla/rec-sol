import json
import uuid
import base64
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from app.database import async_session
from app.models import Conversation, Candidate, ConversationState
from app.services.ai_interviewer import interview_engine
from app.services.evaluation_service import evaluation_engine
from app.services.stt_service import stt_service
from app.services.tts_service import tts_service

logger = logging.getLogger(__name__)
router = APIRouter()

active_connections: dict[str, WebSocket] = {}


@router.websocket("/ws/interview/{candidate_id}")
async def interview_websocket(websocket: WebSocket, candidate_id: str):
    await websocket.accept()
    cid = uuid.UUID(candidate_id)
    active_connections[candidate_id] = websocket

    try:
        async with async_session() as db:
            candidate = await db.execute(select(Candidate).where(Candidate.id == cid))
            candidate = candidate.scalar_one_or_none()
            if not candidate:
                await websocket.send_json({"type": "error", "message": "Candidate not found"})
                await websocket.close()
                return

            conv = await db.execute(select(Conversation).where(Conversation.candidate_id == cid))
            conv = conv.scalar_one_or_none()

            await websocket.send_json({
                "type": "connected",
                "state": conv.state.value if conv else "unknown",
                "candidate_id": candidate_id,
            })

        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "start_interview":
                async with async_session() as db:
                    response = await interview_engine.start_interview(cid, db)
                    await db.commit()
                    audio_data = await tts_service.synthesize(response)
                    await websocket.send_json({
                        "type": "interviewer_message",
                        "text": response,
                        "audio": base64.b64encode(audio_data).decode() if audio_data else None,
                    })

            elif msg_type == "candidate_answer":
                text = data.get("text", "")
                audio_b64 = data.get("audio")
                turn_id = data.get("turn_id", str(uuid.uuid4()))

                if audio_b64 and not text:
                    try:
                        audio_bytes = base64.b64decode(audio_b64)
                        text = await stt_service.transcribe(audio_bytes)
                    except Exception as e:
                        logger.error(f"STT failed: {e}")
                        await websocket.send_json({"type": "error", "message": "Speech recognition failed. Please try again."})
                        continue

                if not text.strip():
                    await websocket.send_json({"type": "error", "message": "Could not understand audio. Please try again."})
                    continue

                await websocket.send_json({"type": "transcription", "text": text, "turn_id": turn_id})
                await websocket.send_json({"type": "processing"})

                async with async_session() as db:
                    response = await interview_engine.process_answer(cid, text, db)
                    await db.commit()

                    conv = await db.execute(select(Conversation).where(Conversation.candidate_id == cid))
                    conv = conv.scalar_one_or_none()

                    audio_data = await tts_service.synthesize(response)
                    await websocket.send_json({
                        "type": "interviewer_message",
                        "text": response,
                        "audio": base64.b64encode(audio_data).decode() if audio_data else None,
                        "state": conv.state.value if conv else "unknown",
                    })

                    if conv and conv.state == ConversationState.COMPLETED:
                        await websocket.send_json({"type": "generating_evaluation"})
                        evaluation = await evaluation_engine.generate_evaluation(cid, db)
                        await db.commit()
                        await websocket.send_json({
                            "type": "interview_complete",
                            "evaluation_id": str(evaluation.id),
                        })

            elif msg_type == "end_interview":
                async with async_session() as db:
                    conv = await db.execute(select(Conversation).where(Conversation.candidate_id == cid))
                    conv = conv.scalar_one_or_none()
                    if conv and conv.state != ConversationState.COMPLETED:
                        candidate = await db.execute(select(Candidate).where(Candidate.id == cid))
                        candidate = candidate.scalar_one()
                        from app.models import Interview, CandidateStatus
                        from datetime import datetime, timezone
                        interview = await db.execute(select(Interview).where(Interview.id == candidate.interview_id))
                        interview = interview.scalar_one()

                        closing = "Thank you for your time today. The interview has been concluded."
                        from app.models import MessageRole
                        conv.last_sequence_number = (conv.last_sequence_number or 0) + 1
                        from app.models import Message
                        msg = Message(
                            conversation_id=conv.id, role=MessageRole.INTERVIEWER,
                            content=closing, sequence_number=conv.last_sequence_number,
                        )
                        db.add(msg)
                        conv.state = ConversationState.COMPLETED
                        candidate.status = CandidateStatus.COMPLETED
                        candidate.completed_at = datetime.now(timezone.utc)

                        await db.commit()

                        await websocket.send_json({"type": "generating_evaluation"})
                        evaluation = await evaluation_engine.generate_evaluation(cid, db)
                        await db.commit()
                        await websocket.send_json({
                            "type": "interview_complete",
                            "evaluation_id": str(evaluation.id),
                        })

            elif msg_type == "ping":
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        logger.info(f"Client {candidate_id} disconnected")
        async with async_session() as db:
            conv = await db.execute(select(Conversation).where(Conversation.candidate_id == cid))
            conv = conv.scalar_one_or_none()
            if conv and conv.state not in (ConversationState.COMPLETED, ConversationState.PAUSED):
                conv.state = ConversationState.PAUSED
                await db.commit()
    except Exception as e:
        logger.error(f"WebSocket error for {candidate_id}: {e}")
    finally:
        active_connections.pop(candidate_id, None)
