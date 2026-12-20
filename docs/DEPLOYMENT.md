# Deployment & migrations

## Components

| Process | Command | Scale |
|---|---|---|
| Web/API + WebSocket | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --ws-ping-interval 30 --ws-ping-timeout 30` | Horizontally, behind a load balancer that supports WebSockets. Stateless: any instance can serve any candidate. |
| Retention job | `python -m app.workers.retention`, daily (cron) | 1 scheduled run. Use `--dry-run` to preview. |
| Evaluation worker | `python -m app.workers.evaluation_worker` | 1+ instances. Separate from web, so long evaluations never block interview turns. |
| Jobs worker | `python -m app.workers.jobs_worker` | 1+ instances. Parses uploaded resumes (4 at a time per instance) and sends email (8 at a time). Needs `tesseract` installed for scanned PDFs. On start and every 5 minutes it re-queues work left stranded by a crash or a Redis flush; Postgres is the source of truth. |
| PostgreSQL 16 | managed | Use PgBouncer (transaction mode) once more than a few instances run. |
| Redis 7 | managed | **Required outside development.** Holds the session registry, global caps, locks, LLM limiter, rate limits and evaluation queue. |
| Frontend (Next.js) | `next build && next start`, or Vercel | Static and edge. Set `NEXT_PUBLIC_API_URL`. |

## Required environment (backend)

| Variable | Notes |
|---|---|
| `ENVIRONMENT=production` | Turns on startup checks. The app **refuses to start** with a weak JWT secret, a missing `REDIS_URL`, or `LLM_PROVIDER=mock`. |
| `JWT_SECRET_KEY` | 32+ random chars: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `DATABASE_URL` | `postgresql+asyncpg://…` |
| `REDIS_URL` | `redis://…` or `rediss://…` |
| `CORS_ORIGINS` | JSON list with your frontend origin only, e.g. `["https://app.example.com"]` |
| `GROQ_API_KEY`, `OPENROUTER_API_KEY` | At least one. Never commit them. |
| `GNANI_API_KEY`, `GNANI_BASE_URL`, `GNANI_STT_*`, `GNANI_TTS_*` | Optional. Without a key candidates answer by text and the browser reads questions aloud. Built to the official contract (docs.gnani.ai) and tested against a local fake; **not yet verified against the live service.** `GNANI_STT_CONCURRENCY`/`GNANI_TTS_CONCURRENCY` must match your plan (the docs show one active request at a time). |
| `LLM_MAX_CONCURRENCY` | Global in-flight LLM calls across all instances. Set it to what your provider quota sustains. |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | Per process. Budget: `instances × (pool + overflow) + workers × (pool + overflow) < Postgres max_connections` (or PgBouncer's client limit). |
| `DB_DISABLE_PREPARED_STATEMENTS=true` | Required behind PgBouncer in transaction mode. |
| `REDIS_MAX_CONNECTIONS` | Per process (default 50). |
| `TRUST_PROXY_HEADERS=true`, `TRUSTED_PROXY_HOPS` | Only behind proxies you operate. The client IP is read `TRUSTED_PROXY_HOPS` entries from the **right** of `X-Forwarded-For`, so client-supplied entries are ignored. |
| `METRICS_TOKEN` | Bearer token for `/api/metrics`. When unset, the endpoint returns 404 outside development and test. |
| `INVITE_TTL_DAYS`, `CANDIDATE_TOKEN_HOURS`, `LOGIN_FAILURES_PER_ACCOUNT` | Invite lifetime (default 14), candidate session lifetime (default 24), and failed logins allowed per account per 15 min (default 10). |
| `RETENTION_RESUME_DAYS`, `RETENTION_TRANSCRIPT_DAYS`, `RETENTION_PROCTORING_DAYS` | See `docs/DATA_PRIVACY.md`. `0` disables a category. |
| `EMAIL_BACKEND=smtp`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `EMAIL_FROM` | Required in production: the app refuses to start with the `file` or `console` backends, which never send. Any SMTP relay works (SES, SendGrid, Postmark, Mailgun SMTP). The status "accepted" means the relay accepted the message, not that it reached the inbox; bounce handling is not implemented. Configure SPF, DKIM and DMARC for the sending domain. |
| `APP_BASE_URL` | Public frontend URL, used in invitation links. Required in production. |
| `OCR_ENABLED`, `OCR_TESSDATA` | OCR for scanned PDFs (Tesseract via PyMuPDF). Without Tesseract, scanned resumes fail with a clear reason instead of creating empty profiles. |

## Migrations

Alembic reads `DATABASE_URL` from the environment (or `.env`); the URL in `alembic.ini` is only a fallback.

```bash
cd backend
pg_dump -Fc "$DATABASE_URL_SYNC" > backup-$(date +%F).dump   # always back up first
venv/bin/alembic upgrade head
venv/bin/alembic check        # must print "No new upgrade operations detected"
```

Run migrations **once per deploy, before new web instances start**: a release command on Render, or a one-off job. Don't run them from every instance at boot.

### Migration `010664ddd3cf` (P0 security)
- Adds `candidates.invite_expires_at`, `session_epoch` and `erased_at`. It is purely additive, and no data is removed.
- Open invites (PENDING or IN_PROGRESS) get `invite_expires_at = now() + 14 days`.
- Candidate session tokens issued before this release are rejected. Candidates reopen their invite link to get a new one.

### Migration `97a3a428fbe7` (this audit)

- Adds blueprint approval, batches, accommodations, question tracking, idempotent turns (`uq_conversation_turn`), nullable evidence scores, and recruiter decisions.
- **Existing interviews become `blueprint_status=draft`.** They stop accepting new candidates until a recruiter approves them on the interview page. Candidates who already received invites can still use them. This is deliberate: old interviews were never reviewed against the new blueprint rules.
- Evidence rows from the old "insufficient data" evaluations, which were placeholder scores, are converted to `score=NULL, status=not_assessed`.
- The column `candidates.access_token_hash` (unused) is dropped.
- Downgrade works, but it is lossy: "not assessed" scores become `0`.

Verified: `upgrade head → downgrade base → upgrade head` on an empty database, plus `alembic check` clean (2026-12-20).

## Render (free tier caveats)

Free Render web services sleep when idle and allow one instance. That's fine for demos, not for interviews: a cold start mid-interview means a reconnect. For real use:
1. Web service: Docker (`backend/Dockerfile`), with the start command from the table above and `/api/ready` as the health check.
2. Background worker: same image, command `python -m app.workers.evaluation_worker`.
3. Managed Postgres and Redis (Render Key Value) in the same region.
4. Pre-deploy command: `alembic upgrade head`.

## Health & metrics

- `GET /api/health`: liveness only.
- `GET /api/ready`: DB and Redis reachable (returns 503 otherwise). Route traffic on this.
- `GET /api/metrics`: connected sessions (global), LLM slots in use and capacity, evaluation queue depth, DB pool usage. Requires `Authorization: Bearer $METRICS_TOKEN`.

## Local development

```bash
brew services start postgresql@16 redis
cd backend && python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
cp .env.example .env      # fill in values
venv/bin/alembic upgrade head
venv/bin/uvicorn app.main:app --port 8001 --reload
venv/bin/python -m app.workers.evaluation_worker     # second terminal
venv/bin/python -m app.workers.jobs_worker           # third terminal: resume parsing and email
# Emails land in backend/var/outbox/*.eml (EMAIL_BACKEND=file); nothing is sent.
cd ../frontend && npm install && npm run dev
```

## Verification commands

```bash
cd backend && venv/bin/pytest -q                 # uses recsol_test DB + Redis db 15; refuses non-test DBs
cd frontend && npx tsc --noEmit && npx eslint src && npx next build
```
