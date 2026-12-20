"""Candidate data erasure and retention purging. See docs/DATA_PRIVACY.md.

Erasure removes personal data and free text written by or about the candidate, and keeps the
non-identifying skeleton (scores, decision, timestamps) so hiring records and audit history stay consistent.
"""
import logging
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, update, delete
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import get_settings
from app.models import (
    Candidate, Conversation, Message, Evaluation, EvaluationEvidence, RecruiterReview, ProctoringViolation,
    AssessmentOverride,
    ResumeUpload, EmailMessage,
)

logger = logging.getLogger(__name__)
ERASED_NAME = "Erased candidate"
ERASED_TEXT = "[erased]"


@dataclass
class PurgeCounts:
    resumes: int = 0
    transcripts: int = 0
    messages: int = 0
    evidence_rows: int = 0
    proctoring_events: int = 0
    upload_files: int = 0
    recording_chunks: int = 0
    recording_segments: int = 0
    recording_objects: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


async def _scrub_transcripts(db: AsyncSession, candidate_ids: list) -> tuple[int, int]:
    if not candidate_ids:
        return 0, 0
    conv_ids = select(Conversation.id).where(Conversation.candidate_id.in_(candidate_ids))
    messages = (await db.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))).rowcount or 0
    eval_ids = select(Evaluation.id).where(Evaluation.candidate_id.in_(candidate_ids))
    evidence = (await db.execute(
        update(EvaluationEvidence).where(EvaluationEvidence.evaluation_id.in_(eval_ids))
        .values(evidence_quotes=[], evidence_sources=[], explanation=None)
    )).rowcount or 0
    await db.execute(update(Evaluation).where(Evaluation.candidate_id.in_(candidate_ids)).values(summary=None))
    return messages, evidence


async def erase_candidate(db: AsyncSession, candidate: Candidate) -> dict:
    """Irreversibly remove a candidate's personal data. Caller audits and commits."""
    messages, evidence = await _scrub_transcripts(db, [candidate.id])
    events = (await db.execute(
        delete(ProctoringViolation).where(ProctoringViolation.candidate_id == candidate.id)
    )).rowcount or 0
    from app.models import Interview, ConsentRecord
    from app.services.recordings import delete_candidate_media
    org_id = (await db.execute(select(Interview.org_id).where(Interview.id == candidate.interview_id))).scalar_one()
    media = await delete_candidate_media(db, candidate.id, org_id, "erasure")
    recording_chunks = media.chunk_rows
    await db.execute(update(ConsentRecord).where(ConsentRecord.candidate_id == candidate.id).values(utterance=None))
    eval_ids = select(Evaluation.id).where(Evaluation.candidate_id == candidate.id)
    reviews = (await db.execute(
        update(RecruiterReview).where(RecruiterReview.evaluation_id.in_(eval_ids)).values(feedback=ERASED_TEXT)
    )).rowcount or 0
    await db.execute(update(AssessmentOverride).where(AssessmentOverride.evaluation_id.in_(eval_ids))
                     .values(reason=ERASED_TEXT))
    await db.execute(update(ResumeUpload).where(ResumeUpload.candidate_id == candidate.id)
                     .values(file_bytes=None, filename="[erased]"))
    await db.execute(update(EmailMessage).where(EmailMessage.candidate_id == candidate.id)
                     .values(to_email="[erased]", subject="[erased]", body_text="[erased]", secret_link=None))
    candidate.resume_profile = {}
    candidate.name = ERASED_NAME
    candidate.email = None
    candidate.resume_text = None
    candidate.resume_skills = []
    candidate.resume_experience = []
    candidate.accommodation_notes = None
    candidate.invite_token_hash = None
    candidate.invite_expires_at = None
    candidate.session_epoch = (candidate.session_epoch or 0) + 1
    candidate.erased_at = datetime.now(timezone.utc)
    return {"messages": messages, "evidence_rows": evidence, "proctoring_events": events, "reviews_redacted": reviews,
            "recording_chunks": recording_chunks, "recording_segments": media.segments, "media_objects": media.objects}


async def purge_expired(db: AsyncSession, now: datetime | None = None, dry_run: bool = False) -> PurgeCounts:
    """Apply RETENTION_*_DAYS. A category with 0 days is never purged."""
    s, now, counts = get_settings(), now or datetime.now(timezone.utc), PurgeCounts()

    if s.retention_resume_days > 0:
        cutoff = now - timedelta(days=s.retention_resume_days)
        ids = (await db.execute(select(Candidate.id).where(
            Candidate.created_at < cutoff, Candidate.resume_text.is_not(None)))).scalars().all()
        counts.resumes = len(ids)
        if ids and not dry_run:
            await db.execute(update(Candidate).where(Candidate.id.in_(ids))
                             .values(resume_text=None, resume_skills=[], resume_experience=[], resume_profile={}))

    if s.retention_transcript_days > 0:
        cutoff = now - timedelta(days=s.retention_transcript_days)
        ids = (await db.execute(select(Candidate.id).where(
            Candidate.completed_at.is_not(None), Candidate.completed_at < cutoff))).scalars().all()
        if ids:
            conv_ids = select(Conversation.id).where(Conversation.candidate_id.in_(ids))
            with_messages = (await db.execute(
                select(Message.conversation_id).where(Message.conversation_id.in_(conv_ids)).distinct()
            )).scalars().all()
            counts.transcripts = len(with_messages)
            if not dry_run:
                counts.messages, counts.evidence_rows = await _scrub_transcripts(db, list(ids))

    # Files are deleted right after parsing; only failed uploads keep bytes (for retry), at most 7 days.
    stale = (await db.execute(select(ResumeUpload.id).where(
        ResumeUpload.file_bytes.is_not(None), ResumeUpload.status == "failed",
        ResumeUpload.updated_at < now - timedelta(days=7)))).scalars().all()
    counts.upload_files = len(stale)
    if stale and not dry_run:
        await db.execute(update(ResumeUpload).where(ResumeUpload.id.in_(stale)).values(file_bytes=None))

    if s.retention_proctoring_days > 0:
        cutoff = now - timedelta(days=s.retention_proctoring_days)
        q = ProctoringViolation.timestamp < cutoff
        if dry_run:
            counts.proctoring_events = len((await db.execute(select(ProctoringViolation.id).where(q))).all())
        else:
            counts.proctoring_events = (await db.execute(delete(ProctoringViolation).where(q))).rowcount or 0

    # Recording media: strict 7-10 day retention, abandoned segments, legacy chunks and orphaned objects.
    from app.services.recordings import purge_media
    media = await purge_media(db, now=now, dry_run=dry_run)
    counts.recording_chunks = media.chunk_rows + media.legacy_chunks
    counts.recording_segments = media.expired_segments
    counts.recording_objects = media.objects + media.orphans

    logger.info("retention purge%s: %s", " (dry run)" if dry_run else "", counts.as_dict())
    return counts
