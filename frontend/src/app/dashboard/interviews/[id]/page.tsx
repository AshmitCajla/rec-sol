"use client";

import { Suspense, use, useCallback, useEffect, useState } from "react";
import { CampaignSettingsForm } from "@/components/campaign-settings";
import { CampaignAnalytics } from "@/components/campaign-analytics";
import Link from "next/link";
import { api, type Interview, type Question, type JobFields } from "@/lib/api";

const input = "flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm";
const small = "rounded-md border border-input bg-background px-2 py-1 text-sm";
const pretty = (s: string) => s.replace(/_/g, " ");
const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

type Tab = "blueprint" | "job" | "campaign" | "preview" | "versions";
type Comp = { name: string; weight: number; description: string };

const STATUS: Record<string, { label: string; style: string }> = {
  draft: { label: "Draft: not open to candidates", style: "bg-amber-500/10 text-amber-600" },
  approved: { label: "Approved", style: "bg-green-500/10 text-green-600" },
  active: { label: "Active: candidates have started", style: "bg-blue-500/10 text-blue-600" },
  completed: { label: "Closed to new candidates", style: "bg-muted text-muted-foreground" },
};

function blankQuestion(competency: string): Question {
  return { question: "", competency, difficulty: 3, expected_concepts: [], evaluation_rubric: "", allowed_followups: [],
    max_time_seconds: 180, weight: 1, expected_answer: "" };
}

function QuestionEditor({ q, i, total, comps, readOnly, onChange, onRemove, onMove }: {
  q: Question; i: number; total: number; comps: string[]; readOnly: boolean;
  onChange: (p: Partial<Question>) => void; onRemove: () => void; onMove: (d: -1 | 1) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="p-4 space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-mono text-muted-foreground">Q{i + 1}</span>
        <select aria-label="Competency" disabled={readOnly} value={q.competency} onChange={(e) => onChange({ competency: e.target.value })} className={small}>
          {comps.map((c) => <option key={c} value={c}>{pretty(c)}</option>)}
        </select>
        <label className="flex items-center gap-1">Difficulty
          <select disabled={readOnly} value={q.difficulty} onChange={(e) => onChange({ difficulty: Number(e.target.value) })} className={small}>
            {[1, 2, 3, 4, 5].map((d) => <option key={d}>{d}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1">Weight
          <input disabled={readOnly} type="number" step={0.5} min={0.5} max={5} value={q.weight ?? 1}
            onChange={(e) => onChange({ weight: Number(e.target.value) })} className={`${small} w-16`} />
        </label>
        <label className="flex items-center gap-1">Max
          <input disabled={readOnly} type="number" step={30} min={30} max={1200} value={q.max_time_seconds}
            onChange={(e) => onChange({ max_time_seconds: Number(e.target.value) })} className={`${small} w-20`} />s
        </label>
        <div className="ml-auto flex gap-2">
          <button onClick={() => setOpen(!open)} className="text-primary hover:underline">{open ? "Hide details" : "Rubric & details"}</button>
          {!readOnly && <>
            <button aria-label="Move up" disabled={i === 0} onClick={() => onMove(-1)} className="disabled:opacity-30">↑</button>
            <button aria-label="Move down" disabled={i === total - 1} onClick={() => onMove(1)} className="disabled:opacity-30">↓</button>
            <button onClick={onRemove} className="text-destructive hover:underline">Remove</button>
          </>}
        </div>
      </div>
      <textarea aria-label={`Question ${i + 1}`} readOnly={readOnly} value={q.question} onChange={(e) => onChange({ question: e.target.value })} rows={2} className={input} />
      {open && (
        <div className="grid gap-2 md:grid-cols-2 text-xs">
          <label className="space-y-1">Expected concepts (comma-separated)
            <input readOnly={readOnly} value={q.expected_concepts.join(", ")} onChange={(e) => onChange({ expected_concepts: list(e.target.value) })} className={input} />
          </label>
          <label className="space-y-1">Characteristics of a strong answer
            <input readOnly={readOnly} value={q.expected_answer ?? ""} onChange={(e) => onChange({ expected_answer: e.target.value })} className={input} />
          </label>
          <label className="space-y-1 md:col-span-2">Evaluation rubric
            <textarea readOnly={readOnly} value={q.evaluation_rubric} onChange={(e) => onChange({ evaluation_rubric: e.target.value })} rows={2} className={input} />
          </label>
          <label className="space-y-1 md:col-span-2">Allowed follow-ups (one per line)
            <textarea readOnly={readOnly} value={q.allowed_followups.join("\n")} rows={2}
              onChange={(e) => onChange({ allowed_followups: e.target.value.split("\n").map((x) => x.trim()).filter(Boolean) })} className={input} />
          </label>
        </div>
      )}
      {!open && q.expected_concepts.length > 0 && <p className="text-xs text-muted-foreground">Looks for: {q.expected_concepts.join(", ")}</p>}
    </div>
  );
}

function JobForm({ interview, onSave, busy }: { interview: Interview; onSave: (d: Parameters<typeof api.updateInterview>[1]) => void; busy: boolean }) {
  const [f, setF] = useState({
    title: interview.title, role: interview.role, company: interview.company || "",
    description: interview.description || "", seniority: interview.seniority || "",
    required: (interview.required_skills || []).join(", "), optional: (interview.optional_skills || []).join(", "),
    years: interview.min_years_experience ?? "", difficulty: interview.difficulty || "medium",
    expectations: interview.assessment_expectations || "", minutes: interview.time_budget_minutes, proctoring: interview.proctoring_mode,
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="p-4 grid gap-4 md:grid-cols-2 text-sm">
      <label className="space-y-1">Title<input value={f.title} onChange={set("title")} className={input} /></label>
      <label className="space-y-1">Company<input value={f.company} onChange={set("company")} className={input} /></label>
      <label className="space-y-1">Role<input value={f.role} onChange={set("role")} className={input} /></label>
      <label className="space-y-1">Seniority
        <select value={f.seniority} onChange={set("seniority")} className={input}>
          <option value="">Not specified</option>
          {["intern", "junior", "mid", "senior", "staff", "principal"].map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
      <label className="space-y-1 md:col-span-2">Job description<textarea value={f.description} onChange={set("description")} rows={4} className={input} /></label>
      <label className="space-y-1">Required skills (comma-separated)<input value={f.required} onChange={set("required")} className={input} /></label>
      <label className="space-y-1">Nice-to-have skills<input value={f.optional} onChange={set("optional")} className={input} /></label>
      <label className="space-y-1">Minimum years of experience<input type="number" min={0} max={50} value={f.years} onChange={set("years")} className={input} /></label>
      <label className="space-y-1">Difficulty
        <select value={f.difficulty} onChange={set("difficulty")} className={input}>
          <option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option>
        </select>
      </label>
      <label className="space-y-1">Interview length (minutes)<input type="number" min={5} max={120} value={f.minutes} onChange={set("minutes")} className={input} /></label>
      <label className="space-y-1">Proctoring
        <select value={f.proctoring} onChange={set("proctoring")} className={input}>
          <option value="standard">Standard: camera required</option><option value="strict">Strict: camera and screen</option><option value="off">Off</option>
        </select>
      </label>
      <label className="space-y-1 md:col-span-2">What a strong candidate should demonstrate
        <textarea value={f.expectations} onChange={set("expectations")} rows={3} className={input} />
      </label>
      <p className="md:col-span-2 text-xs text-muted-foreground">
        These details guide &ldquo;Generate with AI&rdquo;. Changing the interview length changes the assessment, so it creates a new draft version.
      </p>
      <div>
        <button disabled={busy || !f.title.trim() || !f.role.trim()} onClick={() => onSave({
          title: f.title.trim(), role: f.role.trim(), company: f.company, description: f.description || null,
          seniority: f.seniority || null, required_skills: list(f.required), optional_skills: list(f.optional),
          min_years_experience: f.years === "" ? null : Number(f.years), difficulty: f.difficulty as JobFields["difficulty"],
          assessment_expectations: f.expectations || null, proctoring_mode: f.proctoring,
          ...(Number(f.minutes) !== interview.time_budget_minutes ? { time_budget_minutes: Number(f.minutes) } : {}),
        })} className="h-9 px-4 rounded-md bg-primary text-primary-foreground disabled:opacity-50">Save job details</button>
      </div>
    </div>
  );
}

function Preview({ id, refreshKey }: { id: string; refreshKey: number }) {
  const [p, setP] = useState<Awaited<ReturnType<typeof api.blueprintPreview>> | null>(null);
  useEffect(() => { api.blueprintPreview(id).then(setP).catch(() => setP(null)); }, [id, refreshKey]);
  if (!p) return <p className="p-4 text-sm text-muted-foreground">Loading preview…</p>;
  return (
    <div className="p-4 space-y-4 text-sm">
      <p className="text-muted-foreground">
        Saved working copy. About {p.estimated_minutes} min of core questions in a {p.time_budget_minutes}-minute interview;
        up to {p.max_followups_per_question} follow-ups per question. A recommendation needs evidence for at least {Math.round(p.required_coverage * 100)}% of the competency weight.
      </p>
      {p.warnings.map((w) => <p key={w} role="alert" className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-amber-700 dark:text-amber-400">{w}</p>)}
      {p.errors.length > 0 && <ul className="list-disc pl-6 text-destructive">{p.errors.map((e) => <li key={e}>{e}</li>)}</ul>}
      <table className="w-full text-xs border">
        <thead className="bg-muted/40"><tr><th className="p-2 text-left">Competency</th><th className="p-2">Weight</th><th className="p-2">Questions</th><th className="p-2">Time</th><th className="p-2 text-left">Meaning</th></tr></thead>
        <tbody>{Object.entries(p.competencies).map(([c, v]) => (
          <tr key={c} className="border-t"><td className="p-2 capitalize">{pretty(c)}</td><td className="p-2 text-center">{Math.round(v.weight * 100)}%</td>
            <td className={`p-2 text-center ${v.questions ? "" : "text-destructive"}`}>{v.questions}</td><td className="p-2 text-center">{Math.round(v.seconds / 60)} min</td>
            <td className="p-2 text-muted-foreground">{v.description || "—"}</td></tr>))}
        </tbody>
      </table>
      <ol className="space-y-2">
        {p.questions.map((q) => (
          <li key={q.index} className="rounded-md bg-muted/40 px-3 py-2">
            <span className="text-xs text-muted-foreground">Q{q.index + 1} · {pretty(q.competency)} · difficulty {q.difficulty} · ≤{Math.round(q.max_time_seconds / 60)} min</span>
            <p>&ldquo;{q.question}&rdquo;</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Versions({ id, refreshKey }: { id: string; refreshKey: number }) {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof api.blueprintVersions>>>([]);
  useEffect(() => { api.blueprintVersions(id).then(setRows).catch(() => setRows([])); }, [id, refreshKey]);
  if (!rows.length) return <p className="p-4 text-sm text-muted-foreground">No published versions yet. Approving the blueprint publishes version 1.</p>;
  return (
    <div className="p-4 text-sm space-y-2">
      <p className="text-xs text-muted-foreground">Published versions never change. Each candidate is assessed against the version they started on.</p>
      <table className="w-full text-xs border">
        <thead className="bg-muted/40"><tr><th className="p-2 text-left">Version</th><th className="p-2">Approved</th><th className="p-2">Questions</th><th className="p-2">Candidates</th><th className="p-2 text-left">Rubric ID</th></tr></thead>
        <tbody>{rows.map((v) => (
          <tr key={v.id} className="border-t"><td className="p-2">v{v.version}{v.current && <span className="ml-2 rounded bg-primary/10 text-primary px-1.5">current</span>}</td>
            <td className="p-2 text-center">{v.approved_at ? new Date(v.approved_at).toLocaleString() : "—"}</td>
            <td className="p-2 text-center">{v.questions}</td><td className="p-2 text-center">{v.candidates}</td><td className="p-2 font-mono">{v.rubric_version}</td></tr>))}
        </tbody>
      </table>
    </div>
  );
}

function InterviewDetailPageContent({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [interview, setInterview] = useState<Interview | null>(null);
  const [bank, setBank] = useState<Question[]>([]);
  const [comps, setComps] = useState<Comp[]>([]);
  const [coverage, setCoverage] = useState(0.6);
  const [dirty, setDirty] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<Tab>("blueprint");
  const [refreshKey, setRefreshKey] = useState(0);
  const [shareLink, setShareLink] = useState<string | null>(() =>
    typeof window === "undefined" ? null : sessionStorage.getItem(`share_link:${id}`));

  const load = useCallback(() =>
    Promise.all([api.getInterview(id), api.validateBlueprint(id)]).then(([iv, v]) => {
      setInterview(iv);
      setBank(iv.question_bank);
      setComps(Object.entries(iv.competency_weights).map(([name, weight]) => ({
        name, weight: Math.round(weight * 100), description: iv.competency_descriptions?.[name] || "" })));
      setCoverage(iv.required_coverage ?? 0.6);
      setDirty(false);
      setErrors(v.errors);
      setRefreshKey((k) => k + 1);
    }), [id]);

  useEffect(() => {
    load().catch((e) => setMessage({ text: e.message, error: true }));
  }, [load]);

  const saveAsTemplate = async () => {
    if (!interview) return;
    const name = window.prompt("Template name", interview.role || interview.title);
    if (!name || !name.trim()) return;
    await run(async () => {
      const existing = (await api.listTemplates()).find((t) => t.name.toLowerCase() === name.trim().toLowerCase());
      if (existing) {
        if (!window.confirm(`A template called “${existing.name}” exists. Replace its content with this job's current blueprint and settings? Jobs created from it earlier are not changed.`)) return;
        await api.updateTemplate(existing.id, { interview_id: interview.id });
      } else {
        await api.createTemplate({ name: name.trim(), interview_id: interview.id });
      }
    }, "Saved as a template. Find it under Templates.");
  };

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await fn();
      await load();
      if (done) setMessage({ text: done });
    } catch (e) {
      setMessage({ text: e instanceof Error ? e.message : "Something went wrong", error: true });
    } finally {
      setBusy(false);
    }
  };

  if (!interview) {
    return <div className="flex min-h-screen items-center justify-center text-muted-foreground">{message?.text || "Loading…"}</div>;
  }

  const status = interview.blueprint_status;
  const closed = status === "completed";
  const published = interview.current_blueprint_version !== null;
  const open = published && !closed;
  const weightTotal = comps.reduce((s, c) => s + (Number(c.weight) || 0), 0);
  const compNames = comps.map((c) => c.name).filter(Boolean);
  const fullLink = shareLink ? `${window.location.origin}${shareLink}` : null;
  const touch = () => setDirty(true);
  const editQ = (i: number, patch: Partial<Question>) => { setBank((b) => b.map((q, j) => (j === i ? { ...q, ...patch } : q))); touch(); };
  const moveQ = (i: number, d: -1 | 1) => { setBank((b) => { const n = [...b]; [n[i], n[i + d]] = [n[i + d], n[i]]; return n; }); touch(); };
  const save = () => run(() => api.updateInterview(id, {
    question_bank: bank,
    competency_weights: comps.filter((c) => c.name.trim()).map((c) => ({ competency: c.name.trim(), weight: Number(c.weight) / 100 })),
    competency_descriptions: Object.fromEntries(comps.filter((c) => c.name.trim() && c.description.trim()).map((c) => [c.name.trim(), c.description.trim()])),
    required_coverage: coverage,
  }), published ? "Saved as a draft of the next version. Candidates keep using the current version until you approve it." : "Saved.");
  const nextVersion = (interview.current_blueprint_version ?? 0) + 1;
  const canApprove = !busy && !dirty && errors.length === 0 && (!published || interview.blueprint_has_draft_changes || closed);

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-5xl mx-auto px-6 py-4 flex items-center gap-4 text-sm">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          <span className="text-muted-foreground">/</span>
          <span className="font-medium">{interview.title}</span>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-8 space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold">{interview.title}</h1>
            <p className="text-muted-foreground text-sm mt-1">
              {interview.role}{interview.company ? ` at ${interview.company}` : ""}{interview.seniority ? ` · ${interview.seniority}` : ""} · {interview.time_budget_minutes} min · {interview.difficulty} · proctoring: {interview.proctoring_mode}
            </p>
            {(interview.department || interview.location || interview.expires_at) && (
              <p className="text-muted-foreground text-xs mt-1">
                {[interview.department, interview.location, interview.expires_at && `Deadline ${new Date(interview.expires_at).toLocaleString()}`].filter(Boolean).join(" · ")}
              </p>
            )}
          </div>
          <div className="flex flex-col items-end gap-1">
            <span className={`rounded-full px-3 py-1 text-xs font-medium ${STATUS[status].style}`}>
              {STATUS[status].label}{published ? ` · v${interview.current_blueprint_version}` : ""}
            </span>
            {interview.blueprint_has_draft_changes && <span className="text-xs text-amber-600">Unpublished changes (v{nextVersion} draft)</span>}
            {interview.status !== "active" && <span className="text-xs text-amber-600">Campaign closed</span>}
            <button onClick={saveAsTemplate} disabled={busy} className="text-xs text-muted-foreground underline-offset-2 hover:underline disabled:opacity-50">Save as template</button>
          </div>
        </div>

        <ol className="grid grid-cols-3 gap-3 text-sm">
          {[{ label: "1. Approve blueprint", done: published }, { label: "2. Add and invite candidates", done: interview.candidate_count > 0 },
            { label: "3. Review evaluations", done: interview.completed_count > 0 }].map((s) => (
            <li key={s.label} className={`rounded-lg border p-3 ${s.done ? "border-green-500/40" : ""}`}>{s.done ? "✓ " : ""}{s.label}</li>
          ))}
        </ol>

        {message && <div role={message.error ? "alert" : "status"} className={`rounded-md border px-4 py-2 text-sm ${message.error ? "border-destructive/30 bg-destructive/10 text-destructive" : "bg-muted"}`}>{message.text}</div>}

        {interview.candidate_count > 0 && <CampaignAnalytics interviewId={id} />}

        <section className="rounded-lg border bg-card">
          <div className="flex flex-wrap items-center justify-between gap-x-2 border-b px-2">
            <div role="tablist" className="flex overflow-x-auto max-w-full">
              {(["blueprint", "job", "campaign", "preview", "versions"] as Tab[]).map((t) => (
                <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
                  className={`shrink-0 px-3 sm:px-4 py-3 text-sm capitalize border-b-2 ${tab === t ? "border-primary font-medium" : "border-transparent text-muted-foreground"}`}>
                  {t === "job" ? "Job details" : t === "campaign" ? "Campaign" : t}
                </button>
              ))}
            </div>
            {tab === "blueprint" && !closed && (
              <div className="flex flex-wrap gap-2 py-2">
                <button disabled={busy} onClick={() => {
                  if (dirty && !window.confirm("Generating replaces your unsaved edits. Continue?")) return;
                  run(() => api.generateBlueprint(id), "Draft generated from the job details. Review it before approving.");
                }} className="h-9 px-3 rounded-md border text-sm hover:bg-muted disabled:opacity-50">Generate with AI</button>
                <button disabled={busy || !dirty} onClick={save} className="h-9 px-3 rounded-md border text-sm hover:bg-muted disabled:opacity-50">Save draft</button>
                <button disabled={!canApprove} title={dirty ? "Save first" : errors.length ? "Fix the problems listed" : ""}
                  onClick={() => run(() => api.approveBlueprint(id), `Version ${nextVersion} approved and published.`)}
                  className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">
                  {published ? `Approve v${nextVersion}` : "Approve"}
                </button>
              </div>
            )}
          </div>

          {tab === "blueprint" && (
            <>
              {errors.length > 0 && (
                <ul className="px-4 py-3 border-b bg-destructive/5 text-sm text-destructive list-disc pl-8">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
              )}
              {published && !closed && (
                <p className="px-4 py-2 border-b text-xs text-muted-foreground">
                  Edits never change a published version. They become version {nextVersion}; candidates already invited or interviewing keep the version they started on.
                </p>
              )}
              <div className="p-4 border-b space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Competencies</h3>
                  <span className={`text-xs ${weightTotal === 100 ? "text-muted-foreground" : "text-destructive"}`}>Weights total {weightTotal}% (must be 100%)</span>
                </div>
                {comps.map((c, i) => (
                  <div key={i} className="grid grid-cols-[minmax(0,1fr)_80px_auto] sm:grid-cols-[1fr_80px_2fr_auto] gap-2 items-center">
                    <input aria-label="Competency name" readOnly={closed} value={c.name} onChange={(e) => { setComps(comps.map((x, j) => j === i ? { ...x, name: e.target.value.replace(/\s+/g, "_").toLowerCase() } : x)); touch(); }} className={small} />
                    <label className="flex items-center gap-1 text-xs"><input aria-label="Weight percent" readOnly={closed} type="number" min={1} max={100} value={c.weight}
                      onChange={(e) => { setComps(comps.map((x, j) => j === i ? { ...x, weight: Number(e.target.value) } : x)); touch(); }} className={`${small} w-16`} />%</label>
                    <input aria-label="Description" readOnly={closed} placeholder="What this competency means for this role" value={c.description}
                      onChange={(e) => { setComps(comps.map((x, j) => j === i ? { ...x, description: e.target.value } : x)); touch(); }} className={`${small} col-span-3 sm:col-span-1 order-last sm:order-none min-w-0`} />
                    {!closed && <button onClick={() => { setComps(comps.filter((_, j) => j !== i)); touch(); }} className="text-xs text-destructive hover:underline">Remove</button>}
                  </div>
                ))}
                {!closed && <button onClick={() => { setComps([...comps, { name: "", weight: 0, description: "" }]); touch(); }} className="text-xs text-primary hover:underline">+ Add competency</button>}
                <label className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs pt-2">
                  Required coverage for a recommendation
                  <input type="range" min={0.3} max={1} step={0.05} disabled={closed} value={coverage} onChange={(e) => { setCoverage(Number(e.target.value)); touch(); }} />
                  <span className="font-medium">{Math.round(coverage * 100)}%</span>
                  <span className="text-muted-foreground">Below this, the AI reports &ldquo;insufficient evidence&rdquo; instead of a recommendation.</span>
                </label>
              </div>
              <div className="divide-y">
                {bank.map((q, i) => (
                  <QuestionEditor key={i} q={q} i={i} total={bank.length} comps={compNames.length ? compNames : [q.competency]} readOnly={closed}
                    onChange={(p) => editQ(i, p)} onRemove={() => { setBank((b) => b.filter((_, j) => j !== i)); touch(); }} onMove={(d) => moveQ(i, d)} />
                ))}
              </div>
              {!closed && (
                <div className="p-4 border-t">
                  <button onClick={() => { setBank((b) => [...b, blankQuestion(compNames[0] || "communication")]); touch(); }} className="text-sm text-primary hover:underline">+ Add question</button>
                </div>
              )}
            </>
          )}
          {tab === "job" && <JobForm key={refreshKey} interview={interview} busy={busy} onSave={(d) => run(() => api.updateInterview(id, d), "Job details saved.")} />}
          {tab === "campaign" && <CampaignSettingsForm key={refreshKey} interview={interview}
            onSaved={(text) => { setMessage({ text }); void load(); }} />}
          {tab === "preview" && <Preview id={id} refreshKey={refreshKey} />}
          {tab === "versions" && <Versions id={id} refreshKey={refreshKey} />}
        </section>

        <section className="rounded-lg border bg-card p-4 space-y-3">
          <h2 className="font-semibold">Candidates</h2>
          {open ? (
            <>
              <div className="flex flex-wrap gap-2">
                <Link href={`/dashboard/candidates?interview=${id}`} className="h-9 px-4 inline-flex items-center rounded-md bg-primary text-primary-foreground text-sm">Import / manage candidates</Link>
                <Link href={`/dashboard/review?interview=${id}`} className="h-9 px-4 inline-flex items-center rounded-md border text-sm hover:bg-muted">
                  Review & compare ({interview.completed_count}/{interview.candidate_count} completed)
                </Link>
                <button disabled={busy} onClick={() => {
                  if (window.confirm("Close this assessment to new candidates? Interviews already in progress can finish. You can reopen it by approving a new version."))
                    run(() => api.completeAssessment(id), "Assessment closed to new candidates.");
                }} className="h-9 px-4 rounded-md border text-sm hover:bg-muted">Close to new candidates</button>
              </div>
              <div className="text-sm space-y-2 pt-2">
                <p className="text-muted-foreground">
                  Open share link (anyone with it can register{interview.max_uses ? `, ${interview.uses_count}/${interview.max_uses} used` : ""}). Personal invitations from the candidates page are preferred.
                </p>
                {fullLink && (
                  <div className="flex gap-2">
                    <code className="flex-1 rounded border bg-muted/50 px-3 py-2 text-xs break-all">{fullLink}</code>
                    <button onClick={() => navigator.clipboard.writeText(fullLink)} className="px-3 rounded-md border text-xs hover:bg-muted">Copy</button>
                  </div>
                )}
                <button disabled={busy} onClick={() => run(async () => {
                  const r = await api.regenerateLink(id);
                  sessionStorage.setItem(`share_link:${id}`, r.share_link);
                  setShareLink(r.share_link);
                }, fullLink ? "New link created; the old link no longer works." : undefined)}
                  className="text-xs text-primary hover:underline">{fullLink ? "Regenerate link" : "Create share link"}</button>
              </div>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              {closed ? "This assessment is closed to new candidates. Approve a new version to reopen it." : "Approve the blueprint to start inviting candidates."}
              {interview.candidate_count > 0 && <> <Link href={`/dashboard/review?interview=${id}`} className="text-primary hover:underline">Review existing candidates</Link></>}
            </p>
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
