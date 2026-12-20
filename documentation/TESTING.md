# Testing

## Backend (pytest, real Postgres and Redis)

```bash
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://USER:PASS@localhost:5432/recsol_test
export TEST_REDIS_URL=redis://localhost:6379/15
venv/bin/pytest -q
```

Result on 2026-12-20: **163 passed, 1 skipped**. Main suites:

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

### Campaign flow

With the API, the jobs worker (`REDIS_URL` set, `EMAIL_BACKEND=file`) and the built frontend running:

```bash
cd frontend
OUTBOX=../backend/var/outbox node e2e/campaign-flow.mjs /tmp/shots
```

It registers a recruiter, creates a campaign through the wizard, generates and approves the plan and questions,
imports a CSV with unfamiliar headers (one invalid email, one duplicate, one formula-looking name), launches, reads the
three invitation `.eml` files, opens one link as the candidate, checks the open is tracked, and checks the dashboard,
candidate table, CSV export (formula neutralised) and summary-report tab. Result on 2026-12-20: 17/17 checks passed.

**What this does not prove:** no email left the machine (the file backend writes `.eml`); the plan and questions came
from the job-field fallback and the mock model, not a live LLM.
