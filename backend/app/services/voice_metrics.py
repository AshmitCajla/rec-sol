"""Per-turn latency, split into STT, LLM, TTS and end-to-end, plus percentile summaries for /api/metrics."""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy import text
from app.database import async_session
from app.models import TurnMetric

logger = logging.getLogger(__name__)


async def record_turn(candidate_id: uuid.UUID, turn_id: uuid.UUID, *, mode: str, llm_ms: int, total_ms: int,
                      stt_ms: int | None = None, tts_ms: int | None = None, audio_seconds: float | None = None,
                      stt_chunks: int | None = None, outcome: str = "ok") -> None:
    """Best effort: a metrics write must never affect the interview."""
    try:
        async with async_session() as db:
            db.add(TurnMetric(candidate_id=candidate_id, turn_id=turn_id, mode=mode, stt_ms=stt_ms, llm_ms=llm_ms,
                              tts_ms=tts_ms, total_ms=total_ms, audio_seconds=audio_seconds, stt_chunks=stt_chunks,
                              outcome=outcome))
            await db.commit()
    except Exception:
        logger.exception("Could not record turn latency for %s", candidate_id)


async def summary(hours: int = 24) -> dict:
    """p50/p95 per component over the window, from recorded turns (real traffic only, never estimated)."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    async with async_session() as db:
        row = (await db.execute(text("""
            SELECT count(*) AS turns,
                   count(*) FILTER (WHERE mode = 'voice') AS voice_turns,
                   count(*) FILTER (WHERE outcome <> 'ok') AS failed_voice_turns,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY stt_ms) AS stt_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY stt_ms) AS stt_p95,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY llm_ms) FILTER (WHERE outcome = 'ok') AS llm_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY llm_ms) FILTER (WHERE outcome = 'ok') AS llm_p95,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY tts_ms) AS tts_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY tts_ms) AS tts_p95,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY total_ms) FILTER (WHERE outcome = 'ok') AS total_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY total_ms) FILTER (WHERE outcome = 'ok') AS total_p95
            FROM turn_metrics WHERE created_at >= :since"""), {"since": since})).mappings().one()
    return {"window_hours": hours, **{k: (round(v) if isinstance(v, float) else v) for k, v in row.items()}}
