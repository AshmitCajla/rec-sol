import Link from "next/link";

export default function ArchitecturePage() {
  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40 bg-background/95 backdrop-blur">
        <div className="max-w-5xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Link href="/" className="flex items-center gap-2">
              <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
                <span className="text-primary-foreground font-bold text-sm">R</span>
              </div>
              <span className="font-semibold">Rec-sol</span>
            </Link>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm">Architecture</span>
          </div>
          <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground transition-colors">
            Dashboard
          </Link>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-6 py-12 prose prose-invert max-w-none">
        <h1 className="text-3xl font-bold mb-2">System Architecture</h1>
        <p className="text-muted-foreground text-lg mb-10">
          Rec-sol is an AI-powered technical screening platform built for reliability, fairness, and scale.
        </p>

        {/* High-Level Architecture */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">High-Level Architecture</h2>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <pre className="text-sm font-mono text-muted-foreground overflow-x-auto">{`
┌─────────────────────────────────────────────────────────────────────┐
│                        CANDIDATE BROWSER                            │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────────┐  │
│  │  Consent UI   │  │  Voice I/O   │  │   Interview Chat UI      │  │
│  │  (Disclosure) │  │  (Mic/Audio) │  │   (Messages + State)     │  │
│  └──────────────┘  └──────┬───────┘  └──────────────────────────┘  │
│                           │ WebSocket                               │
└───────────────────────────┼─────────────────────────────────────────┘
                            │
┌───────────────────────────┼─────────────────────────────────────────┐
│                     NEXT.JS FRONTEND (Vercel)                       │
│  ┌──────────────┐  ┌─────┴────────┐  ┌──────────────────────────┐  │
│  │  Recruiter    │  │  Candidate   │  │   Architecture Page      │  │
│  │  Dashboard    │  │  Interview   │  │   /architecture          │  │
│  │  (CRUD/Review)│  │  Room        │  │                          │  │
│  └──────┬───────┘  └──────┬───────┘  └──────────────────────────┘  │
│         │ REST API        │ WebSocket                               │
└─────────┼─────────────────┼─────────────────────────────────────────┘
          │                 │
┌─────────┼─────────────────┼─────────────────────────────────────────┐
│         │   FASTAPI BACKEND (Render)                                │
│         │                 │                                         │
│  ┌──────┴───────┐  ┌─────┴────────┐                                │
│  │  REST API     │  │  WebSocket   │                                │
│  │  Routers      │  │  Gateway     │                                │
│  │  (Auth,CRUD)  │  │              │                                │
│  └──────┬───────┘  └─────┬────────┘                                │
│         │                 │                                         │
│  ┌──────┴─────────────────┴────────────────────────────────────┐   │
│  │                    SERVICE LAYER                              │   │
│  │  ┌────────────────┐  ┌────────────────┐  ┌──────────────┐  │   │
│  │  │  Interview      │  │  Evaluation     │  │  LLM Gateway │  │   │
│  │  │  Engine          │  │  Engine          │  │  (Groq +     │  │   │
│  │  │  (State Machine) │  │  (Independent)   │  │  OpenRouter) │  │   │
│  │  └────────────────┘  └────────────────┘  └──────────────┘  │   │
│  │  ┌────────────────┐  ┌────────────────┐                     │   │
│  │  │  Gnani STT      │  │  Gnani TTS      │                     │   │
│  │  │  (Speech→Text)  │  │  (Text→Speech)  │                     │   │
│  │  └────────────────┘  └────────────────┘                     │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                           │                                         │
│  ┌────────────────────────┴────────────────────────────────────┐   │
│  │                    POSTGRESQL (Render)                        │   │
│  │  organizations │ users │ interviews │ candidates              │   │
│  │  conversations │ messages │ evaluations │ evaluation_evidence │   │
│  │  recruiter_reviews │ audit_logs                               │   │
│  └─────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
            `}</pre>
          </div>
        </section>

        {/* Interview State Machine */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Interview State Machine</h2>
          <p className="text-muted-foreground mb-4">
            Every interview session is managed by a persisted state machine that survives
            server restarts, WebSocket reconnections, and dropped connections.
          </p>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <pre className="text-sm font-mono text-muted-foreground overflow-x-auto">{`
  CREATED ──────► WAITING ──────► CONSENT ──────► ASKING
                                                    │
                                                    ▼
                              ┌──── PROCESSING ◄── LISTENING
                              │         │
                              │         ▼
                              │    ┌─────────┐
                              │    │ Analyze  │  Strong → Deeper follow-up
                              │    │ Answer   │  Partial → Probe missing
                              │    │ Quality  │  Weak → Clarify, move on
                              │    └────┬────┘
                              │         │
                              │         ▼
                              │      ASKING ◄─── (loop until time/coverage)
                              │
                              ▼
                           COMPLETED ──────► Evaluation Engine
                              │
  PAUSED ◄── (disconnect) ───┘
     │
     └── (reconnect) ──► Resume from last state
            `}</pre>
          </div>
        </section>

        {/* Adaptive Interview Flow */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Adaptive Interview Flow</h2>
          <div className="grid md:grid-cols-2 gap-6 not-prose">
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-3">Question Blueprint</h3>
              <p className="text-sm text-muted-foreground mb-3">
                Every question has structured metadata for controlled, reproducible interviews:
              </p>
              <ul className="text-sm text-muted-foreground space-y-1.5">
                <li>• <strong>Competency</strong> being tested</li>
                <li>• <strong>Difficulty</strong> level (1-5)</li>
                <li>• <strong>Expected concepts</strong> for evaluation</li>
                <li>• <strong>Allowed follow-ups</strong> (not arbitrary)</li>
                <li>• <strong>Time allocation</strong> per question</li>
                <li>• <strong>Evaluation rubric</strong> per question</li>
              </ul>
            </div>
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-3">Adaptive Logic</h3>
              <p className="text-sm text-muted-foreground mb-3">
                The AI analyzes each answer and adapts dynamically:
              </p>
              <ul className="text-sm text-muted-foreground space-y-1.5">
                <li>• <strong className="text-green-500">Strong answer</strong> → Probe deeper, increase difficulty</li>
                <li>• <strong className="text-yellow-500">Partial answer</strong> → Ask about missing concepts</li>
                <li>• <strong className="text-red-500">Weak answer</strong> → Clarify, then move on</li>
                <li>• <strong className="text-blue-500">Time exhausted</strong> → Next competency</li>
                <li>• All competencies covered → Wrap up gracefully</li>
              </ul>
            </div>
          </div>
        </section>

        {/* Evaluation Pipeline */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Evaluation Pipeline</h2>
          <p className="text-muted-foreground mb-4">
            The evaluation engine is <strong>completely separate</strong> from the interview conductor.
            The interviewer never scores itself — an independent pipeline reviews the transcript.
          </p>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <pre className="text-sm font-mono text-muted-foreground overflow-x-auto">{`
  Interview Transcript
         │
         ▼
  ┌──────────────────────────────────────────┐
  │         EVALUATION ENGINE                 │
  │                                           │
  │  For each competency (with weights):      │
  │  ┌─────────────────────────────────────┐  │
  │  │  Technical Fundamentals (25%)       │  │
  │  │  Problem Solving (25%)              │  │
  │  │  Practical Implementation (25%)     │  │
  │  │  Communication (15%)               │  │
  │  │  Role-Specific Knowledge (10%)     │  │
  │  └─────────────────────────────────────┘  │
  │                                           │
  │  Each score includes:                     │
  │  • Score (1-5)                            │
  │  • Evidence quotes from transcript        │
  │  • Expected answer elements               │
  │  • Missing concepts                       │
  │  • Score explanation                      │
  │  • Assessment confidence (H/M/L)          │
  │                                           │
  │  Versioned: model, prompt, rubric         │
  └───────────────────┬───────────────────────┘
                      │
                      ▼
  ┌──────────────────────────────────────────┐
  │  RECRUITER REVIEW                         │
  │  • View evidence-backed scores            │
  │  • Override recommendations               │
  │  • Add feedback (audit logged)            │
  └──────────────────────────────────────────┘
            `}</pre>
          </div>
        </section>

        {/* Voice Pipeline */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Voice Pipeline (Turn-Based)</h2>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <pre className="text-sm font-mono text-muted-foreground overflow-x-auto">{`
  Candidate speaks into microphone
         │
         ▼
  Browser MediaRecorder captures audio
         │
         ▼ (WebSocket)
  FastAPI receives audio chunk
         │
         ▼
  Gnani STT API → Transcription
         │
         ▼
  AI Interview Engine processes answer
         │
         ▼
  LLM Gateway (Groq primary → OpenRouter fallback)
         │
         ▼
  AI generates response
         │
         ▼
  Gnani TTS API → Audio synthesis
         │
         ▼ (WebSocket)
  Browser plays AI response audio
         │
         ▼
  Candidate's turn again
            `}</pre>
          </div>
        </section>

        {/* LLM Gateway */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">LLM Gateway</h2>
          <div className="grid md:grid-cols-3 gap-4 not-prose">
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-2 text-green-500">Groq (Primary)</h3>
              <p className="text-sm text-muted-foreground">
                Llama 3.1 70B via Groq&apos;s fast inference. Used for all interview interactions
                and evaluations.
              </p>
            </div>
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-2 text-blue-500">OpenRouter (Fallback)</h3>
              <p className="text-sm text-muted-foreground">
                Automatic failover when Groq is unavailable. Uses free-tier models with
                the same prompt structure.
              </p>
            </div>
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-2 text-yellow-500">Structured Output</h3>
              <p className="text-sm text-muted-foreground">
                All LLM outputs validated against Pydantic schemas. Invalid responses trigger
                retries or provider fallback.
              </p>
            </div>
          </div>
        </section>

        {/* Database Schema */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Database Schema</h2>
          <p className="text-muted-foreground mb-4">
            Fully normalized PostgreSQL with separate message records (not JSONB),
            multi-tenant isolation via organization_id, and evaluation versioning.
          </p>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <pre className="text-sm font-mono text-muted-foreground overflow-x-auto">{`
  organizations ──┬── users
                  │
                  └── interviews ──── candidates ──── conversations ──── messages
                       │                   │                               (unique seq#)
                       │                   │
                       └── evaluations ────┘
                            │
                            ├── evaluation_evidence
                            │   (per-competency scores + quotes)
                            │
                            └── recruiter_reviews
                                (overrides + feedback)

  audit_logs (all mutations tracked)
            `}</pre>
          </div>
        </section>

        {/* Tech Stack */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Technology Stack</h2>
          <div className="grid md:grid-cols-2 gap-4 not-prose">
            {[
              { layer: "Frontend", tech: "Next.js (App Router), TypeScript, Tailwind CSS, shadcn/ui" },
              { layer: "Backend", tech: "Python FastAPI, SQLAlchemy 2.0, Pydantic, Alembic" },
              { layer: "Database", tech: "PostgreSQL with async driver (asyncpg)" },
              { layer: "Real-Time", tech: "WebSocket (FastAPI native) with reconnection" },
              { layer: "LLM", tech: "Groq (primary) + OpenRouter (fallback), Pydantic validation" },
              { layer: "Voice", tech: "Gnani STT/TTS API, Browser MediaRecorder" },
              { layer: "Auth", tech: "JWT (access + refresh tokens), bcrypt, org-scoped RBAC" },
              { layer: "Deployment", tech: "Vercel (frontend) + Render (backend + PostgreSQL)" },
            ].map((item) => (
              <div key={item.layer} className="rounded-lg border bg-card px-4 py-3 flex gap-3">
                <span className="text-sm font-semibold w-24 shrink-0">{item.layer}</span>
                <span className="text-sm text-muted-foreground">{item.tech}</span>
              </div>
            ))}
          </div>
        </section>

        {/* Security & Fairness */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Security & Fairness</h2>
          <div className="grid md:grid-cols-2 gap-6 not-prose">
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-3">Security</h3>
              <ul className="text-sm text-muted-foreground space-y-1.5">
                <li>• JWT auth with refresh token rotation</li>
                <li>• Organization-scoped data isolation</li>
                <li>• Hashed share tokens (never stored raw)</li>
                <li>• Expiring interview links with usage limits</li>
                <li>• Audit logging on all mutations</li>
                <li>• API keys server-side only</li>
              </ul>
            </div>
            <div className="rounded-lg border bg-card p-5">
              <h3 className="font-semibold mb-3">Fairness</h3>
              <ul className="text-sm text-muted-foreground space-y-1.5">
                <li>• Consistent rubric for all candidates</li>
                <li>• Red flags limited to verifiable evidence</li>
                <li>• No accent/speed/style penalties</li>
                <li>• Polished answers never flagged as suspicious</li>
                <li>• Confidence scores on assessments</li>
                <li>• Recruiter override with audit trail</li>
              </ul>
            </div>
          </div>
        </section>

        {/* Scaling Considerations */}
        <section className="mb-12">
          <h2 className="text-2xl font-bold mb-4">Scaling to 10,000+ Concurrent Interviews</h2>
          <div className="rounded-lg border bg-card p-6 not-prose">
            <div className="grid md:grid-cols-2 gap-6">
              <div>
                <h3 className="font-semibold mb-2">Current (MVP)</h3>
                <ul className="text-sm text-muted-foreground space-y-1">
                  <li>• Single FastAPI instance</li>
                  <li>• PostgreSQL connection pooling</li>
                  <li>• In-process WebSocket handling</li>
                  <li>• Synchronous evaluation</li>
                </ul>
              </div>
              <div>
                <h3 className="font-semibold mb-2">Future Scale</h3>
                <ul className="text-sm text-muted-foreground space-y-1">
                  <li>• Horizontal FastAPI replicas behind load balancer</li>
                  <li>• Redis for WebSocket session affinity + pub/sub</li>
                  <li>• Background evaluation jobs (Redis + ARQ)</li>
                  <li>• Read replicas for dashboard queries</li>
                  <li>• Object storage for audio recordings</li>
                  <li>• Rate limiting per organization</li>
                </ul>
              </div>
            </div>
          </div>
        </section>
      </div>

      <footer className="border-t border-border/40 py-6">
        <div className="max-w-5xl mx-auto px-6 text-center text-sm text-muted-foreground">
          Rec-sol - AI Technical Screening Platform
        </div>
      </footer>
    </div>
  );
}
