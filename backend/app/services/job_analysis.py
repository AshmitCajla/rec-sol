"""Assessment plan drawn from the recruiter's job description.

Produces what the interview should establish: competencies (mapped onto the blueprint's competency names),
technical knowledge areas, practical problem-solving situations, communication needs, experience-level
expectations and the kinds of resume claims worth verifying. The recruiter reviews and edits it before launch.

Input is recruiter-written text (the job description), never candidate data. When no model is available the plan
is built from the structured job fields alone and says so (source = "job_fields"), instead of inventing content.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from app.config import get_settings
from app.services.llm_service import llm_gateway

logger = logging.getLogger(__name__)

SECTIONS = ("knowledge_areas", "problem_solving", "communication", "experience_expectations", "claims_to_verify")


class _Competency(BaseModel):
    name: str
    what_good_looks_like: str = Field(max_length=600)


class JobAnalysisLLM(BaseModel):
    competencies: list[_Competency]
    knowledge_areas: list[str] = []
    problem_solving: list[str] = []
    communication: list[str] = []
    experience_expectations: list[str] = []
    claims_to_verify: list[str] = []


def _clean_list(values, limit=12, chars=300) -> list[str]:
    out = []
    for v in values or []:
        v = " ".join(str(v).split())[:chars]
        if v and v not in out:
            out.append(v)
    return out[:limit]


def from_job_fields(iv) -> dict:
    """Deterministic plan from structured fields only. Every line restates what the recruiter entered."""
    years = None
    if iv.min_years_experience is not None and iv.max_years_experience is not None:
        years = f"{iv.min_years_experience}-{iv.max_years_experience} years of experience"
    elif iv.min_years_experience is not None:
        years = f"At least {iv.min_years_experience} years of experience"
    exp = [x for x in [years, f"Seniority: {iv.seniority}" if iv.seniority else None] if x]
    skills = list(iv.required_skills or [])
    return {
        "source": "job_fields",
        "competencies": [{"name": c, "what_good_looks_like": (iv.competency_descriptions or {}).get(c, "")}
                         for c in (iv.competency_weights or {})],
        "knowledge_areas": _clean_list(skills + [f"{s} (nice to have)" for s in iv.optional_skills or []]),
        "problem_solving": _clean_list([f"Apply {s} to a realistic problem from this role" for s in skills[:4]]),
        "communication": ["Explain technical reasoning clearly, step by step"],
        "experience_expectations": exp,
        "claims_to_verify": _clean_list([f"Hands-on experience with {s} claimed in the resume" for s in skills[:6]]),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


async def generate(iv, context: str) -> dict:
    weights = list((iv.competency_weights or {}).keys())
    try:
        result, resp = await llm_gateway.call_structured(
            messages=[
                {"role": "system", "content": (
                    "You turn a job description into an interview assessment plan for a first-round screen. "
                    "Only use what the job description and fields say; do not invent requirements, tools or "
                    "employer facts. Keep every item short and observable in a 30-minute spoken interview.")},
                {"role": "user", "content": (
                    f"{context}\n\nCompetencies (use exactly these names, one entry each): {', '.join(weights)}\n"
                    "Return: competencies (what a good answer shows for this role), knowledge_areas, "
                    "problem_solving (practical scenarios to probe), communication (requirements), "
                    "experience_expectations (what this level should show), claims_to_verify (kinds of resume "
                    "claims worth checking for this role).")},
            ],
            schema=JobAnalysisLLM, max_tokens=get_settings().llm_max_tokens_long, temperature=0.3)
        comps = {c.name: c.what_good_looks_like.strip() for c in result.competencies if c.name in weights}
        plan = {
            "source": "ai", "model": getattr(resp, "model", None),
            "competencies": [{"name": c, "what_good_looks_like": comps.get(c, "")} for c in weights],
            **{k: _clean_list(getattr(result, k)) for k in SECTIONS},
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        if not any(plan[k] for k in SECTIONS):
            raise ValueError("empty plan")
        return plan
    except Exception as e:
        logger.warning("Job analysis generation unavailable (%s); using job fields", type(e).__name__)
        return from_job_fields(iv)


class JobAnalysisEdit(BaseModel):
    competencies: list[_Competency] = Field(default=[], max_length=20)
    knowledge_areas: list[str] = Field(default=[], max_length=30)
    problem_solving: list[str] = Field(default=[], max_length=30)
    communication: list[str] = Field(default=[], max_length=30)
    experience_expectations: list[str] = Field(default=[], max_length=30)
    claims_to_verify: list[str] = Field(default=[], max_length=30)


def context_lines(plan: dict | None) -> str:
    """Short text added to the blueprint-generation prompt so questions follow the approved plan."""
    if not plan:
        return ""
    parts = []
    for key, label in (("knowledge_areas", "Knowledge areas"), ("problem_solving", "Practical scenarios"),
                       ("communication", "Communication"), ("experience_expectations", "Level expectations")):
        if plan.get(key):
            parts.append(f"{label}: {'; '.join(plan[key][:8])}")
    return "\n".join(parts)
