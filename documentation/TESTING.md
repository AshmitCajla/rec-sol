# Testing

## Backend (pytest, real Postgres and Redis)

```bash
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://USER:PASS@localhost:5432/recsol_test
export TEST_REDIS_URL=redis://localhost:6379/15
venv/bin/pytest -q
```

Result on 2026-12-20: **169 passed** (after the dependency upgrade to FastAPI 0.168 / Starlette 1.11, PyJWT and bcrypt 5). Main suites:

| File | Covers |
|---|---|
| `test_conversation.py` | Withdrawal phrases (and non-withdrawals such as "I don't know"), mid-interview withdrawal, reconnect never restarts, one confirmation for ambiguous stops, repeat/clarify/process questions/injection/thinking, breaks, withdrawal during speech, evaluation of early-ended interviews, verbal consent (question, repeat, unclear, yes), refusal without pressure, consent withdrawal deletes media and skips evaluation. |
| `test_voice_streaming.py` | Realtime STT stream adapter (fake WebSocket speaking the gnani-vachana protocol), stream errors never become text, TTS SSE chunks, circuit breaker, hands-free PCM utterances over the interview WebSocket (REST and stream), short noise rejected, spoken withdrawal. |
| `test_recordings.py` | Encrypted storage, signed playback with Range, tenant scoping, forged/expired tokens, no capture before consent, magic bytes, gaps → partial, erasure, 7-day expiry, 10-day cap, abandoned/orphan cleanup, consent withdrawal, final flush per policy. |
| `test_auth_team.py` | httpOnly refresh cookie + CSRF header, logout and logout-everywhere revocation, team invitations, RBAC, last-admin guard, dashboard metrics, org-wide candidate search with tenant isolation. |
| Earlier suites | Interview flow, idempotent turns, reconnects, proctoring pauses, provider saturation, Gnani REST contract, evaluation evidence, security config. |

Migrations: `alembic upgrade head`, `alembic downgrade base`, `alembic upgrade head`, `alembic check` (CI runs these).

## Frontend

```bash
cd frontend
npx tsc --noEmit && npx eslint src && npx next build
```

## Real-browser flow (Playwright, Chromium)

Start Postgres, Redis, the API (`uvicorn app.main:app --port 8000`, development environment with a
`MEDIA_ENCRYPTION_KEY`) and the built frontend (`npx next start -p 3000`), then:

```bash
cd frontend
node e2e/interview-flow.mjs /tmp/shots                                   # default: recording deleted on early exit
RECORDING_ON_WITHDRAWAL=retain node e2e/interview-flow.mjs /tmp/shots    # with the API started with the same setting
```

It registers a recruiter (checks no token in localStorage and that a reload keeps the session), creates a job, and as
the candidate: reads the consent disclosure, asks a question (not consent), checks nothing is recorded, agrees, turns on
the fake camera, starts (REC badge appears), answers, asks for a repeat, says "I want to stop", and checks the end
screen, transcript, stage and recording. As the recruiter it plays the recording through a signed URL and clicks a
transcript line to seek. Results on 2026-12-20: 19/19 (delete) and 23/23 (retain) checks passed.

**These runs use Chromium's fake media devices and typed answers.** They are not real-hardware or real-speech tests.
The registration endpoint is rate limited (5 per 5 minutes per IP); clear Redis between repeated runs.

## Candidate edge cases (Playwright, Chromium)

```bash
cd frontend
E2E_BACKEND_DIR=$PWD/../backend API_URL=http://localhost:8000 WEB_URL=http://localhost:3000 node e2e/candidate-edges.mjs /tmp/shots
```

Declining consent (nothing recorded, recruiter sees it, the link cannot restart), an expired invite (aged in the LOCAL
database only, because no recruiter action sets a past expiry), a closed campaign, a deadline that passes, and a
blocked camera (simulated `NotAllowedError`, the error every browser raises when the candidate clicks "Block"). Result on
2026-12-20: 14/14. Synthetic `example.com` candidates only.

## Responsive layout

```bash
E2E_EMAIL=... E2E_PASSWORD=... WEB_URL=http://localhost:3000 node e2e/responsive.mjs /tmp/shots <interviewId> <candidateId>
```

Screenshots of landing, dashboard, candidates, templates, settings, job, manage, review and architecture at 1440, 768
and 375 px, and fails a page that scrolls sideways (content inside an intended scroll container is allowed). Result on
2026-12-20: 27/27 fit.

## Sign-in across browser engines (Playwright: Chromium, WebKit)

```bash
ENGINES=chromium,webkit E2E_EMAIL=... E2E_PASSWORD=... API_URL=... WEB_URL=... node e2e/auth-session.mjs
```

Sign-in through the same-origin `/api/auth/*` proxy, first-party HttpOnly refresh cookie, no token in storage,
reload, navigation, two tabs, browser restart (cookie jar carried over), sign-out, and that a refresh cookie copied
before sign-out is refused. Result on 2026-12-20 (local): Chromium 9/9, WebKit 9/9. WebKit is Safari's engine but
not Safari itself; Firefox could not launch in the test sandbox and is **not verified**.

## Object storage (S3 API)

`tests/test_recordings_s3.py` runs only when `TEST_S3_ENDPOINT`, `TEST_S3_BUCKET`, `TEST_S3_ACCESS_KEY_ID` and
`TEST_S3_SECRET_ACCESS_KEY` are set (and `TEST_S3_SSE`, empty for servers without SSE-S3). It checks that chunks are
encrypted before upload (no plaintext in the bucket), playback decrypts, erasure deletes the objects, and the expiry
sweep removes expired and orphaned objects. Verified 2026-12-20 against a local SeaweedFS S3 server: 2/2. Not yet run
against Cloudflare R2 or AWS S3.

## Evaluation regression benchmark (synthetic, no accuracy claim)

```bash
cd backend
venv/bin/pytest tests/test_eval_regression.py                      # deterministic: a misbehaving scripted evaluator
venv/bin/python -m benchmark.regression --repeats 2 --pause 25     # the real model (uses provider quota)
```

Ten hand-written scenarios (strong, weak, partial, incorrect, missing, unclear, unverified resume claim, prompt
injection, withdrawal, insufficient evidence) through the production evaluator. It measures consistency between
repeats, whether every kept quote is the candidate's own words, that undiscussed competencies are never scored,
rubric compliance, contradictions (a recommendation below required coverage) and ordering (strong > partial > weak).

The scripted test proves the deterministic guardrails hold even when the model scores everything 5 and invents
quotes. The live run on 2026-12-20 (Groq `openai/gpt-oss-120b`, 2 repeats) is in
`backend/benchmark/reports/regression-2026-12-20.json`: 20/20 runs followed the rules, max score spread 1, no
assessed/not-assessed flips, 79/79 proposed quotes were real, ordering held. **These are synthetic scenarios written by
the developers, not human-reviewed interviews: they say nothing about how often the AI agrees with a recruiter.** That
needs `benchmark/run.py` with human-reviewed data (see `benchmark/data/README.md`).
