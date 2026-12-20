# Rec-sol: AI Technical Screening Platform

An AI-powered technical screening platform that conducts structured, adaptive voice interviews and generates evidence-backed candidate assessments.

## Features

- **Interview campaigns**: job details and JD become an editable assessment plan, questions and rubric; candidates come from any CSV/XLSX/XLS sheet (columns detected, mapping editable, every row validated and previewed, resumes matched from PDF/DOCX/ZIP); launching emails each candidate a personal link and tracks queued, handed-to-mail-server, failed, opened, started, completed, withdrawn and expired
- **Campaign dashboard**: funnel, score distribution, competency averages, skill gaps, completion over time, side-by-side comparison (each with a table view), searchable candidate table with CSV/XLSX export, and summary report emails at completion or deadline
- **Candidate report and decisions**: competency scores with quotes, demonstrated vs inferred vs missing evidence, resume claims checked against answers, human follow-up areas; shortlist, reject, hold or human review with a reason when overriding the AI, notes and a full activity history
- **Hands-free conversational interviews**: the candidate just talks. Voice activity detection ends each turn on silence, the interviewer stops when interrupted, and typed answers remain available
- **Candidate control**: saying "I want to stop" (or pressing Leave) ends the interview at once; repeats, clarifications, short breaks, corrections and questions about the process are handled without counting as answers
- **Verbal consent before anything is recorded**: the AI explains what is captured, who sees it, retention and providers; spoken or button answer; versioned consent records
- **Full session recording with automatic deletion**: camera, screen, microphone and interviewer audio, encrypted at rest, signed short-lived playback, 7-day default and 10-day maximum retention
- **Recruiter review**: recording next to the transcript, click a line to jump there, integrity markers on the timeline, AI output labelled apart from human decisions
- **Adaptive Voice Interviews**: AI interviewer probes deeper on strong answers, clarifies weak ones, manages time across competencies
- **Evidence-Backed Evaluations**: Every score tied to specific transcript quotes with confidence levels
- **Interview State Machine**: Persisted states survive server restarts and reconnections
- **Multi-Tenant SaaS**: Organization-scoped RBAC with JWT auth
- **LLM Gateway**: Groq (primary) + OpenRouter (fallback) with Pydantic-validated structured outputs
- **Recruiter Dashboard**: Create interviews, share links, review evaluations with override capability

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | Next.js (App Router), TypeScript, Tailwind CSS, shadcn/ui |
| Backend | Python FastAPI, SQLAlchemy 2.0, Pydantic, Alembic |
| Database | PostgreSQL (asyncpg) |
| Real-Time | WebSocket with reconnection |
| LLM | Groq + OpenRouter (fallback) |
| Voice | Gnani STT/TTS |
| Auth | JWT (access + refresh), bcrypt |
| Deployment | Vercel + Render |

## Project Structure

```
Rec-sol/
├── frontend/          # Next.js app
│   └── src/
│       ├── app/       # Pages (dashboard, interview, architecture)
│       ├── hooks/     # useVoiceInterview hook
│       └── lib/       # API client, utilities
├── backend/           # FastAPI app
│   └── app/
│       ├── routers/   # Auth, interviews, candidates, evaluations
│       ├── services/  # AI interviewer, evaluation engine, LLM gateway, STT/TTS
│       └── websocket/ # Interview WebSocket handler
└── README.md
```

## Setup

### Prerequisites
- Node.js 18+
- Python 3.11+
- PostgreSQL

### Backend

```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Edit with your API keys
alembic upgrade head
uvicorn app.main:app --reload
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### Environment Variables

| Variable | Description |
|----------|-------------|
| `DATABASE_URL` | PostgreSQL connection string |
| `JWT_SECRET_KEY` | Secret for JWT token signing |
| `GROQ_API_KEY` | Groq API key (primary LLM) |
| `OPENROUTER_API_KEY` | OpenRouter API key (fallback LLM) |
| `GNANI_API_KEY` | Gnani STT/TTS API key |
| `CORS_ORIGINS` | Allowed frontend origins |
| `NEXT_PUBLIC_API_URL` | Backend API URL (frontend) |
| `MEDIA_ENCRYPTION_KEY` | 32-byte base64 key for recordings on local disk (required outside development) |
| `RECORDING_RETENTION_DAYS` | Recording retention, default 7, maximum 10 |
| `RECORDING_ON_WITHDRAWAL` | `delete` (default) or `retain` the recording when a candidate stops early |
| `REFRESH_COOKIE_SAMESITE` / `REFRESH_COOKIE_SECURE` | Use `none` / `true` when frontend and API are on different sites |
| `GNANI_STT_MODE` / `GNANI_TTS_MODE` | `rest` (default) or realtime `stream` / `sse` (not yet verified live) |

The full list with comments is in `backend/.env.example`.

## Documentation

* [Architecture](documentation/ARCHITECTURE.md): lifecycle, turns, recording, evaluation, auth
* [Privacy and data handling](documentation/PRIVACY.md): consent, withdrawal, retention, storage (not legal advice)
* [Proctoring](documentation/PROCTORING.md): what a browser can and cannot detect, lockdown design, accommodations
* [Testing](documentation/TESTING.md): backend suite, frontend checks, Playwright flow
* [Interview campaigns](documentation/CAMPAIGNS.md): import, invitations, analytics, reports, decisions, operations
* [Known limitations](documentation/KNOWN_LIMITATIONS.md): what is unverified or not built

## Architecture

Visit `/architecture` in the running app for detailed architecture diagrams including:
- High-level system architecture
- Interview state machine
- Adaptive interview flow
- Evaluation pipeline
- Voice pipeline
- Database schema
- Security & fairness measures
- Scaling considerations

## Deployment

### Frontend (Vercel)
1. Connect your GitHub repo to Vercel
2. Set `NEXT_PUBLIC_API_URL` to your Render backend URL
3. Deploy

Run the workers too (`python -m app.workers.evaluation_worker`, `python -m app.workers.jobs_worker`); the jobs
worker also deletes expired recordings every hour. `backend/start.sh` runs all three in one container.

### Backend (Render)
1. Create a new Web Service from the `backend/` directory
2. Set environment: Docker
3. Add a PostgreSQL database
4. Set all environment variables
5. Deploy

## License

MIT
