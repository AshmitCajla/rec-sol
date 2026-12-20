"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, type InterviewTemplate } from "@/lib/api";
import { RecruiterNav } from "@/components/recruiter-nav";

const input = "h-9 w-full rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function UseTemplate({ t, onCancel }: { t: InterviewTemplate; onCancel: () => void }) {
  const router = useRouter();
  const [title, setTitle] = useState(t.role ? `${t.role}` : t.name);
  const [company, setCompany] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const create = async () => {
    setBusy(true);
    setError("");
    try {
      const iv = await api.interviewFromTemplate(t.id, { title: title.trim(), company: company.trim() });
      router.push(`/dashboard/interviews/${iv.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create the job");
      setBusy(false);
    }
  };
  return (
    <div className="mt-3 rounded-lg border bg-muted/30 p-4 space-y-3">
      <p className="text-sm">A new job gets its own copy of this template. You review and approve its questions before inviting anyone.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Job title</span>
          <input className={input} value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Company (optional)</span>
          <input className={input} value={company} maxLength={255} onChange={(e) => setCompany(e.target.value)} /></label>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <div className="flex gap-2">
        <button disabled={busy || !title.trim()} onClick={create} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">{busy ? "Creating…" : "Create job"}</button>
        <button onClick={onCancel} className="h-9 px-4 rounded-md border text-sm hover:bg-muted">Cancel</button>
      </div>
    </div>
  );
}

function EditTemplate({ t, onDone }: { t: InterviewTemplate; onDone: (msg: string) => void }) {
  const p = t.payload as { time_budget_minutes?: number; question_mode?: string; required_coverage?: number };
  const [name, setName] = useState(t.name);
  const [description, setDescription] = useState(t.description ?? "");
  const [minutes, setMinutes] = useState(p.time_budget_minutes ?? 30);
  const [mode, setMode] = useState(p.question_mode ?? "adaptive");
  const [coverage, setCoverage] = useState(Math.round((p.required_coverage ?? 0.6) * 100));
  const [error, setError] = useState("");
  const save = async () => {
    setError("");
    try {
      await api.updateTemplate(t.id, { name: name.trim(), description: description.trim() || null,
        payload: { time_budget_minutes: minutes, question_mode: mode, required_coverage: coverage / 100 } });
      onDone("Template saved. Jobs already created from it are unchanged.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    }
  };
  return (
    <div className="mt-3 rounded-lg border bg-muted/30 p-4 space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Name</span>
          <input className={input} value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Description</span>
          <input className={input} value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Default duration (minutes, 5–120)</span>
          <input type="number" className={input} min={5} max={120} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Interview type</span>
          <select className={input} value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="adaptive">Adaptive (follow-ups depend on answers)</option>
            <option value="standardized">Standardised (same questions for everyone)</option>
          </select></label>
        <label className="space-y-1 sm:col-span-2"><span className="text-xs text-muted-foreground">Evidence needed before the AI gives a recommendation: {coverage}% of the blueprint</span>
          <input type="range" min={30} max={100} value={coverage} onChange={(e) => setCoverage(Number(e.target.value))} className="w-full" /></label>
      </div>
      <p className="text-xs text-muted-foreground">To change the questions or competencies, edit them on a job created from this template, then use “Update template” on that job.</p>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <button onClick={save} disabled={!name.trim()} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">Save template</button>
    </div>
  );
}

export default function TemplatesPage() {
  const router = useRouter();
  const [items, setItems] = useState<InterviewTemplate[] | null>(null);
  const [open, setOpen] = useState<{ id: string; mode: "use" | "edit" } | null>(null);
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null);

  const load = useCallback(() => api.listTemplates().then(setItems).catch((e) => {
    if (e?.status === 401) router.push("/login");
    else setNotice({ text: e instanceof Error ? e.message : "Could not load templates", error: true });
  }), [router]);
  useEffect(() => { void load(); }, [load]);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setNotice(null);
    try {
      await fn();
      setNotice({ text: done });
      setOpen(null);
      await load();
    } catch (e) {
      setNotice({ text: e instanceof Error ? e.message : "Something went wrong", error: true });
    }
  };

  return (
    <div className="min-h-screen">
      <RecruiterNav />
      <main className="max-w-5xl mx-auto px-4 sm:px-6 py-8 space-y-6">
        <div>
          <h1 className="text-2xl font-semibold">Interview templates</h1>
          <p className="text-sm text-muted-foreground">Reuse a tested blueprint for a new job. Save one from any job with “Save as template”.</p>
        </div>
        {notice && <p role="status" className={`text-sm ${notice.error ? "text-destructive" : "text-emerald-500"}`}>{notice.text}</p>}
        {items === null && <div className="space-y-3">{[0, 1].map((i) => <div key={i} className="h-24 rounded-xl bg-muted animate-pulse" />)}</div>}
        {items?.length === 0 && (
          <div className="rounded-xl border border-dashed p-10 text-center">
            <p className="font-medium">No templates yet</p>
            <p className="text-sm text-muted-foreground mt-1">Open a job whose questions you are happy with and choose “Save as template”.</p>
          </div>
        )}
        <ul className="space-y-3">
          {items?.map((t) => (
            <li key={t.id} className="rounded-xl border bg-card p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="font-medium">{t.name} <span className="text-xs text-muted-foreground font-normal">v{t.version}</span></p>
                  {t.description && <p className="text-sm text-muted-foreground">{t.description}</p>}
                  <p className="text-xs text-muted-foreground mt-1">
                    {[t.role, t.seniority, t.time_budget_minutes && `${t.time_budget_minutes} min`, t.question_mode, `${t.questions} questions`].filter(Boolean).join(" · ")}
                  </p>
                  {t.competencies.length > 0 && <p className="text-xs text-muted-foreground mt-1">Competencies: {t.competencies.map((c) => c.replace(/_/g, " ")).join(", ")}</p>}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button onClick={() => setOpen({ id: t.id, mode: "use" })} className="h-8 px-3 rounded-md bg-primary text-primary-foreground text-sm">Use</button>
                  <button onClick={() => setOpen({ id: t.id, mode: "edit" })} className="h-8 px-3 rounded-md border text-sm hover:bg-muted">Edit</button>
                  <button onClick={() => act(() => api.duplicateTemplate(t.id), "Template duplicated.")} className="h-8 px-3 rounded-md border text-sm hover:bg-muted">Duplicate</button>
                  <button onClick={() => { if (window.confirm(`Archive “${t.name}”? Jobs created from it are not affected.`)) void act(() => api.archiveTemplate(t.id), "Template archived."); }}
                    className="h-8 px-3 rounded-md border text-sm text-muted-foreground hover:bg-muted">Archive</button>
                </div>
              </div>
              {open?.id === t.id && open.mode === "use" && <UseTemplate t={t} onCancel={() => setOpen(null)} />}
              {open?.id === t.id && open.mode === "edit" && <EditTemplate t={t} onDone={(m) => { setNotice({ text: m }); setOpen(null); void load(); }} />}
            </li>
          ))}
        </ul>
      </main>
    </div>
  );
}
