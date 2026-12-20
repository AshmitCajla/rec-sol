"use client";

import { Suspense, use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, type Interview, type Question } from "@/lib/api";

const input = "flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm";

function InterviewDetailPageContent({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [interview, setInterview] = useState<Interview | null>(null);
  const [bank, setBank] = useState<Question[]>([]);
  const [dirty, setDirty] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [shareLink, setShareLink] = useState<string | null>(() =>
    typeof window === "undefined" ? null : sessionStorage.getItem(`share_link:${id}`));

  const load = useCallback(() =>
    Promise.all([api.getInterview(id), api.validateBlueprint(id)]).then(([iv, v]) => {
      setInterview(iv);
      setBank(iv.question_bank);
      setDirty(false);
      setErrors(v.errors);
    }), [id]);

  useEffect(() => {
    load().catch((e) => setMessage(e.message));
  }, [load]);

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await fn();
      await load();
      if (done) setMessage(done);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  const edit = (i: number, patch: Partial<Question>) => {
    setBank((b) => b.map((q, j) => (j === i ? { ...q, ...patch } : q)));
    setDirty(true);
  };

  if (!interview) {
    return <div className="flex min-h-screen items-center justify-center text-muted-foreground">{message || "Loading…"}</div>;
  }

  const approved = interview.blueprint_status === "approved";
  const competencies = Object.keys(interview.competency_weights);
  const fullLink = shareLink ? `${window.location.origin}${shareLink}` : null;

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-5xl mx-auto px-6 py-4 flex items-center gap-4 text-sm">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          <span className="text-muted-foreground">/</span>
          <span className="font-medium">{interview.title}</span>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-6 py-8 space-y-8">
        <div className="flex items-start justify-between gap-6">
          <div>
            <h1 className="text-2xl font-bold">{interview.title}</h1>
            <p className="text-muted-foreground text-sm mt-1">
              {interview.role}{interview.company ? ` at ${interview.company}` : ""} · {interview.time_budget_minutes} min · proctoring: {interview.proctoring_mode}
            </p>
          </div>
          <span className={`rounded-full px-3 py-1 text-xs font-medium ${approved ? "bg-green-500/10 text-green-500" : "bg-amber-500/10 text-amber-500"}`}>
            Blueprint {approved ? "approved" : "draft"}
          </span>
        </div>

        <ol className="grid grid-cols-3 gap-3 text-sm">
          {[
            { label: "1. Approve blueprint", done: approved },
            { label: "2. Add candidates", done: interview.candidate_count > 0 },
            { label: "3. Review evaluations", done: interview.completed_count > 0 },
          ].map((s) => (
            <li key={s.label} className={`rounded-lg border p-3 ${s.done ? "border-green-500/40" : ""}`}>{s.done ? "✓ " : ""}{s.label}</li>
          ))}
        </ol>

        {message && <div className="rounded-md border bg-muted px-4 py-2 text-sm">{message}</div>}

        <section className="rounded-lg border bg-card">
          <div className="p-4 border-b flex items-center justify-between gap-4">
            <div>
              <h2 className="font-semibold">Assessment blueprint</h2>
              <p className="text-xs text-muted-foreground">
                Every candidate gets these core questions in this order; the AI may add up to two follow-ups per question.
                Weights: {competencies.map((c) => `${c.replace(/_/g, " ")} ${Math.round(interview.competency_weights[c] * 100)}%`).join(" · ")}
              </p>
            </div>
            {!approved && (
              <div className="flex gap-2 shrink-0">
                <button disabled={busy} onClick={() => run(() => api.generateBlueprint(id), "Draft generated. Review it before approving.")}
                  className="h-9 px-3 rounded-md border text-sm hover:bg-muted disabled:opacity-50">Generate with AI</button>
                {dirty && (
                  <button disabled={busy} onClick={() => run(() => api.updateInterview(id, { question_bank: bank }), "Saved.")}
                    className="h-9 px-3 rounded-md border text-sm hover:bg-muted disabled:opacity-50">Save changes</button>
                )}
                <button disabled={busy || dirty || errors.length > 0}
                  onClick={() => run(() => api.approveBlueprint(id), "Blueprint approved. You can now invite candidates.")}
                  className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">Approve</button>
              </div>
            )}
          </div>

          {errors.length > 0 && !approved && (
            <ul className="px-4 py-3 border-b bg-destructive/5 text-sm text-destructive list-disc pl-8">
              {errors.map((e) => <li key={e}>{e}</li>)}
            </ul>
          )}

          <div className="divide-y">
            {bank.map((q, i) => (
              <div key={i} className="p-4 space-y-2">
                <div className="flex items-center gap-3 text-xs">
                  <span className="font-mono text-muted-foreground">Q{i + 1}</span>
                  {approved ? (
                    <span className="rounded bg-muted px-2 py-0.5">{q.competency.replace(/_/g, " ")}</span>
                  ) : (
                    <select value={q.competency} onChange={(e) => edit(i, { competency: e.target.value })} className="rounded border bg-background px-2 py-0.5">
                      {competencies.map((c) => <option key={c} value={c}>{c.replace(/_/g, " ")}</option>)}
                    </select>
                  )}
                  <span className="text-muted-foreground">difficulty {q.difficulty}/5</span>
                  {!approved && (
                    <button onClick={() => { setBank((b) => b.filter((_, j) => j !== i)); setDirty(true); }}
                      className="ml-auto text-destructive hover:underline">Remove</button>
                  )}
                </div>
                {approved ? (
                  <p className="text-sm">{q.question}</p>
                ) : (
                  <textarea value={q.question} onChange={(e) => edit(i, { question: e.target.value })} rows={2} className={input} />
                )}
                <p className="text-xs text-muted-foreground">Looks for: {q.expected_concepts.join(", ") || "—"}</p>
              </div>
            ))}
          </div>
          {!approved && (
            <div className="p-4 border-t">
              <button onClick={() => {
                setBank((b) => [...b, { question: "", competency: competencies[0], difficulty: 3, expected_concepts: [],
                  evaluation_rubric: "", allowed_followups: [], max_time_seconds: 180 }]);
                setDirty(true);
              }} className="text-sm text-primary hover:underline">+ Add question</button>
            </div>
          )}
        </section>

        <section className="rounded-lg border bg-card p-4 space-y-3">
          <h2 className="font-semibold">Candidates</h2>
          {approved ? (
            <>
              <div className="flex flex-wrap gap-2">
                <Link href={`/dashboard/candidates?interview=${id}`} className="h-9 px-4 inline-flex items-center rounded-md bg-primary text-primary-foreground text-sm">
                  Upload resumes / add candidates
                </Link>
                <Link href={`/dashboard/review?interview=${id}`} className="h-9 px-4 inline-flex items-center rounded-md border text-sm hover:bg-muted">
                  Review & compare ({interview.completed_count}/{interview.candidate_count} completed)
                </Link>
              </div>
              <div className="text-sm space-y-2 pt-2">
                <p className="text-muted-foreground">
                  Open share link (anyone with it can register{interview.max_uses ? `, ${interview.uses_count}/${interview.max_uses} used` : ""}).
                  Personal invites from the candidates page are preferred.
                </p>
                {fullLink ? (
                  <div className="flex gap-2">
                    <code className="flex-1 rounded border bg-muted/50 px-3 py-2 text-xs break-all">{fullLink}</code>
                    <button onClick={() => navigator.clipboard.writeText(fullLink)} className="px-3 rounded-md border text-xs hover:bg-muted">Copy</button>
                  </div>
                ) : null}
                <button disabled={busy} onClick={() => run(async () => {
                  const r = await api.regenerateLink(id);
                  sessionStorage.setItem(`share_link:${id}`, r.share_link);
                  setShareLink(r.share_link);
                }, fullLink ? "New link created; the old link no longer works." : undefined)}
                  className="text-xs text-primary hover:underline">{fullLink ? "Regenerate link" : "Create share link"}</button>
              </div>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">Approve the blueprint to start inviting candidates.</p>
          )}
        </section>
      </div>
    </div>
  );
}

export default function InterviewDetailPage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <InterviewDetailPageContent params={params} />
    </Suspense>
  );
}
