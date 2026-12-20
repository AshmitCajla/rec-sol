import Link from "next/link";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-12">
      <h2 className="text-2xl font-bold mb-4">{title}</h2>
      {children}
    </section>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg border bg-card p-5">
      <h3 className="font-semibold mb-2">{title}</h3>
      <div className="text-sm text-muted-foreground space-y-1.5">{children}</div>
    </div>
  );
}

const Box = ({ children, accent }: { children: React.ReactNode; accent?: boolean }) => (
  <div className={`rounded-md border px-3 py-2 text-center text-xs ${accent ? "border-primary/50 bg-primary/5" : "bg-card"}`}>{children}</div>
);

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
          <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground">Dashboard</Link>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-6 py-12">
        <h1 className="text-3xl font-bold mb-2">System architecture</h1>
        <p className="text-muted-foreground text-lg mb-10">
          What is built and what has been measured, as of December 2026. Details: <code>docs/AUDIT.md</code>, <code>docs/LOAD_TEST.md</code>, <code>docs/DEPLOYMENT.md</code>, <code>docs/KNOWN_LIMITATIONS.md</code>.
        </p>

        <Section title="Hiring workflow">
          <div className="grid grid-cols-2 md:grid-cols-6 gap-2 items-center">
            {["Create job", "Draft blueprint (template or AI)", "HR edits and approves", "Upload resumes / add candidates", "HR verifies profiles, sends invites", "Interview → evaluation → human decision"].map((s, i) => (
              <Box key={s} accent={i === 2 || i === 5}>{s}</Box>
            ))}
          </div>
          <p className="text-sm text-muted-foreground mt-3">
            Invites and share links are refused until the blueprint is approved. After the first candidate starts, the blueprint is locked, so every candidate is measured against the same questions and weights.
          </p>
        </Section>

        <Section title="Runtime components">
          <div className="grid md:grid-cols-3 gap-3 mb-4">
            <Box>Browser (Next.js)<br />recruiter dashboard · candidate interview room</Box>
            <Box accent>Load balancer (WebSocket-capable)</Box>
            <Box>Web instances × N (FastAPI, stateless)<br />REST + /ws/interview</Box>
            <Box>PostgreSQL<br />source of truth: interviews, turns, evaluations, audit log</Box>
            <Box accent>Redis<br />session registry · locks · LLM limiter · rate limits · eval queue</Box>
            <Box>Evaluation worker × M<br />consumes queue, retries with backoff</Box>
          </div>
          <div className="grid md:grid-cols-3 gap-3">
            <Card title="Interview engine">
              <p>The approved blueprint decides the next question and its competency. The LLM only phrases it and may add up to two follow-ups per question.</p>
              <p>No database connection is held during LLM calls: each turn is a locked read, a call with no DB, then a locked write.</p>
            </Card>
            <Card title="Evaluation engine (separate)">
              <p>Runs in the worker after completion. It sees only the transcript, never the resume.</p>
              <p>Quotes that don&apos;t appear in the candidate&apos;s own words are discarded. A competency without verified evidence is marked <em>not assessed</em>, with no score.</p>
              <p>The overall score and recommendation are computed deterministically from weights and coverage.</p>
            </Card>
            <Card title="LLM gateway">
              <p>Groq first, OpenRouter as fallback, with a per-provider circuit breaker (60 s after a 429).</p>
              <p>A Redis lease semaphore caps in-flight calls <strong>across all instances</strong>. When it&apos;s full, the turn gets <code>busy</code> and the client retries with the same <code>turn_id</code>.</p>
            </Card>
          </div>
        </Section>

        <Section title="A turn, end to end">
          <ol className="text-sm text-muted-foreground space-y-1.5 list-decimal pl-5">
            <li>Client sends <code>candidate_answer</code> with a UUID <code>turn_id</code> (text, or audio → Gnani STT; an STT failure is an error, never stored text).</li>
            <li>A Redis per-candidate lock makes sure only one turn is processed at a time, whichever instance holds the socket.</li>
            <li>Phase A: <code>SELECT … FOR UPDATE</code> on the conversation, then store the answer. A duplicate <code>turn_id</code> replays the stored reply instead.</li>
            <li>Phase B: LLM analysis and phrasing under the global limiter. On provider failure it falls back to the blueprint&apos;s wording.</li>
            <li>Phase C: write the reply and advance the question index, coverage and timing. On completion, enqueue the evaluation.</li>
          </ol>
        </Section>

        <Section title="Recovery">
          <div className="grid md:grid-cols-2 gap-3">
            <Card title="Disconnects">
              <p>All progress is in Postgres. The client reconnects with exponential backoff, reloads the transcript, and the server re-asks the pending question.</p>
              <p>A second tab takes over the session (code 4409), so two tabs can&apos;t answer at once.</p>
            </Card>
            <Card title="Saturation">
              <p>Full LLM slots, an exhausted DB pool or a Redis hiccup all produce a retryable <code>busy</code> or a 1013 close, never a dropped interview.</p>
              <p>Locks and limiter slots are leases with expiry, so a crashed instance can&apos;t leak capacity.</p>
            </Card>
          </div>
        </Section>

        <Section title="Security">
          <div className="grid md:grid-cols-2 gap-3">
            <Card title="Recruiters">
              <p>JWT access and refresh tokens; refresh re-checks that the user is still active.</p>
              <p>Every recruiter query is scoped by organization. Other tenants&apos; IDs return 404. This is enforced in the app; Postgres row-level security is not enabled.</p>
              <p>Audit log entries for blueprint approval, uploads, profile edits, invites and decisions.</p>
            </Card>
            <Card title="Candidates">
              <p>A personal invite issues a candidate session token scoped to one candidate (24 h). It is required on every candidate route and as the first WebSocket message.</p>
              <p>Rate limits on login, signup, invite lookup and share-link registration. Share-link <code>max_uses</code> is enforced atomically.</p>
              <p>Resume and answer text are wrapped as untrusted data in prompts. Resumes affect question phrasing only after HR verifies the profile.</p>
            </Card>
          </div>
        </Section>

        <Section title="Proctoring: what browsers can and cannot do">
          <div className="grid md:grid-cols-3 gap-3">
            <Card title="Detected and logged">
              <p>Tab hidden, window blur, fullscreen exit, devtools shortcuts, camera or screen share stopped. Deduplicated on both client and server.</p>
            </Card>
            <Card title="Enforced">
              <p>In <em>standard</em> mode the camera is required; in <em>strict</em> mode, camera plus screen share. Losing one <strong>pauses the interview server-side</strong> until it comes back. Per-candidate accommodations lift these requirements.</p>
            </Card>
            <Card title="Not possible">
              <p>Blocking Alt+Tab or Cmd+Tab, locking the OS, detecting second devices, or confirming a whole-monitor share on Firefox and Safari (logged as unverified). Nothing is recorded.</p>
            </Card>
          </div>
        </Section>

        <Section title="Measured capacity">
          <p className="text-sm text-muted-foreground mb-3">
            Four instances on one 8-core laptop with shared Postgres and Redis, and a mock LLM at 1.5 s per call with 200 global slots:
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-sm border">
              <thead className="bg-muted/40 text-xs"><tr>{["Connected sessions", "Simultaneous turns", "Turns OK", "Turn p95", "Result"].map((h) => <th key={h} className="p-2 text-left">{h}</th>)}</tr></thead>
              <tbody>
                {[
                  ["100", "100", "100", "3.2 s", "clean"],
                  ["1,000", "1,000", "1,000", "15.7 s", "clean"],
                  ["5,000", "2,000", "2,000", "30.9 s", "clean; 432 turns got busy and succeeded on retry"],
                  ["20,000", "1,000", "1,000", "16.9 s", "2 of 3 runs clean; 1 run lost 11% of idle sockets at 98% host CPU"],
                ].map((r) => <tr key={r[0]} className="border-t">{r.map((c, i) => <td key={i} className="p-2">{c}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
          <p className="text-sm text-muted-foreground mt-3">
            Holding 20,000 connections is an infrastructure problem, and it&apos;s solved here. Serving 20,000 <em>active</em> voice interviews depends on provider quota: about 300 LLM turns per second plus matching STT/TTS. The free Groq tier allows about 1,000 output tokens per minute, roughly 2 turns per minute in total.
          </p>
        </Section>
      </div>
    </div>
  );
}
