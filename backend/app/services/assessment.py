"""Recruiter overrides layered on an AI evaluation.

The AI evaluation rows are never modified. The latest override per competency (and for the overall
recommendation) produces an adjusted view next to the original. Rules:
  - a competency that was never asked (not_assessed) cannot be given a score: there is no evidence to score;
  - every override needs a reason and is audited;
  - the adjusted overall score uses the same weights and only competencies with a score.
"""
from app.models import Evaluation, AssessmentOverride
from app.services.evaluation_service import recommendation_for

MIN_REASON_CHARS = 10


class OverrideRejected(ValueError):
    pass


def validate_override(evaluation: Evaluation, competency: str | None, score: int | None,
                      recommendation: str | None, reason: str) -> dict:
    """Returns the AI values being overridden. Raises OverrideRejected with a message for the recruiter."""
    if len((reason or "").strip()) < MIN_REASON_CHARS:
        raise OverrideRejected(f"Give a reason of at least {MIN_REASON_CHARS} characters for the override.")
    if competency:
        if recommendation is not None:
            raise OverrideRejected("Override a competency score or the overall recommendation, not both at once.")
        row = next((e for e in evaluation.evidence if e.competency == competency), None)
        if row is None:
            raise OverrideRejected(f"'{competency}' is not part of this evaluation.")
        if row.status == "not_assessed":
            raise OverrideRejected("This competency was never asked or answered, so there is no evidence to score. "
                                   "Request another interview instead.")
        if score is None or not 1 <= score <= 5:
            raise OverrideRejected("A competency override needs a score from 1 to 5.")
        return {"ai_score": row.score, "ai_status": row.status}
    if recommendation is None:
        raise OverrideRejected("Choose the recommendation you are replacing the AI's with.")
    if score is not None:
        raise OverrideRejected("The overall recommendation cannot carry a score.")
    ai = evaluation.overall_recommendation
    return {"ai_recommendation": ai.value if ai else None}


def adjusted_view(evaluation: Evaluation, overrides: list[AssessmentOverride]) -> dict:
    latest: dict[str | None, AssessmentOverride] = {}
    for o in sorted(overrides, key=lambda o: o.created_at):
        latest[o.competency] = o
    competencies, weighted, assessed_weight, total_weight = {}, 0.0, 0.0, 0.0
    for e in evaluation.evidence:
        total_weight += e.weight
        o = latest.get(e.competency)
        score = o.override_score if o else e.score
        status = "assessed" if score is not None else e.status
        competencies[e.competency] = {
            "score": score, "status": status, "overridden": o is not None,
            "reason": o.reason if o else None, "ai_score": e.score, "ai_status": e.status,
        }
        if score is not None:
            weighted += e.weight * score
            assessed_weight += e.weight
    overall = round(weighted / assessed_weight, 2) if assessed_weight else None
    coverage = round(assessed_weight / (total_weight or 1.0), 3)
    rec_override = latest.get(None)
    return {
        "has_overrides": bool(latest),
        "competencies": competencies,
        "overall_score": overall,
        "coverage": coverage,
        "computed_recommendation": recommendation_for(overall, coverage).value,
        "recommendation": rec_override.override_recommendation if rec_override else None,
        "recommendation_reason": rec_override.reason if rec_override else None,
    }
