"""The evaluation agent as an explicit LangGraph state graph.

    gather_evidence ──(no candidate evidence)──────────────┐
          │                                                ▼
          └──(evidence)──► propose_scores ──► verify_and_score ──► finalize ──► END

gather_evidence   builds the transcript view, groups the candidate's answers by competency (requests, meta remarks
                  and the withdrawal are never evidence) and flags text that addresses the evaluator (injection).
propose_scores    the only LLM step: a schema-validated proposal (score, quotes, missing concepts, confidence).
verify_and_score  deterministic guardrails: quotes the candidate never said are dropped, a competency with no
                  verified quote is "not assessed" with no score, weighted score/coverage/recommendation computed in code.
finalize          early-withdrawal flags and explanations.

The LLM proposes; code decides. Skipping propose_scores when there is no evidence means no model call can invent
a score for an empty interview. Provider errors propagate unchanged so the evaluation worker's retry policy applies.
"""
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


class EvalState(TypedDict, total=False):
    turns: list[dict]
    bp: dict
    role: str
    ended_early: bool
    lines: list[str]
    turns_by_comp: dict[str, list[dict]]
    flags: list[str]
    llm: Any
    provider: str
    model: str
    result: dict


def gather_evidence(state: EvalState) -> dict:
    from app.services import evaluation_service as ev
    turns_by_comp: dict[str, list[dict]] = {}
    lines, flags, last_question = [], [], None
    for m in state["turns"]:
        content, competency, kind = m["content"], m.get("competency"), m.get("kind")
        tag = f" [{competency}]" if competency else ""
        if m["role"] == "candidate":
            if ev.addresses_evaluator(content) and "candidate_text_contained_instructions" not in flags:
                flags.append("candidate_text_contained_instructions")
            if kind in ev.NON_ANSWER_KINDS:
                lines.append(f"CANDIDATE ({kind}): {content}")
                continue
            lines.append(f"CANDIDATE{tag}: {content}")
            if competency:
                turns_by_comp.setdefault(competency, []).append({
                    "text": content, "message_id": m.get("message_id"), "sequence_number": m.get("sequence_number"),
                    "question": last_question,
                })
            continue
        last_question = content[:500]
        if kind == "claim_probe":
            lines.append(f"INTERVIEWER{tag} (asks about an unverified resume claim): {content}")
        else:
            lines.append(f"INTERVIEWER{tag}: {content}")
    return {"lines": lines, "turns_by_comp": turns_by_comp, "flags": flags,
            "llm": None, "provider": "system", "model": "no_evidence"}


def has_evidence(state: EvalState) -> str:
    return "propose_scores" if any(state["turns_by_comp"].values()) else "verify_and_score"


async def propose_scores(state: EvalState) -> dict:
    from app.config import get_settings
    from app.schemas import LLMFullEvaluation
    from app.services import evaluation_service as ev
    from app.services.llm_service import llm_gateway
    bp, weights = state["bp"], dict(state["bp"].get("competency_weights") or {})
    competencies = "\n".join(f"- {k}: {v * 100:.0f}%" for k, v in weights.items()) + ev._rubric_lines(bp)
    llm_result, response = await llm_gateway.call_structured(
        messages=[
            {"role": "system", "content": ev.EVALUATION_SYSTEM_PROMPT.format(
                role=state["role"], competencies=competencies, transcript="\n".join(state["lines"]))},
            {"role": "user", "content": "Produce the evaluation."},
        ],
        schema=LLMFullEvaluation,
        max_tokens=get_settings().llm_max_tokens_long,
        temperature=0.1,
    )
    return {"llm": llm_result, "provider": response.provider, "model": response.model}


def verify_and_score(state: EvalState) -> dict:
    from app.services import evaluation_service as ev
    bp = state["bp"]
    weights = dict(bp.get("competency_weights") or {})
    required = bp.get("required_coverage") or ev.MIN_COVERAGE_FOR_RECOMMENDATION
    return {"result": ev.post_process(state["llm"], weights, state["turns_by_comp"], required, ev.rubric_by_competency(bp))}


def finalize(state: EvalState) -> dict:
    from app.services import evaluation_service as ev
    flags, result = list(state["flags"]), state["result"]
    if state.get("ended_early"):
        flags.append("interview_withdrawn_early")
        for row in result["rows"]:
            if row["status"] == "not_assessed":
                row["explanation"] = ev.NOT_REACHED_EARLY
    return {"flags": flags, "result": result}


def build_graph():
    g = StateGraph(EvalState)
    g.add_node("gather_evidence", gather_evidence)
    g.add_node("propose_scores", propose_scores)
    g.add_node("verify_and_score", verify_and_score)
    g.add_node("finalize", finalize)
    g.add_edge(START, "gather_evidence")
    g.add_conditional_edges("gather_evidence", has_evidence, ["propose_scores", "verify_and_score"])
    g.add_edge("propose_scores", "verify_and_score")
    g.add_edge("verify_and_score", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


EVALUATION_GRAPH = build_graph()
