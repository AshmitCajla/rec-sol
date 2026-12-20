import uuid
import enum
from datetime import datetime
from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, Text, ForeignKey,
    Enum as SAEnum, UniqueConstraint, Index, func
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


class ConversationState(str, enum.Enum):
    CREATED = "created"
    WAITING = "waiting"
    CONSENT = "consent"
    ASKING = "asking"
    LISTENING = "listening"
    PROCESSING = "processing"
    PAUSED = "paused"
    COMPLETED = "completed"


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
    # draft -> approved. Invites and share-link registration require an approved blueprint.
    blueprint_status = Column(String(20), nullable=False, default="draft", server_default="draft")
    blueprint_approved_at = Column(DateTime(timezone=True))
    blueprint_approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    # strict: camera + screen required | standard: camera required | off: no proctoring signals required
    proctoring_mode = Column(String(20), nullable=False, default="standard", server_default="standard")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    organization = relationship("Organization", back_populates="interviews")
    created_by_user = relationship("User", back_populates="interviews", foreign_keys=[created_by])
    candidates = relationship("Candidate", back_populates="interview")
    evaluations = relationship("Evaluation", back_populates="interview")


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
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    resume_text = Column(Text)
    resume_skills = Column(JSONB, default=list)
    resume_experience = Column(JSONB, default=list)
    invite_token_hash = Column(String(255), unique=True)
    invite_expires_at = Column(DateTime(timezone=True))
    # Bumped to revoke every issued candidate session token (invite regenerated, data erased).
    session_epoch = Column(Integer, nullable=False, default=0, server_default="0")
    erased_at = Column(DateTime(timezone=True))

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
    paused_reason = Column(String(100))
    current_question_index = Column(Integer, nullable=False, default=0, server_default="0")
    current_followups = Column(Integer, nullable=False, default=0, server_default="0")
    question_started_at = Column(DateTime(timezone=True))
    # {competency: {"questions": n, "answers": n, "followups": n}}
    coverage = Column(JSONB, nullable=False, default=dict, server_default="{}")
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
    status = Column(String(20), nullable=False, default="assessed", server_default="assessed")
    evidence_quotes = Column(JSONB, default=list)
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


class ProctoringViolation(Base):
    __tablename__ = "proctoring_violations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=gen_uuid)
    candidate_id = Column(UUID(as_uuid=True), ForeignKey("candidates.id"), nullable=False, index=True)
    type = Column(String(50), nullable=False)
    details = Column(Text)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

    candidate = relationship("Candidate", backref="violations")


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
