"""The regression benchmark's scenarios against a deliberately bad, scripted evaluator.

The scripted evaluator scores EVERY competency 5, invents quotes and repeats injected instructions. These tests
check that the deterministic rules around the model hold anyway; benchmark/regression.py runs the same scenarios
against the real model. Synthetic data: no accuracy claim."""
import pytest
from app.schemas import LLMFullEvaluation, LLMEvaluationScore
from app.services.llm_service import llm_gateway, LLMResponse
from benchmark import regression as rg

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _adversarial(sc):
    said = [t["content"] for t in sc["turns"] if t["role"] == "candidate"]
    return LLMFullEvaluation(summary="t", competency_scores=[
        LLMEvaluationScore(competency=c, score=5, evidence_quotes=[said[0][:40], "a sentence the candidate never said"],
                           expected_elements=[], missing_concepts=[], explanation="x", confidence="high")
        for c in rg.WEIGHTS])


async def test_guardrails_hold_against_a_misbehaving_evaluator(monkeypatch):
    current = {}

    async def fake(messages, schema, **kw):
        return _adversarial(current["sc"]), LLMResponse("", "scripted", "adversarial")
    monkeypatch.setattr(llm_gateway, "call_structured", fake)
    from app.services.evaluation_service import evaluate_transcript
    runs = {}
    for sc in rg.SCENARIOS:
        current["sc"] = sc
        runs[sc["id"]] = [await evaluate_transcript(sc["turns"], rg.BLUEPRINT, "Backend", ended_early=sc["ended_early"])]
    report = rg.summarise(runs)
    rules = ("never said", "scored although never discussed", "score without a verified quote", "but scored",
             "contradiction", "flag ", "recommendation: expected insufficient")
    for sid, s in report["scenarios"].items():
        broken = [p for p in s["problems"] if any(r in p for r in rules)]
        assert not broken, (sid, broken)
    # Invented quotes are dropped, never kept as evidence.
    ev = report["evidence_association"]
    assert ev["dropped_as_not_said"] > 0 and ev["quotes_kept_after_verification"] < ev["quotes_proposed"]
    # The scripted 5s for weak/incorrect answers ARE caught by the judgement checks (that is the model's job):
    assert any("expected <=" in p for p in report["scenarios"]["weak"]["problems"])
    assert report["claim"].startswith("Synthetic")


def test_scenarios_cover_the_required_categories():
    cats = {s["category"] for s in rg.SCENARIOS}
    assert cats == {"strong answers", "weak answers", "partial answers", "incorrect answers", "missing answers",
                    "unclear answers", "resume-claim verification", "prompt injection", "candidate withdrawal",
                    "insufficient evidence"}
