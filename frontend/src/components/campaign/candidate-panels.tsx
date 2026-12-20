"use client";

import { useCallback, useEffect, useState } from "react";
import { campaignApi, type CandidateReport, type Decision } from "@/lib/campaign-api";

const REC: Record<string, string> = { strong_advance: "Strong advance", advance: "Advance", borderline: "Borderline", reject: "Do not advance", insufficient_data: "Insufficient evidence" };
const DECISIONS: Array<[string, string, string]> = [["shortlist", "Shortlist", "bg-emerald-600 hover:bg-emerald-500 text-white"], ["hold", "Hold", "border hover:bg-muted"],
  ["human_review", "Request human review", "border hover:bg-muted"], ["reject", "Reject", "border border-red-500/40 text-red-400 hover:bg-red-500/10"]];
const DECISION_LABEL: Record<string, string> = { shortlist: "Shortlisted", reject: "Rejected", hold: "On hold", human_review: "Human review requested" };

function Section({ title, tag, children }: { title: string; tag?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border bg-card p-5 space-y-3">
      <div className="flex items-center gap-2"><h3 className="font-medium text-sm">{title}</h3>{tag && <span className="text-[10px] uppercase tracking-wide rounded border border-dashed px-1.5 py-0.5 text-muted-foreground">{tag}</span>}</div>
      {children}
    </section>
  );
}

/** The first-round report: demonstrated evidence, AI inference, missing evidence and unverified claims, kept apart. */
export function ReportPanel({ candidateId, onSeek }: { candidateId: string; onSeek?: (sequence: number) => void }) {
  const [r, setR] = useState<CandidateReport | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { campaignApi.report(candidateId).then(setR).catch((e) => setError(e.message)); }, [candidateId]);
  if (error) return <p className="text-sm text-red-400">{error}</p>;
  if (!r) return <div className="h-40 rounded-xl bg-muted animate-pulse" />;
  const seek = (n?: number) => (n !== undefined && onSeek ? <button onClick={() => onSeek(n)} className="ml-1 text-[11px] text-primary hover:underline">jump to answer</button> : null);
  return (
    <div className="space-y-4">
      <div className="grid gap-2 sm:grid-cols-4 text-xs">
        {Object.entries(r.legend).map(([k, v]) => <div key={k} className="rounded-lg bg-muted/30 px-3 py-2"><p className="font-medium capitalize">{k.replace(/_/g, " ")}</p><p className="text-muted-foreground">{v}</p></div>)}
      </div>
      {!r.evaluation && <p className="text-sm text-muted-foreground">No AI evaluation yet{r.termination_reason ? ` (interview ended: ${r.termination_reason.replace(/_/g, " ")})` : ""}.</p>}
      {r.evaluation && (
        <Section title="Overall assessment" tag="AI-generated">
          <div className="flex flex-wrap items-baseline gap-4">
            <p className="text-3xl font-semibold tabular-nums">{r.evaluation.overall_score?.toFixed(1) ?? "—"}<span className="text-base text-muted-foreground">/5</span></p>
            <p className="text-sm">{REC[r.evaluation.recommendation ?? ""] ?? "—"} · evidence covers {Math.round((r.evaluation.coverage ?? 0) * 100)}% of the rubric weight</p>
          </div>
          {r.evaluation.summary && <p className="text-sm text-muted-foreground">{r.evaluation.summary}</p>}
          {r.recruiter_override && <p className="text-sm text-sky-400">Recruiter view: {REC[r.recruiter_override.recommendation]}. Reason: {r.recruiter_override.reason}</p>}
        </Section>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Strengths" tag="demonstrated">
          {r.strengths.length === 0 ? <p className="text-sm text-muted-foreground">None demonstrated with a score of 4 or more.</p> :
            r.strengths.map((s) => <div key={s.competency} className="text-sm"><p className="font-medium">{s.competency} · {s.score}/5</p>{s.quote && <blockquote className="mt-1 border-l-2 border-emerald-500/50 pl-2 text-muted-foreground italic">&ldquo;{s.quote}&rdquo;</blockquote>}</div>)}
        </Section>
        <Section title="Weaknesses" tag="demonstrated">
          {r.weaknesses.length === 0 ? <p className="text-sm text-muted-foreground">No competency scored 2 or below.</p> :
            r.weaknesses.map((s) => <div key={s.competency} className="text-sm"><p className="font-medium">{s.competency} · {s.score}/5</p>
              {s.missing_concepts.length > 0 && <p className="text-xs text-muted-foreground">Missing: {s.missing_concepts.join(", ")}</p>}
              {s.quote && <blockquote className="mt-1 border-l-2 border-amber-500/50 pl-2 text-muted-foreground italic">&ldquo;{s.quote}&rdquo;</blockquote>}</div>)}
        </Section>
      </div>
      <Section title="Competency scores and evidence">
        <div className="space-y-4">
          {r.competencies.map((c) => (
            <div key={c.competency} className="text-sm space-y-1.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="font-medium">{c.label} <span className="text-xs text-muted-foreground">weight {Math.round(c.weight * 100)}%</span></p>
                <p className="tabular-nums">{c.score !== null ? `${c.score}/5` : <span className="text-amber-400 text-xs">not assessed</span>}{c.confidence && c.score !== null && <span className="ml-2 text-xs text-muted-foreground">{c.confidence} confidence</span>}</p>
              </div>
              {c.evidence.map((e, i) => <blockquote key={i} className="border-l-2 border-sky-500/50 pl-2 text-muted-foreground italic">&ldquo;{e.quote}&rdquo;{seek(e.sequence_number)}</blockquote>)}
              {c.inference && <p className="text-xs"><span className="rounded border border-dashed px-1 mr-1 text-muted-foreground">AI inference</span>{c.inference}</p>}
              {c.missing_concepts.length > 0 && <p className="text-xs text-muted-foreground">Not covered: {c.missing_concepts.join(", ")}</p>}
            </div>
          ))}
          {r.competencies.length === 0 && <p className="text-sm text-muted-foreground">No scores.</p>}
        </div>
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Missing evidence" tag="missing">
          {r.missing_evidence.length === 0 ? <p className="text-sm text-muted-foreground">Every competency has evidence.</p> :
            <ul className="text-sm space-y-1">{r.missing_evidence.map((m) => <li key={m.competency}><span className="font-medium">{m.competency}:</span> <span className="text-muted-foreground">{m.detail}</span></li>)}</ul>}
        </Section>
        <Section title="Resume claims" tag="unverified">
          {r.resume_claims.length === 0 ? <p className="text-sm text-muted-foreground">No resume claims on file.</p> :
            <ul className="text-sm space-y-2">{r.resume_claims.map((c, i) => (
              <li key={i}><p>{c.claim}</p>
                <p className={`text-xs ${c.status === "discussed" ? "text-sky-400" : "text-muted-foreground"}`}>{c.status === "discussed" ? "Discussed in the interview (still not verified)" : "Not discussed: unverified"}</p>
                {c.answer && <blockquote className="mt-1 border-l-2 pl-2 text-xs text-muted-foreground italic">&ldquo;{c.answer.slice(0, 400)}&rdquo;</blockquote>}</li>))}</ul>}
        </Section>
      </div>
      <Section title="Important questions and answers">
        {r.important_questions.length === 0 ? <p className="text-sm text-muted-foreground">No answered questions.</p> :
          <ol className="space-y-3 text-sm">{r.important_questions.map((q) => (
            <li key={q.sequence_number}><p className="font-medium">{q.question}</p>
              {q.answers.map((a) => <p key={a.sequence_number} className="mt-1 text-muted-foreground">{a.text}{seek(a.sequence_number)}</p>)}</li>))}</ol>}
      </Section>
      <Section title="Recommended for further human assessment">
        {r.human_follow_up.length === 0 ? <p className="text-sm text-muted-foreground">Nothing specific flagged.</p> :
          <ul className="list-disc pl-5 text-sm space-y-1">{r.human_follow_up.map((f) => <li key={f}>{f}</li>)}</ul>}
      </Section>
    </div>
  );
}

/** Recruiter decisions (human), notes and decision history, visually apart from the AI output. */
export function DecisionPanel({ candidateId, stage, aiRecommendation, onChanged }: { candidateId: string; stage: string; aiRecommendation: string | null; onChanged?: () => void }) {
  const [history, setHistory] = useState<Decision[]>([]);
  const [notes, setNotes] = useState<Array<{ id: string; body: string; by: string; at: string | null }>>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState("");
  const load = useCallback(() => Promise.all([campaignApi.decisions(candidateId), campaignApi.notes(candidateId)])
    .then(([d, n]) => { setHistory(d); setNotes(n); }).catch(() => {}), [candidateId]);
  useEffect(() => { load(); }, [load]);
  const goesAgainstAi = (d: string) => !!aiRecommendation && ((d === "shortlist" && ["reject", "borderline", "insufficient_data"].includes(aiRecommendation))
    || (d === "reject" && ["advance", "strong_advance"].includes(aiRecommendation)));
  const decidable = ["completed", "evaluated", "withdrawn", "expired", "advanced", "hold", "rejected", "human_review"].includes(stage);
  const needReason = pending ? goesAgainstAi(pending) || (pending === "reject" && !aiRecommendation) : false;

  const submit = async () => {
    if (!pending) return;
    setMsg("");
    try {
      await campaignApi.decide(candidateId, pending, reason.trim());
      setPending(null); setReason(""); setMsg("Decision recorded.");
      await load(); onChanged?.();
    } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <section className="rounded-xl border-2 border-primary/30 bg-card p-5 space-y-4">
      <div>
        <h3 className="font-semibold">Recruiter decision</h3>
        <p className="text-xs text-muted-foreground">Made by a person. The AI recommendation{aiRecommendation ? ` (${REC[aiRecommendation]})` : ""} is input only and is never changed by your decision.</p>
      </div>
      {!decidable ? <p className="text-sm text-muted-foreground">Decisions can be recorded once the interview has ended.</p> : (
        <>
          <div className="flex flex-wrap gap-2">
            {DECISIONS.map(([d, label, cls]) => (
              <button key={d} onClick={() => setPending(pending === d ? null : d)} aria-pressed={pending === d}
                className={`h-9 px-4 rounded-lg text-sm ${cls} ${pending === d ? "ring-2 ring-primary ring-offset-2 ring-offset-background" : ""}`}>{label}</button>
            ))}
          </div>
          {pending && (
            <div className="space-y-2">
              {goesAgainstAi(pending) && <p className="text-xs text-amber-400">This goes against the AI recommendation. Record why; the reason is kept in the decision history.</p>}
              <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} aria-label="Reason"
                placeholder={needReason ? "Reason (required, at least 10 characters)" : "Reason (optional)"} className="w-full rounded-md border bg-background px-3 py-2 text-sm" />
              <button disabled={needReason && reason.trim().length < 10} onClick={submit} className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm disabled:opacity-50">Confirm: {DECISION_LABEL[pending]}</button>
            </div>
          )}
        </>
      )}
      {msg && <p className="text-sm" role="status">{msg}</p>}
      {history.length > 0 && (
        <div className="space-y-1.5">
          <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">Decision history</h4>
          {history.map((h) => (
            <div key={h.id} className="rounded-md bg-muted/30 px-3 py-2 text-sm">
              <p><span className="font-medium">{DECISION_LABEL[h.decision] ?? h.decision}</span> <span className="text-xs text-muted-foreground">by {h.by} · {h.at && new Date(h.at).toLocaleString()}</span></p>
              {h.overrides_ai && <p className="text-xs text-amber-400">Overrode AI recommendation: {REC[h.ai_recommendation ?? ""] ?? h.ai_recommendation}</p>}
              {h.reason && <p className="text-xs text-muted-foreground">{h.reason}</p>}
            </div>
          ))}
        </div>
      )}
      <div className="space-y-2 pt-2 border-t">
        <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wide">Notes</h4>
        <form className="flex gap-2" onSubmit={async (e) => { e.preventDefault(); if (!note.trim()) return; await campaignApi.addNote(candidateId, note.trim()); setNote(""); load(); }}>
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note for the hiring team" className="flex-1 rounded-md border bg-background px-3 py-2 text-sm" aria-label="New note" />
          <button disabled={!note.trim()} className="h-9 px-3 rounded-md border text-sm disabled:opacity-50">Add</button>
        </form>
        {notes.map((n) => <div key={n.id} className="text-sm"><p>{n.body}</p><p className="text-[11px] text-muted-foreground">{n.by} · {n.at && new Date(n.at).toLocaleString()}</p></div>)}
      </div>
    </section>
  );
}

const EVENT_LABEL: Record<string, string> = {
  created: "Added to the campaign", invitation_created: "Invitation created", invitation_queued: "Invitation email queued",
  invitation_accepted: "Invitation handed to the mail server", invitation_captured: "Invitation captured by the development mail backend (not sent)",
  invitation_failed: "Invitation email failed", reminder_queued: "Reminder queued", reminder_accepted: "Reminder handed to the mail server",
  reminder_captured: "Reminder captured (not sent)", reminder_failed: "Reminder failed", link_opened: "Candidate opened the link",
  consent_given: "Consent given", interview_started: "Interview started", interview_completed: "Interview completed",
  interview_withdrawn: "Interview ended by the candidate", invitation_expired: "Invitation expired",
};

/** Invitation/interview events and the recording access trail. */
export function ActivityPanel({ candidateId }: { candidateId: string }) {
  const [events, setEvents] = useState<Array<{ at: string; kind: string; detail: string | null }>>([]);
  const [access, setAccess] = useState<Array<{ at: string | null; action: string; by: string; detail: Record<string, unknown> }>>([]);
  useEffect(() => {
    campaignApi.events(candidateId).then(setEvents).catch(() => {});
    campaignApi.accessLog(candidateId).then(setAccess).catch(() => {});
  }, [candidateId]);
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section className="rounded-xl border p-5 space-y-3">
        <h3 className="font-medium text-sm">Invitation and interview history</h3>
        <ol className="space-y-2 text-sm">{events.map((e, i) => (
          <li key={i} className="flex gap-3"><span className="text-xs text-muted-foreground w-36 shrink-0 tabular-nums">{new Date(e.at).toLocaleString()}</span>
            <span>{EVENT_LABEL[e.kind] ?? e.kind.replace(/_/g, " ")}{e.detail && <span className="block text-xs text-muted-foreground">{e.detail}</span>}</span></li>))}</ol>
      </section>
      <section className="rounded-xl border p-5 space-y-3">
        <h3 className="font-medium text-sm">Recording access and deletion</h3>
        {access.length === 0 ? <p className="text-sm text-muted-foreground">Nobody has opened this candidate&apos;s recordings.</p> :
          <ol className="space-y-2 text-sm">{access.map((a, i) => (
            <li key={i} className="flex gap-3"><span className="text-xs text-muted-foreground w-36 shrink-0 tabular-nums">{a.at && new Date(a.at).toLocaleString()}</span>
              <span>{a.action === "recording_playback_issued" ? `Played by ${a.by}` : a.action === "recording_media_deleted" ? `Recording deleted (${String(a.detail.reason ?? "").replace(/_/g, " ")})` : a.action.replace(/_/g, " ")}</span></li>))}</ol>}
      </section>
    </div>
  );
}
