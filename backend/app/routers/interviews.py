import uuid
import secrets
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.database import get_db
from app.models import Interview, Candidate, User, CandidateStatus, InterviewStatus
from app.schemas import InterviewCreate, InterviewOut, InterviewUpdate
from app.auth import get_current_user, hash_token

router = APIRouter(prefix="/api/interviews", tags=["interviews"])

DEFAULT_QUESTION_BANK = [
    {
        "question": "Tell me about yourself and your background relevant to this role.",
        "competency": "communication",
        "difficulty": 1,
        "expected_concepts": ["clear self-introduction", "relevant experience", "career motivation"],
        "evaluation_rubric": "Assess clarity, relevance, and communication skill",
        "allowed_followups": ["What specifically drew you to this role?", "Can you elaborate on that experience?"],
        "max_time_seconds": 120,
    },
    {
        "question": "Describe a challenging technical problem you solved recently. Walk me through your approach.",
        "competency": "problem_solving",
        "difficulty": 3,
        "expected_concepts": ["problem identification", "systematic approach", "solution evaluation", "trade-offs"],
        "evaluation_rubric": "Evaluate structured thinking, depth of analysis, and ability to articulate trade-offs",
        "allowed_followups": ["What alternatives did you consider?", "How did you validate your solution?", "What would you do differently?"],
        "max_time_seconds": 180,
    },
    {
        "question": "How would you design a system to handle [role-specific scenario]? Think out loud.",
        "competency": "technical_fundamentals",
        "difficulty": 4,
        "expected_concepts": ["system components", "scalability", "data flow", "error handling"],
        "evaluation_rubric": "Evaluate technical depth, system thinking, and practical considerations",
        "allowed_followups": ["How would this scale?", "What about failure scenarios?", "How would you monitor this?"],
        "max_time_seconds": 240,
    },
    {
        "question": "Tell me about a project where you had to learn a new technology quickly. How did you approach it?",
        "competency": "practical_implementation",
        "difficulty": 2,
        "expected_concepts": ["learning strategy", "practical application", "knowledge transfer"],
        "evaluation_rubric": "Assess adaptability, learning approach, and practical application",
        "allowed_followups": ["What resources did you use?", "How did you know you had learned enough?"],
        "max_time_seconds": 150,
    },
    {
        "question": "Explain a complex technical concept to me as if I were a non-technical stakeholder.",
        "competency": "communication",
        "difficulty": 3,
        "expected_concepts": ["simplification", "analogies", "audience awareness", "clarity"],
        "evaluation_rubric": "Evaluate ability to simplify without losing accuracy",
        "allowed_followups": ["Can you give me a real-world analogy?", "Why should a business care about this?"],
        "max_time_seconds": 150,
    },
]

DEFAULT_WEIGHTS = {
    "technical_fundamentals": 0.25,
    "problem_solving": 0.25,
    "practical_implementation": 0.25,
    "communication": 0.15,
    "role_specific": 0.10,
}


@router.post("", response_model=InterviewOut)
async def create_interview(
    body: InterviewCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    share_token = secrets.token_urlsafe(32)

    question_bank = [q.model_dump() for q in body.question_bank] if body.question_bank else DEFAULT_QUESTION_BANK
    weights = {w.competency: w.weight for w in body.competency_weights} if body.competency_weights else DEFAULT_WEIGHTS

    interview = Interview(
        org_id=user.org_id,
        created_by=user.id,
        title=body.title,
        role=body.role,
        company=body.company,
        criteria=body.criteria,
        question_bank=question_bank,
        competency_weights=weights,
        time_budget_minutes=body.time_budget_minutes,
        share_token_hash=hash_token(share_token),
        max_uses=body.max_uses,
        expires_at=body.expires_at,
    )
    db.add(interview)
    await db.flush()

    out = InterviewOut.model_validate(interview)
    out.share_link = f"/interview/{share_token}"
    return out


@router.get("", response_model=list[InterviewOut])
async def list_interviews(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    status: InterviewStatus | None = None,
):
    q = select(Interview).where(Interview.org_id == user.org_id).order_by(Interview.created_at.desc())
    if status:
        q = q.where(Interview.status == status)
    result = await db.execute(q)
    interviews = result.scalars().all()

    if not interviews:
        return []

    interview_ids = [iv.id for iv in interviews]
    counts_q = (
        select(
            Candidate.interview_id,
            func.count().label("total"),
            func.count().filter(Candidate.status == CandidateStatus.COMPLETED).label("completed"),
        )
        .where(Candidate.interview_id.in_(interview_ids))
        .group_by(Candidate.interview_id)
    )
    counts_result = await db.execute(counts_q)
    counts_map = {row.interview_id: (row.total, row.completed) for row in counts_result}

    out = []
    for iv in interviews:
        total, completed = counts_map.get(iv.id, (0, 0))
        item = InterviewOut.model_validate(iv)
        item.candidate_count = total
        item.completed_count = completed
        out.append(item)
    return out


@router.get("/{interview_id}", response_model=InterviewOut)
async def get_interview(
    interview_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    return InterviewOut.model_validate(interview)


@router.patch("/{interview_id}", response_model=InterviewOut)
async def update_interview(
    interview_id: uuid.UUID,
    body: InterviewUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")

    updates = body.model_dump(exclude_unset=True)
    if "question_bank" in updates and updates["question_bank"] is not None:
        updates["question_bank"] = [q.model_dump() if hasattr(q, "model_dump") else q for q in updates["question_bank"]]
    if "competency_weights" in updates and updates["competency_weights"] is not None:
        updates["competency_weights"] = {w.competency: w.weight for w in body.competency_weights}

    for k, v in updates.items():
        setattr(interview, k, v)
    return InterviewOut.model_validate(interview)


@router.delete("/{interview_id}")
async def delete_interview(
    interview_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    interview.status = InterviewStatus.ARCHIVED
    return {"status": "archived"}


@router.post("/{interview_id}/regenerate-link")
async def regenerate_link(
    interview_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Interview).where(Interview.id == interview_id, Interview.org_id == user.org_id)
    )
    interview = result.scalar_one_or_none()
    if not interview:
        raise HTTPException(404, "Interview not found")
    new_token = secrets.token_urlsafe(32)
    interview.share_token_hash = hash_token(new_token)
    return {"share_link": f"/interview/{new_token}"}
