"""Phase 6: evaluation benchmark framework.

The items below are TEST FIXTURES built in code to exercise the metrics and pipeline. They are not human-reviewed
data, are never written to benchmark/data, and say nothing about evaluator accuracy."""
import json
import uuid
import pytest
from pydantic import ValidationError
from sqlalchemy import text
from app.database import engine
from app.schemas import LLMFullEvaluation, LLMEvaluationScore
from app.services.llm_service import llm_gateway, LLMResponse
from benchmark import metrics
from benchmark.dataset import load, warnings
from benchmark.export import anonymise, drafts
from benchmark.run import evaluate_items, report, markdown
from benchmark.schema import Item
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")

ANSWER = "I would add a Redis backed queue and make each consumer idempotent so retries are safe."


def item(id_="t1", source="pilot", reviews=None, reference=None, slices=None, **kw) -> dict:
    j = lambda s, ev=(): {"status": "assessed", "score": s, "evidence": list(ev), "confidence": "medium"}  # noqa: E731
    na = {"status": "not_assessed"}
    return {
        "id": id_, "source": source, "consent_basis": "test fixture",
        "transcript": [
            {"role": "interviewer", "content": "How would you make the pipeline reliable?", "competency": "apis"},
            {"role": "candidate", "content": ANSWER, "competency": "apis"},
        ],
        "blueprint": {"version_label": "test/v1", "role": "Backend", "competency_weights": {"apis": 0.5, "databases": 0.5}},
        "reviews": reviews if reviews is not None else [
            {"reviewer": "R1", "competencies": {"apis": j(4, ["make each consumer idempotent"]), "databases": na}},
            {"reviewer": "R2", "competencies": {"apis": j(3, ["Redis backed queue"]), "databases": na}},
        ],
        "reference": reference if reference is not None else {
            "method": "adjudicated",
            "competencies": {"apis": j(4, ["make each consumer idempotent"]), "databases": na},
            "disagreements": [{"competency": "apis", "reviewers": ["R1", "R2"], "scores": [4, 3], "resolution": "discussed"}],
        },
        "slices": slices or {}, **kw,
    }


def fixed_evaluator(monkeypatch, scores):
    """scores: list of {competency: (score, quotes)} returned on successive calls (last repeats)."""
    seq = list(scores)

    async def fake(messages, schema, **kw):
        s = seq.pop(0) if len(seq) > 1 else seq[0]
        return LLMFullEvaluation(summary="t", competency_scores=[
            LLMEvaluationScore(competency=c, score=v, evidence_quotes=q, expected_elements=[], missing_concepts=[],
                               explanation="x", confidence="medium") for c, (v, q) in s.items()]), \
            LLMResponse("", "fixture", "fixed")
    monkeypatch.setattr(llm_gateway, "call_structured", fake)


# ---------- metrics ----------

async def test_qwk_matches_its_definition():
    a, b = [1, 2, 3, 4, 5, 3], [1, 2, 4, 4, 4, 2]
    n = len(a)
    expected = 1 - sum((x - y) ** 2 for x, y in zip(a, b)) / (sum((x - y) ** 2 for x in a for y in b) / n)
    assert metrics.qwk(a, b) == round(expected, 4)
    assert metrics.qwk([1, 2, 3], [1, 2, 3]) == 1.0
    assert metrics.qwk([1, 5], [5, 1]) < 0
    assert metrics.qwk([3, 3], [3, 3]) is None  # no variation: undefined, not "perfect"
    assert metrics.agreement([(4, 4), (3, 5)]) == {"n": 2, "exact": 0.5, "within_1": 0.5, "mae": 1.0,
                                                     "qwk": metrics.qwk([4, 3], [4, 5])}


async def test_status_thresholds_block_premature_claims():
    assert metrics.status_for(0) == "pending"
    assert metrics.status_for(29) == "insufficient"
    assert metrics.status_for(30) == "measured"


# ---------- dataset ----------

async def test_schema_rejects_bad_items():
    Item.model_validate(item())
    bad = [
        item(reviews=[{"reviewer": "jane@corp.com", "competencies": {}}]),           # identifiable reviewer
        item(reviews=[{"reviewer": "R1", "competencies": {"apis": {"status": "not_assessed", "score": 3}}}]),
        item(reviews=[{"reviewer": "R1", "competencies": {"apis": {"status": "assessed"}}}]),  # score missing
        item(reviews=[{"reviewer": "R1", "competencies": {"security": {"status": "not_assessed"}}}]),
        item(source="real_interview", consent_basis=None),
        item(reference={"method": "consensus", "competencies": {"apis": {"status": "not_assessed"}}}),  # incomplete
    ]
    for b in bad:
        with pytest.raises(ValidationError):
            Item.model_validate(b)


async def test_loader_reports_errors_and_warnings(tmp_path):
    good = item(reviews=[{"reviewer": "R1", "competencies": {
        "apis": {"status": "assessed", "score": 4, "evidence": ["words never spoken"]}}}],
        reference={"method": "single_reviewer", "competencies": {"apis": {"status": "assessed", "score": 4},
                                                                 "databases": {"status": "not_assessed"}}})
    (tmp_path / "a.jsonl").write_text(json.dumps(good) + "\n{not json\n" + json.dumps(good) + "\n")
    items, errors = load([str(tmp_path)])
    assert len(items) == 1 and len(errors) == 2  # bad JSON and duplicate id are both reported
    w = warnings(items[0])
    assert any("not in the transcript" in x for x in w)
    assert any("reference confidence missing" in x for x in w)
    assert any("only 1 review" in x for x in w)


# ---------- pipeline ----------

async def test_empty_dataset_reports_pending_and_no_metrics():
    r = report([], {}, [])
    assert r["status"] == "pending" and r["metrics"] is None and "No accuracy claim" in r["claim"]
    assert "PENDING" in markdown(r)


async def test_synthetic_items_never_count(monkeypatch):
    fixed_evaluator(monkeypatch, [{"apis": (5, ["make each consumer idempotent"])}])
    items = [Item.model_validate(item("s1", source="synthetic"))]
    runs = await evaluate_items(items, 1)
    r = report(items, runs, [])
    assert r["status"] == "pending" and r["metrics"] is None
    assert r["dataset"]["excluded_items"] == {"s1": "synthetic"}


async def test_metrics_computed_through_the_production_evaluator(monkeypatch):
    # Two runs per item: second run disagrees, and also scores a competency the humans found no evidence for.
    fixed_evaluator(monkeypatch, [
        {"apis": (4, ["make each consumer idempotent", "a fabricated quote that was never said"])},
        {"apis": (3, ["Redis backed queue"]), "databases": (2, ["Redis backed queue"])},
    ])
    items = [Item.model_validate(item("p1", slices={"input_mode": "voice"}))]
    runs = await evaluate_items(items, 2)
    r = report(items, runs, [])
    m = r["metrics"]
    assert r["status"] == "insufficient" and "indicative only" in r["claim"]
    assert m["human_ai_agreement"]["n"] == 1 and m["human_ai_agreement"]["exact"] == 1.0
    assert m["inter_reviewer_agreement"]["n"] == 1 and m["inter_reviewer_agreement"]["mae"] == 1.0
    assert m["inter_reviewer_agreement"]["status_agreement"] == 1.0
    assert m["evidence"]["verification_rate"] == 0.5          # 1 of 2 proposed quotes verified (first run)
    assert m["evidence"]["matches_human_evidence_rate"] == 1.0
    assert m["not_assessed"] == {"n": 2, "accuracy": 1.0, "false_scores": 0, "missed_scores": 0,
                                 "both_scored": 1, "both_unscored": 1}
    rp = m["repeatability"]
    # apis changed 4 -> 3; databases has no candidate turns, so it stays unscored in both runs (no flip)
    assert rp["runs_per_item"] == 2 and rp["identical_rate"] == 0.5 and rp["status_flip_rate"] == 0.0
    assert rp["mean_score_range"] == 1.0
    assert m["competency_error"] == {"apis": {"n": 1, "mae": 0.0, "mean_signed_error": 0.0}}
    assert m["bias"]["input_mode"]["interpretable"] is False


async def test_false_scores_and_bias_gap(monkeypatch):
    fixed_evaluator(monkeypatch, [{"apis": (5, ["make each consumer idempotent"]),
                                   "databases": (3, ["Redis backed queue"])}])
    items = [Item.model_validate(item(f"v{i}", slices={"input_mode": "voice"})) for i in range(10)] + \
            [Item.model_validate(item(f"t{i}", slices={"input_mode": "text"},
                                      reference={"method": "consensus", "competencies": {
                                          "apis": {"status": "assessed", "score": 5, "confidence": "high"},
                                          "databases": {"status": "not_assessed"}}})) for i in range(10)]
    # Databases answers are tagged apis in the fixture, so the AI cannot verify a databases quote: no false score.
    runs = await evaluate_items(items, 1)
    m = report(items, runs, [])["metrics"]
    assert m["not_assessed"]["false_scores"] == 0
    b = m["bias"]["input_mode"]
    assert b["interpretable"] is True
    assert b["groups"]["voice"]["mean_signed_error"] == 1.0 and b["groups"]["text"]["mean_signed_error"] == 0.0
    assert b["gap"] == 1.0


# ---------- export ----------

async def test_anonymise():
    out = anonymise("I'm Asha Rao, mail asha.rao@x.io or call +91 98765 43210, see https://github.com/asha. Rao here.",
                    ["Asha Rao"])
    assert "Asha" not in out and "Rao" not in out and "@" not in out and "98765" not in out and "github" not in out
    assert out.count("[CANDIDATE]") == 2  # "Asha Rao" once, then the lone "Rao"


async def test_export_produces_unlabelled_anonymised_drafts(client):
    from app.services.ai_interviewer import interview_engine
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"], name="Asha Rao")
    c = uuid.UUID(cid)
    await interview_engine.start(c)
    await interview_engine.answer(c, "Hi, Asha here. Email asha@x.io. " + ANSWER, uuid.uuid4())
    await interview_engine.end(c)
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO evaluations (id, candidate_id, interview_id, version, overall_score) "
                                "VALUES (gen_random_uuid(), :c, :i, 1, 4.0)"), {"c": c, "i": uuid.UUID(iv["id"])})
    rows = await drafts(uuid.UUID(iv["id"]), "pilot participants agreed in writing")
    [d] = rows
    blob = json.dumps(d)
    assert "Asha" not in blob and "asha@x.io" not in blob and cid not in blob
    assert d["reviews"] == [] and d["reference"] is None and "overall_score" not in blob  # no AI anchoring
    assert d["consent_basis"] == "pilot participants agreed in writing"
    item_ = Item.model_validate(d)
    assert not item_.counts_for_accuracy  # a draft is not a benchmark item until humans review it


async def test_repeatability_counts_status_flips(monkeypatch):
    # Run 1 scores with a verified quote; run 2 cites words never said, so the competency ends up unscored.
    fixed_evaluator(monkeypatch, [{"apis": (4, ["make each consumer idempotent"])},
                                  {"apis": (4, ["words the candidate never said at all"])}])
    items = [Item.model_validate(item("f1"))]
    rp = report(items, await evaluate_items(items, 2), [])["metrics"]["repeatability"]
    assert rp["status_flip_rate"] == 0.5 and rp["identical_rate"] == 0.5
