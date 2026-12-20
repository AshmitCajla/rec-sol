"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { api, STAGES, type Interview, type OrgCandidate } from "@/lib/api";
import { RecruiterNav } from "@/components/recruiter-nav";

const PAGE = 25;
const REC_LABEL: Record<string, string> = {
  strong_advance: "Strong advance", advance: "Advance", borderline: "Borderline", reject: "Reject",
  insufficient_data: "Insufficient evidence",
};
const ENDING: Record<string, string> = {
  candidate_requested_exit: "Withdrew", consent_withdrawn: "Withdrew consent", consent_declined: "Declined consent",
  candidate_declined: "Declined",
};

function PeopleContent() {
  const params = useSearchParams();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [stage, setStage] = useState(params.get("stage") ?? "");
  const [job, setJob] = useState("");
  const [rec, setRec] = useState("");
  const [sort, setSort] = useState("created");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ total: number; items: OrgCandidate[] } | null>(null);
  const [jobs, setJobs] = useState<Interview[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listInterviews().then(setJobs).catch(() => {});
  }, []);

  useEffect(() => {
    const t = setTimeout(() => { setQuery(q); setOffset(0); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    api.orgCandidates({ q: query, stage, interviewId: job, recommendation: rec, sort, order, limit: PAGE, offset })
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "Could not load candidates"));
    return () => { cancelled = true; };
  }, [query, stage, job, rec, sort, order, offset]);

  const toggleSort = (key: string) => {
    if (sort === key) setOrder(order === "asc" ? "desc" : "asc");
    else { setSort(key); setOrder(key === "name" ? "asc" : "desc"); }
    setOffset(0);
  };
  const th = (key: string, label: string) => (
    <th scope="col" className="px-3 py-2 text-left font-medium">
      <button onClick={() => toggleSort(key)} className="inline-flex items-center gap-1 hover:text-foreground"
        aria-sort={sort === key ? (order === "asc" ? "ascending" : "descending") : undefined}>
        {label}{sort === key ? (order === "asc" ? " ↑" : " ↓") : ""}
      </button>
    </th>
  );
  const select = "h-9 rounded-md border bg-background px-2 text-sm";

  return (
    <div className="min-h-screen bg-background">
      <RecruiterNav />
      <main className="max-w-7xl mx-auto px-6 py-8 space-y-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Candidates</h1>
          <p className="text-sm text-muted-foreground">Everyone across your jobs. AI recommendations are decision support; the decision is yours.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="sr-only" htmlFor="q">Search</label>
          <input id="q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name, email or job"
            className="h-9 w-64 rounded-md border bg-background px-3 text-sm" />
          <select aria-label="Stage" value={stage} onChange={(e) => { setStage(e.target.value); setOffset(0); }} className={select}>
            <option value="">All stages</option>
            {STAGES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
          <select aria-label="Job" value={job} onChange={(e) => { setJob(e.target.value); setOffset(0); }} className={select}>
            <option value="">All jobs</option>
            {jobs.map((j) => <option key={j.id} value={j.id}>{j.title}</option>)}
          </select>
          <select aria-label="AI recommendation" value={rec} onChange={(e) => { setRec(e.target.value); setOffset(0); }} className={select}>
            <option value="">Any AI recommendation</option>
            {Object.entries(REC_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
        <div className="rounded-xl border overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-muted-foreground">
              <tr>
                {th("name", "Name")}
                <th scope="col" className="px-3 py-2 text-left font-medium">Job</th>
                <th scope="col" className="px-3 py-2 text-left font-medium">Stage</th>
                {th("score", "AI score")}
                <th scope="col" className="px-3 py-2 text-left font-medium">AI recommendation</th>
                {th("completed", "Finished")}
                {th("created", "Added")}
              </tr>
            </thead>
            <tbody className="divide-y">
              {data === null ? (
                Array.from({ length: 5 }, (_, i) => <tr key={i}><td colSpan={7} className="px-3 py-3"><div className="h-4 rounded bg-muted animate-pulse" /></td></tr>)
              ) : data.items.length === 0 ? (
                <tr><td colSpan={7} className="px-3 py-10 text-center text-muted-foreground">
                  {query || stage || job || rec ? "No candidates match these filters." : "No candidates yet. Add some from a job."}
                </td></tr>
              ) : data.items.map((c) => (
                <tr key={c.id} className="hover:bg-muted/30">
                  <td className="px-3 py-2">
                    <Link href={`/dashboard/review?interview=${c.interview_id}&candidate=${c.id}`} className="font-medium hover:underline">{c.name}</Link>
                    {c.email && <p className="text-xs text-muted-foreground">{c.email}</p>}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{c.interview_title}</td>
                  <td className="px-3 py-2">
                    <span className="rounded-full bg-muted px-2 py-0.5 text-xs">{STAGES.find((s) => s.value === c.stage)?.label ?? c.stage}</span>
                    {c.termination_reason && ENDING[c.termination_reason] && <span className="ml-1 text-xs text-rose-500">{ENDING[c.termination_reason]}</span>}
                  </td>
                  <td className="px-3 py-2 tabular-nums">{c.score !== null ? c.score.toFixed(1) : "—"}{c.coverage !== null && <span className="text-xs text-muted-foreground"> · {Math.round(c.coverage * 100)}% covered</span>}</td>
                  <td className="px-3 py-2 text-xs">{c.recommendation ? REC_LABEL[c.recommendation] ?? c.recommendation : "—"}</td>
                  <td className="px-3 py-2 text-xs text-muted-foreground">{c.completed_at ? new Date(c.completed_at).toLocaleDateString() : "—"}</td>
                  <td className="px-3 py-2 text-xs text-muted-foreground">{c.created_at ? new Date(c.created_at).toLocaleDateString() : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {data && data.total > PAGE && (
          <div className="flex items-center justify-between text-sm">
            <span className="text-muted-foreground">{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
            <div className="flex gap-2">
              <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="h-8 px-3 rounded-md border disabled:opacity-50">Previous</button>
              <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className="h-8 px-3 rounded-md border disabled:opacity-50">Next</button>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default function PeoplePage() {
  return <Suspense fallback={null}><PeopleContent /></Suspense>;
}
