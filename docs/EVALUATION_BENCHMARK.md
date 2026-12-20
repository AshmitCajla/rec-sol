# Evaluation benchmark

**Status: PENDING.** No human-reviewed transcripts exist yet, so no evaluator accuracy figure exists. Until a run reports `"status": "measured"`, Rec-sol makes no claim about how well AI scores match human judgement.

## What it measures

`python -m benchmark.run` evaluates each transcript with the production evaluator (`evaluate_transcript`, the same code the app uses), several times. It compares the results with the human reference.

| # | Metric | How |
|---|---|---|
| 1 | Human–AI agreement | Quadratic weighted kappa (QWK), exact, within ±1 and MAE on competencies both scored |
| 2 | Inter-reviewer agreement | The same measures between independent human reviewers, plus agreement on assessed / not assessed. This is the ceiling to compare the AI against |
| 3 | Evidence quote verification | Share of quotes the model proposed that appear verbatim in the candidate's answers; share of verified quotes that overlap human evidence |
| 4 | Not-assessed accuracy | AI scored or not, against the reference. `false_scores` counts the AI scoring a competency the humans found no evidence for |
| 5 | Repeatability | Across repeated runs: share of identical scores, status flips (scored ↔ unscored), mean score range, SD of the overall score |
| 6 | Competency-level error | MAE and mean signed error (AI − reference) per competency |
| 7 | Potential bias | Mean signed error per group for each `slices` attribute, and the gap between groups. Groups with fewer than 10 scored pairs are marked not interpretable |

What the report's `status` means:

| Status | Human-reviewed items | Claim allowed |
|---|---|---|
| `pending` | 0 | No metrics, no claim |
| `insufficient` | 1–29 | Figures are indicative only; no claim |
| `measured` | 30 or more | Results hold only for the recorded dataset, model and prompt version |

Synthetic items are always excluded from metrics.

## Dataset format

The dataset lives in `backend/benchmark/data/*.jsonl`, one item per line. The schema is in `backend/benchmark/schema.py`. Each item has:

- the transcript (each turn tagged with its competency);
- the approved blueprint (`version_label`, weights, descriptions, question bank);
- `reviews`: each reviewer's per-competency status, score, evidence quotes, confidence and notes;
- `reference`: consensus, adjudicated or single reviewer, including reference confidence;
- `disagreements`: competency, reviewers, their scores and how it was resolved;
- `slices`: attributes for the bias analysis;
- `consent_basis`: required for real interviews.

Reviewers are anonymised IDs (`R07`). Names and emails are rejected.

The data folder is git-ignored because items contain interview transcripts. Store the dataset in an access-controlled location.

## Collecting the dataset

1. **Consent.** Use only interviews whose candidates agreed to their anonymised transcript being used to validate the evaluator, or run consented pilot interviews. The current consent screen does not cover this use; update it first or use pilots.
2. **Export unlabelled drafts:** run `python -m benchmark.export --interview <id> --consent-basis "<text>" --out benchmark/drafts/x.jsonl`.
   - It anonymises names, emails, phone numbers and URLs. Read each transcript for other identifying details before sharing.
   - It deliberately omits AI scores, so reviewers aren't anchored by them.
3. **Independent review:** at least 2 reviewers per transcript, using only the blueprint rubric.
   - For every competency, record `assessed` with a 1–5 score, evidence quotes and confidence, or `not_assessed`.
   - Do not look at the AI evaluation.
4. **Adjudicate:** a third person resolves differences, and every resolved difference is recorded in `disagreements`.
5. **Slices** (optional, with consent only): for example `input_mode` (voice or text) or self-described `english_variety`. Never infer them.
6. **Validate:** `python -m benchmark.dataset benchmark/data` must report no errors. Fix the warnings where you can.
7. **Run:** `python -m benchmark.run benchmark/data --repeats 3`. Reports go to `benchmark/results/` as JSON and Markdown.

Aim for 30 to 50 transcripts spread across roles, seniority and answer quality, including weak and partial interviews and some with unanswered competencies.

## Reading results

- Compare human–AI QWK with inter-reviewer QWK. The AI matching humans about as well as humans match each other is the realistic target.
- Any `false_scores` above 0 means the evaluator scored something humans found no evidence for. Investigate each one.
- A bias gap only says something when the slice is marked interpretable. Even then it is a signal to investigate, not proof.
