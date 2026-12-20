import uuid
from datetime import datetime
from pydantic import field_validator, computed_field, BaseModel, EmailStr, Field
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
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(min_length=1, max_length=255)
    password: str = Field(max_length=200)
    organization_name: str = Field(default="Default", min_length=1, max_length=255)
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
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None  # omitted when the browser refreshes through the httpOnly cookie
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
    max_time_seconds: int = Field(default=180, ge=30, le=1200)
    # Relative importance within its competency; shown to the evaluator. Competency weights set the overall score.
    weight: float = Field(default=1.0, gt=0, le=5)
    expected_answer: str = Field(default="", max_length=2000)


class CompetencyWeight(BaseModel):
    competency: str
    weight: float = Field(ge=0, le=1)


SENIORITY = "^(intern|junior|mid|senior|staff|principal)$"
DIFFICULTY = "^(easy|medium|hard)$"


# Speech recognition and synthesis are configured and tested for this language only. Adding one means verifying
# Gnani STT/TTS and the interviewer prompts in it first; until then the API refuses anything else.
SUPPORTED_LANGUAGES = ("en-IN",)


class ReminderRules(BaseModel):
    """Automatic candidate reminders for one campaign (sent by the jobs worker; see app/services/reminders.py)."""
    enabled: bool = False
    first_after_hours: int = Field(default=48, ge=1, le=336)     # after the invitation, if not started
    every_hours: int = Field(default=72, ge=12, le=336)          # between reminders
    max_reminders: int = Field(default=2, ge=0, le=5)            # per candidate, all kinds together
    deadline_hours_before: int | None = Field(default=24, ge=1, le=168)  # one last nudge before the deadline
    include_started: bool = True                                 # also nudge started-but-unfinished interviews


class CampaignFields(BaseModel):
    department: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    language: str = Field(default="en-IN", pattern="^(en-IN)$")
    invite_expiry_days: int | None = Field(default=None, ge=1, le=60)
    reminder_rules: ReminderRules = ReminderRules()


class JobFields(BaseModel):
    description: str | None = Field(default=None, max_length=20000)
    seniority: str | None = Field(default=None, pattern=SENIORITY)
    required_skills: list[str] = Field(default=[], max_length=50)
    optional_skills: list[str] = Field(default=[], max_length=50)
    min_years_experience: int | None = Field(default=None, ge=0, le=50)
    difficulty: str = Field(default="medium", pattern=DIFFICULTY)
    assessment_expectations: str | None = Field(default=None, max_length=5000)


class InterviewCreate(JobFields, CampaignFields):
    title: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=255)
    company: str = ""
    criteria: list[str] = []
    competency_descriptions: dict[str, str] = {}
    required_coverage: float = Field(default=0.6, ge=0.3, le=1.0)
    question_bank: list[QuestionBlueprint] = []
    competency_weights: list[CompetencyWeight] = []
    time_budget_minutes: int = Field(default=30, ge=5, le=120)
    max_uses: int = Field(default=0, ge=0)
    expires_at: datetime | None = None
    proctoring_mode: str = Field(default="standard", pattern="^(strict|standard|off)$")
    question_mode: str = Field(default="adaptive", pattern="^(adaptive|standardized)$")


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
    blueprint_has_draft_changes: bool = False
    current_blueprint_version_id: uuid.UUID | None = None
    current_blueprint_version: int | None = None
    description: str | None = None
    seniority: str | None = None
    required_skills: list = []
    optional_skills: list = []
    min_years_experience: int | None = None
    difficulty: str = "medium"
    assessment_expectations: str | None = None
    competency_descriptions: dict = {}
    required_coverage: float = 0.6
    proctoring_mode: str = "standard"
    question_mode: str = "adaptive"
    department: str | None = None
    location: str | None = None
    language: str = "en-IN"
    invite_expiry_days: int | None = None
    reminder_rules: dict = {}
    created_at: datetime
    share_link: str | None = None
    candidate_count: int = 0
    completed_count: int = 0
    model_config = {"from_attributes": True}


class InterviewUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    role: str | None = Field(default=None, min_length=1, max_length=255)
    company: str | None = None
    criteria: list[str] | None = None
    description: str | None = Field(default=None, max_length=20000)
    seniority: str | None = Field(default=None, pattern=SENIORITY)
    required_skills: list[str] | None = Field(default=None, max_length=50)
    optional_skills: list[str] | None = Field(default=None, max_length=50)
    min_years_experience: int | None = Field(default=None, ge=0, le=50)
    difficulty: str | None = Field(default=None, pattern=DIFFICULTY)
    assessment_expectations: str | None = Field(default=None, max_length=5000)
    question_bank: list[QuestionBlueprint] | None = None
    competency_weights: list[CompetencyWeight] | None = None
    competency_descriptions: dict[str, str] | None = None
    required_coverage: float | None = Field(default=None, ge=0.3, le=1.0)
    time_budget_minutes: int | None = Field(default=None, ge=5, le=120)
    status: InterviewStatus | None = None
    proctoring_mode: str | None = Field(default=None, pattern="^(strict|standard|off)$")
    question_mode: str | None = Field(default=None, pattern="^(adaptive|standardized)$")
    department: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    language: str | None = Field(default=None, pattern="^(en-IN)$")
    invite_expiry_days: int | None = Field(default=None, ge=1, le=60)
    reminder_rules: ReminderRules | None = None
    expires_at: datetime | None = None  # campaign deadline; null removes it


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
    stage: str = "needs_review"
    invited_at: datetime | None = None
    scheduled_for: datetime | None = None
    blueprint_version_id: uuid.UUID | None = None
    resume_profile: dict = {}
    model_config = {"from_attributes": True}

    @field_validator("resume_profile", mode="before")
    @classmethod
    def _profile(cls, v):
        return v or {}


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
    attempts: int | None = None
    evidence_quotes: list
    evidence_sources: list = []
    rubric_criteria: list = []
    expected_elements: list
    missing_concepts: list
    explanation: str | None
    confidence: Confidence
    model_config = {"from_attributes": True}

    @field_validator("evidence_quotes", "evidence_sources", "rubric_criteria", "expected_elements", "missing_concepts",
                     mode="before")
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
    blueprint_version_id: uuid.UUID | None = None
    flags: list = []
    evidence: list[EvidenceOut] = []
    created_at: datetime
    # Filled by the API: recruiter overrides and the adjusted view. AI fields above are never changed.
    overrides: list["OverrideOut"] = []
    adjusted: dict | None = None
    model_config = {"from_attributes": True}

    @field_validator("flags", mode="before")
    @classmethod
    def _flags(cls, v):
        return v or []

    @computed_field
    @property
    def assessment_complete(self) -> bool:
        """False when some weighted competencies have no score: the overall score is then partial."""
        return self.coverage is not None and self.coverage >= 0.999


class OverrideCreate(BaseModel):
    competency: str | None = Field(default=None, max_length=100)
    score: int | None = Field(default=None, ge=1, le=5)
    recommendation: Recommendation | None = None
    reason: str = Field(min_length=1, max_length=5000)


class OverrideOut(BaseModel):
    id: uuid.UUID
    reviewer_id: uuid.UUID
    competency: str | None
    ai_score: int | None
    ai_status: str | None
    override_score: int | None
    ai_recommendation: str | None
    override_recommendation: str | None
    reason: str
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
    quality: str = Field(description="strong, partial, weak, or ambiguous")
    concepts_demonstrated: list[str]
    concepts_missing: list[str]
    should_follow_up: bool
    follow_up_question: str | None = None
    reasoning: str = ""

    @field_validator("quality", mode="before")
    @classmethod
    def _quality(cls, v):
        v = str(v or "").strip().lower()
        return v if v in ("strong", "partial", "weak", "ambiguous") else "unknown"

    @field_validator("concepts_demonstrated", "concepts_missing", mode="before")
    @classmethod
    def _concepts(cls, v):
        return [str(x)[:100] for x in (v or [])][:20]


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
