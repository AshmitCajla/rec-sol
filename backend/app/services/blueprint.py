import logging
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from app.config import get_settings
from app.services.llm_service import llm_gateway

logger = logging.getLogger(__name__)

MAX_QUESTIONS = 30
DEFAULT_WEIGHTS = {
    "technical_fundamentals": 0.25,
    "problem_solving": 0.25,
    "practical_implementation": 0.25,
    "communication": 0.15,
    "role_specific": 0.10,
}


def default_blueprint(role: str, criteria: list[str]) -> list[dict]:
    focus = ", ".join(criteria[:3]) if criteria else role
    return [
        {
            "question": f"Walk me through your background and the work most relevant to a {role} role.",
            "competency": "communication", "difficulty": 1,
            "expected_concepts": ["clear structure", "relevant experience", "motivation"],
            "evaluation_rubric": "Clarity, relevance and structure of the explanation.",
            "allowed_followups": ["Which of those projects best shows your skills, and why?"],
            "max_time_seconds": 120,
        },
        {
            "question": "Describe a difficult technical problem you solved recently. How did you approach it?",
            "competency": "problem_solving", "difficulty": 3,
            "expected_concepts": ["problem framing", "systematic approach", "alternatives considered", "trade-offs"],
            "evaluation_rubric": "Structured reasoning, depth of analysis, explicit trade-offs.",
            "allowed_followups": ["What alternatives did you reject and why?", "How did you verify the fix?"],
            "max_time_seconds": 180,
        },
        {
            "question": f"Explain the core technical fundamentals you rely on most as a {role}, using a concrete example.",
            "competency": "technical_fundamentals", "difficulty": 3,
            "expected_concepts": ["correct fundamentals", "concrete example", "limitations"],
            "evaluation_rubric": "Accuracy and depth of fundamental knowledge.",
            "allowed_followups": ["Where does that approach break down?"],
            "max_time_seconds": 180,
        },
        {
            "question": "Tell me about something you built and shipped end to end. What decisions did you make along the way?",
            "competency": "practical_implementation", "difficulty": 2,
            "expected_concepts": ["ownership", "implementation decisions", "testing", "deployment"],
            "evaluation_rubric": "Evidence of hands-on delivery and sound engineering decisions.",
            "allowed_followups": ["How did you test it?", "What would you change now?"],
            "max_time_seconds": 180,
        },
        {
            "question": f"How would you approach a typical {role} challenge involving {focus}?",
            "competency": "role_specific", "difficulty": 4,
            "expected_concepts": ["role-relevant design", "scalability", "failure handling"],
            "evaluation_rubric": "Applies role-specific knowledge to a realistic scenario.",
            "allowed_followups": ["How would it scale?", "What happens when a component fails?"],
            "max_time_seconds": 240,
        },
    ]


MIN_REQUIRED_COVERAGE, MAX_REQUIRED_COVERAGE = 0.3, 1.0


def validate_blueprint(question_bank: list[dict], weights: dict[str, float], required_coverage: float = 0.6,
                       descriptions: dict | None = None) -> list[str]:
    errors: list[str] = []
    if not MIN_REQUIRED_COVERAGE <= required_coverage <= MAX_REQUIRED_COVERAGE:
        errors.append(f"Required coverage must be between {MIN_REQUIRED_COVERAGE:.0%} and {MAX_REQUIRED_COVERAGE:.0%}")
    for comp in (descriptions or {}):
        if comp not in weights:
            errors.append(f"Description given for unknown competency '{comp}'")
    if not question_bank:
        errors.append("Blueprint has no questions")
    if len(question_bank) > MAX_QUESTIONS:
        errors.append(f"Blueprint has more than {MAX_QUESTIONS} questions")
    if not weights:
        errors.append("No competency weights defined")
    if any(w <= 0 for w in weights.values()):
        errors.append("Every competency weight must be greater than 0")
    total = sum(weights.values())
    if weights and abs(total - 1.0) > 0.01:
        errors.append(f"Competency weights must sum to 1.0 (got {total:.2f})")
    covered = set()
    for i, q in enumerate(question_bank):
        if not str(q.get("question", "")).strip():
            errors.append(f"Question {i + 1} has no text")
        if not 1 <= int(q.get("difficulty", 3) or 0) <= 5:
            errors.append(f"Question {i + 1} difficulty must be 1-5")
        if float(q.get("weight", 1.0) or 0) <= 0:
            errors.append(f"Question {i + 1} weight must be greater than 0")
        comp = q.get("competency")
        if comp not in weights:
            errors.append(f"Question {i + 1} maps to unknown competency '{comp}'")
        else:
            covered.add(comp)
    for comp in weights:
        if comp not in covered:
            errors.append(f"Competency '{comp}' has no question")
    return errors


class _GeneratedQuestion(BaseModel):
    question: str
    competency: str
    difficulty: int = Field(ge=1, le=5)
    expected_concepts: list[str]
    evaluation_rubric: str
    allowed_followups: list[str] = []


class _GeneratedBlueprint(BaseModel):
    questions: list[_GeneratedQuestion]


DIFFICULTY_TARGET = {"easy": "mostly 1-2", "medium": "mostly 2-4", "hard": "mostly 3-5"}


def job_context(interview) -> str:
    """Recruiter-written job definition, used to draft questions. Recruiter text, not candidate data."""
    parts = [f"Role: {interview.role}"]
    if interview.seniority:
        parts.append(f"Seniority: {interview.seniority}")
    if interview.min_years_experience is not None:
        parts.append(f"Experience: {interview.min_years_experience}+ years")
    if interview.required_skills:
        parts.append(f"Required skills: {', '.join(interview.required_skills)}")
    if interview.optional_skills:
        parts.append(f"Nice to have: {', '.join(interview.optional_skills)}")
    if interview.criteria:
        parts.append(f"Focus areas: {', '.join(interview.criteria)}")
    if interview.description:
        parts.append(f"Job description: {interview.description[:3000]}")
    if interview.assessment_expectations:
        parts.append(f"What a good candidate should show: {interview.assessment_expectations[:1500]}")
    if interview.max_years_experience is not None:
        parts.append(f"Experience ceiling: {interview.max_years_experience} years")
    if interview.department:
        parts.append(f"Department: {interview.department}")
    from app.services.job_analysis import context_lines
    plan = context_lines(getattr(interview, "job_analysis", None))
    if plan:
        parts.append(f"Approved assessment plan:\n{plan}")
    parts.append(f"Question difficulty: {DIFFICULTY_TARGET.get(interview.difficulty or 'medium')} on a 1-5 scale")
    return "\n".join(parts)


async def generate_blueprint(role: str, criteria: list[str], weights: dict[str, float],
                             context: str | None = None) -> list[dict]:
    """LLM draft for HR to review. Falls back to the template if the output is invalid."""
    try:
        result, _ = await llm_gateway.call_structured(
            messages=[
                {"role": "system", "content": "You design structured, fair technical screening interviews."},
                {"role": "user", "content": (
                    f"{context or f'Role: {role}'}\n"
                    f"Competencies (use exactly these names): {', '.join(weights)}\n"
                    "Write 1-2 open questions per competency. Each question must be answerable verbally "
                    "in 2-3 minutes and must not depend on a specific resume. For each, list the concepts a strong "
                    "answer covers and a short rubric."
                )},
            ],
            schema=_GeneratedBlueprint,
            max_tokens=get_settings().llm_max_tokens_long,
            temperature=0.4,
        )
        bank = [{**q.model_dump(), "max_time_seconds": 180, "weight": 1.0, "expected_answer": ""}
                for q in result.questions]
        if not validate_blueprint(bank, weights):
            return bank
        logger.warning("Generated blueprint failed validation; using template")
    except Exception as e:
        logger.warning(f"Blueprint generation failed: {e}")
    return default_blueprint(role, criteria)


def snapshot_of(interview) -> dict:
    return {
        "question_bank": list(interview.question_bank or []),
        "competency_weights": dict(interview.competency_weights or {}),
        "competency_descriptions": dict(interview.competency_descriptions or {}),
        "required_coverage": float(interview.required_coverage if interview.required_coverage is not None else 0.6),
        "time_budget_minutes": interview.time_budget_minutes or 30,
    }


async def publish_version(db, interview, user):
    """Freeze the working copy as the next immutable version and make it current."""
    from app.models import BlueprintVersion
    latest = (await db.execute(
        select(func.max(BlueprintVersion.version)).where(BlueprintVersion.interview_id == interview.id)
    )).scalar() or 0
    now = datetime.now(timezone.utc)
    version = BlueprintVersion(
        interview_id=interview.id, version=latest + 1,
        rubric_version=f"{interview.id.hex[:8]}-v{latest + 1}", approved_by=user.id, approved_at=now,
        **snapshot_of(interview),
    )
    db.add(version)
    await db.flush()
    interview.current_blueprint_version_id = version.id
    interview.rubric_version = version.rubric_version
    interview.blueprint_has_draft_changes = False
    interview.blueprint_approved_at = now
    interview.blueprint_approved_by = user.id
    if interview.blueprint_status in ("draft", "completed", None):
        interview.blueprint_status = "approved"
    return version


async def effective_blueprint(db, candidate, interview) -> dict:
    """The assessment this candidate is measured against: their pinned version, else the current published one.

    Falls back to the interview's working copy only for legacy rows with no version at all.
    """
    from app.models import BlueprintVersion
    version_id = candidate.blueprint_version_id or interview.current_blueprint_version_id
    if version_id:
        v = (await db.execute(select(BlueprintVersion).where(BlueprintVersion.id == version_id))).scalar_one_or_none()
        if v is not None:
            return {"id": v.id, "version": v.version, "rubric_version": v.rubric_version,
                    "question_bank": v.question_bank, "competency_weights": v.competency_weights,
                    "competency_descriptions": v.competency_descriptions,
                    "required_coverage": v.required_coverage, "time_budget_minutes": v.time_budget_minutes}
    return {"id": None, "version": None, "rubric_version": interview.rubric_version, **snapshot_of(interview)}
