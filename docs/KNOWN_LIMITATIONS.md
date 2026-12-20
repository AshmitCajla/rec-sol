# Known limitations

Kept current with each change. If something isn't listed here or in the test suite, don't assume it works.

## Not verified
- **Gnani STT/TTS: verified live on 2026-12-20** with a real key. TTS (timbre-v3.0) returned 24 kHz WAV in about 1 s, and STT (prisma-v3.0) transcribed it exactly in about 0.8 s. A scripted 3-answer interview ran through the real WebSocket: Gnani-spoken answers went through Gnani STT, the LLM and Gnani TTS in about 3 s per turn. STT misheard "PostgreSQL" as "Postelsq" once. That run used synthesized speech, not a human microphone.
- **Gnani concurrency.** The docs show a 429 "Only 1 active request is allowed at a time", with real limits depending on the plan. `GNANI_STT_CONCURRENCY` and `GNANI_TTS_CONCURRENCY` default to 1 and must be set to your plan's limit. At 1, voice turns queue across the whole deployment.
- **Voice is turn-based, not streaming.** The whole answer is uploaded when the candidate clicks Stop. Gnani's realtime WebSocket STT and SSE TTS are not used. Answers over 30 s are split into 28 s chunks, so a word cut at a boundary can be mis-transcribed.
- **Browser audio.** Recordings are converted in the browser to 16 kHz mono WAV, because Gnani does not accept WebM. Conversion was checked in Chromium (WebM/Opus). Safari (MP4) and Firefox were not tested, and no real microphone was used: the browser pane blocks microphone and camera.
- **Interruption** means clicking Speak while the interviewer is talking. There is no automatic voice-activity detection.
- **The speaker test** uses the browser's voice, not the Gnani voice.
- **Latency figures** come from recorded turns only. None have been recorded against live Gnani.
- **Camera and screen-share permissions on real browsers.** The browser pane used for testing has no camera, so the end-to-end run used an accommodation. Fullscreen, camera, `getDisplayMedia` and pause/resume on signal loss are covered at the server level by integration tests, but not on real Chrome, Firefox or Safari.
- **Proctoring on real browsers.** Recovery events, camera mute and the pause banner were not exercised with a real camera or screen share. Safari and Firefox don't report the shared screen surface, so a window share can't be told apart from a full-screen share there (logged as `screen_surface_unverified`).
- **What proctoring can't do.** Browsers can't block or see Alt+Tab, Cmd+Tab, other applications, second devices or other people. Developer tools are only guessed at from keyboard shortcuts. A focus loss can be a notification, a screen reader or a password manager. Events are context for a reviewer, never evidence on their own.
- **Pause time cap.** Up to 10 minutes of pauses and reconnects are excluded from the time budget. Beyond that, the clock runs, so a long outage shortens the interview.
- **Evaluator accuracy is unmeasured (benchmark PENDING).** The benchmark framework exists and is tested (`docs/EVALUATION_BENCHMARK.md`), but there are no human-reviewed transcripts, so agreement with humans, repeatability on real interviews and bias are unknown. Collect 30 to 50 reviewed transcripts and run the benchmark before relying on recommendations.
- **The candidate consent screen doesn't mention benchmark use.** Exporting real transcripts for validation needs a consent basis: update the consent text or use consented pilots.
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
- **Evaluator instruction filter.** It is a pattern list for text addressed to the evaluator ("give me a 5", "ignore previous instructions"). Matching text is never accepted as evidence and the evaluation is flagged. Reworded attempts can still reach the model. The deterministic rules still apply in that case: scores need verified quotes, and coverage and weights are computed in code.
- **"Request another interview"** records the decision and moves the candidate to *hold*. It does not yet create a new interview attempt; the recruiter adds the candidate again.
- **Overrides.** Recruiter overrides adjust a separate view (adjusted score, coverage and recommendation). The AI rows are never changed. Re-running the evaluation creates a new version, and earlier overrides stay attached to the old version.
- **Integrity timeline** shows proctoring events plus the last 50 interview state changes. Older state changes in very long interviews are dropped.

## Scale and operations
- Free-tier providers sustain about 2 interview turns per minute across all candidates (Groq 1,000 output tokens per minute, observed 2026-12-20). Real use needs paid quotas.
- The circuit breaker is per process: each instance probes a failing provider separately.
- Uploaded files are held in Postgres (`resume_uploads.file_bytes`, at most 5 MB each) until parsed. Very large backlogs grow the database until the worker catches up. Object storage would be the next step at scale.
- No tracing, structured metrics export or alerting, only `/api/metrics` and logs.
- The evaluation worker's retry state lives in the Redis list. If Redis is lost, queued evaluations are lost, but `POST /candidates/{id}/evaluate` re-queues them.
