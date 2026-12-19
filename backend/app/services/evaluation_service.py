import json
import logging
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import (
    Evaluation, EvaluationEvidence, Candidate, Interview,
    Conversation, Message, Recommendation, Confidence, MessageRole,
)
from app.schemas import LLMFullEvaluation
from app.services.llm_service import llm_gateway

logger = logging.getLogger(__name__)

EVALUATION_SYSTEM_PROMPT = """You are an expert technical interview evaluator. You are SEPARATE from the interviewer — you are reviewing a completed interview transcript to produce a fair, evidence-backed assessment.

ROLE BEING ASSESSED: {role}
EVALUATION RUBRIC VERSION: {rubric_version}

COMPETENCY WEIGHTS:
{competencies}

EVALUATION PRINCIPLES:
1. Every score MUST be backed by direct evidence from the transcript.
2. If the candidate was not asked about a competency, mark confidence as "low" and note insufficient evidence.
3. Never penalize for accent, speaking speed, or communication style.
4. A polished answer is not suspicious — only flag verifiable contradictions or repeated avoidance.
5. Score what was demonstrated, not what you assume.
6. Expected elements are what a strong candidate would cover — not all are required for a good score.

SCORING GUIDE:
5 - Exceptional: Demonstrates deep expertise, mentions advanced concepts unprompted
4 - Strong: Covers all key concepts, shows practical understanding
3 - Adequate: Covers most concepts, some gaps but fundamentally sound
2 - Below expectations: Significant gaps, only surface-level understanding
1 - Insufficient: Unable to demonstrate meaningful knowledge

TRANSCRIPT:
{transcript}

Produce a detailed, fair evaluation. For each competency, cite specific quotes from the transcript as evidence."""

RECOMMENDATION_MAP = {
    "strong_advance": Recommendation.STRONG_ADVANCE,
    "advance": Recommendation.ADVANCE,
    "borderline": Recommendation.BORDERLINE,
    "reject": Recommendation.REJECT,
    "insufficient_data": Recommendation.INSUFFICIENT_DATA,
}

CONFIDENCE_MAP = {
    "high": Confidence.HIGH,
    "medium": Confidence.MEDIUM,
    "low": Confidence.LOW,
}


class EvaluationEngine:
    async def generate_evaluation(self, candidate_id, db: AsyncSession) -> Evaluation:
        candidate = await db.execute(select(Candidate).where(Candidate.id == candidate_id))
        candidate = candidate.scalar_one()
        interview = await db.execute(select(Interview).where(Interview.id == candidate.interview_id))
        interview = interview.scalar_one()
        conv = await db.execute(select(Conversation).where(Conversation.candidate_id == candidate_id))
        conv = conv.scalar_one()

        messages = await db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.sequence_number)
        )
        messages = messages.scalars().all()

        transcript = "\n".join(
            f"{'INTERVIEWER' if m.role == MessageRole.INTERVIEWER else 'CANDIDATE'}: {m.content}"
            for m in messages
        )

        if len(messages) < 4:
            return await self._create_insufficient_evaluation(candidate, interview, db)

        weights = interview.competency_weights or {}
        competencies_str = "\n".join(f"- {k}: {v*100:.0f}%" for k, v in weights.items())

        existing = await db.execute(
            select(Evaluation)
            .where(Evaluation.candidate_id == candidate_id)
            .order_by(Evaluation.version.desc())
        )
        latest = existing.scalars().first()
        new_version = (latest.version + 1) if latest else 1

        try:
            eval_result, llm_response = await llm_gateway.call_structured(
                messages=[
                    {"role": "system", "content": EVALUATION_SYSTEM_PROMPT.format(
                        role=interview.role,
                        rubric_version=interview.rubric_version,
                        competencies=competencies_str,
                        transcript=transcript,
                    )},
                    {"role": "user", "content": "Generate the complete evaluation."},
                ],
                schema=LLMFullEvaluation,
                temperature=0.2,
            )
        except Exception as e:
            logger.error(f"Evaluation generation failed: {e}")
            return await self._create_insufficient_evaluation(candidate, interview, db)

        recommendation = RECOMMENDATION_MAP.get(
            eval_result.overall_recommendation.lower().replace(" ", "_"),
            Recommendation.BORDERLINE,
        )

        evaluation = Evaluation(
            candidate_id=candidate_id,
            interview_id=interview.id,
            version=new_version,
            overall_recommendation=recommendation,
            overall_score=eval_result.overall_score,
            model_provider=llm_response.provider,
            model_name=llm_response.model,
            prompt_version="1.0",
            rubric_version=interview.rubric_version,
        )
        db.add(evaluation)
        await db.flush()

        for score in eval_result.competency_scores:
            weight = weights.get(score.competency, 0.0)
            confidence = CONFIDENCE_MAP.get(score.confidence.lower(), Confidence.MEDIUM)
            evidence = EvaluationEvidence(
                evaluation_id=evaluation.id,
                competency=score.competency,
                weight=weight,
                score=max(1, min(5, score.score)),
                evidence_quotes=score.evidence_quotes,
                expected_elements=score.expected_elements,
                missing_concepts=score.missing_concepts,
                explanation=score.explanation,
                confidence=confidence,
            )
            db.add(evidence)

        return evaluation

    async def _create_insufficient_evaluation(self, candidate, interview, db) -> Evaluation:
        evaluation = Evaluation(
            candidate_id=candidate.id,
            interview_id=interview.id,
            version=1,
            overall_recommendation=Recommendation.INSUFFICIENT_DATA,
            overall_score=0.0,
            model_provider="system",
            model_name="insufficient_data",
            prompt_version="1.0",
            rubric_version=interview.rubric_version,
        )
        db.add(evaluation)
        await db.flush()

        evidence = EvaluationEvidence(
            evaluation_id=evaluation.id,
            competency="overall",
            weight=1.0,
            score=0,
            evidence_quotes=[],
            expected_elements=[],
            missing_concepts=["Insufficient transcript for evaluation"],
            explanation="The interview did not produce enough data for a reliable assessment.",
            confidence=Confidence.LOW,
        )
        db.add(evidence)
        return evaluation


evaluation_engine = EvaluationEngine()
