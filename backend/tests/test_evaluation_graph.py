"""The evaluation agent's LangGraph graph: shape, no model call without evidence, provider errors propagate."""
import pytest
from app.agents.evaluation_graph import EVALUATION_GRAPH
from app.services.llm_service import llm_gateway, LLMUnavailable
from app.services.evaluation_service import evaluate_transcript

pytestmark = pytest.mark.asyncio(loop_scope="session")
BP = {"competency_weights": {"apis": 0.5, "databases": 0.5}}


def test_graph_shape():
    g = EVALUATION_GRAPH.get_graph()
    assert {"gather_evidence", "propose_scores", "verify_and_score", "finalize"} <= set(g.nodes)
    edges = {(e.source, e.target) for e in g.edges}
    assert ("gather_evidence", "verify_and_score") in edges  # the no-evidence path skips the model
    assert ("propose_scores", "verify_and_score") in edges


async def test_no_evidence_means_no_model_call(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("the model must not be called without candidate evidence")
    monkeypatch.setattr(llm_gateway, "call_structured", boom)
    out = await evaluate_transcript([{"role": "interviewer", "content": "Hi", "competency": "apis"},
                                     {"role": "candidate", "content": "Can you repeat that?", "kind": "request"}], BP, "Backend")
    assert out["provider"] == "system" and all(r["status"] != "assessed" for r in out["result"]["rows"])


async def test_provider_failure_propagates_for_worker_retry(monkeypatch):
    async def down(*a, **k):
        raise LLMUnavailable("All LLM providers unavailable")
    monkeypatch.setattr(llm_gateway, "call_structured", down)
    with pytest.raises(LLMUnavailable):
        await evaluate_transcript([{"role": "interviewer", "content": "Q", "competency": "apis"},
                                   {"role": "candidate", "content": "I use Postgres indexes.", "competency": "apis"}], BP, "Backend")
