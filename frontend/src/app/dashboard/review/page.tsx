"use client";

import { useCallback, useEffect, useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { api, type Candidate, type Evaluation, type Interview } from "@/lib/api";

type Comparison = Awaited<ReturnType<typeof api.getComparison>>;
type Review = Awaited<ReturnType<typeof api.listReviews>>[number];
type Turn = Awaited<ReturnType<typeof api.getTranscript>>[number];
type Violation = Awaited<ReturnType<typeof api.getViolations>>[number];

const REC: Record<string, { label: string; style: string }> = {
  strong_advance: { label: "Strong advance", style: "bg-green-500/10 text-green-500 border-green-500/20" },
  advance: { label: "Advance", style: "bg-blue-500/10 text-blue-500 border-blue-500/20" },
  borderline: { label: "Borderline", style: "bg-yellow-500/10 text-yellow-500 border-yellow-500/20" },
  reject: { label: "Reject", style: "bg-red-500/10 text-red-500 border-red-500/20" },
  insufficient_data: { label: "Insufficient evidence", style: "bg-muted text-muted-foreground border-border" },
};

const pretty = (s: string) => s.replace(/_/g, " ");

export default function ReviewPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <ReviewContent />
    </Suspense>
  );
}

function CandidateDetail({ candidateId }: { candidateId: string }) {
  const [evaluation, setEvaluation] = useState<Evaluation | null | undefined>(undefined);
  const [reviews, setReviews] = useState<Review[]>([]);
  const [transcript, setTranscript] = useState<Turn[]>([]);
  const [violations, setViolations] = useState<Violation[]>([]);
  const [tab, setTab] = useState<"evidence" | "transcript">("evidence");
  const [decision, setDecision] = useState("");
  const [feedback, setFeedback] = useState("");
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() =>
    Promise.all([
      api.getEvaluation(candidateId).catch(() => null),
      api.getTranscript(candidateId).catch(() => []),
      api.getViolations(candidateId).catch(() => []),
    ]).then(([ev, tr, vi]) => {
      setEvaluation(ev);
      setTranscript(tr);
      setViolations(vi);
      if (ev) api.listReviews(ev.id).then(setReviews).catch(() => setReviews([]));
    }), [candidateId]);

  useEffect(() => {
    load();
  }, [load]);

  const submit = async () => {
    if (!evaluation || !feedback.trim()) return;
    try {
      await api.addReview(evaluation.id, { feedback: feedback.trim(), ...(decision ? { decision } : {}) });
      setFeedback("");
      setDecision("");
      setNote("Decision recorded.");
      load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Failed to save");
    }
  };

  const reevaluate = async () => {
    try {
      await api.requestEvaluation(candidateId);
      setNote("Re-evaluation queued. Refresh in a minute; previous versions are kept.");
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Failed");
    }
  };

  if (evaluation === undefined) return <p className="py-16 text-center text-muted-foreground">Loading…</p>;

  return (
    <div className="space-y-6">
      {!evaluation ? (
        <div className="rounded-lg border p-6 text-center text-sm text-muted-foreground space-y-3">
          <p>No evaluation yet. It is generated in the background after the interview ends.</p>
          <button onClick={reevaluate} className="text-primary hover:underline">Queue evaluation</button>
        </div>
      ) : (
        <div className="flex items-start justify-between gap-6">
          <div>
            <h2 className="text-xl font-bold">AI evaluation <span className="text-sm font-normal text-muted-foreground">v{evaluation.version}</span></h2>
            <p className="text-xs text-muted-foreground mt-1">
              {evaluation.model_provider}/{evaluation.model_name} · prompt {evaluation.prompt_version} · rubric {evaluation.rubric_version}
            </p>
            {evaluation.summary && <p className="text-sm mt-3 max-w-2xl">{evaluation.summary}</p>}
            <p className="text-xs text-muted-foreground mt-2">
              This is decision support only. Scores use quotes verified against the transcript; competencies without evidence are marked not assessed.
            </p>
          </div>
          <div className="text-right shrink-0">
            <span className={`inline-flex rounded-full border px-3 py-1 text-sm font-medium ${REC[evaluation.overall_recommendation]?.style || ""}`}>
              {REC[evaluation.overall_recommendation]?.label || evaluation.overall_recommendation}
            </span>
            <div className="text-2xl font-bold mt-1">{evaluation.overall_score != null ? `${evaluation.overall_score.toFixed(1)}/5` : "—"}</div>
            <div className="text-xs text-muted-foreground">evidence coverage {Math.round((evaluation.coverage ?? 0) * 100)}%</div>
            <button onClick={reevaluate} className="text-xs text-primary hover:underline mt-1">Re-run evaluation</button>
          </div>
        </div>
      )}

      {note && <div className="rounded-md border bg-muted px-3 py-2 text-sm">{note}</div>}

      <div className="flex gap-4 border-b text-sm">
        {(["evidence", "transcript"] as const).map((t) => (
          <button key={t} onClick={() => setTab(t)} className={`pb-2 capitalize ${tab === t ? "border-b-2 border-primary font-medium" : "text-muted-foreground"}`}>{t}</button>
        ))}
      </div>

      {tab === "evidence" && evaluation && (
        <div className="space-y-4">
          {evaluation.evidence.map((ev) => (
            <div key={ev.competency} className={`rounded-lg border bg-card p-5 ${ev.status === "not_assessed" ? "opacity-70" : ev.status === "attempted_unscored" ? "border-amber-500/40" : ""}`}>
              <div className="flex items-center justify-between mb-2">
                <div>
                  <h3 className="font-semibold capitalize">{pretty(ev.competency)}</h3>
                  <p className="text-xs text-muted-foreground">
                    Weight {Math.round(ev.weight * 100)}%{typeof ev.attempts === "number" ? ` · ${ev.attempts} answer${ev.attempts === 1 ? "" : "s"}` : ""}
                  </p>
                </div>
                {ev.status === "not_assessed" ? (
                  <span className="text-xs rounded-full bg-muted px-2 py-0.5">Not assessed (never asked or answered)</span>
                ) : ev.status === "attempted_unscored" ? (
                  <span className="text-xs rounded-full bg-amber-500/10 text-amber-600 px-2 py-0.5">Answered, not scored: needs your review</span>
                ) : (
                  <div className="flex items-center gap-3">
                    <span className="text-xs text-muted-foreground">{ev.confidence} confidence</span>
                    <span className="text-xl font-bold">{ev.score}/5</span>
                  </div>
                )}
              </div>
              {ev.explanation && <p className="text-sm text-muted-foreground mb-2">{ev.explanation}</p>}
              {ev.evidence_quotes.map((q, i) => (
                <blockquote key={i} className="border-l-2 border-primary/30 pl-3 py-1 my-1 text-sm italic">&ldquo;{q}&rdquo;</blockquote>
              ))}
              {ev.missing_concepts.length > 0 && (
                <p className="text-xs text-muted-foreground mt-2">Missing: {ev.missing_concepts.join(", ")}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {tab === "transcript" && (
        <div className="space-y-2 text-sm">
          {transcript.map((m, i) => (
            <div key={i} className={`rounded-md px-3 py-2 ${m.role === "candidate" ? "bg-primary/5 ml-8" : "bg-muted mr-8"}`}>
              <div className="text-[10px] uppercase tracking-wide text-muted-foreground mb-0.5">
                {m.role}{m.kind ? ` · ${m.kind}` : ""}{m.competency ? ` · ${pretty(m.competency)}` : ""}
              </div>
              {m.content}
            </div>
          ))}
          {transcript.length === 0 && <p className="text-muted-foreground">No transcript.</p>}
        </div>
      )}

      {violations.length > 0 && (
        <div className="rounded-lg border p-5">
          <h3 className="font-semibold mb-1">Proctoring events ({violations.length})</h3>
          <p className="text-xs text-muted-foreground mb-3">Browser signals only. They can have innocent causes (notifications, accessibility tools) and should be reviewed, not treated as proof.</p>
          <div className="space-y-1 text-sm">
            {violations.map((v) => (
              <div key={v.id} className="flex gap-3">
                <span className="text-xs rounded bg-muted px-2 py-0.5">{pretty(v.type)}</span>
                <span className="text-muted-foreground flex-1">{v.details}</span>
                {v.timestamp && <span className="text-xs text-muted-foreground">{new Date(v.timestamp).toLocaleTimeString()}</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {evaluation && (
        <div className="rounded-lg border bg-card p-5 space-y-3">
          <h3 className="font-semibold">Hiring decision</h3>
          {reviews.length > 0 && (
            <div className="space-y-2 text-sm">
              {reviews.map((r) => (
                <div key={r.id} className="rounded-md bg-muted/40 px-3 py-2">
                  <span className="text-xs text-muted-foreground">{new Date(r.created_at).toLocaleString()}</span>
                  {r.decision && <span className="ml-2 text-xs font-medium uppercase">{r.decision}</span>}
                  <p>{r.feedback}</p>
                </div>
              ))}
            </div>
          )}
          <div className="flex gap-2">
            {[["advance", "Advance"], ["hold", "Hold"], ["reject", "Reject"], ["reinterview", "Request another interview"]].map(([d, label]) => (
              <button key={d} onClick={() => setDecision(decision === d ? "" : d)} aria-pressed={decision === d}
                className={`h-8 px-3 rounded-md border text-xs ${decision === d ? "bg-primary text-primary-foreground" : "hover:bg-muted"}`}>{label}</button>
            ))}
          </div>
          <textarea value={feedback} onChange={(e) => setFeedback(e.target.value)} rows={3}
            className="flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
            placeholder="Reasoning (required). Recorded in the audit log with the AI recommendation it agrees or disagrees with." />
          <button onClick={submit} disabled={!feedback.trim()} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">
            Record decision
          </button>
        </div>
      )}
    </div>
  );
}

function ReviewContent() {
  const params = useSearchParams();
  const interviewId = params.get("interview") || "";
  const [interview, setInterview] = useState<Interview | null>(null);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [selected, setSelected] = useState<string | null>(params.get("candidate"));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!interviewId) return;
    Promise.all([api.getInterview(interviewId), api.listCandidates(interviewId), api.getComparison(interviewId)])
      .then(([iv, cands, cmp]) => {
        setInterview(iv);
        setCandidates(cands);
        setComparison(cmp);
      })
      .catch((e) => setError(e.message));
  }, [interviewId]);

  if (!interviewId) return <p className="p-8 text-muted-foreground">No interview selected. <Link href="/dashboard" className="text-primary">Back to dashboard</Link></p>;
  if (error) return <p className="p-8 text-destructive">{error}</p>;

  const competencies = Object.keys(comparison?.competencies || {});

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center gap-4 text-sm">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          <span className="text-muted-foreground">/</span>
          <Link href={`/dashboard/interviews/${interviewId}`} className="text-muted-foreground hover:text-foreground">{interview?.title || "Interview"}</Link>
          <span className="text-muted-foreground">/</span>
          <span className="font-medium">Review</span>
        </div>
      </nav>

      <div className="max-w-7xl mx-auto px-6 py-8 space-y-8">
        {comparison && comparison.candidates.length > 0 && (
          <section className="rounded-lg border bg-card overflow-x-auto">
            <div className="p-4 border-b">
              <h2 className="font-semibold">Comparison</h2>
              <p className="text-xs text-muted-foreground">
                Listed alphabetically, not ranked. Every candidate was asked the same core questions. — means not assessed.
              </p>
            </div>
            {comparison.warnings.map((w) => (
              <div key={w.code} role="alert" className="mx-4 mt-3 rounded-md border border-yellow-500/30 bg-yellow-500/10 px-3 py-2 text-xs text-yellow-700 dark:text-yellow-400">
                {w.message} Rows marked &ldquo;older version&rdquo; used a different blueprint.
              </div>
            ))}
            <table className="w-full text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr className="border-b">
                  <th className="text-left p-3">Candidate</th>
                  {competencies.map((c) => <th key={c} className="p-3 capitalize">{pretty(c)}</th>)}
                  <th className="p-3">Overall</th>
                  <th className="p-3">Coverage</th>
                  <th className="p-3">AI</th>
                  <th className="p-3">Decision</th>
                </tr>
              </thead>
              <tbody>
                {comparison.candidates.map((row) => (
                  <tr key={row.candidate_id} onClick={() => setSelected(row.candidate_id)}
                    className={`border-b cursor-pointer hover:bg-muted/40 ${selected === row.candidate_id ? "bg-primary/5" : ""}`}>
                    <td className="p-3 font-medium">
                      {row.name}
                      {!row.current_rubric && <span className="ml-2 rounded border px-1.5 py-0.5 text-[10px] text-yellow-600">older version</span>}
                    </td>
                    {competencies.map((c) => (
                      <td key={c} className="p-3 text-center">{row.scores[c]?.score ?? "—"}</td>
                    ))}
                    <td className="p-3 text-center font-semibold">{row.overall_score?.toFixed(1) ?? "—"}</td>
                    <td className="p-3 text-center">{Math.round((row.coverage ?? 0) * 100)}%</td>
                    <td className="p-3 text-center text-xs">{REC[row.recommendation || ""]?.label || "—"}</td>
                    <td className="p-3 text-center text-xs capitalize">{row.decision || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        <div className="flex gap-8">
          <aside className="w-60 shrink-0 space-y-1">
            <h3 className="text-sm font-semibold mb-2">All candidates</h3>
            {candidates.map((c) => (
              <button key={c.id} onClick={() => setSelected(c.id)}
                className={`w-full text-left rounded-md px-3 py-2 text-sm ${selected === c.id ? "bg-primary/10 text-primary" : "hover:bg-muted"}`}>
                <div className="font-medium">{c.name}</div>
                <div className="text-xs text-muted-foreground">{pretty(c.status)}</div>
              </button>
            ))}
            {candidates.length === 0 && <p className="text-sm text-muted-foreground">No candidates yet.</p>}
          </aside>
          <main className="flex-1 min-w-0">
            {selected ? <CandidateDetail key={selected} candidateId={selected} /> : <p className="py-16 text-center text-muted-foreground">Select a candidate.</p>}
          </main>
        </div>
      </div>
    </div>
  );
}
