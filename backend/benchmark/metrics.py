"""Benchmark metrics. Pure functions; every result carries its sample size.

Scores are 1-5 ordinal. Agreement uses quadratic weighted kappa (QWK), exact agreement, agreement within one
point, and mean absolute error. QWK is undefined (None) when there is no variation to compare against.
"""
import itertools
import re
import statistics
from collections import defaultdict

MIN_ITEMS_FOR_RESULT = 30  # mandate: 30-50 human-reviewed transcripts before any accuracy claim
MIN_GROUP_N = 10           # bias comparisons below this per group are reported as not interpretable


def qwk(a: list[int], b: list[int]) -> float | None:
    """Quadratic weighted kappa for paired 1-5 scores: 1 - observed/expected squared disagreement."""
    n = len(a)
    if n == 0 or n != len(b):
        return None
    observed = sum((x - y) ** 2 for x, y in zip(a, b))
    expected = sum((x - y) ** 2 for x in a for y in b) / n
    if expected == 0:
        return None
    return round(1 - observed / expected, 4)


def agreement(pairs: list[tuple[int, int]]) -> dict:
    if not pairs:
        return {"n": 0}
    a, b = [p[0] for p in pairs], [p[1] for p in pairs]
    diffs = [abs(x - y) for x, y in pairs]
    return {
        "n": len(pairs),
        "exact": round(sum(d == 0 for d in diffs) / len(diffs), 4),
        "within_1": round(sum(d <= 1 for d in diffs) / len(diffs), 4),
        "mae": round(sum(diffs) / len(diffs), 4),
        "qwk": qwk(a, b),
    }


def inter_reviewer(items) -> dict:
    """Agreement between independent human reviewers on the same competency."""
    score_pairs, status_same, status_total = [], 0, 0
    for item in items:
        for r1, r2 in itertools.combinations(item.reviews, 2):
            for comp in set(r1.competencies) & set(r2.competencies):
                j1, j2 = r1.competencies[comp], r2.competencies[comp]
                status_total += 1
                status_same += j1.status == j2.status
                if j1.score is not None and j2.score is not None:
                    score_pairs.append((j1.score, j2.score))
    out = agreement(score_pairs)
    out["status_agreement"] = round(status_same / status_total, 4) if status_total else None
    out["items_with_multiple_reviewers"] = sum(len(i.reviews) >= 2 for i in items)
    return out


def _ai_rows(run: dict) -> dict:
    return {r["competency"]: r for r in run["result"]["rows"]}


def human_ai(items, runs: dict) -> dict:
    """AI (first run) vs reference, on competencies both scored."""
    pairs = []
    for item in items:
        rows = _ai_rows(runs[item.id][0])
        for comp, ref in item.reference.competencies.items():
            ai = rows.get(comp)
            if ref.score is not None and ai and ai["score"] is not None:
                pairs.append((ai["score"], ref.score))
    return agreement(pairs)


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def _overlaps(quote: str, spans: list[str]) -> bool:
    q = set(_norm(quote).split())
    for s in spans:
        t = set(_norm(s).split())
        if q and t and (len(q & t) / len(q | t) >= 0.5 or _norm(quote) in _norm(s) or _norm(s) in _norm(quote)):
            return True
    return False


def evidence(items, runs: dict) -> dict:
    """How many quotes the model proposed survive verification, and how many match human evidence."""
    proposed = verified = matched = 0
    for item in items:
        for run in runs[item.id]:
            llm = run["llm"]
            if llm is not None:
                proposed += sum(len(s.evidence_quotes) for s in llm.competency_scores)
        rows = _ai_rows(runs[item.id][0])
        for comp, ref in item.reference.competencies.items():
            for q in (rows.get(comp) or {}).get("evidence_quotes", []):
                verified += 1
                matched += _overlaps(q, ref.evidence)
    first_run_proposed = sum(
        sum(len(s.evidence_quotes) for s in runs[i.id][0]["llm"].competency_scores)
        for i in items if runs[i.id][0]["llm"] is not None)
    return {
        "proposed_quotes_all_runs": proposed,
        "verification_rate": round(verified / first_run_proposed, 4) if first_run_proposed else None,
        "verified_quotes": verified,
        "matches_human_evidence_rate": round(matched / verified, 4) if verified else None,
    }


def not_assessed(items, runs: dict) -> dict:
    """AI status (scored or not) vs reference status. A score where the reference says not_assessed is the
    error that matters most: it awards a score for something the humans found no evidence of."""
    c = defaultdict(int)
    for item in items:
        rows = _ai_rows(runs[item.id][0])
        for comp, ref in item.reference.competencies.items():
            ai_scored = (rows.get(comp) or {}).get("score") is not None
            ref_scored = ref.status == "assessed"
            c[(ai_scored, ref_scored)] += 1
    total = sum(c.values())
    if not total:
        return {"n": 0}
    return {
        "n": total,
        "accuracy": round((c[(True, True)] + c[(False, False)]) / total, 4),
        "false_scores": c[(True, False)],      # AI scored, humans: not assessed
        "missed_scores": c[(False, True)],     # AI left unscored, humans scored
        "both_scored": c[(True, True)],
        "both_unscored": c[(False, False)],
    }


def repeatability(items, runs: dict) -> dict:
    """Same transcript, repeated evaluator runs: do scores and statuses stay the same?"""
    identical = total = flips = 0
    ranges, overall_sd = [], []
    for item in items:
        item_runs = runs[item.id]
        if len(item_runs) < 2:
            continue
        overalls = [r["result"]["overall"] for r in item_runs if r["result"]["overall"] is not None]
        if len(overalls) >= 2:
            overall_sd.append(statistics.pstdev(overalls))
        for comp in item.blueprint.competency_weights:
            scores = [_ai_rows(r).get(comp, {}).get("score") for r in item_runs]
            total += 1
            identical += len(set(scores)) == 1
            if len({s is None for s in scores}) > 1:
                flips += 1
            present = [s for s in scores if s is not None]
            if len(present) >= 2:
                ranges.append(max(present) - min(present))
    if not total:
        return {"n": 0}
    return {
        "n": total,
        "runs_per_item": max(len(runs[i.id]) for i in items),
        "identical_rate": round(identical / total, 4),
        "status_flip_rate": round(flips / total, 4),
        "mean_score_range": round(sum(ranges) / len(ranges), 4) if ranges else None,
        "mean_overall_sd": round(sum(overall_sd) / len(overall_sd), 4) if overall_sd else None,
    }


def competency_error(items, runs: dict) -> dict:
    errs = defaultdict(list)
    for item in items:
        rows = _ai_rows(runs[item.id][0])
        for comp, ref in item.reference.competencies.items():
            ai = (rows.get(comp) or {}).get("score")
            if ai is not None and ref.score is not None:
                errs[comp].append(ai - ref.score)
    return {comp: {"n": len(e), "mae": round(sum(map(abs, e)) / len(e), 4),
                   "mean_signed_error": round(sum(e) / len(e), 4)} for comp, e in sorted(errs.items())}


def bias(items, runs: dict) -> dict:
    """Mean signed error (AI - reference) per group of each slice attribute. Reports gaps; proves nothing alone."""
    by_slice: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for item in items:
        rows = _ai_rows(runs[item.id][0])
        for comp, ref in item.reference.competencies.items():
            ai = (rows.get(comp) or {}).get("score")
            if ai is None or ref.score is None:
                continue
            for key, value in item.slices.items():
                by_slice[key][value].append(ai - ref.score)
    out = {}
    for key, groups in sorted(by_slice.items()):
        stats = {g: {"n": len(e), "mean_signed_error": round(sum(e) / len(e), 4),
                     "mae": round(sum(map(abs, e)) / len(e), 4)} for g, e in sorted(groups.items())}
        means = [s["mean_signed_error"] for s in stats.values()]
        interpretable = len(stats) >= 2 and all(s["n"] >= MIN_GROUP_N for s in stats.values())
        out[key] = {"groups": stats, "gap": round(max(means) - min(means), 4) if len(means) >= 2 else None,
                    "interpretable": interpretable,
                    "note": None if interpretable else f"Fewer than {MIN_GROUP_N} scored pairs in a group, or only one group: not interpretable."}
    return out


def status_for(n_items: int) -> str:
    if n_items == 0:
        return "pending"
    return "measured" if n_items >= MIN_ITEMS_FOR_RESULT else "insufficient"
