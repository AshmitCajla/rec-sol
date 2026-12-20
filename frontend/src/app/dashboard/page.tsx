"use client";

import { useState, useEffect, useMemo } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { api, auth, type Interview, type DashboardSummary, type DashboardPerson, type Stage } from "@/lib/api";

interface User {
  id: string;
  name: string;
  email: string;
  role: string;
}

const REC: Record<string, { label: string; cls: string; dot: string }> = {
  strong_advance: { label: "Strong advance", cls: "bg-emerald-500/15 text-emerald-400 ring-emerald-500/30", dot: "bg-emerald-400" },
  advance: { label: "Advance", cls: "bg-green-500/15 text-green-400 ring-green-500/30", dot: "bg-green-400" },
  borderline: { label: "Borderline", cls: "bg-amber-500/15 text-amber-400 ring-amber-500/30", dot: "bg-amber-400" },
  reject: { label: "Reject", cls: "bg-red-500/15 text-red-400 ring-red-500/30", dot: "bg-red-400" },
  insufficient_data: { label: "Insufficient evidence", cls: "bg-zinc-500/15 text-zinc-400 ring-zinc-500/30", dot: "bg-zinc-400" },
};

// Funnel buckets, in pipeline order.
const FUNNEL: Array<{ key: string; label: string; stages: Stage[]; color: string }> = [
  { key: "sourced", label: "Sourced", stages: ["needs_review", "reviewed"], color: "bg-zinc-500" },
  { key: "invited", label: "Invited", stages: ["invited", "scheduled"], color: "bg-sky-500" },
  { key: "live", label: "Interviewing", stages: ["in_progress"], color: "bg-violet-500" },
  { key: "review", label: "Awaiting decision", stages: ["completed", "evaluated"], color: "bg-amber-500" },
  { key: "decided", label: "Decided", stages: ["advanced", "hold", "rejected"], color: "bg-emerald-500" },
  { key: "withdrawn", label: "Withdrew", stages: ["withdrawn"], color: "bg-rose-400" },
];

type Filter = "all" | "open" | "draft" | "closed";

function timeAgo(iso: string | null): string {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function greeting(): string {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function RecBadge({ rec }: { rec: string | null }) {
  if (!rec) return <span className="text-xs text-muted-foreground">Evaluating…</span>;
  const r = REC[rec] ?? REC.insufficient_data;
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${r.cls}`}>{r.label}</span>;
}

function interviewState(i: Interview): { label: string; cls: string; filter: Filter } {
  if (i.blueprint_status === "completed") return { label: "Closed", cls: "bg-zinc-500/15 text-zinc-400", filter: "closed" };
  if (i.blueprint_status === "draft") return { label: "Draft", cls: "bg-amber-500/15 text-amber-400", filter: "draft" };
  return { label: "Open", cls: "bg-green-500/15 text-green-400", filter: "open" };
}

function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-border/60 bg-card ${className}`}>{children}</div>;
}

export default function DashboardPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [interviews, setInterviews] = useState<Interview[]>([]);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");

  useEffect(() => {
    auth.ensure().then((t) => {
      if (!t) {
        router.push("/login");
        return;
      }
      return Promise.all([api.me(), api.listInterviews(), api.dashboard().catch(() => null)])
      .then(([u, list, s]) => {
        setUser(u);
        setInterviews(list);
        setSummary(s);
      })
      .catch(() => router.push("/login"))
      .finally(() => setLoading(false));
    });
  }, [router]);

  const stages = summary?.stages ?? {};
  const count = (keys: Stage[]) => keys.reduce((n, k) => n + (stages[k] ?? 0), 0);
  const funnel = FUNNEL.map((f) => ({ ...f, n: count(f.stages) }));
  const funnelTotal = funnel.reduce((n, f) => n + f.n, 0);
  const openRoles = interviews.filter((i) => i.blueprint_status === "approved" || i.blueprint_status === "active").length;
  const awaiting = summary?.awaiting_decision_total ?? 0;
  const setup = interviews.filter((i) => i.blueprint_status === "draft" || i.blueprint_has_draft_changes);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return interviews.filter((i) =>
      (filter === "all" || interviewState(i).filter === filter) &&
      (!q || `${i.title} ${i.role} ${i.company ?? ""}`.toLowerCase().includes(q)));
  }, [interviews, filter, query]);

  const handleLogout = () => {
    void auth.logout().finally(() => router.push("/login"));
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-background">
        <div className="max-w-7xl mx-auto px-6 py-10 space-y-6 animate-pulse">
          <div className="h-8 w-64 rounded bg-muted" />
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">{[0, 1, 2, 3].map((i) => <div key={i} className="h-28 rounded-xl bg-muted" />)}</div>
          <div className="h-64 rounded-xl bg-muted" />
        </div>
      </div>
    );
  }

  const initials = (user?.name ?? "?").split(" ").map((p) => p[0]).slice(0, 2).join("").toUpperCase();
  const firstName = user?.name?.split(" ")[0] ?? "";

  return (
    <div className="min-h-screen bg-background">
      <nav className="sticky top-0 z-20 border-b border-border/40 bg-background/80 backdrop-blur">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between">
          <div className="flex items-center gap-8">
            <Link href="/dashboard" className="flex items-center gap-2.5">
              <div className="h-7 w-7 rounded-lg bg-primary flex items-center justify-center">
                <span className="text-primary-foreground font-bold text-xs">R</span>
              </div>
              <span className="font-semibold">Rec-sol</span>
            </Link>
            <div className="hidden lg:flex items-center gap-1 text-sm">
              <Link href="/dashboard" className="px-3 py-1.5 rounded-md bg-muted text-foreground">Overview</Link>
              <Link href="/dashboard/people" className="px-3 py-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60">Candidates</Link>
              <Link href="/dashboard/candidates" className="px-3 py-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60">Manage by job</Link>
              <Link href="/dashboard/templates" className="px-3 py-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60">Templates</Link>
              <Link href="/dashboard/settings" className="px-3 py-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60">Settings</Link>
              <Link href="/architecture" className="px-3 py-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60">Architecture</Link>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <div className="hidden sm:block text-right leading-tight">
              <p className="text-sm font-medium">{user?.name}</p>
              <p className="text-xs text-muted-foreground">{user?.email}</p>
            </div>
            <div className="h-8 w-8 rounded-full bg-muted flex items-center justify-center text-xs font-semibold">{initials}</div>
            <button onClick={handleLogout} className="text-sm text-muted-foreground hover:text-foreground transition-colors ml-1">
              Sign out
            </button>
          </div>
        </div>
        <div className="lg:hidden flex gap-1 overflow-x-auto px-4 pb-2 text-sm">
          {([["/dashboard", "Overview"], ["/dashboard/people", "Candidates"], ["/dashboard/candidates", "Manage by job"], ["/dashboard/templates", "Templates"], ["/dashboard/settings", "Settings"]] as const).map(([href, label]) => (
            <Link key={href} href={href} className={`shrink-0 px-3 py-1.5 rounded-md ${href === "/dashboard" ? "bg-muted text-foreground" : "text-muted-foreground"}`}>{label}</Link>
          ))}
        </div>
      </nav>

      <main className="max-w-7xl mx-auto px-6 py-8 space-y-6">
        {/* Header */}
        <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{greeting()}{firstName ? `, ${firstName}` : ""}</h1>
            <p className="text-sm text-muted-foreground mt-1">
              {awaiting > 0
                ? `${awaiting} candidate${awaiting === 1 ? "" : "s"} finished and ${awaiting === 1 ? "is" : "are"} waiting for your decision.`
                : setup.length > 0
                  ? `${setup.length} interview${setup.length === 1 ? " needs" : "s need"} its questions approved before candidates can join.`
                  : "You're all caught up."}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link href="/dashboard/candidates" className="inline-flex items-center rounded-md border border-input hover:bg-muted h-9 px-4 text-sm font-medium transition-colors">
              Manage candidates
            </Link>
            <Link href="/dashboard/create" className="inline-flex items-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-9 px-4 text-sm font-medium transition-colors">
              + New interview
            </Link>
          </div>
        </div>

        {/* KPIs */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {[
            { label: "Open roles", value: openRoles, hint: `${interviews.length} interview${interviews.length === 1 ? "" : "s"} in total` },
            { label: "Candidates in pipeline", value: funnelTotal, hint: `${count(["in_progress"])} interviewing now` },
            { label: "Awaiting your decision", value: awaiting, hint: awaiting ? "Review evidence and decide" : "Nothing waiting", accent: awaiting > 0 },
            { label: "Interviews completed", value: summary?.completed_last_7_days ?? 0, hint: "in the last 7 days" },
          ].map((k) => (
            <Card key={k.label} className={`p-5 ${k.accent ? "border-amber-500/40 bg-amber-500/[0.04]" : ""}`}>
              <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{k.label}</p>
              <p className={`text-3xl font-semibold mt-2 tabular-nums ${k.accent ? "text-amber-400" : ""}`}>{k.value}</p>
              <p className="text-xs text-muted-foreground mt-1">{k.hint}</p>
            </Card>
          ))}
        </div>

        {/* Attention and outcomes, from the database (no sample data) */}
        {summary && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <Card className="p-5 space-y-3">
              <h2 className="text-sm font-semibold">Needs attention</h2>
              <ul className="space-y-2 text-sm">
                <li className="flex justify-between"><span className="text-muted-foreground">Finished, AI evaluation pending</span><span className="tabular-nums font-medium">{summary.pending_evaluation}</span></li>
                <li className="flex justify-between"><span className="text-muted-foreground">Withdrew during the interview</span><span className="tabular-nums font-medium">{summary.withdrawn}</span></li>
                <li className="flex justify-between"><span className="text-muted-foreground">Declined consent</span><span className="tabular-nums font-medium">{summary.endings?.consent_declined ?? 0}</span></li>
                <li className="flex justify-between"><span className="text-muted-foreground">Withdrew consent (media deleted)</span><span className="tabular-nums font-medium">{summary.endings?.consent_withdrawn ?? 0}</span></li>
              </ul>
              {summary.withdrawn > 0 && <Link href="/dashboard/people?stage=withdrawn" className="text-xs text-primary hover:underline">See who withdrew</Link>}
            </Card>
            <Card className="p-5 space-y-3">
              <h2 className="text-sm font-semibold">Upcoming interviews</h2>
              {summary.scheduled.length ? (
                <ul className="space-y-2 text-sm">
                  {summary.scheduled.map((p) => (
                    <li key={p.id} className="flex justify-between gap-2">
                      <Link href={`/dashboard/review?interview=${p.interview_id}&candidate=${p.id}`} className="truncate hover:underline">{p.name}</Link>
                      <span className="text-xs text-muted-foreground shrink-0">{new Date(p.scheduled_for).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="text-sm text-muted-foreground">Nothing scheduled.</p>}
            </Card>
            <Card className="p-5 space-y-3">
              <h2 className="text-sm font-semibold">AI recommendations <span className="font-normal text-xs text-muted-foreground">(decision support, latest evaluations)</span></h2>
              {Object.keys(summary.recommendations).length ? (
                <ul className="space-y-1.5 text-sm">
                  {Object.entries(summary.recommendations).sort((a, b) => b[1] - a[1]).map(([k, n]) => (
                    <li key={k} className="flex justify-between"><span className="text-muted-foreground capitalize">{k.replace(/_/g, " ")}</span><span className="tabular-nums font-medium">{n}</span></li>
                  ))}
                </ul>
              ) : <p className="text-sm text-muted-foreground">No evaluations yet.</p>}
            </Card>
            {summary.competency_averages.length > 0 && (
              <Card className="p-5 space-y-3 lg:col-span-2">
                <h2 className="text-sm font-semibold">Average AI score by competency <span className="font-normal text-xs text-muted-foreground">(assessed answers only; 1 to 5)</span></h2>
                <ul className="space-y-2">
                  {summary.competency_averages.map((c) => (
                    <li key={c.competency} className="grid grid-cols-[10rem_1fr_4rem] items-center gap-3 text-sm">
                      <span className="truncate capitalize">{c.competency.replace(/_/g, " ")}</span>
                      <span className="h-2 rounded-full bg-muted overflow-hidden"><span className="block h-full bg-primary/70" style={{ width: `${(c.avg_score / 5) * 100}%` }} /></span>
                      <span className="text-right tabular-nums text-muted-foreground">{c.avg_score.toFixed(1)} <span className="text-[10px]">n={c.n}</span></span>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
            <Card className={`p-5 space-y-3 ${summary.competency_averages.length ? "" : "lg:col-span-3"}`}>
              <h2 className="text-sm font-semibold">Recent activity</h2>
              {summary.recent_activity.length ? (
                <ul className="space-y-1.5 text-xs">
                  {summary.recent_activity.map((a, i) => (
                    <li key={i} className="flex justify-between gap-2"><span className="truncate">{a.action.replace(/_/g, " ")}{a.by ? ` · ${a.by}` : ""}</span>
                      <span className="text-muted-foreground shrink-0">{a.at ? new Date(a.at).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : ""}</span></li>
                  ))}
                </ul>
              ) : <p className="text-sm text-muted-foreground">No activity yet.</p>}
            </Card>
          </div>
        )}

        {/* Pipeline funnel */}
        {funnelTotal > 0 && (
          <Card className="p-5">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-semibold">Pipeline</h2>
              <span className="text-xs text-muted-foreground">{funnelTotal} candidate{funnelTotal === 1 ? "" : "s"} across all interviews</span>
            </div>
            <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted">
              {funnel.filter((f) => f.n > 0).map((f) => (
                <div key={f.key} className={`${f.color} h-full`} style={{ width: `${(f.n / funnelTotal) * 100}%` }} title={`${f.label}: ${f.n}`} />
              ))}
            </div>
            <div className="mt-3 grid grid-cols-2 sm:grid-cols-5 gap-3">
              {funnel.map((f) => (
                <div key={f.key} className="flex items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${f.color}`} />
                  <span className="text-xs text-muted-foreground">{f.label}</span>
                  <span className="text-xs font-semibold tabular-nums ml-auto sm:ml-0">{f.n}</span>
                </div>
              ))}
            </div>
          </Card>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Awaiting decision */}
          <Card className="lg:col-span-2">
            <div className="flex items-center justify-between px-5 py-4 border-b border-border/40">
              <div>
                <h2 className="text-sm font-semibold">Awaiting your decision</h2>
                <p className="text-xs text-muted-foreground mt-0.5">AI recommendations are decision support. You make the call.</p>
              </div>
              {awaiting > (summary?.awaiting_decision.length ?? 0) && (
                <Link href="/dashboard/candidates" className="text-xs text-muted-foreground hover:text-foreground">View all {awaiting} →</Link>
              )}
            </div>
            {!summary || summary.awaiting_decision.length === 0 ? (
              <div className="px-5 py-10 text-center">
                <p className="text-sm text-muted-foreground">No completed interviews waiting for a decision.</p>
                <p className="text-xs text-muted-foreground mt-1">Finished interviews appear here with the AI&apos;s evidence-backed assessment.</p>
              </div>
            ) : (
              <ul className="divide-y divide-border/40">
                {summary.awaiting_decision.map((p: DashboardPerson) => (
                  <li key={p.id}>
                    <Link
                      href={`/dashboard/review?interview=${p.interview_id}&candidate=${p.id}`}
                      className="flex items-center gap-4 px-5 py-3.5 hover:bg-muted/40 transition-colors group"
                    >
                      <div className="h-9 w-9 shrink-0 rounded-full bg-muted flex items-center justify-center text-xs font-semibold">
                        {p.name.split(" ").map((x) => x[0]).slice(0, 2).join("").toUpperCase()}
                      </div>
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium truncate">{p.name}</p>
                        <p className="text-xs text-muted-foreground truncate">{p.interview_title} · finished {timeAgo(p.completed_at)}</p>
                      </div>
                      <div className="hidden sm:block text-right">
                        {p.score != null && <p className="text-sm font-semibold tabular-nums">{p.score.toFixed(1)}<span className="text-muted-foreground font-normal">/5</span></p>}
                        {p.coverage != null && <p className="text-[11px] text-muted-foreground">{Math.round(p.coverage * 100)}% covered</p>}
                      </div>
                      <RecBadge rec={p.recommendation} />
                      <span className="text-muted-foreground group-hover:text-foreground transition-colors">→</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <div className="space-y-6">
            {/* Live now */}
            <Card>
              <div className="flex items-center gap-2 px-5 py-4 border-b border-border/40">
                <span className="relative flex h-2 w-2">
                  {(summary?.live_now.length ?? 0) > 0 && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-green-400 opacity-60" />}
                  <span className={`relative inline-flex h-2 w-2 rounded-full ${(summary?.live_now.length ?? 0) > 0 ? "bg-green-400" : "bg-zinc-600"}`} />
                </span>
                <h2 className="text-sm font-semibold">Interviewing now</h2>
              </div>
              {!summary || summary.live_now.length === 0 ? (
                <p className="px-5 py-6 text-sm text-muted-foreground">No interviews in progress.</p>
              ) : (
                <ul className="divide-y divide-border/40">
                  {summary.live_now.map((p) => (
                    <li key={p.id} className="px-5 py-3">
                      <p className="text-sm font-medium truncate">{p.name}</p>
                      <p className="text-xs text-muted-foreground truncate">{p.interview_title} · started {timeAgo(p.started_at)}</p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            {/* Needs setup */}
            <Card>
              <div className="px-5 py-4 border-b border-border/40">
                <h2 className="text-sm font-semibold">Needs setup</h2>
              </div>
              {setup.length === 0 ? (
                <p className="px-5 py-6 text-sm text-muted-foreground">Every interview has approved questions.</p>
              ) : (
                <ul className="divide-y divide-border/40">
                  {setup.slice(0, 5).map((i) => (
                    <li key={i.id}>
                      <Link href={`/dashboard/interviews/${i.id}`} className="block px-5 py-3 hover:bg-muted/40 transition-colors">
                        <p className="text-sm font-medium truncate">{i.title}</p>
                        <p className="text-xs text-amber-400">
                          {i.blueprint_status === "draft" ? "Approve questions to start inviting" : "Unpublished question changes"}
                        </p>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>

        {/* Interviews */}
        <Card>
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3 px-5 py-4 border-b border-border/40">
            <h2 className="text-sm font-semibold">Interviews</h2>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex rounded-md border border-border/60 p-0.5 text-xs">
                {(["all", "open", "draft", "closed"] as Filter[]).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFilter(f)}
                    className={`px-2.5 py-1 rounded capitalize transition-colors ${filter === f ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground"}`}
                  >
                    {f}
                  </button>
                ))}
              </div>
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search interviews"
                aria-label="Search interviews"
                className="h-8 w-full sm:w-44 rounded-md border border-input bg-background px-3 text-xs"
              />
            </div>
          </div>

          {interviews.length === 0 ? (
            <div className="px-5 py-12">
              <p className="text-center text-sm font-medium">Set up your first AI screening interview</p>
              <div className="mt-6 grid grid-cols-1 sm:grid-cols-3 gap-4 max-w-3xl mx-auto">
                {[
                  ["1", "Describe the role", "Paste the job description and the skills that matter."],
                  ["2", "Approve the questions", "The AI drafts a structured blueprint; you edit and approve it."],
                  ["3", "Invite and review", "Share links, then review evidence-backed evaluations."],
                ].map(([n, t, d]) => (
                  <div key={n} className="rounded-lg border border-border/60 p-4">
                    <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-muted text-xs font-semibold">{n}</span>
                    <p className="text-sm font-medium mt-2">{t}</p>
                    <p className="text-xs text-muted-foreground mt-1">{d}</p>
                  </div>
                ))}
              </div>
              <div className="text-center mt-6">
                <Link href="/dashboard/create" className="inline-flex items-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-9 px-4 text-sm font-medium">
                  Create interview
                </Link>
              </div>
            </div>
          ) : visible.length === 0 ? (
            <p className="px-5 py-8 text-center text-sm text-muted-foreground">No interviews match.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-muted-foreground border-b border-border/40">
                    <th className="font-medium px-5 py-2.5">Interview</th>
                    <th className="font-medium px-3 py-2.5">Status</th>
                    <th className="font-medium px-3 py-2.5 w-48">Progress</th>
                    <th className="font-medium px-3 py-2.5">AI recommendations</th>
                    <th className="font-medium px-3 py-2.5 text-right">Avg score</th>
                    <th className="font-medium px-5 py-2.5 text-right">Created</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/40">
                  {visible.map((i) => {
                    const st = interviewState(i);
                    const stats = summary?.per_interview[i.id];
                    const pct = i.candidate_count ? Math.round((i.completed_count / i.candidate_count) * 100) : 0;
                    const recs = Object.entries(stats?.recommendations ?? {}).sort(
                      (a, b) => Object.keys(REC).indexOf(a[0]) - Object.keys(REC).indexOf(b[0]));
                    return (
                      <tr key={i.id} className="hover:bg-muted/40 transition-colors cursor-pointer" onClick={() => router.push(`/dashboard/interviews/${i.id}`)}>
                        <td className="px-5 py-3.5">
                          <Link href={`/dashboard/interviews/${i.id}`} className="font-medium hover:underline" onClick={(e) => e.stopPropagation()}>
                            {i.title}
                          </Link>
                          <p className="text-xs text-muted-foreground mt-0.5">
                            {i.role}{i.company ? ` · ${i.company}` : ""} · {i.time_budget_minutes} min · proctoring {i.proctoring_mode}
                          </p>
                        </td>
                        <td className="px-3 py-3.5">
                          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${st.cls}`}>{st.label}</span>
                          {i.blueprint_has_draft_changes && <p className="text-[11px] text-amber-400 mt-1">unpublished changes</p>}
                        </td>
                        <td className="px-3 py-3.5">
                          <div className="flex items-center gap-2">
                            <div className="h-1.5 flex-1 rounded-full bg-muted overflow-hidden">
                              <div className="h-full bg-primary" style={{ width: `${pct}%` }} />
                            </div>
                            <span className="text-xs tabular-nums text-muted-foreground w-12 text-right">{i.completed_count}/{i.candidate_count}</span>
                          </div>
                        </td>
                        <td className="px-3 py-3.5">
                          {recs.length === 0 ? (
                            <span className="text-xs text-muted-foreground">—</span>
                          ) : (
                            <div className="flex flex-wrap items-center gap-2.5">
                              {recs.map(([rec, n]) => (
                                <span key={rec} className="inline-flex items-center gap-1 text-xs" title={REC[rec]?.label ?? rec}>
                                  <span className={`h-2 w-2 rounded-full ${REC[rec]?.dot ?? "bg-zinc-400"}`} />
                                  <span className="tabular-nums">{n}</span>
                                </span>
                              ))}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-3.5 text-right tabular-nums">
                          {stats?.avg_score != null ? stats.avg_score.toFixed(1) : <span className="text-muted-foreground">—</span>}
                        </td>
                        <td className="px-5 py-3.5 text-right text-xs text-muted-foreground whitespace-nowrap">
                          {new Date(i.created_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {interviews.length > 0 && (
            <div className="flex flex-wrap items-center gap-4 px-5 py-3 border-t border-border/40 text-[11px] text-muted-foreground">
              {Object.entries(REC).map(([k, r]) => (
                <span key={k} className="inline-flex items-center gap-1.5"><span className={`h-2 w-2 rounded-full ${r.dot}`} />{r.label}</span>
              ))}
            </div>
          )}
        </Card>
      </main>
    </div>
  );
}
