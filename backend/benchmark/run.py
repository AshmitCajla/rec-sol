"""Run the production evaluator over the benchmark dataset and report measured agreement with human reviewers.

    python -m benchmark.run benchmark/data --repeats 3 --out benchmark/results

Uses app.services.evaluation_service.evaluate_transcript, the same code path as production, with the LLM provider
configured in the environment. Calls are sequential to respect provider rate limits.

The report's "status" is "pending" (no human-reviewed items), "insufficient" (fewer than 30) or "measured".
Only "measured" results support any statement about evaluator accuracy, and only for the model, prompt version and
dataset recorded in the report.
"""
import argparse
import asyncio
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from benchmark import metrics
from benchmark.dataset import load
from benchmark.schema import Item

CLAIM = {
    "pending": "No human-reviewed transcripts yet. No accuracy claim can be made.",
    "insufficient": "Fewer than 30 human-reviewed transcripts. Figures are indicative only; no accuracy claim can be made.",
    "measured": "Measured on the dataset, model and prompt version recorded here. Not valid for other roles or models.",
}


async def evaluate_items(items: list[Item], repeats: int) -> dict:
    from app.services.evaluation_service import evaluate_transcript
    runs: dict[str, list[dict]] = {}
    for item in items:
        bp = item.blueprint.model_dump()
        turns = [t.model_dump() for t in item.transcript]
        runs[item.id] = [await evaluate_transcript(turns, bp, item.blueprint.role) for _ in range(repeats)]
    return runs


def report(items: list[Item], runs: dict, errors: list[str]) -> dict:
    from app.services.evaluation_service import PROMPT_VERSION
    scored = [i for i in items if i.counts_for_accuracy]
    status = metrics.status_for(len(scored))
    first = next((r[0] for r in runs.values() if r), None)
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit(),
        "evaluator": {"prompt_version": PROMPT_VERSION, "provider": first["provider"] if first else None,
                      "model": first["model"] if first else None},
        "status": status,
        "claim": CLAIM[status],
        "dataset": {
            "items_loaded": len(items), "invalid_lines": len(errors),
            "human_reviewed_items": len(scored),
            "excluded_items": {i.id: ("synthetic" if i.source == "synthetic" else "no human review or reference")
                               for i in items if not i.counts_for_accuracy},
            "minimum_for_claims": metrics.MIN_ITEMS_FOR_RESULT,
        },
        "metrics": None,
    }
    if scored:
        out["metrics"] = {
            "human_ai_agreement": metrics.human_ai(scored, runs),
            "inter_reviewer_agreement": metrics.inter_reviewer(scored),
            "evidence": metrics.evidence(scored, runs),
            "not_assessed": metrics.not_assessed(scored, runs),
            "repeatability": metrics.repeatability(scored, runs),
            "competency_error": metrics.competency_error(scored, runs),
            "bias": metrics.bias(scored, runs),
        }
    return out


def markdown(r: dict) -> str:
    lines = [f"# Evaluation benchmark: {r['status'].upper()}", "", r["claim"], "",
             f"- Generated: {r['generated_at']} (commit {r['git_commit'] or 'unknown'})",
             f"- Evaluator: {r['evaluator']['provider']}/{r['evaluator']['model']}, prompt {r['evaluator']['prompt_version']}",
             f"- Human-reviewed items: {r['dataset']['human_reviewed_items']} (minimum for claims: {r['dataset']['minimum_for_claims']})", ""]
    m = r["metrics"]
    if not m:
        return "\n".join(lines + ["No metrics: there are no human-reviewed items to compare against."])
    ha, ir, na, rp = m["human_ai_agreement"], m["inter_reviewer_agreement"], m["not_assessed"], m["repeatability"]
    lines += ["| Metric | Value | n |", "|---|---|---|",
              f"| Human-AI QWK | {ha.get('qwk')} | {ha['n']} |",
              f"| Human-AI exact / within 1 / MAE | {ha.get('exact')} / {ha.get('within_1')} / {ha.get('mae')} | {ha['n']} |",
              f"| Inter-reviewer QWK | {ir.get('qwk')} | {ir['n']} |",
              f"| Quote verification rate | {m['evidence']['verification_rate']} | {m['evidence']['verified_quotes']} |",
              f"| Quotes matching human evidence | {m['evidence']['matches_human_evidence_rate']} | {m['evidence']['verified_quotes']} |",
              f"| Not-assessed accuracy | {na.get('accuracy')} | {na['n']} |",
              f"| Scores where humans found no evidence | {na.get('false_scores')} | {na['n']} |",
              f"| Repeatability (identical across runs) | {rp.get('identical_rate')} | {rp['n']} |", ""]
    lines += ["Per-competency error:", ""] + [f"- {c}: MAE {v['mae']}, mean signed {v['mean_signed_error']} (n={v['n']})"
                                              for c, v in m["competency_error"].items()]
    lines += ["", "Bias slices (mean signed error AI - reference):", ""]
    for key, b in m["bias"].items():
        groups = ", ".join(f"{g}: {s['mean_signed_error']} (n={s['n']})" for g, s in b["groups"].items())
        lines.append(f"- {key}: {groups}; gap {b['gap']}" + ("" if b["interpretable"] else f" ({b['note']})"))
    return "\n".join(lines)


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*", default=["benchmark/data"])
    ap.add_argument("--repeats", type=int, default=3, choices=range(1, 11))
    ap.add_argument("--out", default="benchmark/results")
    args = ap.parse_args(argv)
    items, errors = load(args.paths)
    for e in errors:
        print("ERROR", e, file=sys.stderr)
    runs = await evaluate_items([i for i in items if i.counts_for_accuracy or i.source == "synthetic"], args.repeats)
    r = report(items, runs, errors)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"benchmark-{stamp}.json").write_text(json.dumps(r, indent=2, default=str))
    (out / f"benchmark-{stamp}.md").write_text(markdown(r))
    print(markdown(r))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
