# Known limitations

Kept current with each change. If something isn't listed here or in the test suite, don't assume it works.

## Not verified
- **Gnani STT/TTS.** No key is configured. The adapter's URL, auth header and response fields were never checked against Gnani's documentation or a live call. Until they are, candidates answer by text and the browser reads questions aloud with Web Speech.
- **Voice recording in browsers.** `MediaRecorder` MIME selection (`webm/opus` in Chrome and Firefox, `mp4` in Safari) is implemented, but no real audio was sent through STT.
- **Camera and screen-share permissions on real browsers.** The browser pane used for testing has no camera, so the end-to-end run used an accommodation. Fullscreen, camera, `getDisplayMedia` and pause/resume on signal loss are covered at the server level by integration tests, but not on real Chrome, Firefox or Safari.
- **Evaluation consistency against human-reviewed examples.** The deterministic safeguards are unit tested (quote verification, not-assessed handling, weighted scores). There is no labelled set of human-scored interviews yet, so agreement with human reviewers is **unmeasured**. Build a set of 30 to 50 human-scored transcripts before relying on recommendations.
- **20k on separate machines.** See `LOAD_TEST.md`: one of three single-host runs lost 11% of idle sockets under CPU saturation.

## Security
- **Rotate the Groq and OpenRouter keys.** They were pasted into an AI chat transcript (never committed to git). Only the account owner can rotate them.
- Recruiter tokens are kept in `localStorage`, so they're readable by any XSS. Moving to httpOnly cookies is a follow-up.
- There is no refresh-token revocation list for **recruiters**. Deactivating a user blocks refresh, but an access token stays valid for up to 30 minutes. Candidate sessions *are* revocable: a new invite or an erasure revokes them immediately.
- Tenant isolation is enforced in application queries and covered by a two-organisation test matrix (`test_full_tenant_isolation_matrix`). Postgres row-level security is **not** enabled: it needs per-request session variables, which conflict with PgBouncer transaction pooling.
- Any self-registered user becomes admin of a **new** organization. There is no invitation to join an existing organization yet.
- Retention and erasure exist (`docs/DATA_PRIVACY.md`), but purged data stays in database backups until they rotate, and no legal review has been done. No DPDP or GDPR compliance is claimed.
- The CI workflow exists but has never run: the repository has no git remote.

## Product
- Resume parsing handles text PDFs, DOCX and scanned PDFs (OCR, English only). Legacy `.doc`, images and multi-column layouts are not specifically handled; OCR text is flagged for careful review. Extraction confidence is a heuristic (whether the value appears verbatim in the resume), not a measured accuracy.
- Duplicate detection matches the same email or identical file within one interview. The same person with a different email or a re-exported file is not detected.
- Core questions are spoken verbatim; only follow-ups are personalised. Resume-claim probes use HR-verified profiles only, at most 2 per interview, and only after a strong answer that touches the claim. Claim relevance is keyword overlap, not semantic matching. The injection filter is a pattern list: it lowers risk, it does not eliminate it.
- Repeat and clarify requests are recognised by English phrases only. Other languages fall through to normal answer analysis.
- Answer quality (strong/partial/weak/ambiguous) comes from the LLM. It only steers follow-ups, never scores, and its accuracy is unmeasured.
- A failed interview (state `failed`) cannot yet be restarted from the UI; the recruiter must add the candidate again.
- Email: SMTP only. "Accepted" means the relay accepted it; bounces, opens and inbox delivery are not tracked (no provider webhooks). Real SMTP sending has been tested only with a stubbed `smtplib`, never against a live relay. Scheduled interview dates are shown in the invitation but nothing enforces them, and reminders are sent manually, not automatically.
- Blueprint versions are per interview. Edits after approval become a draft of the next version. Candidates are pinned to the version they were invited on or started with, and the comparison view warns when versions are mixed. A version cannot be rolled back to; publish a corrected version instead.
- Candidate comparison shows the latest evaluation per candidate. Older versions are kept in the database but not shown in the UI.

## Scale and operations
- Free-tier providers sustain about 2 interview turns per minute across all candidates (Groq 1,000 output tokens per minute, observed 2026-12-20). Real use needs paid quotas.
- The circuit breaker is per process: each instance probes a failing provider separately.
- Uploaded files are held in Postgres (`resume_uploads.file_bytes`, at most 5 MB each) until parsed. Very large backlogs grow the database until the worker catches up. Object storage would be the next step at scale.
- No tracing, structured metrics export or alerting, only `/api/metrics` and logs.
- The evaluation worker's retry state lives in the Redis list. If Redis is lost, queued evaluations are lost, but `POST /candidates/{id}/evaluate` re-queues them.
