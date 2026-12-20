import Link from "next/link";

const REPO = "https://github.com/AshmitCajla/rec-sol";

function Section({ id, title, lead, children }: { id: string; title: string; lead?: string; children: React.ReactNode }) {
  return (
    <section id={id} className="mb-14 scroll-mt-20">
      <h2 className="text-xl sm:text-2xl font-bold mb-1">{title}</h2>
      {lead && <p className="text-muted-foreground mb-5 max-w-3xl">{lead}</p>}
      {children}
    </section>
  );
}

function Card({ title, tag, children }: { title: string; tag?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg border bg-card p-5">
      <div className="flex items-start justify-between gap-2 mb-2">
        <h3 className="font-semibold">{title}</h3>
        {tag && <span className="shrink-0 rounded border px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-muted-foreground">{tag}</span>}
      </div>
      <div className="text-sm text-muted-foreground space-y-1.5">{children}</div>
    </div>
  );
}

/** Wide diagrams scroll inside their frame on phones instead of shrinking to unreadable text. */
function Diagram({ label, children, minWidth = 720 }: { label: string; children: React.ReactNode; minWidth?: number }) {
  return (
    <figure className="rounded-lg border bg-card p-3 sm:p-5">
      <div className="overflow-x-auto">
        <div style={{ minWidth }}>{children}</div>
      </div>
      <figcaption className="mt-2 text-xs text-muted-foreground">{label}</figcaption>
    </figure>
  );
}

// ---- SVG helpers (theme-aware through currentColor and CSS variables) ----
type BoxProps = { x: number; y: number; w: number; h: number; title: string; sub?: string; accent?: boolean; dashed?: boolean };
function B({ x, y, w, h, title, sub, accent, dashed }: BoxProps) {
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={8}
        className={accent ? "fill-primary/10 stroke-primary" : "fill-background stroke-border"}
        strokeWidth={1.5} strokeDasharray={dashed ? "5 4" : undefined} />
      <text x={x + w / 2} y={y + (sub ? h / 2 - 4 : h / 2 + 4)} textAnchor="middle" className="fill-foreground" fontSize={13} fontWeight={600}>{title}</text>
      {sub && sub.split("\n").map((l, i) => (
        <text key={i} x={x + w / 2} y={y + h / 2 + 13 + i * 13} textAnchor="middle" className="fill-muted-foreground" fontSize={10.5}>{l}</text>
      ))}
    </g>
  );
}
function A({ d, label, lx, ly, dashed }: { d: string; label?: string; lx?: number; ly?: number; dashed?: boolean }) {
  return (
    <g>
      <path d={d} fill="none" className="stroke-muted-foreground" strokeWidth={1.4} markerEnd="url(#arrow)" strokeDasharray={dashed ? "4 4" : undefined} />
      {label && <text x={lx} y={ly} textAnchor="middle" className="fill-muted-foreground" fontSize={10}>{label}</text>}
    </g>
  );
}
const Defs = () => (
  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" className="fill-muted-foreground" />
    </marker>
  </defs>
);

function SystemDiagram() {
  return (
    <svg viewBox="0 0 960 440" className="w-full h-auto" role="img" aria-label="System architecture diagram">
      <Defs />
      {/* clients */}
      <B x={20} y={30} w={190} h={62} title="Recruiter dashboard" sub="Next.js 16 · React 19" />
      <B x={20} y={120} w={190} h={62} title="Candidate interview room" sub="mic VAD · WAV encode · MediaRecorder" />
      <B x={250} y={60} w={150} h={92} title="Vercel" sub={"Next.js app\n/api/auth/* same-origin\nproxy (cookie first-party)"} />
      {/* api */}
      <B x={450} y={30} w={230} h={150} title="FastAPI (Render)" accent
        sub={"REST API · /ws/interview WebSocket\ninterview state machine\nconsent · proctoring · recordings\nJWT + single-use refresh tokens\nprovider limiters + circuit breakers"} />
      {/* workers */}
      <B x={450} y={215} w={110} h={70} title="Eval worker" sub={"queue consumer\nretries + backoff"} />
      <B x={570} y={215} w={110} h={70} title="Jobs worker" sub={"reminders · imports\nretention purge"} />
      {/* data */}
      <B x={240} y={330} w={170} h={70} title="PostgreSQL 16" sub={"source of truth: jobs, turns,\nevaluations, audit log"} />
      <B x={430} y={330} w={170} h={70} title="Redis" sub={"session locks · rate limits\nLLM/STT/TTS slots · eval queue"} />
      <B x={620} y={330} w={170} h={70} title="Media storage" sub={"AES-256-GCM chunks\nlocal disk | S3 / R2"} />
      {/* providers */}
      <B x={740} y={20} w={200} h={62} title="Gnani STT" sub="prisma-v3.0 · en-IN · REST" />
      <B x={740} y={95} w={200} h={62} title="Gnani TTS" sub="timbre-v3.0 · voice Sunaina" />
      <B x={740} y={170} w={200} h={62} title="LLM gateway" sub={"Groq (primary) → OpenRouter\n(fallback)"} />
      <B x={740} y={245} w={200} h={52} title="SMTP" sub="invites · reminders · summaries" dashed />

      <A d="M210,61 L250,85" />
      <A d="M210,151 L250,128" />
      <A d="M400,90 L450,90" label="HTTPS" lx={425} ly={82} />
      <A d="M210,165 C330,210 390,175 450,160" label="WebSocket + REST (bearer)" lx={318} ly={206} />
      <A d="M680,51 L740,51" />
      <A d="M680,110 L740,126" />
      <A d="M680,160 L740,200" />
      <A d="M680,255 L740,268" dashed />
      <A d="M505,180 L505,215" />
      <A d="M480,285 L360,330" />
      <A d="M540,285 L515,330" />
      <A d="M680,168 C722,200 722,290 712,330" label="encrypted chunks" lx={655} ly={318} />
      <A d="M470,180 C380,240 330,290 325,330" />
      <text x={20} y={430} className="fill-muted-foreground" fontSize={11}>Solid boxes run today. Dashed: optional (SMTP is configured per environment; tests use a file outbox).</text>
    </svg>
  );
}

function TurnDiagram() {
  const lanes = ["Candidate browser", "FastAPI /ws/interview", "Gnani STT", "PostgreSQL", "LLM gateway", "Gnani TTS"];
  const X = (i: number) => 80 + i * 160;
  const steps: [number, number, string, number][] = [
    [0, 1, "utterance audio frames {turn_id}", 80],
    [1, 2, "audio (≤28 s chunks)", 115],
    [2, 1, "transcript (failure → text input)", 150],
    [1, 3, "Phase A: lock row, store answer", 185],
    [1, 4, "Phase B: analyse + phrase (no DB held)", 220],
    [4, 1, "next question (blueprint fallback)", 255],
    [1, 3, "Phase C: write reply, advance state", 290],
    [1, 5, "reply text", 325],
    [5, 1, "speech audio", 360],
    [1, 0, "interviewer turn + audio", 395],
  ];
  return (
    <svg viewBox="0 0 960 430" className="w-full h-auto" role="img" aria-label="Sequence diagram of one interview turn">
      <Defs />
      {lanes.map((l, i) => (
        <g key={l}>
          <rect x={X(i) - 70} y={15} width={140} height={34} rx={6} className={i === 1 ? "fill-primary/10 stroke-primary" : "fill-background stroke-border"} strokeWidth={1.4} />
          <text x={X(i)} y={37} textAnchor="middle" fontSize={11.5} fontWeight={600} className="fill-foreground">{l}</text>
          <line x1={X(i)} y1={49} x2={X(i)} y2={415} className="stroke-border" strokeDasharray="3 4" />
        </g>
      ))}
      {steps.map(([a, b, label, y], i) => {
        const x1 = X(a), x2 = X(b), dir = x2 > x1 ? -6 : 6;
        return (
          <g key={i}>
            <path d={`M${x1},${y} L${x2 + dir},${y}`} className="stroke-muted-foreground" strokeWidth={1.4} markerEnd="url(#arrow)" />
            <text x={(x1 + x2) / 2} y={y - 5} textAnchor="middle" fontSize={10.5} className="fill-muted-foreground">{label}</text>
          </g>
        );
      })}
    </svg>
  );
}

function StateDiagram() {
  const main = ["invited", "waiting", "consent", "setup", "ready", "active"];
  const loop = ["speaking", "listening", "processing"];
  return (
    <svg viewBox="0 0 960 300" className="w-full h-auto" role="img" aria-label="Interview state machine">
      <Defs />
      {main.map((s, i) => (
        <g key={s}>
          <B x={20 + i * 125} y={30} w={105} h={40} title={s} accent={s === "active"} />
          {i < main.length - 1 && <A d={`M${125 + i * 125},50 L${145 + i * 125},50`} />}
        </g>
      ))}
      {loop.map((s, i) => <B key={s} x={560 + i * 135} y={130} w={115} h={40} title={s} accent />)}
      <A d="M695,70 L620,130" />
      <A d="M675,150 L695,150" />
      <A d="M810,150 L830,150" />
      <A d="M887,130 C887,95 680,95 620,128" label="next question" lx={760} ly={100} />
      <B x={20} y={130} w={150} h={40} title="declined" sub="" />
      <A d="M290,70 L120,130" label="no consent" lx={190} ly={98} />
      <B x={560} y={225} w={115} h={40} title="paused" />
      <B x={700} y={225} w={115} h={40} title="reconnecting" />
      <B x={835} y={225} w={105} h={40} title="completed" accent />
      <B x={300} y={225} w={115} h={40} title="withdrawn" />
      <A d="M600,170 L600,225" />
      <A d="M757,170 L757,225" />
      <A d="M870,170 L885,225" />
      <A d="M560,165 C470,190 430,210 415,232" label="'I want to stop'" lx={470} ly={190} />
      <text x={20} y={290} fontSize={11} className="fill-muted-foreground">Transitions are validated server-side (conversation_state.py). paused = a required camera/screen is missing; reconnecting resumes the pending question; withdrawn and declined are terminal.</text>
    </svg>
  );
}

function RecordingDiagram() {
  return (
    <svg viewBox="0 0 960 200" className="w-full h-auto" role="img" aria-label="Recording pipeline">
      <Defs />
      <B x={10} y={60} w={150} h={70} title="Consent" sub={"read aloud + shown\nnothing recorded before"} />
      <B x={190} y={60} w={160} h={70} title="MediaRecorder" sub={"camera + mic (+ screen)\n5 s chunks, REC badge"} />
      <B x={380} y={60} w={160} h={70} title="Upload API" sub={"sequence-checked\nsize + type limits"} accent />
      <B x={570} y={60} w={160} h={70} title="AES-256-GCM" sub={"encrypted by the app\nkey fingerprint guard"} accent />
      <B x={760} y={20} w={190} h={60} title="Local disk" sub="dev · or demo (labelled)" dashed />
      <B x={760} y={110} w={190} h={60} title="S3 / Cloudflare R2" sub="private bucket · durable" />
      <A d="M160,95 L190,95" /><A d="M350,95 L380,95" /><A d="M540,95 L570,95" />
      <A d="M730,85 L760,55" /><A d="M730,105 L760,135" />
      <text x={10} y={190} fontSize={11} className="fill-muted-foreground">Playback: short-lived signed link, checked against the recruiter&apos;s account and organisation, audited. Deleted after 7 days by default (max 10), on erasure, or on withdrawal.</text>
    </svg>
  );
}

function EvalGraphDiagram() {
  return (
    <svg viewBox="0 0 960 190" className="w-full h-auto" role="img" aria-label="LangGraph evaluation agent graph">
      <Defs />
      <B x={10} y={65} w={90} h={44} title="START" />
      <B x={130} y={55} w={170} h={64} title="gather_evidence" sub={"answers by competency\ninjection screening"} />
      <B x={340} y={10} w={170} h={64} title="propose_scores" sub={"LLM · schema-validated\nscores, quotes, gaps"} accent />
      <B x={550} y={55} w={180} h={64} title="verify_and_score" sub={"drop invented quotes\nno quote → not assessed"} accent />
      <B x={760} y={55} w={110} h={64} title="finalize" sub={"withdrawal flags"} />
      <B x={890} y={65} w={60} h={44} title="END" />
      <A d="M100,87 L130,87" />
      <A d="M300,75 L340,50" label="evidence" lx={305} ly={52} />
      <A d="M510,50 L550,75" />
      <A d="M300,105 C380,160 480,160 550,110" label="no evidence: skip the model" lx={425} ly={168} dashed />
      <A d="M730,87 L760,87" /><A d="M870,87 L890,87" />
    </svg>
  );
}

export default function ArchitecturePage() {
  const toc: [string, string][] = [["system", "System"], ["agents", "AI agents"], ["deploy", "Current vs future"], ["turn", "Interview turn"], ["state", "State machine"],
    ["eval", "Evaluation"], ["recording", "Recording"], ["security", "Security"], ["capacity", "Capacity"]];
  return (
    <div className="min-h-screen bg-background">
      <nav className="sticky top-0 z-20 border-b border-border/40 bg-background/90 backdrop-blur">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <Link href="/" className="flex items-center gap-2 shrink-0">
              <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
                <span className="text-primary-foreground font-bold text-sm">R</span>
              </div>
              <span className="font-semibold">Rec-sol</span>
            </Link>
            <span className="text-muted-foreground">/</span>
            <span className="text-sm truncate">Architecture</span>
          </div>
          <div className="flex items-center gap-4 text-sm">
            <a href={REPO} className="text-muted-foreground hover:text-foreground">GitHub</a>
            <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">Dashboard</Link>
          </div>
        </div>
        <div className="max-w-6xl mx-auto px-4 sm:px-6 pb-2 flex gap-1 overflow-x-auto text-xs">
          {toc.map(([id, label]) => (
            <a key={id} href={`#${id}`} className="shrink-0 rounded-md px-2.5 py-1 text-muted-foreground hover:bg-muted hover:text-foreground">{label}</a>
          ))}
        </div>
      </nav>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-10 sm:py-14">
        <header className="mb-12">
          <h1 className="text-3xl sm:text-4xl font-bold mb-3">System architecture</h1>
          <p className="text-muted-foreground text-base sm:text-lg max-w-3xl">
            An AI technical screening platform: recruiters approve a question blueprint, candidates take a turn-based voice
            interview (Gnani speech-to-text and text-to-speech, LLM-phrased questions), and a separate evaluator scores only
            what the transcript evidences. Recruiters make every decision. This page describes what runs today and marks
            what is future design.
          </p>
          <div className="mt-5 flex flex-wrap gap-2 text-xs">
            {["Next.js 16 · Vercel", "FastAPI · Render", "PostgreSQL 16", "Redis", "Gnani STT + TTS", "Groq → OpenRouter", "LangGraph", "AES-256-GCM media"].map((t) => (
              <span key={t} className="rounded-full border px-3 py-1 text-muted-foreground">{t}</span>
            ))}
          </div>
        </header>

        <Section id="system" title="System overview" lead="Every component in this diagram is in the repository and running in the current deployment.">
          <Diagram label="Runtime components and how they talk. The API is stateless; all interview state lives in PostgreSQL, coordination in Redis.">
            <SystemDiagram />
          </Diagram>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4 mt-5">
            <Card title="Frontend (Next.js)">
              <p>Recruiter dashboard (jobs, blueprint editor, campaigns, templates, review and comparison) and the candidate room.</p>
              <p>Sign-in calls go through a same-origin <code>/api/auth/*</code> rewrite so the HttpOnly refresh cookie is first-party (works in Safari). Access tokens live in memory only.</p>
            </Card>
            <Card title="API (FastAPI)">
              <p>REST for recruiters, a WebSocket per live interview. Stateless: any instance can serve any request.</p>
              <p>Alembic migrations run on start. Startup refuses production without required secrets.</p>
            </Card>
            <Card title="Workers">
              <p><b className="text-foreground">Evaluation worker</b>: consumes the Redis queue after an interview ends, retries with backoff, never invents scores on provider failure.</p>
              <p><b className="text-foreground">Jobs worker</b>: resume imports, automatic reminders (every 15 min, Redis lock), retention purge.</p>
            </Card>
            <Card title="PostgreSQL">
              <p>Source of truth: organisations, users, jobs, versioned blueprints, candidates, every turn, evaluations with evidence rows, recruiter reviews, audit log.</p>
            </Card>
            <Card title="Redis">
              <p>Per-candidate session locks, rate limits, distributed slots for LLM / STT / TTS calls, the evaluation queue, single-use refresh tokens.</p>
            </Card>
            <Card title="Providers">
              <p><b className="text-foreground">Gnani</b> STT (prisma-v3.0) and TTS (timbre-v3.0), en-IN.</p>
              <p><b className="text-foreground">LLM</b>: Groq <code>gpt-oss-120b</code> first, OpenRouter fallback; per-provider circuit breaker; outputs validated with Pydantic.</p>
            </Card>
          </div>
        </Section>

        <Section id="agents" title="AI agents" lead="Two agents with different jobs and different freedom. The interviewer converses; the evaluator judges. Neither sees the other's reasoning, and neither makes the hiring decision.">
          <div className="grid lg:grid-cols-2 gap-4">
            <Card title="Interviewer agent" tag="real-time">
              <p><b className="text-foreground">Loop per turn:</b> perceive (Gnani STT, intent: answer, repeat, clarify, explain a term, break, question about the process, stop) → plan → act (LLM phrasing, Gnani TTS) → persist state.</p>
              <p><b className="text-foreground">Actions:</b> next core question, follow-up probe (max 2 per question), probe an unverified resume claim, repeat, rephrase, explain, answer a process question, break and resume, confirm withdrawal, close when the time budget is used.</p>
              <p><b className="text-foreground">Guardrails:</b> the approved blueprint fixes which competency comes next, its rubric and difficulty; the LLM may only phrase and decide whether one more probe would improve the evidence. A withdrawal is detected by rules before any model call. Every action is a validated state-machine transition.</p>
              <p>Hand-built rather than framework-driven on purpose: a live voice turn needs tight latency control, and fairness needs the same blueprint for every candidate, not open-ended autonomy.</p>
            </Card>
            <Card title="Evaluation agent" tag="LangGraph">
              <p>An explicit <b className="text-foreground">LangGraph</b> state graph (<code>app/agents/evaluation_graph.py</code>), run by the evaluation worker after the interview, on the transcript only.</p>
              <p>The model proposes; code decides. The LLM node is skipped entirely when there is no candidate evidence, and its output must survive deterministic verification before it becomes a score.</p>
              <p>Provider errors propagate to the worker, which retries with backoff, so a failure never becomes a made-up score.</p>
            </Card>
          </div>
          <div className="mt-4">
            <Diagram label="The evaluation agent's graph (nodes and edges as compiled by LangGraph)." minWidth={760}>
              <EvalGraphDiagram />
            </Diagram>
          </div>
        </Section>

        <Section id="deploy" title="Current deployment vs future scaling" lead="What is live now is a small, free-tier deployment. The scaling design is how the same code would be deployed for volume; it has not been run in production.">
          <div className="grid md:grid-cols-2 gap-4">
            <Card title="Running today" tag="live">
              <p>Vercel: Next.js frontend. Render (free tier): one Docker web service that runs the API <i>and</i> both workers in one container, a managed PostgreSQL and a managed Redis (key-value).</p>
              <p>Recording storage: encrypted chunks on the instance disk, reported as <b className="text-foreground">ephemeral (demo storage)</b> by <code>/api/ready</code> and in Settings: erased on each deploy. Real hiring requires switching to S3/R2 (one config change).</p>
              <p>Free instances sleep when idle (first request can take ~50 s). Groq free tier: about 8,000 tokens per minute, so only a few interviews can be evaluated at once.</p>
              <p>Language: English (India) only.</p>
            </Card>
            <Card title="Scaling design" tag="future">
              <p>N API instances behind a WebSocket-capable load balancer, workers as separate autoscaled services, managed Postgres with a connection pooler, Redis with persistence, S3/R2 with a 10-day lifecycle rule.</p>
              <p>The code already supports this: no in-process state, Redis locks and leases with expiry, idempotent turns (turn_id), bounded queues and retries.</p>
              <p>The real ceiling is provider quota: each active voice interview needs LLM, STT and TTS capacity. Paid tiers and agreed rate limits are prerequisites.</p>
              <p><b className="text-foreground">Not claimed:</b> thousands of simultaneous voice interviews. No production load test has been run.</p>
            </Card>
          </div>
        </Section>

        <Section id="turn" title="Data flow: one interview turn" lead="Hands-free voice: a voice-activity detector in the browser streams the answer's audio to the server while the candidate speaks and marks where it ends; Gnani transcribes the finished answer. If the candidate talks over the interviewer, playback stops at once (barge-in) and the new answer is taken. Recognition runs per answer, not word-by-word streaming.">
          <Diagram label="One answer → next question. A Redis per-candidate lock serialises turns across instances; a repeated turn_id replays the stored reply instead of creating a second one." minWidth={760}>
            <TurnDiagram />
          </Diagram>
          <div className="grid sm:grid-cols-3 gap-4 mt-5">
            <Card title="No DB held during AI calls">Phase A locks and stores, Phase B calls providers with no database connection, Phase C writes. A slow provider cannot exhaust the connection pool.</Card>
            <Card title="Failures degrade, never invent">STT failure → the candidate is offered typing; nothing is stored as their answer. LLM failure → the blueprint&apos;s own wording is used. TTS failure → text only.</Card>
            <Card title="Recovery">All progress is in Postgres. The client reconnects with backoff and the server re-asks the pending question. A second tab takes over the session so two tabs never answer at once.</Card>
          </div>
        </Section>

        <Section id="state" title="Interview state machine" lead="The approved blueprint decides which competency comes next; the LLM only phrases the question and may add up to two follow-ups.">
          <Diagram label="Persisted conversation states (models.ConversationState).">
            <StateDiagram />
          </Diagram>
        </Section>

        <Section id="eval" title="Evidence-based evaluation" lead="The evaluation agent (LangGraph, above) runs in the worker after the interview. It sees the transcript, not the resume, and it never decides.">
          <div className="grid md:grid-cols-4 gap-3 items-stretch">
            {[
              ["1. Transcript", "candidate turns grouped by competency; requests and the withdrawal are never evidence"],
              ["2. LLM proposal", "score 1–5, quotes, expected vs missing concepts, confidence — validated schema"],
              ["3. Verification", "quotes not in the candidate's own words are dropped; no verified quote → not assessed, no score"],
              ["4. Deterministic result", "weighted score and coverage; below required coverage → insufficient evidence"],
            ].map(([t, d]) => (
              <div key={t} className="rounded-lg border bg-card p-4">
                <p className="font-semibold text-sm mb-1">{t}</p>
                <p className="text-xs text-muted-foreground">{d}</p>
              </div>
            ))}
          </div>
          <div className="grid sm:grid-cols-2 gap-4 mt-4">
            <Card title="Human in the loop">The recruiter sees every score next to the quotes behind it, can override with a reason, and makes the advance / hold / reject decision. Every decision is audited.</Card>
            <Card title="Regression benchmark (synthetic)">Ten scenarios (strong, weak, incorrect, prompt injection, withdrawal, insufficient evidence…) check consistency and rule compliance. These are developer-written cases, <b className="text-foreground">not an accuracy measurement</b>; no human-reviewed accuracy figure is claimed.</Card>
          </div>
        </Section>

        <Section id="recording" title="Encrypted recording and storage abstraction" lead="Recording starts only after consent and is shown by a REC badge whenever it runs.">
          <Diagram label="Recording pipeline. One storage interface with two backends; the status is reported honestly (durable, ephemeral, local_dev, disabled, error, key_mismatch).">
            <RecordingDiagram />
          </Diagram>
          <div className="grid sm:grid-cols-3 gap-4 mt-5">
            <Card title="Encrypted before storage">Each chunk is AES-256-GCM encrypted by the app, so a bucket only ever holds ciphertext. A stored key fingerprint stops recording if the key ever changes.</Card>
            <Card title="Never silently ephemeral">Production on local disk records only with an explicit demo opt-in, and is labelled as such. Without it, recording is off.</Card>
            <Card title="Retention">7 days by default, 10 maximum, enforced by the jobs worker; withdrawal and erasure delete the objects.</Card>
          </div>
        </Section>

        <Section id="security" title="Security and privacy">
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
            <Card title="Recruiters">Short-lived JWT access tokens in memory; HttpOnly refresh cookie, single-use with reuse detection, revoked on sign-out. Every query scoped to the organisation (enforced in the app; Postgres row-level security is not enabled). Audit log for approvals, invites, bulk actions and decisions.</Card>
            <Card title="Candidates">Invite tokens are random, stored hashed, expiring and revoked when reissued. A session token is bound to one candidate and required on the WebSocket. Resume and answer text are treated as untrusted data in prompts.</Card>
            <Card title="Proctoring, honestly">Tab switches, fullscreen exits and a stopped camera are detected and logged; a missing required camera pauses the interview. Browsers cannot block Alt+Tab, lock the OS or detect second devices, and the product does not claim to.</Card>
          </div>
        </Section>

        <Section id="capacity" title="Measured capacity (lab, not production)" lead="Four API instances on one 8-core laptop with shared Postgres and Redis and a MOCK LLM (1.5 s per call, 200 slots). This tests the connection and locking design, not providers.">
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full min-w-[560px] text-sm">
              <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
                <tr><th className="p-3">Connected sockets</th><th className="p-3">Simultaneous turns</th><th className="p-3">Turn p95</th><th className="p-3">Result</th></tr>
              </thead>
              <tbody className="[&_td]:p-3 [&_tr]:border-t">
                <tr><td>100</td><td>100</td><td>3.2 s</td><td>all turns completed</td></tr>
                <tr><td>1,000</td><td>1,000</td><td>15.7 s</td><td>all turns completed</td></tr>
                <tr><td>5,000</td><td>2,000</td><td>30.9 s</td><td>all completed; 432 got &quot;busy&quot; and succeeded on retry</td></tr>
                <tr><td>20,000</td><td>1,000</td><td>16.9 s</td><td>2 of 3 runs clean; 1 run lost 11% of idle sockets at 98% host CPU</td></tr>
              </tbody>
            </table>
          </div>
          <p className="text-sm text-muted-foreground mt-3 max-w-3xl">
            These numbers show that holding many connections is an infrastructure problem the design handles; they do
            <b className="text-foreground"> not</b> show that many simultaneous voice interviews work. That depends on LLM,
            STT and TTS quota, which on the current free tiers allows only a handful at a time. No 10,000-interview claim is
            made.
          </p>
        </Section>

        <footer className="border-t pt-6 text-sm text-muted-foreground flex flex-wrap gap-x-6 gap-y-2">
          <a className="hover:text-foreground" href={REPO}>Source on GitHub</a>
          <a className="hover:text-foreground" href={`${REPO}/blob/main/documentation/ARCHITECTURE.md`}>ARCHITECTURE.md</a>
          <a className="hover:text-foreground" href={`${REPO}/blob/main/documentation/SECURITY.md`}>SECURITY.md</a>
          <a className="hover:text-foreground" href={`${REPO}/blob/main/documentation/TESTING.md`}>TESTING.md</a>
          <a className="hover:text-foreground" href={`${REPO}/blob/main/documentation/KNOWN_LIMITATIONS.md`}>KNOWN_LIMITATIONS.md</a>
        </footer>
      </main>
    </div>
  );
}
