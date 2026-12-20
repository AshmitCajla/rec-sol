import uuid
from datetime import datetime
from pydantic import field_validator, BaseModel, EmailStr, Field
from app.models import (
    UserRole, CandidateStatus, ConversationState, InterviewStatus,
    MessageRole, Recommendation, Confidence
)


class OrgCreate(BaseModel):
    name: str
    slug: str


class OrgOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    model_config = {"from_attributes": True}


class UserCreate(BaseModel):
    email: str
    name: str
    password: str
    organization_name: str = "Default"
    role: UserRole = UserRole.RECRUITER


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    org_id: uuid.UUID
    role: UserRole
    is_active: bool
    created_at: datetime
    model_config = {"from_attributes": True}


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class QuestionBlueprint(BaseModel):
    question: str
    competency: str
    difficulty: int = Field(ge=1, le=5)
    expected_concepts: list[str] = []
    evaluation_rubric: str = ""
    allowed_followups: list[str] = []
    max_time_seconds: int = 180


class CompetencyWeight(BaseModel):
    competency: str
    weight: float = Field(ge=0, le=1)


class InterviewCreate(BaseModel):
    title: str
    role: str
    company: str = ""
    criteria: list[str] = []
    question_bank: list[QuestionBlueprint] = []
    competency_weights: list[CompetencyWeight] = []
    time_budget_minutes: int = Field(default=30, ge=5, le=120)
    max_uses: int = Field(default=0, ge=0)
    expires_at: datetime | None = None
    proctoring_mode: str = Field(default="standard", pattern="^(strict|standard|off)$")


class InterviewOut(BaseModel):
    id: uuid.UUID
    title: str
    role: str
    company: str | None
    status: InterviewStatus
    criteria: list
    question_bank: list
    competency_weights: list | dict
    time_budget_minutes: int
    rubric_version: str
    max_uses: int
    uses_count: int = 0
    expires_at: datetime | None
    blueprint_status: str = "draft"
    blueprint_approved_at: datetime | None = None
    proctoring_mode: str = "standard"
    created_at: datetime
    share_link: str | None = None
    candidate_count: int = 0
    completed_count: int = 0
    model_config = {"from_attributes": True}


class InterviewUpdate(BaseModel):
    title: str | None = None
    role: str | None = None
    company: str | None = None
    criteria: list[str] | None = None
    question_bank: list[QuestionBlueprint] | None = None
    competency_weights: list[CompetencyWeight] | None = None
    time_budget_minutes: int | None = Field(default=None, ge=5, le=120)
    status: InterviewStatus | None = None
    proctoring_mode: str | None = Field(default=None, pattern="^(strict|standard|off)$")


class CandidateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: str = Field(default="", max_length=255)


class CandidateProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    resume_skills: list[str] | None = None
    resume_experience: list[dict] | None = None
    verified: bool | None = None
    proctoring_accommodation: bool | None = None
    accommodation_notes: str | None = Field(default=None, max_length=2000)


class CandidateOut(BaseModel):
    id: uuid.UUID
    interview_id: uuid.UUID
    name: str
    email: str | None
    status: CandidateStatus
    batch_id: uuid.UUID | None = None
    profile_verified_at: datetime | None = None
    proctoring_accommodation: bool = False
    accommodation_notes: str | None = None
    resume_skills: list | None = None
    resume_experience: list | None = None
    consent_given_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    invite_expires_at: datetime | None = None
    erased_at: datetime | None = None
    model_config = {"from_attributes": True}


class MessageOut(BaseModel):
    id: uuid.UUID
    role: MessageRole
    content: str
    kind: str | None = None
    competency: str | None = None
    sequence_number: int
    timestamp: datetime
    duration_ms: int | None
    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    id: uuid.UUID
    candidate_id: uuid.UUID
    state: ConversationState
    current_competency: str | None
    competencies_tested: list
    time_elapsed_seconds: int
    messages: list[MessageOut] = []
    model_config = {"from_attributes": True}


class EvidenceOut(BaseModel):
    competency: str
    weight: float
    score: int | None
    status: str = "assessed"
    evidence_quotes: list
    expected_elements: list
    missing_concepts: list
    explanation: str | None
    confidence: Confidence
    model_config = {"from_attributes": True}

    @field_validator("evidence_quotes", "expected_elements", "missing_concepts", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v if v is not None else []


class EvaluationOut(BaseModel):
    id: uuid.UUID
    candidate_id: uuid.UUID
    interview_id: uuid.UUID
    version: int
    overall_recommendation: Recommendation | None
    overall_score: float | None
    model_provider: str | None
    model_name: str | None
    rubric_version: str | None
    prompt_version: str | None = None
    coverage: float | None = None
    summary: str | None = None
    evidence: list[EvidenceOut] = []
    created_at: datetime
    model_config = {"from_attributes": True}


class RecruiterReviewCreate(BaseModel):
    override_recommendation: Recommendation | None = None
    decision: str | None = Field(default=None, pattern="^(advance|hold|reject|reinterview)$")
    feedback: str = Field(min_length=1, max_length=10000)


class RecruiterReviewOut(BaseModel):
    id: uuid.UUID
    evaluation_id: uuid.UUID
    reviewer_id: uuid.UUID
    override_recommendation: Recommendation | None
    decision: str | None = None
    feedback: str
    created_at: datetime
    model_config = {"from_attributes": True}


class LLMQuestionSelection(BaseModel):
    question: str
    competency: str
    difficulty: int
    expected_concepts: list[str]
    reasoning: str


class LLMAnswerAnalysis(BaseModel):
    quality: str = Field(description="strong, partial, or weak")
    concepts_demonstrated: list[str]
    concepts_missing: list[str]
    should_follow_up: bool
    follow_up_question: str | None = None
    reasoning: str


class LLMEvaluationScore(BaseModel):
    competency: str
    assessed: bool = True
    score: int | None = Field(default=None, ge=1, le=5)
    evidence_quotes: list[str]
    expected_elements: list[str]
    missing_concepts: list[str]
    explanation: str
    confidence: str = Field(description="high, medium, or low")


class LLMFullEvaluation(BaseModel):
    competency_scores: list[LLMEvaluationScore]
    summary: str
