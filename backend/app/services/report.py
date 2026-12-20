"""First-round interview report for one candidate, assembled deterministically from stored rows.

Nothing in here calls a model. Every statement is traceable to one of four sources and labelled with it:
  - demonstrated: a competency score backed by verbatim transcript quotes (verified by the evaluator post-processing)
  - inference: the evaluator's explanation of a score (model-written, shown as such)
  - missing: a competency that was not reached or had no verifiable evidence
  - unverified claim: a resume statement; it becomes "discussed" only when the interviewer asked about it, and the
    candidate's own answer is shown. The system never marks a resume claim as true.
"""
from __future__ import annotations

from sqlalchemy import select
from app.models import (
    AssessmentOverride, Candidate, Conversation, Evaluation, EvaluationEvidence, Interview, Message, MessageRole,
)
from app.services.interview_policy import extract_claims

QUESTION_KINDS = {"question", "followup", "claim_probe", "clarification"}


def _label(comp: str) -> str:
    return comp.replace("_", " ").capitalize()


async def build_report(db, candidate: Candidate, interview: Interview) -> dict:
    ev = (await db.execute(select(Evaluation).where(Evaluation.candidate_id == candidate.id)
                           .order_by(Evaluation.version.desc()).limit(1))).scalar_one_or_none()
    conv = (await db.execute(select(Conversation).where(Conversation.candidate_id == candidate.id))).scalar_one_or_none()
    messages = []
    if conv is not None:
        messages = (await db.execute(select(Message).where(Message.conversation_id == conv.id)
                                     .order_by(Message.sequence_number))).scalars().all()
    evidence = []
    overrides = []
    if ev is not None:
        evidence = (await db.execute(select(EvaluationEvidence).where(
            EvaluationEvidence.evaluation_id == ev.id))).scalars().all()
        overrides = (await db.execute(select(AssessmentOverride).where(
            AssessmentOverride.evaluation_id == ev.id).order_by(AssessmentOverride.created_at))).scalars().all()

    # Question -> answers pairs, with sequence numbers for transcript/recording navigation.
    qa: list[dict] = []
    current = None
    for m in messages:
        if m.role == MessageRole.INTERVIEWER and (m.kind in QUESTION_KINDS):
            current = {"question": m.content, "kind": m.kind, "competency": m.competency,
                       "sequence_number": m.sequence_number, "at": m.timestamp.isoformat() if m.timestamp else None,
                       "answers": []}
            qa.append(current)
        elif m.role == MessageRole.CANDIDATE and current is not None and m.kind not in ("request", "meta",
                                                                                         "withdrawal"):
            current["answers"].append({"text": m.content, "sequence_number": m.sequence_number,
                                       "at": m.timestamp.isoformat() if m.timestamp else None})

    competencies, strengths, weaknesses, missing = [], [], [], []
    for e in sorted(evidence, key=lambda e: -(e.weight or 0)):
        item = {"competency": e.competency, "label": _label(e.competency), "weight": e.weight, "score": e.score,
                "status": e.status, "confidence": e.confidence.value if e.confidence else None,
                "evidence": e.evidence_sources or [{"quote": q} for q in (e.evidence_quotes or [])],
                "inference": e.explanation, "missing_concepts": e.missing_concepts or [],
                "rubric": e.rubric_criteria or []}
        competencies.append(item)
        quotes = item["evidence"]
        if e.status != "assessed" or e.score is None:
            missing.append({"competency": item["label"],
                            "detail": e.explanation or "No verifiable answer for this competency."})
        elif e.score >= 4 and quotes:
            strengths.append({"competency": item["label"], "score": e.score, "quote": quotes[0].get("quote"),
                              "sequence_number": quotes[0].get("sequence_number")})
        elif e.score <= 2:
            weaknesses.append({"competency": item["label"], "score": e.score,
                               "missing_concepts": (e.missing_concepts or [])[:5],
                               "quote": quotes[0].get("quote") if quotes else None,
                               "sequence_number": quotes[0].get("sequence_number") if quotes else None})

    # Resume claims: listed as unverified; "discussed" only if a claim probe was asked, with the answer shown.
    claims, _ = extract_claims(candidate.resume_profile or {}) if candidate.resume_profile else ([], 0)
    probed = set((conv.probed_claims or []) if conv else [])
    probes = [q for q in qa if q["kind"] == "claim_probe"]
    claim_items = []
    for c in claims:
        item = {"claim": c.text, "kind": c.kind, "status": "not_discussed", "question": None, "answer": None}
        if c.id in probed:
            match = next((q for q in probes if any(w in q["question"].lower() for w in list(c.keywords)[:6])), None)
            item["status"] = "discussed"
            if match:
                item["question"] = match["question"]
                item["answer"] = " ".join(a["text"] for a in match["answers"])[:1500] or None
                item["sequence_number"] = match["sequence_number"]
        claim_items.append(item)

    followups = []
    for m in missing:
        followups.append(f"{m['competency']}: not assessed in this interview")
    for w in weaknesses:
        followups.append(f"{w['competency']}: scored {w['score']}/5; confirm with a human interviewer")
    for e in evidence:
        if e.status == "assessed" and e.confidence and e.confidence.value == "low":
            followups.append(f"{_label(e.competency)}: low-confidence assessment (little evidence)")
    if any(c["status"] == "not_discussed" for c in claim_items):
        followups.append("Resume claims that were not discussed remain unverified")
    if ev is not None and ev.flags:
        followups.append("The evaluation carries flags: " + ", ".join(str(f) for f in ev.flags))

    overall_override = next((o for o in reversed(overrides) if o.competency is None), None)
    important = sorted([q for q in qa if q["answers"] and q["kind"] in ("question", "claim_probe")],
                       key=lambda q: q["sequence_number"])[:12]
    return {
        "candidate": {"id": str(candidate.id), "name": candidate.name, "stage": candidate.stage,
                      "status": candidate.status.value},
        "job": {"id": str(interview.id), "title": interview.title, "role": interview.role},
        "evaluation": None if ev is None else {
            "id": str(ev.id), "version": ev.version, "created_at": ev.created_at.isoformat() if ev.created_at else None,
            "overall_score": ev.overall_score, "coverage": ev.coverage,
            "recommendation": ev.overall_recommendation.value if ev.overall_recommendation else None,
            "summary": ev.summary, "flags": ev.flags or [], "model": ev.model_name, "rubric_version": ev.rubric_version,
            "prompt_version": ev.prompt_version},
        "recruiter_override": None if overall_override is None else {
            "recommendation": overall_override.override_recommendation, "reason": overall_override.reason,
            "at": overall_override.created_at.isoformat() if overall_override.created_at else None},
        "competencies": competencies, "strengths": strengths, "weaknesses": weaknesses, "missing_evidence": missing,
        "resume_claims": claim_items, "important_questions": important, "questions": qa,
        "human_follow_up": followups,
        "termination_reason": conv.termination_reason if conv else None,
        "legend": {
            "demonstrated": "Scored from verbatim quotes of the candidate's answers.",
            "inference": "The AI evaluator's explanation. Read it as an opinion, not a fact.",
            "missing": "Not reached or no verifiable answer. This is missing evidence, not a lack of skill.",
            "unverified_claim": "Stated in the resume. Never treated as evidence; a person must verify it.",
        },
    }
