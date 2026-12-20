import pytest
from app.models import Recommendation
from app.schemas import LLMFullEvaluation, LLMEvaluationScore
from app.services.evaluation_service import post_process, verify_quotes, recommendation_for

pytestmark = pytest.mark.asyncio(loop_scope="session")

WEIGHTS = {"problem_solving": 0.5, "communication": 0.3, "role_specific": 0.2}


def score(comp, s, quotes, confidence="high", assessed=True):
    return LLMEvaluationScore(competency=comp, assessed=assessed, score=s, evidence_quotes=quotes,
                              expected_elements=[], missing_concepts=[], explanation="", confidence=confidence)


async def test_fabricated_quotes_are_rejected():
    turns = {"problem_solving": ["I profiled the service and found an N+1 query in the orders endpoint."]}
    llm = LLMFullEvaluation(summary="", competency_scores=[
        score("problem_solving", 5, ["I designed a globally distributed consensus protocol"]),
    ])
    result = post_process(llm, {"problem_solving": 1.0}, turns)
    row = result["rows"][0]
    # Answered, so not "never assessed"; but the score is withheld because no quote could be verified.
    assert row["status"] == "attempted_unscored" and row["score"] is None and row["attempts"] == 1
    assert result["overall"] is None
    assert result["recommendation"] == Recommendation.INSUFFICIENT_DATA


async def test_unasked_competency_is_not_assessed_even_if_llm_scores_it():
    turns = {
        "problem_solving": ["I profiled the service and found an N+1 query in the orders endpoint."],
        "communication": ["I explained the trade-off to the product manager with a simple diagram."],
    }
    llm = LLMFullEvaluation(summary="", competency_scores=[
        score("problem_solving", 4, ["found an N+1 query in the orders endpoint"]),
        score("communication", 3, ["explained the trade-off to the product manager"]),
        score("role_specific", 5, ["anything at all here"]),
    ])
    result = post_process(llm, WEIGHTS, turns)
    rows = {r["competency"]: r for r in result["rows"]}
    assert rows["role_specific"]["status"] == "not_assessed" and rows["role_specific"]["score"] is None
    # Overall uses only assessed weights: (0.5*4 + 0.3*3) / 0.8
    assert result["overall"] == pytest.approx(3.62, abs=0.01)
    assert result["coverage"] == pytest.approx(0.8)
    assert result["recommendation"] == Recommendation.ADVANCE


async def test_partial_quote_verification_caps_confidence():
    turns = {"problem_solving": ["I profiled the service and found an N+1 query in the orders endpoint."]}
    llm = LLMFullEvaluation(summary="", competency_scores=[
        score("problem_solving", 4, ["found an N+1 query in the orders endpoint", "invented claim never said"], "high"),
    ])
    row = post_process(llm, {"problem_solving": 1.0}, turns)["rows"][0]
    assert row["evidence_quotes"] == ["found an N+1 query in the orders endpoint"]
    assert row["confidence"].value == "medium"


async def test_low_coverage_never_produces_a_hiring_recommendation():
    assert recommendation_for(4.9, 0.4) == Recommendation.INSUFFICIENT_DATA
    assert recommendation_for(None, 1.0) == Recommendation.INSUFFICIENT_DATA
    assert recommendation_for(4.3, 0.9) == Recommendation.STRONG_ADVANCE
    assert recommendation_for(2.0, 0.9) == Recommendation.REJECT


async def test_quote_verification_ignores_case_punctuation_and_rejects_tiny_quotes():
    turns = ["Honestly, I'd use a Redis-backed queue here."]
    assert verify_quotes(["i'd use a redis backed queue"], turns) == ["i'd use a redis backed queue"]
    assert verify_quotes(["redis"], turns) == []


async def test_no_llm_output_marks_everything_not_assessed():
    result = post_process(None, WEIGHTS, {})
    assert all(r["status"] == "not_assessed" and r["score"] is None for r in result["rows"])
    assert result["coverage"] == 0 and result["overall"] is None
