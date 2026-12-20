"""Load and check benchmark items.

    python -m benchmark.dataset benchmark/data          # validate every *.jsonl file
"""
import json
import re
import sys
from pathlib import Path
from pydantic import ValidationError
from benchmark.schema import Item


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def files(paths: list[str]) -> list[Path]:
    out = []
    for p in map(Path, paths):
        out.extend(sorted(p.glob("*.jsonl")) if p.is_dir() else [p])
    return out


def load(paths: list[str]) -> tuple[list[Item], list[str]]:
    """Returns (valid items, errors). Invalid lines are reported, never silently dropped."""
    items, errors, seen = [], [], set()
    for f in files(paths):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if not line.strip():
                continue
            where = f"{f.name}:{n}"
            try:
                item = Item.model_validate(json.loads(line))
            except (json.JSONDecodeError, ValidationError) as e:
                errors.append(f"{where}: {e}")
                continue
            if item.id in seen:
                errors.append(f"{where}: duplicate id {item.id}")
                continue
            seen.add(item.id)
            items.append(item)
    return items, errors


def warnings(item: Item) -> list[str]:
    """Problems that do not invalidate the item but weaken it as a benchmark example."""
    out = []
    candidate_text = [_norm(t.content) for t in item.transcript if t.role == "candidate"]
    for r in item.reviews:
        for comp, j in r.competencies.items():
            for q in j.evidence:
                if not any(_norm(q) in t for t in candidate_text):
                    out.append(f"{item.id}: {r.reviewer} evidence for {comp} is not in the transcript: {q[:60]!r}")
    if item.reference:
        for comp, j in item.reference.competencies.items():
            scores = [r.competencies[comp].score for r in item.reviews if comp in r.competencies]
            if len(set(scores)) > 1 and not any(d.competency == comp for d in item.reference.disagreements):
                out.append(f"{item.id}: reviewers disagree on {comp} ({scores}) but no disagreement is recorded")
            if j.status == "assessed" and j.confidence is None:
                out.append(f"{item.id}: reference confidence missing for {comp}")
    if item.source != "synthetic" and len(item.reviews) < 2:
        out.append(f"{item.id}: only {len(item.reviews)} review(s); inter-reviewer agreement needs at least 2")
    return out


def main(argv: list[str]) -> int:
    items, errors = load(argv or ["benchmark/data"])
    for e in errors:
        print("ERROR", e)
    for item in items:
        for w in warnings(item):
            print("WARN ", w)
    counted = sum(i.counts_for_accuracy for i in items)
    print(f"{len(items)} valid item(s), {len(errors)} invalid, {counted} count towards accuracy metrics")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
