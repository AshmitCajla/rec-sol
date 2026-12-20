# Interview campaigns

End-to-end first-round workflow: define a role, approve an AI assessment plan, import candidates from a spreadsheet,
email personal interview links, watch the funnel, read evidence-backed reports, decide, and send summary reports.
Built on the conversational interviewer, consent, recording, retention and review features already in the product.

Status as of 2026-12-20. What was verified, and how, is listed at the end; read that before relying on any part.

## Recruiter flow

1. **Dashboard → Campaigns → New campaign** (`/dashboard/campaigns/new`), four steps:
   1. **Job details**: title, company, department, location, experience range, level, JD (paste or `.txt`/`.md`),
      required and optional skills, competency weights (must total 100%), length, difficulty, language, what is
      recorded (mic / camera + mic / camera + mic + screen), deadline, invitation validity, support contact, extra
      summary-report recipients.
   2. **Assessment plan**: generated from the JD by the LLM (or from the job fields when no LLM is configured, labelled
      as such): competencies, knowledge areas, problem-solving themes, communication expectations, experience
      expectations and resume claims to verify. Every list is editable. Then questions are drafted from the plan,
      previewed with validation errors, and the rubric is approved (versioned).
   3. **Candidates**: spreadsheet import (below).
   4. **Review and launch**: summary, blocking problems (for example no approved rubric, deadline passed), and
      "Launch and invite N candidates". "Save as draft" keeps it unlaunched.
2. **Campaign dashboard** (`/dashboard/campaigns/{id}`): status, deadline, rubric version; actions to remind
   not-started candidates, retry failed emails, close the campaign (optionally deleting all recordings now).
   Tabs: Overview (KPIs and charts), Candidates (table), Import candidates, Summary reports.
3. **Candidate review** (`/dashboard/review?candidate=…`): Report tab (default), transcript, recording, profile,
   decisions, notes and an activity tab with the event history and recording access log.

## Spreadsheet import

`POST /api/campaigns/{id}/imports` (multipart: `file` plus optional `resumes[]` PDF/DOCX/ZIP). Runs as a job on the
`import` queue; the UI polls `GET /api/imports/{id}`.

* **Reading**: `.csv` (delimiter sniffed, UTF-8, UTF-8-BOM, UTF-16 or cp1252), `.xlsx` (openpyxl, read-only, cached values),
  `.xls` (xlrd). Limits 10 MB, 20,000 rows, 60 columns. Malformed files fail with a message, not a crash.
* **Header detection**: the row among the first 15 that looks most like headers. **Column detection** scores header
  synonyms plus the values (emails, phones, years). Fields: full name or first + last name, email (required), phone,
  resume file name, experience, college, location, current company, notes. The recruiter can change every mapping.
* **Validation** per row: missing name, invalid email, phone format, experience parsed from text ("3-5 years" → 3),
  duplicates within the file and against existing candidates in the campaign (case-insensitive email), resume matched
  by the file-name column or by candidate name/email in the file name, extraction quality of each resume. Each row is
  `valid`, `warning`, `invalid` or `duplicate` with reasons. Nothing is skipped silently and existing candidates are
  never overwritten.
* **Preview**: counts, filters, paginated rows, a CSV error report, "add more resumes" and "change mapping".
* **Confirm** commits importable rows in chunks of 200 with row locks, creates candidates (source `spreadsheet`), links
  resumes (parsed in the existing resume pipeline; a resume whose email differs from the sheet is flagged, the sheet
  wins), deletes the uploaded file, and invites them at once if the campaign is already launched.
* **Formula injection**: values starting with `=`, `+`, `-`, `@`, tab or CR are stored as text and exported with a
  leading `'`.

## Invitations

* Launch (`POST /api/campaigns/{id}/launch`) queues a `campaign` job that issues one invitation per eligible candidate.
* Each invitation is a random token (only its hash is stored), expires after the invitation validity or at the
  deadline, whichever is first, and has an idempotency key (`invite:{candidate}:{epoch}`) so retries and repeated
  launches never send twice.
* Email: responsive HTML plus plain text with company, role, what to expect, duration, deadline, requirements
  (camera/mic/screen, browser), what is recorded and for how long, the link, and the support contact. All values are
  escaped. The link is substituted at send time and cleared from the database after hand-off.
* Delivery states shown: queued, sending, handed to the mail server (SMTP accepted), failed (with retries and a
  "retry failed" button). "Opened link" is recorded when the candidate loads their page. Started, completed, withdrawn
  and expired come from the interview itself.
* Expiry: a scheduled tick marks unstarted invitations expired; the candidate sees a clear message. Re-inviting an
  expired candidate issues a fresh link.

## Analytics

`GET /api/campaigns/{id}/analytics`, computed from the database on request: totals by state, invite→start and
start→completion rates, average duration, score distribution, competency averages, skill gaps (share below 3 per
competency and most-missed concepts), funnel, daily started/completed (UTC), top-candidate comparison. Every chart in
the UI has a "Show table" view and empty states say why they are empty. AI scores are labelled as decision support.

## Reports and decisions

* **Candidate report** (`GET /api/candidates/{id}/report`), built deterministically from the stored evaluation and
  transcript (no extra LLM call): competency scores with quoted evidence and confidence, strengths, weaknesses,
  missing evidence, resume claims (verified in the interview / probed but not supported / not discussed), important
  questions and answers, areas for a human follow-up. A legend separates *demonstrated*, *inferred*, *missing* and
  *unverified*.
* **Decisions** (`POST /api/candidates/{id}/decisions`): shortlist, reject, hold, human review. Going against the AI
  recommendation, or rejecting without one, needs a reason of at least 10 characters. Every decision is kept with who
  and when; the pipeline stage follows it.
* **Notes**, **event history** and **recording access log** per candidate.

## Summary report emails

* Sent automatically once when every invited candidate has finished, and once at the deadline (unique index on
  campaign + trigger), if `CAMPAIGN_AUTO_REPORT=true`. Also on demand, with preview and resend.
* Recipients: the campaign creator plus the extra recipients. Contents: counts, rates, top candidates by name and
  score, and a dashboard link. No email addresses, phone numbers, transcripts or recording links.
* Delivery status and errors show in the Summary reports tab.

## Operations

* Queues `import` and `campaign` join the existing Redis job queues; Postgres is the source of truth and the worker
  recovers stuck imports and unfinished launches on start.
* The campaign tick (`CAMPAIGN_TICK_SECONDS`) runs under a Redis lock so only one worker does it.
* `EMAIL_MAX_PER_MINUTE` caps sending across workers.
* `/metrics` reports queue depth for the new queues and 24-hour failure counts; `GET /api/campaigns/ops/health` shows
  failed emails, imports, evaluations, recording uploads and retention errors for the organisation (Overview →
  System health).
* Tenant isolation: every query is scoped to the recruiter's organisation; tests check cross-organisation access
  returns 404.

## Setup and migration

```bash
cd backend
pip install -r requirements.txt          # adds openpyxl and xlrd
alembic upgrade head                     # migration d7f3a9c1e5b2
uvicorn app.main:app --port 8000
REDIS_URL=redis://localhost:6379/0 python -m app.workers.jobs_worker
```

New settings (see `backend/.env.example`): `EMAIL_MAX_PER_MINUTE`, `CAMPAIGN_TICK_SECONDS`, `CAMPAIGN_AUTO_REPORT`,
`IMPORT_FILE_RETENTION_HOURS`, `IMPORT_ROWS_RETENTION_DAYS`. Production also needs `EMAIL_BACKEND=smtp` with
`SMTP_*`, `APP_BASE_URL` set to the public frontend URL, and the jobs worker running (without Redis the API runs jobs
in-process, which is for development only).

Deployment: run the migration before starting the new API; deploy the worker with the API (same image); rebuild the
frontend. Rollback: `alembic downgrade c41d7e2a9b10` drops the new tables and columns (data in them is lost).

## Implementation report

### Built

Campaign fields and lifecycle (draft → launched → closed); assessment plan generation and editing; spreadsheet import
with detection, mapping, validation, preview, resume matching, error report and retention; HTML invitations with
idempotency, expiry, retry, reminders and tracking; candidate expiry handling; campaign dashboard with analytics and
charts; candidate table with search, filters, sorting and CSV/XLSX export; deterministic candidate report; decisions
with override reasons; notes; activity and recording-access history; summary report emails (auto and manual) with
status and resend; close campaign with immediate recording deletion; failure dashboard and metrics; animated AI
interviewer (idle, listening, hearing, thinking, speaking, waiting, error) with time remaining and a progress bar in
the interview room.

### Tested

* Backend: 175 tests pass on Postgres 16 and Redis (12 new in `tests/test_campaigns.py`: column detection and
  validation, CSV variants, XLSX import with resumes, launch with HTML email and tracking, failed-email retry, expiry and
  re-invite and one-time auto report, deadline close, report/decisions/notes/analytics consistency, formula-safe export,
  tenant isolation, close-role recording deletion and import retention, plan fallback and editing).
* Migration upgrade, downgrade and `alembic check` (no drift).
* Frontend: `tsc`, ESLint and `next build` pass.
* Real browser (Chromium/Playwright): `e2e/campaign-flow.mjs`, 17/17 checks. It caught and fixed a CORS bug (PUT was
  not allowed, so mapping and plan edits failed in the browser while the API tests passed).

### Not verified

* Real email delivery (only `.eml` files and the SMTP code path were exercised; no SMTP server here).
* Live LLM plan, question and evaluation quality (mock model and job-field fallback only).
* Live Gnani speech, real cameras and microphones (fake devices only; see KNOWN_LIMITATIONS).
* Load: imports of 20,000 rows, many concurrent launches, analytics on very large campaigns.
* The animated interviewer was checked by build and type check; its look across browsers was not reviewed.

### Remaining security and privacy concerns

* Consent and invitation wording has not had legal review; no claim of DPDP or GDPR compliance is made.
* Summary reports go to email addresses the recruiter types; a typo sends candidate names and scores to that address.
* Uploaded resumes and spreadsheets are treated as untrusted (size and type limits, ZIP limits of 1,000 files and 300 MB uncompressed, no macros, text
  only to the LLM inside delimited blocks), but there is no malware scanning.
* The resume text and candidate answers reach the LLM; prompt-injection defences reduce but cannot eliminate the risk
  of a manipulated score. Recruiters make the decision and see the quoted evidence.
