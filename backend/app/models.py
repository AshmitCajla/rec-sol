import uuid
import enum
from datetime import datetime
from sqlalchemy import (
    Column, String, Integer, BigInteger, Float, Boolean, DateTime, Text, ForeignKey, LargeBinary,
    Enum as SAEnum, UniqueConstraint, Index, func, text
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from app.database import Base


def gen_uuid():
    return uuid.uuid4()


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    RECRUITER = "recruiter"


class CandidateStatus(str, enum.Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"  # left, declined consent, or withdrew consent; terminal for this attempt


class ConversationState(str, enum.Enum):
    """Transitions are validated in app/services/conversation_state.py; never assign .state directly."""
    CREATED = "created"
    INVITED = "invited"
    WAITING = "waiting"  # candidate opened their link; consent not yet given
    CONSENT = "consent"  # consent recorded; interview not started
    SETUP = "setup"  # consented; camera/screen/fullscreen being set up
    READY = "ready"  # required signals present; about to start
    ACTIVE = "active"
    SPEAKING = "speaking"  # interviewer turn delivered, being played to the candidate
    LISTENING = "listening"
    PROCESSING = "processing"
    PAUSED = "paused"  # proctoring requirement missing
    RECONNECTING = "reconnecting"  # connection lost mid-interview
    COMPLETED = "completed"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"  # candidate ended the interview (terminal; reconnects never restart it)
    DECLINED = "declined"  # candidate declined consent (terminal)
    ASKING = "asking"  # legacy, unused; kept so old rows still load


class InterviewStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class MessageRole(str, enum.Enum):
    INTERVIEWER = "interviewer"
    CANDIDATE = "candidate"
    SYSTEM = "system"


class Recommendation(str, enum.Enum):
    STRONG_ADVANCE = "strong_advance"
    ADVANCE = "advance"
    BORDERLINE = "borderline"
    REJECT = "reject"
    INSUFFICIENT_DATA = "insufficient_data"


class Confidence(str, enum.Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    name = Column(String(255), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    settings = Column(JSONB, default=dict)
    subscription_status = Column(String(50), default="active")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    users = relationship("User", back_populates="organization")
    interviews = relationship("Interview", back_populates="organization")


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    email = Column(String(255), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    password_hash = Column(String(255), nullable=False)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    role = Column(SAEnum(UserRole), default=UserRole.RECRUITER)
    is_active = Column(Boolean, default=True)
    # Bumped to revoke every access and refresh token issued to this user (logout everywhere, deactivation).
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    last_login_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    organization = relationship("Organization", back_populates="users")
    interviews = relationship("Interview", back_populates="created_by_user", foreign_keys="Interview.created_by")
    reviews = relationship("RecruiterReview", back_populates="reviewer")


class Interview(Base):
    __tablename__ = "interviews"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    title = Column(String(255), nullable=False)
    role = Column(String(255), nullable=False)
    company = Column(String(255))
    status = Column(SAEnum(InterviewStatus), default=InterviewStatus.ACTIVE)
    criteria = Column(JSONB, default=list)
    question_bank = Column(JSONB, default=list)
    competency_weights = Column(JSONB, default=dict)
    time_budget_minutes = Column(Integer, default=30)
    share_token_hash = Column(String(255), unique=True)
    rubric_version = Column(String(50), default="1.0")
    expires_at = Column(DateTime(timezone=True))
    max_uses = Column(Integer, default=0)
    uses_count = Column(Integer, nullable=False, default=0, server_default="0")
    # Job definition (recruiter-authored).
    description = Column(Text)
    seniority = Column(String(20))  # intern | junior | mid | senior | staff | principal
    required_skills = Column(JSONB, nullable=False, default=list, server_default="[]")
    optional_skills = Column(JSONB, nullable=False, default=list, server_default="[]")
    min_years_experience = Column(Integer)
    difficulty = Column(String(10), nullable=False, default="medium", server_default="medium")  # easy | medium | hard
    assessment_expectations = Column(Text)
    # Working copy of the blueprint (question_bank, competency_weights above plus these). Published as an
    # immutable BlueprintVersion on approval; candidates are pinned to the version they start on.
    competency_descriptions = Column(JSONB, nullable=False, default=dict, server_default="{}")
    required_coverage = Column(Float, nullable=False, default=0.6, server_default="0.6")
    current_blueprint_version_id = Column(UUID(as_uuid=True), ForeignKey("blueprint_versions.id", use_alter=True,
                                                                         name="fk_interviews_current_blueprint_version"))
    blueprint_has_draft_changes = Column(Boolean, nullable=False, default=False, server_default="false")
    # Lifecycle of the published assessment: draft -> approved -> active -> completed.
    # draft: never approved. approved: published, nobody started. active: a candidate started. completed: closed.
    blueprint_status = Column(String(20), nullable=False, default="draft", server_default="draft")
    blueprint_approved_at = Column(DateTime(timezone=True))
    blueprint_approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    # strict: camera + screen required | standard: camera required | off: no proctoring signals required
    proctoring_mode = Column(String(20), nullable=False, default="standard", server_default="standard")
    # adaptive: core questions are tailored to the candidate (same competency, concepts and rubric) |
    # standardized: core questions are spoken verbatim from the approved blueprint.
    question_mode = Column(String(20), nullable=False, default="adaptive", server_default="adaptive")
    # ---- Hiring campaign (one job opening, its candidate list, invitations and reporting) ----
    department = Column(String(255))
    location = Column(String(255))
    max_years_experience = Column(Integer)
    interview_language = Column(String(20), nullable=False, default="en-IN", server_default="en-IN")
    # Last day candidates can take the interview; invitations never outlive it.
    deadline_at = Column(DateTime(timezone=True))
    invite_ttl_days = Column(Integer)  # NULL = INVITE_TTL_DAYS
    support_email = Column(String(255))
    # Structured assessment plan drawn from the job description (competencies, knowledge areas, resume claims
    # to verify ...). Recruiter-editable; recruiter text, never candidate data.
    job_analysis = Column(JSONB, nullable=False, default=dict, server_default="{}")
    # draft -> launched (invitations going out) -> closed (deadline passed or closed by a recruiter)
    campaign_status = Column(String(20), nullable=False, default="draft", server_default="draft")
    launched_at = Column(DateTime(timezone=True))
    launched_by = Column(UUID(as_uuid=True), ForeignKey("users.id", name="fk_interviews_launched_by"))
    closed_at = Column(DateTime(timezone=True))
    # Extra recipients of the campaign summary (the campaign owner always receives it).
    report_recipients = Column(JSONB, nullable=False, default=list, server_default="[]")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    organization = relationship("Organization", back_populates="interviews")
    created_by_user = relationship("User", back_populates="interviews", foreign_keys=[created_by])
    candidates = relationship("Candidate", back_populates="interview")
    evaluations = relationship("Evaluation", back_populates="interview")


class BlueprintVersion(Base):
    """Immutable snapshot of an approved assessment. Never updated after insert."""
    __tablename__ = "blueprint_versions"
    __table_args__ = (UniqueConstraint("interview_id", "version", name="uq_blueprint_version"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    rubric_version = Column(String(50), nullable=False)
    question_bank = Column(JSONB, nullable=False)
    competency_weights = Column(JSONB, nullable=False)
    competency_descriptions = Column(JSONB, nullable=False, default=dict)
    required_coverage = Column(Float, nullable=False)
    time_budget_minutes = Column(Integer, nullable=False)
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    approved_at = Column(DateTime(timezone=True), server_default=func.now())


class CandidateBatch(Base):
    __tablename__ = "candidate_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    source = Column(String(30), nullable=False, default="bulk_upload")
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Candidate(Base):
    __tablename__ = "candidates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("candidate_batches.id"), index=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255))
    status = Column(SAEnum(CandidateStatus), default=CandidateStatus.PENDING, index=True)
    profile_verified_at = Column(DateTime(timezone=True))
    proctoring_accommodation = Column(Boolean, nullable=False, default=False, server_default="false")
    accommodation_notes = Column(Text)
    attempts_used = Column(Integer, default=0)
    consent_given_at = Column(DateTime(timezone=True))
    consent_withdrawn_at = Column(DateTime(timezone=True))
    consent_policy_version = Column(String(40))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    resume_text = Column(Text)
    resume_skills = Column(JSONB, default=list)
    resume_experience = Column(JSONB, default=list)
    invite_token_hash = Column(String(255), unique=True)
    invite_expires_at = Column(DateTime(timezone=True))
    invited_at = Column(DateTime(timezone=True))
    scheduled_for = Column(DateTime(timezone=True))
    # Recruitment pipeline stage; transitions validated in app/services/pipeline.py.
    stage = Column(String(20), nullable=False, default="needs_review", server_default="needs_review", index=True)
    # Assessment version this candidate is measured against (set when the interview starts).
    blueprint_version_id = Column(UUID(as_uuid=True), ForeignKey("blueprint_versions.id", name="fk_candidates_blueprint_version"))
    # Full extraction: phone, education, projects, achievements, per-field confidence and source snippets.
    resume_profile = Column(JSONB, nullable=False, default=dict, server_default="{}")
    # Bumped to revoke every issued candidate session token (invite regenerated, data erased).
    session_epoch = Column(Integer, nullable=False, default=0, server_default="0")
    erased_at = Column(DateTime(timezone=True))
    # Spreadsheet-import details (as given by the recruiter's file, not inferred).
    phone = Column(String(40))
    college = Column(String(255))
    experience_label = Column(String(100))  # as written in the sheet, e.g. "2 years", "Fresher"
    experience_years = Column(Float)  # parsed from experience_label when unambiguous
    source = Column(String(20), nullable=False, default="manual", server_default="manual")  # manual | resume | spreadsheet | share_link
    import_id = Column(UUID(as_uuid=True), ForeignKey("candidate_imports.id", use_alter=True,
                                                      name="fk_candidates_import"), index=True)
    # Server-observed invitation events (no tracking pixels).
    link_opened_at = Column(DateTime(timezone=True))
    expired_at = Column(DateTime(timezone=True))

    interview = relationship("Interview", back_populates="candidates")
    conversation = relationship("Conversation", back_populates="candidate", uselist=False)
    evaluations = relationship("Evaluation", back_populates="candidate")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), unique=True, nullable=False)
    state = Column(SAEnum(ConversationState), default=ConversationState.CREATED)
    current_competency = Column(String(100))
    competencies_tested = Column(JSONB, default=list)
    concepts_demonstrated = Column(JSONB, default=list)
    concepts_missing = Column(JSONB, default=list)
    time_elapsed_seconds = Column(Integer, default=0)
    version = Column(Integer, default=1)
    last_sequence_number = Column(Integer, default=0)
    paused_at = Column(DateTime(timezone=True))
    # Total seconds spent paused or reconnecting (excluded from the time budget, capped in ai_interviewer).
    paused_seconds = Column(Integer, nullable=False, default=0, server_default="0")
    paused_reason = Column(String(100))
    current_question_index = Column(Integer, nullable=False, default=0, server_default="0")
    current_followups = Column(Integer, nullable=False, default=0, server_default="0")
    question_started_at = Column(DateTime(timezone=True))
    # {competency: {"questions": n, "answers": n, "followups": n}}
    coverage = Column(JSONB, nullable=False, default=dict, server_default="{}")
    # Repeat/clarify requests for the current question (bounded); resume-claim probes asked so far.
    current_clarifications = Column(Integer, nullable=False, default=0, server_default="0")
    claim_probes = Column(Integer, nullable=False, default=0, server_default="0")
    probed_claims = Column(JSONB, nullable=False, default=list, server_default="[]")
    # Last 50 transitions: [{"from", "to", "at", "reason"}]
    state_log = Column(JSONB, nullable=False, default=list, server_default="[]")
    failure_reason = Column(String(300))
    # Why a terminal state was reached: completed | time_budget_used | candidate_requested_exit |
    # candidate_declined | consent_withdrawn | consent_declined | failed
    termination_reason = Column(String(50))
    terminated_at = Column(DateTime(timezone=True))
    # Interviewer working memory: difficulty level, pending confirmation, break, asked questions, flags.
    adaptive_state = Column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    candidate = relationship("Candidate", back_populates="conversation")
    messages = relationship("Message", back_populates="conversation", order_by="Message.sequence_number")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence_number", name="uq_conversation_sequence"),
        UniqueConstraint("conversation_id", "turn_id", name="uq_conversation_turn"),
        Index("ix_messages_conversation_id", "conversation_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    conversation_id = Column(UUID(as_uuid=True), ForeignKey("conversations.id"), nullable=False)
    role = Column(SAEnum(MessageRole), nullable=False)
    content = Column(Text, nullable=False)
    turn_id = Column(UUID(as_uuid=True), default=gen_uuid, nullable=False)
    # question | followup | answer | closing
    kind = Column(String(20))
    competency = Column(String(100))
    question_index = Column(Integer)
    status = Column(String(50), default="delivered")
    duration_ms = Column(Integer)
    sequence_number = Column(Integer, nullable=False)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    conversation = relationship("Conversation", back_populates="messages")


class Evaluation(Base):
    __tablename__ = "evaluations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    version = Column(Integer, default=1)
    overall_recommendation = Column(SAEnum(Recommendation))
    overall_score = Column(Float)
    model_provider = Column(String(50))
    model_name = Column(String(100))
    prompt_version = Column(String(50))
    rubric_version = Column(String(50))
    # Fraction of total competency weight that has verified evidence (0..1).
    coverage = Column(Float)
    summary = Column(Text)
    # The approved blueprint version the candidate was measured against (comparison must match on this).
    blueprint_version_id = Column(UUID(as_uuid=True), ForeignKey("blueprint_versions.id", name="fk_evaluations_blueprint_version"))
    # e.g. ["candidate_text_contained_instructions"]: shown to the recruiter, never used to score.
    flags = Column(JSONB, nullable=False, default=list, server_default="[]")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    candidate = relationship("Candidate", back_populates="evaluations")
    interview = relationship("Interview", back_populates="evaluations")
    evidence = relationship("EvaluationEvidence", back_populates="evaluation")
    reviews = relationship("RecruiterReview", back_populates="evaluation")


class EvaluationEvidence(Base):
    __tablename__ = "evaluation_evidence"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    evaluation_id = Column(UUID(as_uuid=True), ForeignKey("evaluations.id"), nullable=False, index=True)
    competency = Column(String(100), nullable=False)
    weight = Column(Float, nullable=False)
    # NULL when not assessed; never a placeholder number.
    score = Column(Integer)
    # assessed | not_assessed (never asked or answered) | attempted_unscored (answered, but no verifiable score)
    status = Column(String(20), nullable=False, default="assessed", server_default="assessed")
    attempts = Column(Integer)  # candidate answers for this competency, regardless of quality
    evidence_quotes = Column(JSONB, default=list)
    # Where each verified quote came from: [{quote, message_id, sequence_number, question}]
    evidence_sources = Column(JSONB, nullable=False, default=list, server_default="[]")
    # The approved rubric text this competency was judged against (from the pinned blueprint version).
    rubric_criteria = Column(JSONB, nullable=False, default=list, server_default="[]")
    expected_elements = Column(JSONB, default=list)
    missing_concepts = Column(JSONB, default=list)
    explanation = Column(Text)
    confidence = Column(SAEnum(Confidence), default=Confidence.MEDIUM)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    evaluation = relationship("Evaluation", back_populates="evidence")


class RecruiterReview(Base):
    __tablename__ = "recruiter_reviews"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    evaluation_id = Column(UUID(as_uuid=True), ForeignKey("evaluations.id"), nullable=False)
    reviewer_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    override_recommendation = Column(SAEnum(Recommendation))
    decision = Column(String(20))  # advance | hold | reject | reinterview
    feedback = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    evaluation = relationship("Evaluation", back_populates="reviews")
    reviewer = relationship("User", back_populates="reviews")


class AssessmentOverride(Base):
    """A recruiter's change to one AI assessment. The AI row is never modified; overrides are layered on top."""
    __tablename__ = "assessment_overrides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    evaluation_id = Column(UUID(as_uuid=True), ForeignKey("evaluations.id"), nullable=False, index=True)
    reviewer_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    competency = Column(String(100))  # NULL = overall recommendation override
    ai_score = Column(Integer)
    ai_status = Column(String(20))
    override_score = Column(Integer)
    ai_recommendation = Column(String(30))
    override_recommendation = Column(String(30))
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ProctoringViolation(Base):
    __tablename__ = "proctoring_violations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    type = Column(String(50), nullable=False)
    details = Column(Text)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    candidate = relationship("Candidate", backref="violations")


class RecordingChunk(Base):
    """One piece of a session recording, uploaded by the candidate's browser every few seconds.

    kind: "session" (camera video, if used, plus the conversation audio) or "screen" (shared screen, strict mode).
    segment: one continuous recording (a page refresh or a camera restart starts a new one); its chunks, joined in
    seq order, form a playable WebM file.
    """
    __tablename__ = "recording_chunks"
    __table_args__ = (UniqueConstraint("candidate_id", "kind", "segment", "seq", name="uq_recording_chunk"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    segment = Column(BigInteger, nullable=False)
    seq = Column(Integer, nullable=False)
    mime = Column(String(100), nullable=False)
    size = Column(Integer, nullable=False)
    # Legacy rows kept bytes in Postgres; new chunks live in private object storage under storage_key.
    data = Column(LargeBinary)
    storage_key = Column(String(300))
    segment_id = Column(UUID(as_uuid=True), ForeignKey("recording_segments.id"), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class RecordingSegment(Base):
    """One continuous MediaRecorder run (camera+audio "session" or "screen"). Media expires at expires_at.

    status: recording -> complete | partial (chunks missing or the browser stopped without finalising) |
    deleted (media removed by retention, erasure or consent withdrawal; the row stays as an audit trace).
    """
    __tablename__ = "recording_segments"
    __table_args__ = (UniqueConstraint("candidate_id", "kind", "segment", name="uq_recording_segment"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    segment = Column(BigInteger, nullable=False)
    mime = Column(String(100), nullable=False)
    # Server-clock start of the recording (client start corrected by the measured clock offset).
    started_at = Column(DateTime(timezone=True), nullable=False)
    last_chunk_at = Column(DateTime(timezone=True))
    ended_at = Column(DateTime(timezone=True))
    status = Column(String(16), nullable=False, default="recording", server_default="recording", index=True)
    chunks = Column(Integer, nullable=False, default=0, server_default="0")
    bytes = Column(BigInteger, nullable=False, default=0, server_default="0")
    retention_days = Column(Integer, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    deleted_at = Column(DateTime(timezone=True))
    deletion_reason = Column(String(40))  # retention_expired | consent_withdrawn | candidate_withdrawn | erasure
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ConsentRecord(Base):
    """Append-only record of every consent decision (granted, declined, withdrawn)."""
    __tablename__ = "consent_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    status = Column(String(20), nullable=False)  # granted | declined | withdrawn
    method = Column(String(20), nullable=False)  # verbal | typed | button
    policy_version = Column(String(40), nullable=False)
    disclosure_sha256 = Column(String(64), nullable=False)
    # What was disclosed (retention days, providers, recorded streams), so the record stands on its own.
    disclosure = Column(JSONB, nullable=False, default=dict)
    utterance = Column(Text)  # the candidate's words (verbal or typed), when applicable
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class TeamInvitation(Base):
    """An admin invites a colleague into the organisation; the link sets their name and password."""
    __tablename__ = "team_invitations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)
    email = Column(String(255), nullable=False)
    role = Column(SAEnum(UserRole), nullable=False, default=UserRole.RECRUITER)
    token_hash = Column(String(64), unique=True, nullable=False)
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True))
    revoked_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"))
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    action = Column(String(100), nullable=False)
    target_type = Column(String(100))
    target_id = Column(UUID(as_uuid=True))
    meta = Column("metadata", JSONB, default=dict)
    ip_address = Column(String(45))
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ResumeUpload(Base):
    """One uploaded file in a batch. File bytes are deleted as soon as parsing finishes."""
    __tablename__ = "resume_uploads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("candidate_batches.id"), nullable=False, index=True)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(10), nullable=False)  # pdf | docx
    file_sha256 = Column(String(64), nullable=False)
    file_bytes = Column(LargeBinary)
    # queued | processing | parsed | duplicate | failed
    status = Column(String(20), nullable=False, default="queued", index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    error = Column(Text)
    ocr_used = Column(Boolean, nullable=False, default=False, server_default="false")
    ai_parsed = Column(Boolean)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EmailMessage(Base):
    """Outbox. status: queued -> sending -> accepted (mail server took it) | captured (dev, not sent) | failed.
    'accepted' is not 'delivered': SMTP acceptance does not prove the inbox received it."""
    __tablename__ = "email_messages"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_email_messages_idempotency_key"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), index=True)
    kind = Column(String(30), nullable=False)  # invitation | reminder | completion_notice
    to_email = Column(String(255), nullable=False)
    subject = Column(String(255), nullable=False)
    body_text = Column(Text, nullable=False)  # contains {link} placeholder; never the live token
    # Live invite URL, held only until the message is handed to the mail server, then cleared.
    secret_link = Column(Text)
    status = Column(String(20), nullable=False, default="queued", index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    last_error = Column(Text)
    backend = Column(String(20))
    provider_message_id = Column(String(255))
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sent_at = Column(DateTime(timezone=True))
    # HTML alternative (same {link} placeholder rule as body_text).
    body_html = Column(Text)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id", name="fk_email_messages_interview"), index=True)
    # Prevents the same logical email being queued twice (e.g. campaign launch retried, summary sent twice).
    idempotency_key = Column(String(120))


class TurnMetric(Base):
    """Latency of one candidate turn, split by component. No transcript text is stored here."""
    __tablename__ = "turn_metrics"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    turn_id = Column(UUID(as_uuid=True), nullable=False)
    mode = Column(String(10), nullable=False)  # voice | text
    stt_ms = Column(Integer)  # null for text answers
    llm_ms = Column(Integer, nullable=False)
    tts_ms = Column(Integer)  # null when the browser speaks the turn
    total_ms = Column(Integer, nullable=False)  # answer received -> reply sent
    audio_seconds = Column(Float)
    stt_chunks = Column(Integer)
    outcome = Column(String(30), nullable=False, default="ok")  # ok | stt_failed | empty_transcript
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


class CandidateImport(Base):
    """One uploaded candidate spreadsheet (CSV/XLSX/XLS) and its validation/import progress.

    status: uploaded -> parsing -> mapping (headers read, mapping needed or proposed) -> validating -> ready
    (preview available) -> importing -> imported | failed | cancelled. The original file is deleted once the
    import finishes (or after IMPORT_FILE_RETENTION_HOURS), and per-row values after RETENTION_IMPORT_ROWS_DAYS.
    """
    __tablename__ = "candidate_imports"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("candidate_batches.id"))
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(10), nullable=False)  # csv | xlsx | xls
    file_sha256 = Column(String(64), nullable=False)
    file_bytes = Column(LargeBinary)
    file_deleted_at = Column(DateTime(timezone=True))
    status = Column(String(20), nullable=False, default="uploaded", index=True)
    sheet_name = Column(String(255))
    header_row = Column(Integer)
    headers = Column(JSONB, nullable=False, default=list, server_default="[]")
    # {field: column index} detected automatically, and the one the recruiter confirmed.
    detected_mapping = Column(JSONB, nullable=False, default=dict, server_default="{}")
    mapping = Column(JSONB, nullable=False, default=dict, server_default="{}")
    total_rows = Column(Integer, nullable=False, default=0, server_default="0")
    counts = Column(JSONB, nullable=False, default=dict, server_default="{}")
    warnings = Column(JSONB, nullable=False, default=list, server_default="[]")
    error = Column(Text)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    confirmed_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    rows_purged_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CandidateImportRow(Base):
    """One data row of an import. status: valid | warning (importable, with warnings) | invalid | duplicate |
    imported | skipped. Values are recruiter-supplied data; purged after the import retention period."""
    __tablename__ = "candidate_import_rows"
    __table_args__ = (UniqueConstraint("import_id", "row_number", name="uq_import_row"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    import_id = Column(UUID(as_uuid=True), ForeignKey("candidate_imports.id", ondelete="CASCADE"), nullable=False,
                       index=True)
    row_number = Column(Integer, nullable=False)  # 1-based spreadsheet row
    values = Column(JSONB, nullable=False, default=dict)  # normalised {field: value}
    status = Column(String(20), nullable=False, index=True)
    errors = Column(JSONB, nullable=False, default=list, server_default="[]")
    warnings = Column(JSONB, nullable=False, default=list, server_default="[]")
    duplicate_of = Column(String(120))  # "row 4" or "existing candidate"
    resume_ref = Column(String(500))  # what the sheet says about the resume (file name / link)
    resume_upload_id = Column(UUID(as_uuid=True), ForeignKey("resume_uploads.id"))
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"))


class ImportAttachment(Base):
    """A resume file uploaded alongside a spreadsheet (loose files or inside a ZIP), matched to rows by name."""
    __tablename__ = "import_attachments"
    __table_args__ = (UniqueConstraint("import_id", "filename_key", name="uq_import_attachment"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    import_id = Column(UUID(as_uuid=True), ForeignKey("candidate_imports.id", ondelete="CASCADE"), nullable=False,
                       index=True)
    filename = Column(String(255), nullable=False)
    filename_key = Column(String(255), nullable=False)  # lower-cased base name, used for matching
    file_type = Column(String(10), nullable=False)
    file_sha256 = Column(String(64), nullable=False)
    file_bytes = Column(LargeBinary)
    matched_row = Column(Integer)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CandidateDecision(Base):
    """Recruiter decision history for a candidate. Append-only. The AI recommendation at the time is copied in,
    and a decision that goes against it must carry a reason (overrides_ai)."""
    __tablename__ = "candidate_decisions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    decided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    decision = Column(String(20), nullable=False)  # shortlist | reject | hold | human_review
    from_stage = Column(String(20))
    to_stage = Column(String(20), nullable=False)
    ai_recommendation = Column(String(30))
    overrides_ai = Column(Boolean, nullable=False, default=False, server_default="false")
    reason = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CandidateNote(Base):
    __tablename__ = "candidate_notes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    author_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CampaignReport(Base):
    """A campaign summary emailed to the recruiter. trigger: deadline | all_finished | manual.
    Automatic reports are unique per campaign (partial unique index); manual ones may be resent."""
    __tablename__ = "campaign_reports"
    __table_args__ = (Index("uq_campaign_auto_report", "interview_id", unique=True,
                            postgresql_where=text("trigger <> 'manual'")),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    interview_id = Column(UUID(as_uuid=True), ForeignKey("interviews.id"), nullable=False, index=True)
    org_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False)
    trigger = Column(String(20), nullable=False)
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    # Aggregate numbers only (no candidate contact details), as sent.
    snapshot = Column(JSONB, nullable=False, default=dict)
    email_ids = Column(JSONB, nullable=False, default=list, server_default="[]")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
