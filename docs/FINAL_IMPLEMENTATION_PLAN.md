# Rec-sol: final implementation plan

Written 2026-12-20 from reading the code in this repository at commit `2e7a68d`, not from earlier summaries or commit messages. Status labels:

- **VERIFIED**: tested and passed.
- **IMPLEMENTED**: code exists; end-to-end validation pending.
- **PARTIAL**: some of it works.
- **BLOCKED**: needs external access.
- **NOT IMPLEMENTED**: not built.

Priority classes:

- **P0**: security or the integrity of hiring decisions
- **P1**: core recruiter workflow
- **P2**: voice and evaluation quality
- **P3**: scale and operations
- **P4**: UX

## 1. What exists today (checked in code)

| Area | Status | Evidence |
|---|---|---|
| Candidate session JWT required on consent, violations, own conversation, and WebSocket | VERIFIED | `app/auth.py:get_current_candidate`, `interview_ws.py` auth frame. Tests: `test_candidate_routes_require_candidate_token`, `test_websocket_rejects_missing_and_foreign_tokens` |
| Recruiter routes org-scoped (404 for other tenants) | VERIFIED for the routes in `test_cross_tenant_access_is_denied` | `get_org_candidate`, `get_org_interview` |
| Blueprint draft → approved gate before invites and share links | VERIFIED | `test_invites_require_approved_blueprint`, `test_share_link_enforces_max_uses_and_approval` |
| Atomic share-link `max_uses` | VERIFIED | `UPDATE … RETURNING` in `candidates.py`; test above |
| Upload magic-byte check, 5 MB / 15-page limit | VERIFIED (magic bytes); IMPLEMENTED (size and pages) | `resume_service.extract_text_from_pdf`, `test_upload_rejects_non_pdf_content` |
| Prompt-injection wrapping of resume and answers | VERIFIED (escaping); behaviour checked once with real Groq | `untrusted_block`, `test_untrusted_block_cannot_be_escaped` |
| Blueprint-driven questions, at most 2 follow-ups, coverage tracking | VERIFIED | `tests/test_interview_flow.py` |
| Idempotent turns, reconnect, single owner per session | VERIFIED | `test_interview_flow.py` |
| Quote verification, `not_assessed` → NULL score, weighted overall, coverage gate | VERIFIED | `tests/test_evaluation.py` |
| Recruiter decisions advance/hold/reject with mandatory feedback, audited | VERIFIED (API), browser e2e once | `routers/evaluations.py`, `RecruiterReviewCreate.feedback min_length=1` |
| Redis rate limits, LLM limiter, session registry, eval queue | VERIFIED under load (mock LLM) | `docs/LOAD_TEST.md` |
| Gnani STT/TTS | Built to the official docs and tested against a local fake. Live: BLOCKED (no key). See Phase 4 results | `services/stt_service.py`, `tts_service.py` |

## 2. Outstanding defects found in this audit

### P0: security and decision integrity
| # | Defect | Files | Fix | Acceptance test |
|---|---|---|---|---|
| 1 | ✅ **Candidate sessions can't be revoked.** Regenerating an invite leaves issued session tokens valid for 24 h. Tokens also don't carry the interview. | `auth.py`, `candidates.py`, `interview_ws.py`, `models.py` | Add a `session_epoch` per candidate, embedded in the token (`ep`, `iv`), and check it on every candidate route and the WS. Regenerating or erasing bumps it. | `test_regenerated_invite_revokes_old_sessions`, `test_expired_and_tampered_candidate_tokens_rejected`, `test_token_for_other_interview_rejected` |
| 2 | **Invites never expire** unless the whole interview expires. | `candidates.py`, `models.py`, `config.py` | `invite_expires_at` (default `INVITE_TTL_DAYS=14`), set on create and regenerate, checked on redemption | `test_expired_invite_rejected` |
| 3 | **Client-spoofable rate limits.** With `TRUST_PROXY_HEADERS` on, the leftmost `X-Forwarded-For` is used, which the client sets. | `ratelimit.py` | Use the entry appended by our own proxy (`TRUSTED_PROXY_HOPS`, counted from the right) | `test_forwarded_for_uses_proxy_appended_address` |
| 4 | **Login brute force across IPs.** Only a per-IP limit exists. | `routers/auth.py` | Add a per-account failure limit | `test_login_limited_per_account_across_ips` |
| 5 | **`/api/metrics` is public.** | `main.py`, `config.py` | Require a `METRICS_TOKEN` bearer token. With no token set, it is refused outside development. | `test_metrics_requires_token` |
| 6 | **Comparison mixes blueprint versions silently.** | `routers/evaluations.py`, review UI | Return `rubric_version` per row and a `mixed_versions` warning; show the warning in the UI | `test_comparison_flags_mixed_rubric_versions` |
| 7 | **No retention or erasure.** Resumes, transcripts and proctoring events are kept forever. | new `services/privacy.py`, `routers/candidates.py`, worker | `DELETE /api/candidates/{id}/personal-data` (audited, PII-free tombstone) plus a retention job driven by `RETENTION_*_DAYS`. Document the data inventory. | `test_candidate_erasure_removes_pii_and_revokes_access`, `test_retention_purges_only_expired_records`, `test_erasure_is_org_scoped` |
| 8 | **"Request another interview" decision missing.** Only advance/hold/reject exist. | `schemas.py`, review UI | Add the `reinterview` decision. Override reason stays mandatory. | `test_review_decisions_and_override_audit` |

### P1: core workflow (not yet built)
- Jobs lack a description, seniority, required/optional skills, years of experience and difficulty. Interviews carry only title, role, company and criteria. NOT IMPLEMENTED.
- The blueprint editor covers question text and competency only. It can't edit concepts, rubric, difficulty, question or competency weights, or required coverage, and has no preview. PARTIAL.
- **Blueprint versioning:** the blueprint is locked once candidates start (409), but no new version is created. Lifecycle states `active`/`completed` don't exist. PARTIAL.
- **Resume pipeline:**
  - DOCX: NOT IMPLEMENTED
  - OCR: NOT IMPLEMENTED
  - background parsing jobs with progress and retry: NOT IMPLEMENTED (parsing runs in the request)
  - per-field confidence and source tracing: NOT IMPLEMENTED
  - phone, education and projects: NOT IMPLEMENTED
- **Candidate pipeline stages** (Uploaded → … → Advanced/Hold/Rejected): only PENDING/IN_PROGRESS/COMPLETED/EXPIRED plus a decision field. There's no search and no stage filters. PARTIAL.
- **Email invitations, reminders and delivery status:** NOT IMPLEMENTED. Links are copied by hand.
- **Organisation and user settings:** inviting teammates into an org isn't possible. NOT IMPLEMENTED.

### P2: interview intelligence, voice, evaluation
- **Resume-claim follow-ups:** only verified skills are used in phrasing. Follow-ups don't probe specific project claims. PARTIAL.
- **Adaptive branches:** repeat and clarify requests aren't handled explicitly. PARTIAL.
- **Explicit state machine** (Invited/Reconnecting/Speaking/Failed): states exist only partly, and transitions aren't centrally validated. PARTIAL.
- **Gnani:** request and response shapes are unverified, and there's no mock server contract test. BLOCKED, with the mock path NOT IMPLEMENTED.
- **Latency metrics** for STT, LLM, TTS and end-to-end: NOT IMPLEMENTED.
- **Evaluation benchmark framework** (dataset schema, agreement metrics): NOT IMPLEMENTED. The labelled data must come from humans, so that part is BLOCKED.

### P3: scale and operations
- **Per-provider quotas:** there's one global limiter. Groq and OpenRouter need independent concurrency, RPM and TPM limits. NOT IMPLEMENTED.
- **Circuit breaker:** per process. PARTIAL.
- **Request IDs and structured logs:** NOT IMPLEMENTED.
- **Error tracking and metrics export:** NOT IMPLEMENTED.
- **CI pipeline:** NOT IMPLEMENTED.
- **Dockerfile:** runs as root, no worker entry, no graceful-shutdown settings. PARTIAL.
- **Soak and chaos tests** (process kill, Redis down, provider 429 under load) and a separate client/server load run: NOT IMPLEMENTED or BLOCKED by hardware.

### P4: UX
- **Missing pieces:** global navigation, toasts, confirm dialogs, empty and error states, settings page, accessible voice state indicator (`Listening → Transcribing → Thinking → Speaking`). PARTIAL.

## 3. Ten highest-priority issues
1. Candidate session revocation and interview scoping (#1). P0.
2. Invite expiry (#2). P0.
3. Spoofable proxy IP in rate limits (#3). P0.
4. Per-account login limiting (#4). P0.
5. Retention and erasure controls plus data inventory (#7). P0.
6. Metrics endpoint authentication (#5). P0.
7. Rubric-version-safe comparison and `reinterview` decision (#6, #8). P0.
8. CI pipeline running backend tests, type check, lint, build and migrations on every PR. P0 release gate.
9. Background resume-parsing jobs with progress, retry and DOCX support. P1.
10. Per-provider LLM quota tracking (concurrency, RPM, TPM), so the fallback provider has its own budget. P3, but it blocks honest capacity claims.

## 4. Sequence and acceptance criteria
| Phase | Scope | Done when |
|---|---|---|
| 1. P0 security and privacy | Items 1–8 above | Each named test passes; the full suite passes; migration round-trips on a clean DB and upgrades the dev DB without data loss |
| 2. Recruiter workflow | Job fields, blueprint editor and versioning, background parsing with DOCX/OCR, pipeline stages, email outbox with a dev mailer | API tests for each transition; a browser e2e run of job → blueprint → upload → correct → invite |
| 3. Interview intelligence | Claim-probing follow-ups from verified profiles, repeat and clarify intents, validated state transitions | Interview-flow tests for each branch; identical core questions across two candidates |
| 4. Voice | Gnani adapter against the official docs plus a mock server contract test, latency metrics, UI states | Contract test passes against the mock. Real-provider check is BLOCKED until a key is provided. |
| 5. Evaluation | Benchmark dataset schema and metrics runner, override audit UI | The runner computes agreement metrics on a synthetic fixture, marked as such. Real benchmark PENDING. |
| 6. Scale and ops | Per-provider quotas, request IDs and JSON logs, CI, hardened Dockerfile, soak and chaos scripts | Tests for quota isolation; CI green; documented soak run |
| 7. UX | Navigation, toasts, dialogs, states, settings | `tsc`, `eslint`, `next build` clean; browser walkthrough |

## 5. External dependencies and blockers
- Rotation of the Groq and OpenRouter keys. Owner action; not claimed as done.
- Gnani API key and access to the official API docs, needed for live voice verification.
- An SMTP or email provider account. Without one, the dev mailer (a local outbox) is the only delivery path.
- 30–50 human-reviewed transcripts for the evaluation benchmark.
- Paid LLM, STT and TTS quotas, plus separate client and server machines, for any capacity claim beyond connected sessions.
- A legal assessment before any DPDP or GDPR compliance claim.

## 6. Progress log
Updated as each phase lands. Each entry gives the command and its result.

### 2026-12-20: Phase 1 (P0 security and privacy)
Commits `95dc95c` (backend), `b760a77` (frontend), `7825263` (CI).

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Revocable, interview-scoped candidate sessions (`iv`, `ep`, `jti` claims; epoch check on REST and WS; live socket closed with 4401) | **VERIFIED** | `test_regenerated_invite_revokes_old_link_and_sessions`, `test_token_for_other_interview_rejected`, `test_expired_tampered_and_wrong_type_candidate_tokens_rejected`, `test_every_candidate_route_rejects_other_candidates_token` |
| 2 | Invite expiry (`INVITE_TTL_DAYS`, 410 on redemption; migration backfills open invites with 14 days) | **VERIFIED** | `test_expired_invite_rejected` |
| 3 | `X-Forwarded-For` read from the right (`TRUSTED_PROXY_HOPS`) | **VERIFIED** | `test_forwarded_for_uses_proxy_appended_address` |
| 4 | Per-account login lock across IPs (also applies to unknown emails, so no account enumeration) | **VERIFIED** | `test_login_limited_per_account_across_ips` |
| 5 | `/api/metrics` requires `METRICS_TOKEN`; returns 404 outside dev/test when unset | **VERIFIED** | `test_metrics_requires_token` |
| 6 | Comparison flags mixed rubric versions; sorted alphabetically, not ranked | **VERIFIED** (API); IMPLEMENTED (UI warning, not shown in browser because the dev data has one version) | `test_comparison_flags_mixed_rubric_versions` |
| 7 | Erasure endpoint (admin, org-scoped, audited without PII) and retention job | **VERIFIED** | `test_candidate_erasure_removes_pii_and_revokes_access`, `test_erasure_requires_admin`, `test_retention_purges_only_expired_records`; dry run against the dev DB: 0 records due |
| 8 | `reinterview` decision; reason mandatory; override and AI recommendation audited | **VERIFIED** (API); button seen in browser | `test_review_decisions_and_override_audit` |
| — | Two-organisation isolation matrix, 11 reads and 9 writes | **VERIFIED** | `test_full_tenant_isolation_matrix` |
| — | CI workflow | **IMPLEMENTED, never run**: the repository has no git remote | `.github/workflows/ci.yml` |

Checks:
- **Mutation check:** disabling the session check and reverting the proxy-IP fix made 4 of the new tests fail; restored, all pass.
- **Results:**
  - `venv/bin/pytest -q`: 43 passed
  - `alembic check`: clean
  - migration downgrade then upgrade of `010664ddd3cf`, re-run as a no-op: OK
  - frontend `tsc`, `eslint`, `next build`: clean
- **Dev DB:** backed up to `~/recsol-backups/recsol-pre-p0-202612201023.dump`, then upgraded. 3 candidates and 13 messages before and after.

**Behaviour change on deploy:** candidate session tokens issued before this release lack the new claims and are rejected. Candidates just reopen their invite link, which issues a new token. Invite links themselves keep working.

**Not done in Phase 1:**
- Postgres row-level security: evaluated, not enabled. Every query already filters by org and is covered by the isolation matrix. RLS would need a per-request `SET app.org_id` on pooled connections, which interacts with PgBouncer transaction mode. Revisit together with PgBouncer.
- Recruiter refresh-token revocation.
- Moving recruiter tokens out of `localStorage`.

## Phase 2 results: assessment definition, candidate pipeline, invitations

Migration `2b5ce18a2c45` adds:
- tables `blueprint_versions`, `resume_uploads` and `email_messages`;
- interview job fields;
- candidate `stage`, `blueprint_version_id`, `resume_profile`, `invited_at` and `scheduled_for`.

The migration backfills:
- version 1 for every approved interview;
- `active` status where a candidate has started;
- pinning for started candidates;
- each candidate's stage, derived from their status, evaluation and latest decision.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Job fields: description, seniority, required and optional skills, minimum years, difficulty, expectations. They feed AI blueprint generation. | **VERIFIED** | `test_job_fields_persist_and_validate`; created through the UI in the browser |
| 2 | Blueprint editor (UI): competencies with weights and descriptions; per question difficulty, weight, time limit, expected concepts, strong-answer description, rubric and follow-ups, with reordering; required coverage | **VERIFIED** (API); UI exercised in the browser (description saved and shown in the preview) | `test_blueprint_editor_fields_preview_and_validation` |
| 3 | Preview before approval: per-competency coverage and time, over-budget warnings, validation errors | **VERIFIED** | Same test; Preview tab checked in the browser |
| 4 | Lifecycle `draft → approved → active → completed`. Unapproved or closed assessments accept no candidates. | **VERIFIED** | `test_versions_pin_candidates_and_lifecycle` |
| 5 | Immutable versions. Edits after approval become the next draft; candidates are pinned to their version for questions, evaluation weights and rubric ID; comparison warns on mixed versions. | **VERIFIED** | `test_versions_pin_candidates_and_lifecycle`; updated `test_blueprint_rules` (the old 409 lock was replaced by versioning). A mutation that ignores the pin fails the test. |
| 6 | Background resume pipeline. Files are checked synchronously, then parsed by `jobs_worker` with bounded queues (503 when full), atomic claims, 3 attempts with backoff, and a recovery sweep. Progress is shown per batch. | **VERIFIED** (tests and a live worker in the browser) | `test_background_upload_pdf_docx_duplicates_and_progress`, `test_failed_upload_reason_retry_and_recovery` |
| 7 | DOCX (stdlib, zip-bomb guarded) and OCR for scanned PDFs (Tesseract) | **VERIFIED** | `test_scanned_pdf_is_read_with_ocr` (skipped when Tesseract is absent); a scanned PDF uploaded in the browser was parsed by the real worker with Groq |
| 8 | Duplicate detection by email or file hash; failure reasons; retry | **VERIFIED** | Same tests |
| 9 | Profile with per-field confidence and source snippets, skills traced to text, projects, flags; resume text preview; editable | **VERIFIED** (API); seen in the browser | `test_background_upload…`. Confidence is a heuristic, not measured accuracy. |
| 10 | Pipeline stages with validated transitions. Recruiter actions get 409 on invalid moves; system events never break an interview. Decisions map to Advanced, Hold or Rejected. | **VERIFIED** | `test_pipeline_transitions_are_validated`, `test_decisions_move_pipeline` |
| 11 | Search, stage and batch filters, pagination with `X-Total-Count` | **VERIFIED** | `test_search_filters_and_total` |
| 12 | Invitations by email, individually or in bulk: personal link, expiry, optional schedule, reminders, safe resend (60 s cooldown, a new link revokes the old), visible status and failures | **VERIFIED** with the file backend and stubbed SMTP; **NOT VERIFIED against a real SMTP relay** | `test_invitation_email_flow`, `test_bulk_invite_skips_unreviewed_and_emailless`, `test_smtp_failures_retry_then_fail_and_success_is_accepted`; the browser showed "Saved to local dev outbox (not sent)" and the cooldown refusal |
| 13 | Completion notice to the recruiter, once, never affecting the interview | **VERIFIED** | `test_completion_notifies_recruiter_once` |
| 14 | Production refuses non-SMTP email and a localhost `APP_BASE_URL` | **VERIFIED** | `test_runtime_refuses_weak_secret_and_mock_llm_in_production` |
| 15 | Erasure and retention cover uploads, emails and parsed profiles | **VERIFIED** | `test_erasure_also_clears_uploads_and_emails`, `test_retention_purges_only_expired_records` |
| — | Tenant isolation for all 11 new endpoints | **VERIFIED** | `test_phase2_endpoints_are_tenant_isolated` |

Checks:
- **Results:**
  - `pytest`: 58 passed
  - `alembic check`: clean
  - the migration down and up on `recsol_test`: OK
  - frontend `tsc`, `eslint`, `next build`: clean
- **Mutation check:** ignoring the version pin, skipping the review-before-invite rule and keeping the secret link each made a test fail.
- **Dev DB:** backed up to `~/recsol-backups/recsol-pre-phase2-202612201102.dump`, then upgraded. 3 candidates, 13 messages, 1 evaluation and 1 review before and after. "Backend Engineer E2E" became `active` v1 with its completed candidate pinned and at stage `advanced`.

**Behaviour changes:**
- Uploads now return `queued` per file, and candidates appear when the worker finishes. **The `jobs_worker` process must run.**
- Uploaded candidates start in "Needs review" and cannot be invited until reviewed.
- Editing a blueprint after candidates have started no longer returns 409; it creates a draft of the next version.

**Not done:**
- Bounce and delivery webhooks.
- Automatic reminder scheduling.
- Calendar integration for scheduled interviews.
- Object storage for upload files.

## Phase 3 results: interview intelligence

Migration `60b26bd1f468` adds:
- conversation states `invited`, `active`, `speaking`, `reconnecting` and `failed`;
- per-conversation repeat/clarify counts, claim-probe tracking and a 50-entry state log;
- `evaluation_evidence.attempts`.

Backfill: conversations paused by a disconnect (no proctoring reason) become `reconnecting`; invited conversations become `invited`.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Blueprint decides competency, order, difficulty and progression; core questions spoken verbatim with a fixed lead-in | **VERIFIED** | `test_core_questions_identical_across_candidates` (a strong and a weak candidate receive byte-identical core questions); live Groq run |
| 2 | Controlled adaptation: strong → deeper or claim probe, partial → clarification, ambiguous → clarify, weak / "I don't know" → next core question | **VERIFIED** | `test_policy_branches`; live Groq run produced repeat, clarify, next |
| 3 | Follow-ups bounded per question and only when time remains for every remaining core question | **VERIFIED** | `test_policy_branches`; removing the reserve fails the test |
| 4 | Repeat and clarify requests: not counted as answers, excluded from evaluation evidence, max 2 per question | **VERIFIED** | `test_repeat_and_clarify_do_not_count_as_answers`, `test_evaluator_never_sees_resume_and_ignores_requests` |
| 5 | Resume-claim probes from HR-verified profiles only; one claim at a time to the model; claims that look like instructions are dropped; generated questions validated with fixed fallback wording; judging acknowledgements removed | **VERIFIED** | `test_claim_probe_investigates_verified_claims_once`, `test_unverified_profile_is_never_probed`, `test_claims_are_extracted_and_injection_is_dropped` |
| 6 | Evaluator never receives the resume; claim-based questions labelled as unverified | **VERIFIED** | `test_evaluator_never_sees_resume_and_ignores_requests` |
| 7 | Attempts tracked independently of quality; weak answers are attempts; never-asked stays `not_assessed`; answered-but-unverifiable is `attempted_unscored` (no invented score) | **VERIFIED** | `test_dont_know_is_an_attempt_and_scored_not_skipped`, updated `test_fabricated_quotes_are_rejected`; review page shows answer counts (browser) |
| 8 | Explicit state machine with validated transitions and a persisted state log | **VERIFIED** | `test_state_machine_rules`, `test_lifecycle_states_through_api`, `test_websocket_speaking_done_and_reconnect_state` |
| 9 | Recovery: a turn interrupted after the answer was saved is completed on reconnect, exactly once | **VERIFIED** | `test_recovers_turn_interrupted_after_answer_was_saved` |
| 10 | `failed` is terminal for start/answer/end | **VERIFIED** | `test_failed_interview_is_terminal` |

Checks:
- **Results:**
  - `pytest`: 72 passed
  - migration down and up on `recsol_test` and `alembic check`: clean
  - frontend `tsc`, `eslint`, `next build`: clean
- **Mutation check:** four mutations each made a test fail:
  - rephrasing core questions with the LLM;
  - removing the time reserve;
  - disabling the injection filter;
  - counting repeat requests as evidence.
- **Live run** with Groq on a synthetic QA candidate: repeat, clarification follow-up, "I don't know" moving on, verbatim next question, evaluation with attempts and `not_assessed`. It exposed the model praising answers ("That's a solid foundation."), which is now stripped and tested.
- **Dev DB:** backed up to `~/recsol-backups/recsol-pre-phase3-202612201417.dump`, then upgraded. 4 candidates, 13 messages, 1 evaluation and 1 email before and after.

**Behaviour changes:**
- Core questions are no longer reworded by the LLM. This makes them consistent and saves one LLM call per turn.
- The WebSocket `state` field now reports `speaking`, `reconnecting` and the other new states. Existing clients treat unknown states as listening.
- Evidence rows carry `attempts` and may have status `attempted_unscored`.

## Phase 4 results: voice

**Contract source:** Gnani's official docs (docs.gnani.ai, read 2026-12-20).

| Item | Detail |
|---|---|
| Base URL | `https://api.vachana.ai` |
| Auth | `X-API-Key-ID` header |
| STT | `POST /stt/v3`, multipart (`audio_file`, `language_code`, `model`, `format`) |
| STT input | WAV, MP3, OGG, FLAC, AAC or M4A; at most 30 s per request |
| STT response | JSON `{success, request_id, transcript, …}` |
| TTS | `POST /api/v1/tts/inference`, JSON (`text` ≤ 2048, `model`, `voice`, `language`, `audio_config`) |
| TTS response | raw audio bytes |
| Errors | `{success:false, error:{type,message}}`; 429 `{detail:{error_code:"RATE_LIMITED"}}`; 504 `UPSTREAM_TIMEOUT` |
| Rate limit | one active request at a time in the docs' example; actual limit by plan |
| Streaming | realtime WebSocket STT and SSE TTS exist; this build doesn't use them |

**Key:** none available.
- `backend/.env` has `GNANI_API_KEY` empty.
- The Alaap project's code and env files are no longer on this machine, and its key does not appear in any saved session log.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | STT and TTS adapters rewritten to the documented endpoints, auth, request and response shapes; old guessed URLs removed | **IMPLEMENTED**, verified against the fake only | `test_stt_request_matches_documented_contract`, `test_tts_request_matches_documented_contract` (`tests/fake_gnani.py` checks requests the way the docs describe) |
| 2 | Live Gnani calls | **BLOCKED** | No API key |
| 3 | Answers over 30 s split into ≤28 s chunks and joined in order; answers over 10 min rejected | **VERIFIED** (against the fake) | `test_long_answers_are_split_under_the_30s_limit_and_joined_in_order`, `test_split_wav_rejects_unsupported_audio` |
| 4 | Bounded retries: one retry on 429/5xx or transport error; 401/403/400 not retried; per-deployment concurrency limit with queue timeout | **VERIFIED** (against the fake) | `test_stt_errors_never_become_text` |
| 5 | STT failure, an empty transcript, or malformed audio is never stored or scored as an answer. The candidate gets a message and a text fallback; the same question stays open | **VERIFIED** | `test_stt_failure_offers_text_and_stores_nothing`, `test_voice_unavailable_without_key` |
| 6 | TTS failure falls back to the browser's voice; question text is always shown | **VERIFIED** (server side) | `test_tts_request_matches_documented_contract`, `test_voice_unavailable_without_key` |
| 7 | Latency recorded per turn for STT, LLM, TTS and end to end (`turn_metrics`, no transcript text), with p50/p95 in `/api/metrics` | **VERIFIED** with the fake and the mock LLM | `test_voice_turn_records_stt_llm_tts_and_end_to_end_latency` |
| 8 | Browser converts recordings to 16 kHz mono WAV | **VERIFIED** in Chromium | A 2 s WebM/Opus 48 kHz stereo recording became 16 kHz mono with the same duration and signal |
| 9 | Clear states: Listening → Transcribing → Thinking → Speaking → Waiting (`aria-live`); recording indicator | **IMPLEMENTED** | Server sends `status: transcribing` then `processing` (test checks the order). Not seen live: the browser pane blocks the camera this QA interview requires |
| 10 | Microphone permission messages (blocked, missing, unsupported) with automatic switch to text input | **PARTIALLY VERIFIED** | Blocked-microphone message seen in the browser pane. Recording with a real microphone not tested |
| 11 | Speaker and microphone check before the interview; repeat question replayed locally (doesn't count as a request); Speak interrupts the interviewer; 5-minute recording cap | **IMPLEMENTED** | Sound check seen in the browser; the rest needs a real microphone |
| 12 | Network recovery: an answer recorded while disconnected is sent after reconnect, with the same turn id (no duplicate) | **IMPLEMENTED** | Existing reconnect and idempotency tests cover the server side |

**Checks:**
- **Results:**
  - `pytest`: 80 passed (3 consecutive runs)
  - migration `df4f75a84307` down and up on `recsol_test` and `alembic check`: clean
  - frontend `tsc`, `eslint`, `next build`: clean
- **Mutation check:** two mutations, each caught by the tests:
  - turning an STT error into answer text;
  - raising the chunk size above Gnani's 30 s limit.
- **Dev DB:** backed up to `~/recsol-backups/recsol-pre-phase4-202612201454.dump`, then upgraded. 4 candidates, 23 messages and 2 evaluations before and after.
- **Synthetic QA candidate added for the browser check:** "Dev Voice QA (synthetic)".

**To verify live:**
1. Put the key in `backend/.env` as `GNANI_API_KEY`.
2. Set `GNANI_STT_CONCURRENCY` and `GNANI_TTS_CONCURRENCY` to your plan's limits.
3. Run one interview with a real microphone in Chrome and Safari.
4. Read `turn_latency_ms_24h` from `/api/metrics`.

## Phase 5 results: evaluation and hiring intelligence

Migration `7a99a751a552` adds:
- per-quote evidence sources and the rubric criteria applied (`evaluation_evidence`);
- the blueprint version used and integrity flags (`evaluations`);
- an `assessment_overrides` table.

Backfill: existing evaluations get their candidate's pinned version. Evaluator prompt version is now 2.1.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Every assessed competency stores score, status, verified quotes with their source (message, sequence number, question answered), confidence, explanation and the approved rubric criteria | **VERIFIED** | `test_quotes_keep_their_source_and_rubric_is_attached`, `test_evaluation_records_sources_version_and_flags_injection`; live Groq evaluation of a QA candidate on the dev DB |
| 2 | Missing evidence never becomes 0 or 1: `score NULL` + `not_assessed`; unverifiable answers `attempted_unscored`; overall from assessed weight only, flagged as partial when coverage < 100% | **VERIFIED** | Phase 3 tests plus `assessment_complete` in the API; review page shows "Partial score: covers 35%" |
| 3 | Evaluator separate from the interviewer: own prompt, never gets the resume, transcript in `<transcript>` delimiters; text addressed to the evaluator is never evidence and flags the evaluation | **VERIFIED** (deterministic rules) | `test_instructions_in_answers_are_never_evidence`, `test_evaluation_records_sources_version_and_flags_injection`, `test_evaluator_never_sees_resume_and_ignores_requests`. Whether the model itself resists a reworded attempt is not measured |
| 4 | Recruiter overrides per competency and of the overall recommendation: reason required, audited with before/after, AI rows unchanged, adjusted score recomputed with the approved weights; a never-asked competency cannot be scored; an answered-but-unscored one can be scored by a human | **VERIFIED** | `test_overrides_are_reasoned_audited_and_never_touch_ai_rows`, `test_attempted_unscored_can_be_scored_by_a_human`; override made in the browser, then audit row and unchanged AI score checked in the DB |
| 5 | Review page tabs: assessment (evidence with sources, rubric, confidence, unassessed list, overrides), transcript, question history, profile and resume (marked not evidence), integrity timeline; notes and final decision (advance, hold, reject, request another interview) | **VERIFIED** in the browser | All tabs exercised on the dev QA candidate |
| 6 | Integrity timeline: proctoring events and interview state changes in time order, org-scoped | **VERIFIED** | `test_integrity_timeline_merges_events_and_states` |
| 7 | Comparison on the same competencies with coverage, verified-quote count, confidence, strengths (≥4 with evidence), missing evidence, recruiter adjustments; alphabetical, no ranking; warns on partial coverage and on different blueprint versions (by pinned version id, falling back to rubric label for older rows) | **VERIFIED** | `test_comparison_aligns_evidence_and_warns_on_blueprint_versions`, existing `test_comparison_flags_mixed_rubric_versions`; browser |
| 8 | "Request another interview" creates a new attempt | **NOT IMPLEMENTED** | Records the decision and moves the candidate to *hold* only |
| 9 | Agreement of AI scores with human reviewers | **NOT MEASURED** | No human-scored set exists |

**Checks:**
- **Results:**
  - `pytest`: 87 passed
  - migration down and up on `recsol_test` and `alembic check`: clean
  - frontend `tsc`, `eslint`, `next build`: clean
- **Mutation check:** both mutations were caught by 3 tests:
  - accepting quotes addressed to the evaluator;
  - allowing a score on a never-asked competency.
- **Dev DB:**
  - Backed up to `~/recsol-backups/recsol-pre-phase5-202612201507.dump`, then upgraded. Counts before and after: 5 candidates, 23 messages, 2 evaluations, 1 review.
  - Cara Diaz (synthetic QA) was re-evaluated live with Groq (version 2) and given one QA override (communication 3 → 4, audited).

## Phase 6 results: evaluation validation benchmark

**Benchmark status: PENDING.** There are no human-reviewed transcripts, so no evaluator accuracy figures exist and none are claimed. No labelled data was created.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Dataset format: transcript, approved blueprint, per-reviewer scores, evidence, confidence, anonymised reviewer IDs, adjudicated reference with confidence, recorded disagreements, consent basis, bias slices | **IMPLEMENTED** and tested | `benchmark/schema.py`; `test_schema_rejects_bad_items` (identifiable reviewer, score on not_assessed, unknown competency, real interview without consent, incomplete reference) |
| 2 | Validator with errors and warnings (evidence not in transcript, unrecorded disagreement, missing reference confidence, fewer than 2 reviewers) | **VERIFIED** | `test_loader_reports_errors_and_warnings`; CLI run on the empty dataset and on an exported draft |
| 3 | Runner uses the production evaluator (`evaluate_transcript`, extracted from the DB-bound engine) with repeated runs; JSON and Markdown report with git commit, model and prompt version | **VERIFIED** | Pipeline tests; CLI run on the empty dataset printed PENDING with no metrics |
| 4 | Metrics: human–AI agreement (QWK, exact, ±1, MAE), inter-reviewer agreement, quote verification and human-evidence overlap, not-assessed accuracy with false scores, repeatability with status flips, per-competency error, per-slice signed error with group-size guard | **VERIFIED** on code-built test fixtures | `test_qwk_matches_its_definition` (checked against the closed-form definition), `test_metrics_computed_through_the_production_evaluator`, `test_false_scores_and_bias_gap`, `test_repeatability_counts_status_flips` |
| 5 | Claims gated by sample size: `pending` (0), `insufficient` (under 30), `measured` (30 or more); synthetic items never count | **VERIFIED** | `test_status_thresholds_block_premature_claims`, `test_synthetic_items_never_count`, `test_empty_dataset_reports_pending_and_no_metrics` |
| 6 | Anonymised, unlabelled export of completed interviews (no AI scores, consent basis required) | **VERIFIED** | `test_anonymise`, `test_export_produces_unlabelled_anonymised_drafts`; exported the dev QA interview (no names or emails in the output, file deleted afterwards) |
| 7 | 30–50 human-reviewed transcripts and measured results | **BLOCKED** | Needs consented interviews and at least 2 human reviewers each |

**Checks:**
- `pytest`: 98 passed.
- The Phase 6 tests were run 8 times in a row, after fixing a nondeterministic name-replacement order found by repeated runs.
- Benchmark data, drafts and results are git-ignored because they contain transcripts.
- Protocol: `docs/EVALUATION_BENCHMARK.md`.

## Phase 7 results: proctoring and interview integrity

One policy module (`backend/app/services/proctoring.py`) now decides what pauses the interview, what the browser watches, whether copy/paste is blocked in the page, and what the consent screen discloses. Server, client and consent text can no longer disagree.

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Modes Strict / Standard / Off with explicit per-mode policy (required signals, monitored signals, in-page blocking) | **VERIFIED** | `test_policy_per_mode_and_accommodation`; policy returned in both entry endpoints (`test_entry_returns_policy_with_accommodation`) |
| 2 | Candidate accommodations: remove device requirements and in-page copy/paste blocking; events still logged | **VERIFIED** | Same tests; browser run on the dev QA candidate (Standard + accommodation): copy and paste not blocked, both logged |
| 3 | Fullscreen, visibility and focus changes, camera end and mute, screen-share end, with recovery events (`tab_visible`, `fullscreen_restored`, `camera_restored`, `screen_share_restored`) | **IMPLEMENTED**; recovery types accepted server-side **VERIFIED** | `test_recovery_events_are_accepted_and_deduplicated`. Browser-side listeners were not exercised on a real camera or screen share (the pane has no camera) |
| 4 | Event deduplication: 3 s per type in the client, 5 s per type on the server, plus 60 per minute per candidate | **VERIFIED** (server) | Duplicate returns `deduplicated`; unknown type returns 400 |
| 5 | Signal-loss pause and recovery: a required signal pauses the interview and restoring it resumes; paused and reconnecting time no longer counts against the time budget (capped at 10 min in total) | **VERIFIED** | `test_paused_time_does_not_count_against_the_budget`, `test_excluded_pause_time_is_capped`; migration `075ac8d94ab3` (`conversations.paused_seconds`) |
| 6 | Explain what happened, without blame: the pause banner names the device, says answers are saved, the clock is stopped and it is not treated as misconduct | **IMPLEMENTED** | Copy in `interview-room.tsx` (`role="alert"`). Not seen live, because the pause needs a camera |
| 7 | Disclosure of what is accessed, sent, not recorded and cannot be detected, generated from the policy | **VERIFIED** | Browser: consent screen for the accommodated candidate shows "The camera is not used" and the Alt+Tab limitation |
| 8 | Events never reach the evaluator and are never labelled cheating | **VERIFIED** | `test_integrity_events_never_reach_the_evaluator` (marker event absent from every LLM prompt); recruiter timeline says "never part of the score or proof of misconduct" |
| 9 | Recording indicators | **VERIFIED** (reviewed) | The only red dot shows while the microphone is capturing an answer, which is accurate. The camera badge says "not recorded", which is also accurate: video stays local |

**Checks:**
- `pytest`: 104 passed.
- Mutation check: removing the pause-time accounting on resume, and blocking copy/paste in Standard mode, each failed a Phase 7 test.
- Migration round trip clean (downgrade, upgrade, `alembic check`).
- Dev DB backed up to `~/recsol-backups/recsol-pre-phase7-202612201554.dump` before migrating. Row counts were unchanged (5 candidates, 23 messages, 3 evaluations).
- On the dev DB, the synthetic "Dev Voice QA (synthetic)" candidate was given an accommodation for the browser run.

### 2026-12-20: Gnani live verification

**VERIFIED** live. With a real key, Gnani TTS and STT were each called directly (about 1 s and 0.8 s; the transcript matched exactly). A scripted interview then ran over the real WebSocket against the running server: Gnani TTS produced spoken answers, the server transcribed them with Gnani STT, the LLM planned replies, and Gnani TTS voiced them, about 3 s per turn. The evaluation worker returned `INSUFFICIENT_DATA`, which is correct for a 3-answer interview. No human microphone was used: the browser pane blocks it.
