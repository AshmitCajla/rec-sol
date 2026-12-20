"""Operational failure counters, read from the database (the source of truth), for /api/metrics and the
recruiter-facing operations panel. Each counter is a plain count over a time window; nothing is sampled."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from sqlalchemy import select, func
from app.models import (
    Candidate, CandidateImport, Conversation, ConversationState, EmailMessage, Interview, RecordingSegment, TurnMetric,
)


async def failure_summary(db, hours: int = 24, org_id=None) -> dict:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=hours)

    def org(q, model):
        if org_id is None:
            return q
        if model is Candidate:
            return q.where(Candidate.interview_id.in_(select(Interview.id).where(Interview.org_id == org_id)))
        if hasattr(model, "org_id"):
            return q.where(model.org_id == org_id)
        return q.where(model.candidate_id.in_(select(Candidate.id).join(Interview, Interview.id == Candidate.interview_id)
                                              .where(Interview.org_id == org_id)))

    async def count(model, *where):
        q = org(select(func.count()).select_from(model).where(*where), model)
        return (await db.execute(q)).scalar() or 0

    interviews_failed = await count(Conversation, Conversation.state == ConversationState.FAILED,
                                    Conversation.created_at > since - timedelta(days=1))
    stt_failed = await count(TurnMetric, TurnMetric.outcome == "stt_failed", TurnMetric.created_at > since)
    empty = await count(TurnMetric, TurnMetric.outcome == "empty_transcript", TurnMetric.created_at > since)
    lat_q = org(select(func.percentile_cont(0.5).within_group(TurnMetric.llm_ms),
                       func.percentile_cont(0.95).within_group(TurnMetric.llm_ms), func.count())
                .where(TurnMetric.created_at > since), TurnMetric)
    p50, p95, turns = (await db.execute(lat_q)).one()
    tts_q = org(select(func.count()).select_from(TurnMetric).where(
        TurnMetric.created_at > since, TurnMetric.mode == "voice", TurnMetric.tts_ms.is_(None)), TurnMetric)
    emails_failed = await count(EmailMessage, EmailMessage.status == "failed", EmailMessage.created_at > since)
    emails_backlog = await count(EmailMessage, EmailMessage.status.in_(("queued", "sending")),
                                 EmailMessage.created_at < now - timedelta(minutes=5))
    uploads_partial = await count(RecordingSegment, RecordingSegment.status == "partial",
                                  RecordingSegment.started_at > since)
    deletion_overdue = await count(RecordingSegment, RecordingSegment.deleted_at.is_(None),
                                   RecordingSegment.status != "deleted",
                                   RecordingSegment.expires_at < now - timedelta(hours=2))
    eval_backlog = await count(Candidate, Candidate.stage == "completed",
                               Candidate.completed_at < now - timedelta(hours=1))
    imports_failed = await count(CandidateImport, CandidateImport.status == "failed",
                                 CandidateImport.created_at > since)
    imports_stuck = await count(CandidateImport, CandidateImport.status.in_(("uploaded", "validating", "importing",
                                                                             "parsing", "validating_run")),
                                CandidateImport.updated_at < now - timedelta(minutes=15))
    return {
        "window_hours": hours,
        "interview_failures": interviews_failed,
        "stt_failures": stt_failed, "empty_transcripts": empty,
        "voice_turns_without_server_tts": (await db.execute(tts_q)).scalar() or 0,
        "llm_turn_latency_ms": {"p50": round(p50) if p50 is not None else None,
                                "p95": round(p95) if p95 is not None else None, "turns": turns},
        "email_failures": emails_failed, "email_backlog_over_5_min": emails_backlog,
        "recording_uploads_incomplete": uploads_partial,
        "evaluations_waiting_over_1h": eval_backlog,
        "retention_deletions_overdue": deletion_overdue,
        "import_failures": imports_failed, "imports_stuck": imports_stuck,
        "note": "Counts over the window from database rows; 0 can also mean there was no activity.",
    }
