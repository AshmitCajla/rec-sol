# Rec-sol: AI Technical Screening Platform

An AI-powered technical screening platform that conducts structured, adaptive voice interviews and generates evidence-backed candidate assessments.

## Features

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

### Backend (Render)
1. Create a new Web Service from the `backend/` directory
2. Set environment: Docker
3. Add a PostgreSQL database
4. Set all environment variables
5. Deploy

## License

MIT
