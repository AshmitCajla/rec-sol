import json
import logging
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import (
    Conversation, Message, Candidate, Interview,
    ConversationState, MessageRole, CandidateStatus,
)
from app.schemas import LLMQuestionSelection, LLMAnswerAnalysis
from app.services.llm_service import llm_gateway

logger = logging.getLogger(__name__)

INTERVIEWER_SYSTEM_PROMPT = """You are a professional AI technical interviewer conducting a first-round screening interview.

ROLE: {role}
COMPANY: {company}
TIME BUDGET: {time_budget} minutes

COMPETENCIES TO ASSESS (with weights):
{competencies}

INTERVIEW STATE:
- Competencies already tested: {tested}
- Concepts demonstrated: {demonstrated}
- Concepts missing: {missing}
- Time elapsed: {elapsed}s / {total}s
- Questions asked so far: {question_count}

CANDIDATE BACKGROUND:
{resume_context}

RULES:
1. Be professional, warm, and encouraging. Never be condescending.
2. Ask ONE question at a time. Wait for the candidate's response.
3. Adapt your follow-ups based on their answer quality.
4. If they give a strong answer, probe deeper with harder follow-ups.
5. If they give a partial answer, ask about the missing concepts.
6. If they give a weak answer, ask a clarifying question, then move on.
7. Track time — don't spend too long on any one competency.
8. Never hint at scores, evaluation, or how well they're doing.
9. Use natural transitions between topics.
10. When time is nearly up, wrap up gracefully.
11. PERSONALIZE questions based on the candidate's resume — reference their specific projects, skills, and experience when asking questions. Verify resume claims through targeted questions.

QUESTION BANK:
{question_bank}

Respond naturally as a human interviewer would. Keep responses concise (2-3 sentences max for transitions and follow-ups)."""

QUESTION_SELECTION_PROMPT = """Based on the interview state, select the next question to ask.

Untested competencies: {untested}
Time remaining: {time_remaining}s
Question bank: {question_bank}

Select the most appropriate question. Prioritize untested competencies and match difficulty to the candidate's demonstrated level."""

ANSWER_ANALYSIS_PROMPT = """Analyze the candidate's answer to this interview question.

Question: {question}
Expected concepts: {expected}
Candidate's answer: {answer}

Assess which concepts were demonstrated, which are missing, and whether a follow-up is needed."""


class InterviewEngine:
    async def start_interview(self, candidate_id, db: AsyncSession) -> str:
        conv = await self._get_conversation(candidate_id, db)
        candidate = await self._get_candidate(candidate_id, db)
        interview = await self._get_interview(candidate.interview_id, db)

        if conv.state not in (ConversationState.CONSENT, ConversationState.CREATED):
            if conv.state == ConversationState.COMPLETED:
                return "This interview has already been completed. Thank you for your participation."
            return await self._resume_interview(conv, interview, db)

        conv.state = ConversationState.ASKING
        candidate.status = CandidateStatus.IN_PROGRESS
        candidate.started_at = datetime.now(timezone.utc)

        first_question = interview.question_bank[0]['question'] if interview.question_bank else 'Tell me about yourself and your relevant experience.'

        if candidate.resume_text and candidate.resume_skills:
            top_skills = ", ".join(candidate.resume_skills[:3])
            greeting = (
                f"Hello {candidate.name}! I'm your AI interviewer today. "
                f"I've had a chance to review your resume — I can see you have experience with {top_skills}, which is great. "
                f"We'll be discussing your background and skills for the {interview.role} position"
                f"{' at ' + interview.company if interview.company else ''}. "
                f"This will take about {interview.time_budget_minutes} minutes. "
                f"Let's start — {first_question}"
            )
        else:
            greeting = (
                f"Hello {candidate.name}! I'm your AI interviewer today. "
                f"We'll be discussing your experience and skills for the {interview.role} position"
                f"{' at ' + interview.company if interview.company else ''}. "
                f"This interview will take about {interview.time_budget_minutes} minutes. "
                f"I'll ask you questions across several areas, and please feel free to think out loud. "
                f"Let's start — {first_question}"
            )

        await self._add_message(conv, MessageRole.INTERVIEWER, greeting, db)
        conv.current_competency = interview.question_bank[0]["competency"] if interview.question_bank else "communication"
        return greeting

    async def process_answer(self, candidate_id, answer: str, db: AsyncSession) -> str:
        conv = await self._get_conversation(candidate_id, db)
        candidate = await self._get_candidate(candidate_id, db)
        interview = await self._get_interview(candidate.interview_id, db)

        if conv.state == ConversationState.COMPLETED:
            return "This interview has already been completed. Thank you!"

        await self._add_message(conv, MessageRole.CANDIDATE, answer, db)
        conv.state = ConversationState.PROCESSING

        time_budget_seconds = interview.time_budget_minutes * 60
        time_remaining = time_budget_seconds - conv.time_elapsed_seconds

        if time_remaining <= 30:
            return await self._wrap_up(conv, candidate, interview, db)

        analysis = await self._analyze_answer(conv, interview, answer, db)

        if analysis:
            current_demonstrated = list(conv.concepts_demonstrated or [])
            current_missing = list(conv.concepts_missing or [])
            current_demonstrated.extend(analysis.concepts_demonstrated)
            current_missing.extend(analysis.concepts_missing)
            conv.concepts_demonstrated = list(set(current_demonstrated))
            conv.concepts_missing = list(set(current_missing) - set(current_demonstrated))

        response = await self._generate_response(conv, interview, analysis, time_remaining, db)
        await self._add_message(conv, MessageRole.INTERVIEWER, response, db)

        conv.state = ConversationState.LISTENING
        if candidate.started_at:
            conv.time_elapsed_seconds = int((datetime.now(timezone.utc) - candidate.started_at).total_seconds())

        if self._should_end(conv, interview, time_remaining):
            return await self._wrap_up(conv, candidate, interview, db)

        return response

    async def _analyze_answer(self, conv, interview, answer, db) -> LLMAnswerAnalysis | None:
        current_q = self._get_current_question(conv, interview)
        if not current_q:
            return None

        try:
            analysis, _ = await llm_gateway.call_structured(
                messages=[
                    {"role": "system", "content": "You are an interview answer analyzer. Be objective and fair."},
                    {"role": "user", "content": ANSWER_ANALYSIS_PROMPT.format(
                        question=current_q.get("question", ""),
                        expected=json.dumps(current_q.get("expected_concepts", [])),
                        answer=answer,
                    )},
                ],
                schema=LLMAnswerAnalysis,
                temperature=0.2,
            )
            return analysis
        except Exception as e:
            logger.warning(f"Answer analysis failed: {e}")
            return None

    async def _generate_response(self, conv, interview, analysis, time_remaining, db) -> str:
        messages_result = await db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.sequence_number.desc())
            .limit(10)
        )
        recent_messages = messages_result.scalars().all()

        chat_history = [
            {"role": "assistant" if m.role == MessageRole.INTERVIEWER else "user", "content": m.content}
            for m in reversed(list(recent_messages))
        ]

        weights = interview.competency_weights or {}
        competencies_str = "\n".join(f"- {k}: {v*100:.0f}%" for k, v in weights.items())
        tested = conv.competencies_tested or []
        untested = [c for c in weights.keys() if c not in tested]

        resume_context = "No resume provided."
        candidate = await self._get_candidate(conv.candidate_id, db)
        if candidate.resume_text:
            skills = ", ".join(candidate.resume_skills or [])
            exp_lines = []
            for exp in (candidate.resume_experience or [])[:3]:
                if isinstance(exp, dict):
                    exp_lines.append(f"- {exp.get('title', '')} at {exp.get('company', '')} ({exp.get('duration', '')})")
            resume_context = f"Skills: {skills}\nExperience:\n" + "\n".join(exp_lines) if exp_lines else f"Skills: {skills}"
            resume_context += f"\n\nFull resume excerpt:\n{candidate.resume_text[:1500]}"

        system_msg = INTERVIEWER_SYSTEM_PROMPT.format(
            role=interview.role,
            company=interview.company or "the company",
            time_budget=interview.time_budget_minutes,
            competencies=competencies_str,
            tested=", ".join(tested) or "none yet",
            demonstrated=", ".join(conv.concepts_demonstrated or []) or "none yet",
            missing=", ".join(conv.concepts_missing or []) or "none yet",
            elapsed=conv.time_elapsed_seconds,
            total=interview.time_budget_minutes * 60,
            question_count=conv.last_sequence_number // 2,
            question_bank=json.dumps(interview.question_bank[:3], indent=2),
            resume_context=resume_context,
        )

        context = ""
        if analysis:
            context = f"\n\nLast answer analysis: quality={analysis.quality}, "
            context += f"demonstrated={analysis.concepts_demonstrated}, missing={analysis.concepts_missing}"
            if analysis.should_follow_up and analysis.follow_up_question:
                context += f"\nSuggested follow-up: {analysis.follow_up_question}"

            if analysis.quality == "strong" and untested:
                context += f"\nConsider moving to untested competency: {untested[0]}"
                tested_list = list(conv.competencies_tested or [])
                if conv.current_competency and conv.current_competency not in tested_list:
                    tested_list.append(conv.current_competency)
                conv.competencies_tested = tested_list

        if time_remaining < 120:
            context += "\n\nIMPORTANT: Less than 2 minutes remaining. Begin wrapping up."

        messages = [{"role": "system", "content": system_msg + context}] + chat_history
        messages.append({"role": "user", "content": "Generate the interviewer's next response."})

        response = await llm_gateway.call(messages, temperature=0.7)
        return response.content

    async def _wrap_up(self, conv, candidate, interview, db) -> str:
        closing = (
            "Thank you for taking the time to speak with me today. "
            "You've given some thoughtful answers, and I appreciate your openness. "
            f"The team at {interview.company or 'the company'} will review your interview "
            "and get back to you with next steps. Do you have any questions about the role "
            "or the process before we wrap up?"
        )
        await self._add_message(conv, MessageRole.INTERVIEWER, closing, db)
        conv.state = ConversationState.COMPLETED
        candidate.status = CandidateStatus.COMPLETED
        candidate.completed_at = datetime.now(timezone.utc)
        return closing

    async def _resume_interview(self, conv, interview, db) -> str:
        messages = await db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.sequence_number.desc())
            .limit(1)
        )
        last = messages.scalar_one_or_none()

        if conv.state == ConversationState.PAUSED:
            conv.state = ConversationState.ASKING
            resume = "Welcome back! Let's continue where we left off. "
            if last and last.role == MessageRole.INTERVIEWER:
                resume += "I had just asked you a question — take your time to answer."
            else:
                resume += "I'll ask you the next question now."
            return resume

        if last and last.role == MessageRole.INTERVIEWER:
            return last.content
        return "Let's continue. I'll ask you the next question."

    def _get_current_question(self, conv, interview) -> dict | None:
        bank = interview.question_bank or []
        for q in bank:
            if q.get("competency") == conv.current_competency:
                return q
        return bank[0] if bank else None

    def _should_end(self, conv, interview, time_remaining) -> bool:
        weights = interview.competency_weights or {}
        all_tested = all(c in (conv.competencies_tested or []) for c in weights.keys())
        return time_remaining <= 0 or all_tested

    async def _add_message(self, conv: Conversation, role: MessageRole, content: str, db: AsyncSession):
        conv.last_sequence_number = (conv.last_sequence_number or 0) + 1
        msg = Message(
            conversation_id=conv.id,
            role=role,
            content=content,
            sequence_number=conv.last_sequence_number,
        )
        db.add(msg)

    async def _get_conversation(self, candidate_id, db) -> Conversation:
        result = await db.execute(
            select(Conversation).where(Conversation.candidate_id == candidate_id)
        )
        conv = result.scalar_one_or_none()
        if not conv:
            raise ValueError("Conversation not found")
        return conv

    async def _get_candidate(self, candidate_id, db) -> Candidate:
        result = await db.execute(select(Candidate).where(Candidate.id == candidate_id))
        candidate = result.scalar_one_or_none()
        if not candidate:
            raise ValueError("Candidate not found")
        return candidate

    async def _get_interview(self, interview_id, db) -> Interview:
        result = await db.execute(select(Interview).where(Interview.id == interview_id))
        interview = result.scalar_one_or_none()
        if not interview:
            raise ValueError("Interview not found")
        return interview


interview_engine = InterviewEngine()
