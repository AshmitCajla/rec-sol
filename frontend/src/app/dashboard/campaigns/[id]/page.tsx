"use client";

import { Suspense, use, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ArrowDown, ArrowUp, Download, Loader2, Mail, RefreshCw, Rocket, Send, Upload, XCircle } from "lucide-react";
import { RecruiterNav } from "@/components/recruiter-nav";
import { ImportWizard } from "@/components/campaign/import-wizard";
import { ChartCard, DailyLines, DataTable, Funnel, GapBars, HBars, Histogram, ScoreGrid, Stat } from "@/components/campaign/charts";
import { api, type Interview } from "@/lib/api";
import { campaignApi, downloadFile, type Analytics, type CampaignCandidate, type CampaignReport, type ImportState, type OpsHealth } from "@/lib/campaign-api";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);
const REC: Record<string, string> = { strong_advance: "Strong advance", advance: "Advance", borderline: "Borderline", reject: "Do not advance", insufficient_data: "Insufficient evidence" };
const STATUS_LABEL: Record<string, string> = { pending: "Not started", in_progress: "In progress", completed: "Completed", withdrawn: "Withdrawn", expired: "Expired" };
const STAGE_LABEL: Record<string, string> = { needs_review: "Needs review", reviewed: "Not invited yet", invited: "Invited", scheduled: "Scheduled", in_progress: "Interviewing",
  completed: "Awaiting evaluation", evaluated: "Awaiting decision", advanced: "Shortlisted", hold: "On hold", rejected: "Rejected", human_review: "Human review", withdrawn: "Withdrawn", expired: "Invitation expired" };
const DECISION_LABEL: Record<string, string> = { shortlist: "Shortlisted", reject: "Rejected", hold: "On hold", human_review: "Human review" };
const EMAIL_LABEL: Record<string, string> = { queued: "Queued", sending: "Sending", accepted: "Handed to mail server", captured: "Not sent (dev mail backend)", failed: "Failed" };
type Tab = "overview" | "candidates" | "import" | "reports";

function Badge({ children, tone = "muted" }: { children: React.ReactNode; tone?: "muted" | "ok" | "warn" | "bad" | "info" }) {
  const c = { muted: "bg-muted text-muted-foreground", ok: "bg-emerald-500/10 text-emerald-400", warn: "bg-amber-500/10 text-amber-400", bad: "bg-red-500/10 text-red-400", info: "bg-sky-500/10 text-sky-400" }[tone];
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${c}`}>{children}</span>;
}

function statusTone(s: string) {
  return s === "completed" ? "ok" : s === "in_progress" ? "info" : s === "withdrawn" || s === "expired" ? "warn" : "muted";
}

function Overview({ a, iv }: { a: Analytics; iv: Interview }) {
  const t = a.totals;
  const comps = a.competencies;
  return (
    <div className="space-y-6">
      <div className="grid gap-3 grid-cols-2 md:grid-cols-4 xl:grid-cols-7">
        <Stat label="Imported" value={t.candidates} hint={`${t.valid} with a valid email`} />
        <Stat label="Invitations sent" value={t.invitations_sent} hint={t.invitations_queued ? `${t.invitations_queued} still queued` : "Handed to the mail server"} />
        <Stat label="Email failures" value={t.invitations_failed} tone={t.invitations_failed ? "warn" : undefined} />
        <Stat label="Not started" value={t.not_started} />
        <Stat label="In progress" value={t.in_progress} />
        <Stat label="Completed" value={t.completed} hint={`Completion rate ${pct(a.rates.completion_rate)}`} />
        <Stat label="Withdrawn" value={t.withdrawn} />
        <Stat label="Expired" value={t.expired} />
        <Stat label="Awaiting evaluation" value={t.awaiting_evaluation} tone={t.awaiting_evaluation ? "warn" : undefined} />
        <Stat label="Awaiting decision" value={t.awaiting_decision} />
        <Stat label="Shortlisted" value={t.shortlisted} />
        <Stat label="Rejected" value={t.rejected} />
        <Stat label="Human review" value={t.manual_review} />
        <Stat label="Avg. duration" value={a.duration.average_minutes !== null ? `${a.duration.average_minutes}m` : "—"} hint={a.duration.count ? `${a.duration.count} completed` : "No completed interviews"} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard title="Candidate funnel" subtitle={`Invitation to start ${pct(a.rates.invitation_to_start)} · start to completion ${pct(a.rates.start_to_completion)}`}
          table={<DataTable head={["Stage", "Candidates"]} rows={a.funnel.map((f) => [f.label, f.count])} />}
          note={t.link_opened === 0 && t.invited > 0 ? "\u201cOpened link\u201d is counted when the candidate opens their personal page, not from email tracking pixels." : undefined}>
          <Funnel steps={a.funnel} />
        </ChartCard>
        <ChartCard title="Overall score distribution" subtitle={`AI-assessed overall score (1-5), ${a.evaluated} evaluated`}
          table={<DataTable head={["Score", "Candidates"]} rows={a.score_distribution.map((b) => [b.label, b.count])} />}
          note={a.small_sample && a.evaluated > 0 ? `Only ${a.evaluated} evaluated interview${a.evaluated === 1 ? "" : "s"}: too few to read a pattern.` : undefined}>
          <Histogram bins={a.score_distribution} />
        </ChartCard>
        <ChartCard title="Average score by competency" subtitle="Assessed candidates only; competencies without evidence are not averaged"
          table={<DataTable head={["Competency", "Weight", "Average", "Assessed", "Not assessed"]} rows={comps.map((c) => [c.label, `${Math.round(c.weight * 100)}%`, c.average, c.assessed, c.not_assessed])} />}>
          <HBars max={5} format={(v) => v.toFixed(1)} emptyText="No competency has been assessed yet."
            data={comps.map((c) => ({ label: `${c.label} (${Math.round(c.weight * 100)}%)`, value: c.average, hint: `${c.assessed} assessed, ${c.not_assessed} without evidence` }))} />
        </ChartCard>
        <ChartCard title="Skill gaps across candidates" subtitle="How assessed candidates scored per competency"
          table={<DataTable head={["Competency", "1-2", "3", "4-5", "Not assessed"]} rows={comps.map((c) => [c.label, c.gap, c.adequate, c.strong, c.not_assessed])} />}>
          <GapBars rows={comps} />
          {a.missing_concepts.length > 0 && (
            <div className="mt-4 pt-3 border-t">
              <p className="text-xs text-muted-foreground mb-2">Concepts most often missing from answers</p>
              <div className="flex flex-wrap gap-1.5">{a.missing_concepts.map((m) => <Badge key={m.concept}>{m.concept} · {m.count}</Badge>)}</div>
            </div>
          )}
        </ChartCard>
        <ChartCard title="Interviews over time" subtitle="Started and completed per day (UTC)"
          table={<DataTable head={["Date", "Started", "Completed", "Withdrawn"]} rows={a.timeline.map((d) => [d.date, d.started, d.completed, d.withdrawn])} />}>
          <DailyLines points={a.timeline} />
        </ChartCard>
        <ChartCard title="Candidates compared" subtitle="Top evaluated candidates by overall score, per competency">
          <ScoreGrid competencies={comps.map((c) => ({ key: c.competency, label: c.label }))} rows={a.comparison} />
        </ChartCard>
      </div>
      <p className="text-xs text-muted-foreground">All figures come from this campaign&apos;s records at the time the page loaded. AI scores are decision support; recruiters make every decision. Rubric version {iv.current_blueprint_version ?? "—"}.</p>
    </div>
  );
}

function CandidatesTable({ id }: { id: string }) {
  const [data, setData] = useState<{ competencies: string[]; total: number; items: CampaignCandidate[] } | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [rec, setRec] = useState("");
  const [sort, setSort] = useState("name");
  const [order, setOrder] = useState<"asc" | "desc">("asc");
  const [error, setError] = useState("");
  useEffect(() => {
    const t = setTimeout(() => campaignApi.candidates(id, { q, status, recommendation: rec, sort, order }).then(setData).catch((e) => setError(e.message)), 200);
    return () => clearTimeout(t);
  }, [id, q, status, rec, sort, order]);
  const th = (key: string, label: string) => (
    <th className="text-left px-3 py-2 font-medium whitespace-nowrap">
      <button onClick={() => { if (sort === key) setOrder(order === "asc" ? "desc" : "asc"); else { setSort(key); setOrder(key === "score" ? "desc" : "asc"); } }}
        className="inline-flex items-center gap-1 hover:text-foreground" aria-sort={sort === key ? (order === "asc" ? "ascending" : "descending") : undefined}>
        {label}{sort === key && (order === "asc" ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
      </button>
    </th>
  );
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 items-center">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name, email, phone, college" aria-label="Search candidates"
          className="h-9 w-64 rounded-md border bg-background px-3 text-sm" />
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Interview status" className="h-9 rounded-md border bg-background px-2 text-sm">
          <option value="">All statuses</option>{Object.entries(STATUS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={rec} onChange={(e) => setRec(e.target.value)} aria-label="AI recommendation" className="h-9 rounded-md border bg-background px-2 text-sm">
          <option value="">Any AI recommendation</option>{Object.entries(REC).map(([k, v]) => <option key={k} value={k}>{v}</option>)}<option value="none">Not evaluated</option>
        </select>
        <span className="text-xs text-muted-foreground">{data?.total ?? 0} candidates</span>
        <div className="ml-auto flex gap-2">
          <button onClick={() => downloadFile(`/api/campaigns/${id}/export?format=csv`, "candidates.csv").catch((e) => setError(e.message))} className="h-9 px-3 rounded-md border text-sm inline-flex items-center gap-1.5"><Download className="h-4 w-4" />CSV</button>
          <button onClick={() => downloadFile(`/api/campaigns/${id}/export?format=xlsx`, "candidates.xlsx").catch((e) => setError(e.message))} className="h-9 px-3 rounded-md border text-sm inline-flex items-center gap-1.5"><Download className="h-4 w-4" />Excel</button>
        </div>
      </div>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="overflow-x-auto rounded-xl border">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs text-muted-foreground">
            <tr>
              {th("name", "Candidate")}<th className="text-left px-3 py-2 font-medium">Contact</th>{th("experience_years", "Experience")}
              <th className="text-left px-3 py-2 font-medium">Resume</th><th className="text-left px-3 py-2 font-medium">Interview</th>
              {th("started_at", "Date")}{th("duration_seconds", "Duration")}{th("score", "AI score")}
              {data?.competencies.map((c) => <th key={c} className="px-2 py-2 font-medium text-center capitalize max-w-20 truncate" title={c.replace(/_/g, " ")}>{c.replace(/_/g, " ").split(" ")[0]}</th>)}
              <th className="text-left px-3 py-2 font-medium">AI recommendation</th><th className="text-left px-3 py-2 font-medium">Recruiter decision</th>
            </tr>
          </thead>
          <tbody>
            {!data && <tr><td colSpan={12} className="p-6 text-center text-muted-foreground">Loading…</td></tr>}
            {data?.items.length === 0 && <tr><td colSpan={12} className="p-8 text-center text-muted-foreground">No candidates match.</td></tr>}
            {data?.items.map((c) => (
              <tr key={c.id} id={`cand-${c.id}`} className="border-t hover:bg-muted/20 align-top">
                <td className="px-3 py-2">
                  <Link href={`/dashboard/review?interview=${id}&candidate=${c.id}`} className="font-medium hover:underline">{c.name}</Link>
                  {c.college && <p className="text-xs text-muted-foreground">{c.college}</p>}
                </td>
                <td className="px-3 py-2 text-xs"><p>{c.email}</p><p className="text-muted-foreground">{c.phone}</p>
                  {c.email_status && <p className={c.email_status === "failed" ? "text-red-400" : "text-muted-foreground"} title={c.email_error ?? undefined}>{EMAIL_LABEL[c.email_status] ?? c.email_status}</p>}</td>
                <td className="px-3 py-2 text-xs">{c.experience ?? "—"}</td>
                <td className="px-3 py-2 text-xs">{c.has_resume ? "Yes" : <span className="text-muted-foreground">Missing</span>}</td>
                <td className="px-3 py-2"><Badge tone={statusTone(c.status)}>{STATUS_LABEL[c.status] ?? c.status}</Badge>
                  <p className="text-[11px] text-muted-foreground mt-0.5">{STAGE_LABEL[c.stage] ?? c.stage}</p></td>
                <td className="px-3 py-2 text-xs whitespace-nowrap">{c.started_at ? new Date(c.started_at).toLocaleDateString() : c.invited_at ? <span className="text-muted-foreground">invited {new Date(c.invited_at).toLocaleDateString()}</span> : "—"}</td>
                <td className="px-3 py-2 text-xs tabular-nums">{c.duration_seconds ? `${Math.round(c.duration_seconds / 60)} min` : "—"}</td>
                <td className="px-3 py-2 tabular-nums font-medium">{c.score !== null ? c.score.toFixed(1) : "—"}{c.coverage !== null && c.coverage < 1 && <span className="block text-[10px] font-normal text-amber-400">{pct(c.coverage)} covered</span>}</td>
                {data.competencies.map((k) => <td key={k} className="px-2 py-2 text-center tabular-nums text-xs">{c.competency_scores[k]?.score ?? <span className="text-muted-foreground">—</span>}</td>)}
                <td className="px-3 py-2 text-xs">{c.recommendation ? <span className="rounded border border-dashed px-1.5 py-0.5">AI: {REC[c.recommendation]}</span> : "—"}
                  {c.recruiter_override && <p className="mt-1 text-[11px] text-sky-400">Recruiter view: {REC[c.recruiter_override]}</p>}</td>
                <td className="px-3 py-2 text-xs">{c.decision ? <><Badge tone={c.decision === "shortlist" ? "ok" : c.decision === "reject" ? "bad" : "info"}>{DECISION_LABEL[c.decision]}</Badge>
                  {c.decision_overrides_ai && <p className="text-[10px] text-muted-foreground mt-0.5">overrode AI, reason recorded</p>}</> : <span className="text-muted-foreground">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">Dashed &ldquo;AI&rdquo; labels are model output. Recruiter decisions are separate and always made by a person.</p>
    </div>
  );
}

function Reports({ id }: { id: string }) {
  const [reports, setReports] = useState<CampaignReport[] | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const load = useCallback(() => campaignApi.reports(id).then(setReports).catch((e) => setMsg(e.message)), [id]);
  useEffect(() => { load(); }, [load]);
  const hasFailed = (r: CampaignReport) => r.emails.some((e) => e.status === "failed");
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-2">
        <button disabled={busy} onClick={async () => { setBusy(true); setMsg(""); try { await campaignApi.sendReport(id); setMsg("Summary queued for email."); load(); } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); } setBusy(false); }}
          className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm inline-flex items-center gap-2"><Send className="h-4 w-4" />Email a summary now</button>
        <button onClick={() => campaignApi.previewReport(id).then((p) => setPreview(p.html)).catch((e) => setMsg(e.message))} className="h-9 px-4 rounded-lg border text-sm">Preview summary</button>
      </div>
      <p className="text-xs text-muted-foreground">A summary is also emailed automatically once, when every invited candidate has finished or when the deadline passes. It holds aggregate numbers and candidate names only; details stay behind sign-in.</p>
      {msg && <p className="text-sm" role="status">{msg}</p>}
      {preview && (
        <div className="rounded-xl border overflow-hidden">
          <div className="flex justify-between items-center px-3 py-2 bg-muted/40 text-xs"><span>Email preview (not sent)</span><button onClick={() => setPreview(null)}>Close</button></div>
          <iframe title="Summary email preview" sandbox="" srcDoc={preview} className="w-full h-[640px] bg-white" />
        </div>
      )}
      <div className="space-y-3">
        {reports?.length === 0 && <p className="text-sm text-muted-foreground">No summary has been sent yet.</p>}
        {reports?.map((r) => (
          <div key={r.id} className="rounded-xl border p-4 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium">{r.trigger_label}</p>
              <span className="text-xs text-muted-foreground">{r.created_at && new Date(r.created_at).toLocaleString()}</span>
            </div>
            <p className="text-xs text-muted-foreground">{r.snapshot.totals.completed} completed of {r.snapshot.totals.invitations_sent} invited · {r.snapshot.evaluated} evaluated</p>
            <ul className="text-xs space-y-1">{r.emails.map((e) => (
              <li key={e.id} className="flex flex-wrap gap-2 items-center"><Mail className="h-3.5 w-3.5 text-muted-foreground" />{e.to}
                <Badge tone={e.status === "failed" ? "bad" : e.status === "accepted" ? "ok" : "muted"}>{EMAIL_LABEL[e.status] ?? e.status}</Badge>
                {e.error && <span className="text-red-400">{e.error}</span>}</li>))}</ul>
            {hasFailed(r) && <button onClick={() => campaignApi.resendReport(id, r.id).then(load)} className="text-xs text-primary hover:underline">Resend failed emails</button>}
          </div>
        ))}
      </div>
    </div>
  );
}

function OpsPanel() {
  const [h, setH] = useState<OpsHealth | null>(null);
  useEffect(() => { campaignApi.health().then(setH).catch(() => {}); }, []);
  if (!h) return null;
  const items: Array<[string, number | string, boolean]> = [
    ["Interview failures", h.interview_failures, h.interview_failures > 0], ["Speech-to-text failures", h.stt_failures, h.stt_failures > 0],
    ["LLM latency p50 / p95", h.llm_turn_latency_ms.p50 !== null ? `${h.llm_turn_latency_ms.p50} / ${h.llm_turn_latency_ms.p95} ms` : "no turns", false],
    ["Email failures", h.email_failures, h.email_failures > 0], ["Email backlog > 5 min", h.email_backlog_over_5_min, h.email_backlog_over_5_min > 0],
    ["Recording uploads incomplete", h.recording_uploads_incomplete, h.recording_uploads_incomplete > 0],
    ["Evaluations waiting > 1 h", h.evaluations_waiting_over_1h, h.evaluations_waiting_over_1h > 0],
    ["Retention deletions overdue", h.retention_deletions_overdue, h.retention_deletions_overdue > 0],
    ["Queues (email/resume/import)", `${h.queues.email ?? 0} / ${h.queues.resume ?? 0} / ${h.queues.import ?? 0}`, false],
  ];
  return (
    <details className="rounded-xl border p-4">
      <summary className="cursor-pointer text-sm font-medium">System health (last {h.window_hours} h, your organisation)</summary>
      <dl className="mt-3 grid gap-2 sm:grid-cols-3 text-sm">
        {items.map(([k, v, bad]) => <div key={k} className="rounded-lg bg-muted/30 px-3 py-2"><dt className="text-xs text-muted-foreground">{k}</dt><dd className={`tabular-nums ${bad ? "text-amber-400" : ""}`}>{v}</dd></div>)}
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">{h.note}</p>
    </details>
  );
}

function CampaignContent({ id }: { id: string }) {
  const [iv, setIv] = useState<Interview | null>(null);
  const [a, setA] = useState<Analytics | null>(null);
  const [imports, setImports] = useState<ImportState[]>([]);
  const [tab, setTab] = useState<Tab>("overview");
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  const [deleteMedia, setDeleteMedia] = useState(true);

  const load = useCallback(() => Promise.all([api.getInterview(id), campaignApi.analytics(id), campaignApi.imports(id)])
    .then(([x, y, z]) => { setIv(x); setA(y); setImports(z); }).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, [load]);

  const act = async (label: string, fn: () => Promise<string>) => {
    setBusy(label); setMsg("");
    try { setMsg(await fn()); await load(); } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); } finally { setBusy(null); }
  };
  const openImport = useMemo(() => imports.find((i) => ["uploaded", "parsing", "mapping", "validating", "ready", "importing"].includes(i.status)), [imports]);

  if (error) return <p className="p-8 text-red-400">{error}</p>;
  if (!iv || !a) return <div className="max-w-7xl mx-auto p-8 space-y-4">{[0, 1, 2].map((i) => <div key={i} className="h-32 rounded-xl bg-muted animate-pulse" />)}</div>;
  const status = iv.campaign_status ?? "draft";
  const tabs: Array<[Tab, string]> = [["overview", "Overview"], ["candidates", `Candidates (${a.totals.candidates})`], ["import", "Import candidates"], ["reports", "Summary reports"]];
  return (
    <main className="max-w-7xl mx-auto px-6 py-8 space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-xs text-muted-foreground"><Link href="/dashboard/campaigns" className="hover:text-foreground">Campaigns</Link><span>/</span><span>{iv.id.slice(0, 8)}</span></div>
          <h1 className="text-2xl font-semibold">{iv.title}</h1>
          <p className="text-sm text-muted-foreground">{[iv.role, iv.department, iv.location, `${iv.time_budget_minutes} min interview`].filter(Boolean).join(" · ")}</p>
          <div className="flex flex-wrap gap-2 pt-1">
            <Badge tone={status === "launched" ? "ok" : "muted"}>{status === "launched" ? "Running" : status === "closed" ? "Closed" : "Draft"}</Badge>
            {iv.deadline_at && <Badge>Deadline {new Date(iv.deadline_at).toLocaleString()}</Badge>}
            <Badge>Rubric {iv.blueprint_status === "draft" ? "not approved" : `v${iv.current_blueprint_version}`}</Badge>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {status !== "closed" && iv.blueprint_status === "draft" && <Link href={`/dashboard/campaigns/new?id=${iv.id}`} className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm inline-flex items-center">Finish setup</Link>}
          {status !== "closed" && iv.blueprint_status !== "draft" && (a.ready_to_invite > 0 || status === "draft") && (
            <button disabled={!!busy || a.launch_problems.length > 0} title={a.launch_problems.join("; ")}
              onClick={() => act("launch", async () => { const r = await campaignApi.launch(id); return `${r.invitations_to_queue} invitation${r.invitations_to_queue === 1 ? "" : "s"} queued.`; })}
              className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm inline-flex items-center gap-2 disabled:opacity-50">
              {busy === "launch" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Rocket className="h-4 w-4" />}{status === "draft" ? "Launch campaign" : `Invite ${a.ready_to_invite} new`}</button>
          )}
          {status === "launched" && <>
            <button disabled={!!busy || a.totals.not_started === 0} onClick={() => act("remind", async () => `${(await campaignApi.remind(id)).queued} reminder(s) queued.`)} className="h-9 px-3 rounded-lg border text-sm inline-flex items-center gap-1.5 disabled:opacity-50"><Mail className="h-4 w-4" />Remind not started</button>
            {a.totals.invitations_failed > 0 && <button disabled={!!busy} onClick={() => act("retry", async () => `${(await campaignApi.retryFailed(id)).queued} invitation(s) re-sent with new links.`)} className="h-9 px-3 rounded-lg border text-sm inline-flex items-center gap-1.5"><RefreshCw className="h-4 w-4" />Retry failed emails</button>}
          </>}
          <Link href={`/dashboard/interviews/${iv.id}`} className="h-9 px-3 rounded-lg border text-sm inline-flex items-center">Blueprint</Link>
          {status !== "closed" && <button onClick={() => setClosing(true)} className="h-9 px-3 rounded-lg border text-sm inline-flex items-center gap-1.5"><XCircle className="h-4 w-4" />Close</button>}
        </div>
      </header>
      {msg && <p className="text-sm rounded-lg border px-3 py-2" role="status">{msg}</p>}
      {a.launch_problems.length > 0 && status === "draft" && <p className="text-sm text-amber-400">Before launching: {a.launch_problems.join("; ")}.</p>}
      {openImport && tab !== "import" && <button onClick={() => setTab("import")} className="text-sm text-primary inline-flex items-center gap-1.5"><Upload className="h-4 w-4" />An import of {openImport.filename} is waiting for you ({openImport.status}).</button>}

      <nav className="flex gap-1 border-b overflow-x-auto" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`px-4 py-2 text-sm -mb-px border-b-2 whitespace-nowrap ${tab === k ? "border-primary font-medium" : "border-transparent text-muted-foreground hover:text-foreground"}`}>{label}</button>
        ))}
      </nav>
      {tab === "overview" && <><Overview a={a} iv={iv} /><OpsPanel /></>}
      {tab === "candidates" && <CandidatesTable id={id} />}
      {tab === "import" && (
        <div className="space-y-6">
          <div className="rounded-2xl border bg-card p-6">
            {status === "closed" ? <p className="text-sm text-muted-foreground">This campaign is closed to new candidates.</p> :
              <ImportWizard key={openImport?.id ?? "new"} campaignId={id} resumeImportId={openImport?.id} onImported={load} />}
          </div>
          {imports.length > 0 && (
            <div className="rounded-xl border">
              <h3 className="px-4 py-3 text-sm font-medium border-b">Import history</h3>
              <DataTable head={["File", "Status", "Rows", "Imported", "Invalid", "Duplicates", "Uploaded"]}
                rows={imports.map((i) => [i.filename, i.status, i.total_rows, i.counts.imported ?? "—", i.counts.invalid ?? "—", i.counts.duplicate ?? "—", i.created_at ? new Date(i.created_at).toLocaleString() : ""])} />
            </div>
          )}
        </div>
      )}
      {tab === "reports" && <Reports id={id} />}

      {closing && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-labelledby="close-title">
          <div className="max-w-md w-full rounded-2xl border bg-card p-6 space-y-4">
            <h2 id="close-title" className="text-lg font-semibold">Close this campaign?</h2>
            <p className="text-sm text-muted-foreground">No new interviews can start and unused invitation links stop working. Interviews already in progress can finish. Results, transcripts and decisions stay available.</p>
            <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={deleteMedia} onChange={(e) => setDeleteMedia(e.target.checked)} className="mt-0.5" />
              <span>The role is closed: delete all interview recordings of this campaign now instead of waiting for the retention period. This cannot be undone.</span></label>
            <div className="flex justify-end gap-2">
              <button autoFocus onClick={() => setClosing(false)} className="h-9 px-4 rounded-lg border text-sm">Cancel</button>
              <button onClick={() => { setClosing(false); act("close", async () => { const r = await campaignApi.close(id, deleteMedia); return `Campaign closed.${deleteMedia ? ` ${r.recording_segments_deleted} recording(s) deleted.` : ""}`; }); }}
                className="h-9 px-4 rounded-lg bg-red-600 text-white text-sm">Close campaign</button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}

function CampaignFromParams({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <CampaignContent id={id} />;
}

export default function CampaignPage({ params }: { params: Promise<{ id: string }> }) {
  return (
    <div className="min-h-screen bg-background">
      <Suspense fallback={<div className="p-8 text-sm text-muted-foreground">Loading…</div>}>
        <RecruiterNav />
        <CampaignFromParams params={params} />
      </Suspense>
    </div>
  );
}
