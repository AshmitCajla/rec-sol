"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, type CampaignReport } from "@/lib/api";

const REC_LABEL: Record<string, string> = {
  strong_advance: "Strong advance", advance: "Advance", borderline: "Borderline", reject: "Reject",
  insufficient_data: "Insufficient evidence",
};
const pct = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);
const pretty = (s: string) => s.replace(/_/g, " ");

function Stat({ label, value, hint, tone }: { label: string; value: string | number; hint?: string; tone?: "warn" | "bad" }) {
  return (
    <div className="rounded-lg border border-border/60 p-3">
      <p className="text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className={`text-xl font-semibold tabular-nums mt-1 ${tone === "warn" ? "text-amber-400" : tone === "bad" ? "text-red-400" : ""}`}>{value}</p>
      {hint && <p className="text-[11px] text-muted-foreground mt-0.5">{hint}</p>}
    </div>
  );
}

function Bars({ rows, max }: { rows: Array<{ label: string; value: number; display?: string }>; max: number }) {
  return (
    <div className="space-y-1.5">
      {rows.map((r) => (
        <div key={r.label} className="flex items-center gap-2 text-xs">
          <span className="w-36 shrink-0 truncate capitalize text-muted-foreground" title={r.label}>{r.label}</span>
          <div className="h-2 flex-1 rounded-full bg-muted overflow-hidden">
            <div className="h-full rounded-full bg-primary" style={{ width: `${max ? (r.value / max) * 100 : 0}%` }} />
          </div>
          <span className="w-10 text-right tabular-nums">{r.display ?? r.value}</span>
        </div>
      ))}
    </div>
  );
}

export function CampaignAnalytics({ interviewId }: { interviewId: string }) {
  const [report, setReport] = useState<CampaignReport | null>(null);
  const [emails, setEmails] = useState<Awaited<ReturnType<typeof api.summaryEmails>>>([]);
  const [note, setNote] = useState<{ text: string; error?: boolean } | null>(null);
  const [sending, setSending] = useState(false);

  const load = useCallback(() => {
    api.campaignReport(interviewId).then(setReport).catch(() => setReport(null));
    api.summaryEmails(interviewId).then(setEmails).catch(() => setEmails([]));
  }, [interviewId]);
  useEffect(() => { load(); }, [load]);

  const send = async () => {
    setSending(true);
    try {
      const r = await api.sendSummaryEmail(interviewId);
      setNote({ text: `Summary queued for ${r.to}.` });
      load();
    } catch (e) {
      setNote({ text: e instanceof Error ? e.message : "Could not send the summary", error: true });
    } finally {
      setSending(false);
    }
  };

  if (!report) return null;
  const t = report.totals;
  const e = report.invitation_emails;
  const last = emails[0];

  return (
    <section className="rounded-lg border bg-card p-4 space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold mr-auto">Campaign analytics</h2>
        <button onClick={send} disabled={sending} className="h-8 px-3 rounded-md border text-xs hover:bg-muted disabled:opacity-50">
          {sending ? "Sending…" : "Email me a summary"}
        </button>
      </div>
      {note && <p role={note.error ? "alert" : "status"} className={`text-xs ${note.error ? "text-destructive" : "text-muted-foreground"}`}>{note.text}</p>}
      {last && (
        <p className="text-[11px] text-muted-foreground">
          Last summary to {last.to}: <span className={last.status === "failed" ? "text-red-400" : ""}>{
            last.status === "accepted" ? "accepted by the mail server" : last.status === "captured" ? "captured (email sending is off in this environment)" : last.status
          }</span>{last.error ? ` (${last.error})` : ""} · {new Date(last.created_at ?? "").toLocaleString()}
        </p>
      )}

      {t.candidates === 0 ? (
        <p className="text-sm text-muted-foreground">No candidates yet. Analytics appear once candidates are added and interviewed.</p>
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <Stat label="Candidates" value={t.candidates} hint={`${t.invited} invited`} />
            <Stat label="Completed" value={t.completed} hint={`${t.in_progress} in progress · ${t.pending} not started`} />
            <Stat label="Invite → start" value={pct(report.rates.invite_to_start)} hint={`completion ${pct(report.rates.completion)}`} />
            <Stat label="Avg duration" value={report.average_duration_minutes != null ? `${report.average_duration_minutes} min` : "—"} />
            <Stat label="Withdrawn" value={t.withdrawn} />
            <Stat label="Expired invites" value={t.expired} tone={t.expired ? "warn" : undefined} />
            <Stat label="Invite emails failed" value={e.failed} tone={e.failed ? "bad" : undefined} hint={`${e.accepted_by_mail_server} accepted by mail server${e.queued ? `, ${e.queued} queued` : ""}`} />
            <Stat label="Need your review" value={t.needs_review + t.evaluations_pending} tone={t.needs_review ? "warn" : undefined}
              hint={`${t.needs_review} borderline/low evidence · ${t.evaluations_pending} evaluating`} />
          </div>

          <div className="grid gap-5 md:grid-cols-2">
            <div className="space-y-2">
              <h3 className="text-xs font-medium">Score distribution (overall, 1–5)</h3>
              {report.score_distribution.length ? (
                <Bars rows={report.score_distribution.map((b) => ({ label: b.range, value: b.count }))}
                  max={Math.max(...report.score_distribution.map((b) => b.count))} />
              ) : <p className="text-xs text-muted-foreground">No scored evaluations yet.</p>}
            </div>
            <div className="space-y-2">
              <h3 className="text-xs font-medium">Competency averages <span className="text-muted-foreground font-normal">(lowest first: skill gaps)</span></h3>
              {report.competencies.length ? (
                <Bars rows={report.competencies.map((c) => ({ label: pretty(c.competency), value: c.average ?? 0,
                  display: c.average != null ? c.average.toFixed(1) : "n/a" }))} max={5} />
              ) : <p className="text-xs text-muted-foreground">No assessed competencies yet.</p>}
            </div>
          </div>

          {report.leaders.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-xs font-medium">Highest AI-assessed <span className="text-muted-foreground font-normal">(decision support; review the evidence before deciding)</span></h3>
              <ul className="divide-y rounded-lg border">
                {report.leaders.map((l, i) => (
                  <li key={l.candidate_id}>
                    <Link href={`/dashboard/review?interview=${interviewId}&candidate=${l.candidate_id}`} className="flex items-center gap-3 px-3 py-2 text-sm hover:bg-muted/40">
                      <span className="w-5 text-muted-foreground tabular-nums">{i + 1}</span>
                      <span className="flex-1 truncate">{l.name}</span>
                      <span className="text-xs text-muted-foreground">{l.coverage != null ? `${Math.round(l.coverage * 100)}% covered` : ""}</span>
                      <span className="text-xs">{l.recommendation ? REC_LABEL[l.recommendation] ?? l.recommendation : ""}</span>
                      <span className="w-12 text-right font-semibold tabular-nums">{l.score.toFixed(1)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}
