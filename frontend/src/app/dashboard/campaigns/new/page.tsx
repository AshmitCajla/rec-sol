"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Loader2, Sparkles, Video, Mic, MonitorUp, Plus, X } from "lucide-react";
import { RecruiterNav } from "@/components/recruiter-nav";
import { ImportWizard } from "@/components/campaign/import-wizard";
import { api, type Interview } from "@/lib/api";
import { campaignApi, type JobPlan } from "@/lib/campaign-api";

const field = "flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const split = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
const pretty = (s: string) => s.replace(/_/g, " ");
const COMPETENCIES = [
  ["technical_fundamentals", "Technical fundamentals"], ["problem_solving", "Problem solving"],
  ["practical_implementation", "Practical implementation"], ["communication", "Communication"],
  ["role_specific", "Role-specific skills"],
] as const;
const DEFAULT_WEIGHTS: Record<string, number> = { technical_fundamentals: 25, problem_solving: 25, practical_implementation: 25, communication: 15, role_specific: 10 };
const RECORDING = [
  { value: "off", label: "Microphone only", icon: [Mic], detail: "Voice answers are transcribed and the conversation audio is recorded. No camera." },
  { value: "standard", label: "Camera + microphone", icon: [Video, Mic], detail: "Camera video and conversation audio are recorded. Works on laptops and phones." },
  { value: "strict", label: "Camera + microphone + screen", icon: [Video, Mic, MonitorUp], detail: "Adds a full-screen share. Desktop browsers only; candidates are told before they start." },
] as const;
const STEPS = ["Job details", "Assessment plan", "Candidates", "Review and launch"];
const PLAN_SECTIONS: Array<[keyof JobPlan, string, string]> = [
  ["knowledge_areas", "Technical knowledge areas", "What the candidate should know"],
  ["problem_solving", "Practical problem solving", "Scenarios the interviewer can probe"],
  ["communication", "Communication", "How they should explain their reasoning"],
  ["experience_expectations", "Experience-level expectations", "What this level should demonstrate"],
  ["claims_to_verify", "Resume claims worth verifying", "Claims are never treated as evidence; they are probed in the interview"],
];

function Stepper({ step, maxStep, go }: { step: number; maxStep: number; go: (n: number) => void }) {
  return (
    <ol className="flex flex-wrap gap-2 sm:gap-0 sm:items-center" aria-label="Progress">
      {STEPS.map((s, i) => (
        <li key={s} className="flex items-center">
          <button disabled={i > maxStep} onClick={() => go(i)} aria-current={i === step ? "step" : undefined}
            className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-sm ${i === step ? "bg-primary text-primary-foreground" : i < step || i <= maxStep ? "text-foreground hover:bg-muted" : "text-muted-foreground"}`}>
            <span className={`flex h-5 w-5 items-center justify-center rounded-full text-[11px] ${i < step ? "bg-emerald-500 text-white" : "border"}`}>{i < step ? <Check className="h-3 w-3" /> : i + 1}</span>{s}
          </button>
          {i < STEPS.length - 1 && <span className="hidden sm:block w-8 h-px bg-border mx-1" aria-hidden />}
        </li>
      ))}
    </ol>
  );
}

function ListEditor({ items, onChange, placeholder }: { items: string[]; onChange: (v: string[]) => void; placeholder: string }) {
  const [draft, setDraft] = useState("");
  return (
    <div className="space-y-1.5">
      {items.map((it, i) => (
        <div key={i} className="flex gap-2">
          <input value={it} onChange={(e) => onChange(items.map((x, j) => (j === i ? e.target.value : x)))} className={field} aria-label={`Item ${i + 1}`} />
          <button onClick={() => onChange(items.filter((_, j) => j !== i))} aria-label="Remove" className="px-2 text-muted-foreground hover:text-foreground"><X className="h-4 w-4" /></button>
        </div>
      ))}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (draft.trim()) { onChange([...items, draft.trim()]); setDraft(""); } }}>
        <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={placeholder} className={field} />
        <button className="px-3 rounded-md border text-sm inline-flex items-center gap-1"><Plus className="h-3.5 w-3.5" />Add</button>
      </form>
    </div>
  );
}

function JobStep({ initial, onSaved }: { initial: Interview | null; onSaved: (iv: Interview) => void }) {
  const [f, setF] = useState(() => ({
    title: initial?.title ?? "", role: initial?.role ?? "", company: initial?.company ?? "",
    department: initial?.department ?? "", location: initial?.location ?? "",
    min: initial?.min_years_experience?.toString() ?? "", max: initial?.max_years_experience?.toString() ?? "",
    seniority: initial?.seniority ?? "", description: initial?.description ?? "",
    required: (initial?.required_skills ?? []).join(", "), optional: (initial?.optional_skills ?? []).join(", "),
    minutes: initial?.time_budget_minutes ?? 30, difficulty: initial?.difficulty ?? "medium",
    language: initial?.interview_language ?? "en-IN",
    deadline: initial?.deadline_at ? initial.deadline_at.slice(0, 16) : "",
    ttl: initial?.invite_ttl_days?.toString() ?? "7", mode: initial?.proctoring_mode ?? "standard",
    support: initial?.support_email ?? "", recipients: (initial?.report_recipients ?? []).join(", "),
  }));
  const [weights, setWeights] = useState<Record<string, number>>(() => initial
    ? Object.fromEntries(Object.entries(initial.competency_weights).map(([k, v]) => [k, Math.round(v * 100)]))
    : { ...DEFAULT_WEIGHTS });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const total = Object.values(weights).reduce((a, b) => a + b, 0);
  const locked = !!initial && initial.blueprint_status !== "draft";

  const loadJd = async (file: File | undefined) => {
    if (!file) return;
    if (file.size > 200_000 || !/\.(txt|md)$/i.test(file.name)) { setError("Upload the job description as a .txt or .md file (or paste it)."); return; }
    setF({ ...f, description: (await file.text()).slice(0, 20000) });
  };

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const body = {
        title: f.title.trim() || f.role.trim(), role: f.role.trim(), company: f.company.trim(),
        department: f.department.trim() || null, location: f.location.trim() || null,
        min_years_experience: f.min === "" ? null : Number(f.min), max_years_experience: f.max === "" ? null : Number(f.max),
        seniority: f.seniority || null, description: f.description.trim() || null,
        required_skills: split(f.required), optional_skills: split(f.optional), time_budget_minutes: Number(f.minutes),
        difficulty: f.difficulty as "easy" | "medium" | "hard", interview_language: f.language,
        deadline_at: f.deadline ? new Date(f.deadline).toISOString() : null, invite_ttl_days: Number(f.ttl) || null,
        proctoring_mode: f.mode, support_email: f.support.trim() || null, report_recipients: split(f.recipients),
        criteria: split(f.required).slice(0, 6),
      };
      const weightList = Object.entries(weights).filter(([, w]) => w > 0).map(([competency, w]) => ({ competency, weight: w / 100 }));
      const iv = initial
        ? await api.updateInterview(initial.id, { ...body, ...(locked ? {} : { competency_weights: weightList }) } as Parameters<typeof api.updateInterview>[1])
        : await api.createInterview({ ...body, competency_weights: weightList } as Parameters<typeof api.createInterview>[0]);
      onSaved(iv);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    } finally {
      setSaving(false);
    }
  };

  const valid = f.role.trim() && total === 100 && (!f.min || !f.max || Number(f.max) >= Number(f.min));
  return (
    <div className="space-y-8">
      <section className="grid gap-4 sm:grid-cols-2">
        <label className="space-y-1.5 text-sm"><span>Job title <span className="text-red-400">*</span></span><input value={f.role} onChange={set("role")} className={field} placeholder="Backend Engineer" /></label>
        <label className="space-y-1.5 text-sm"><span>Campaign name</span><input value={f.title} onChange={set("title")} className={field} placeholder="Defaults to the job title" /></label>
        <label className="space-y-1.5 text-sm"><span>Company</span><input value={f.company} onChange={set("company")} className={field} /></label>
        <label className="space-y-1.5 text-sm"><span>Department</span><input value={f.department} onChange={set("department")} className={field} placeholder="Engineering" /></label>
        <label className="space-y-1.5 text-sm"><span>Location</span><input value={f.location} onChange={set("location")} className={field} placeholder="Bengaluru / Remote" /></label>
        <div className="grid grid-cols-3 gap-2 text-sm">
          <label className="space-y-1.5"><span>Min years</span><input type="number" min={0} max={50} value={f.min} onChange={set("min")} className={field} /></label>
          <label className="space-y-1.5"><span>Max years</span><input type="number" min={0} max={50} value={f.max} onChange={set("max")} className={field} /></label>
          <label className="space-y-1.5"><span>Level</span>
            <select value={f.seniority} onChange={set("seniority")} className={field}><option value="">—</option>{["intern", "junior", "mid", "senior", "staff", "principal"].map((s) => <option key={s} value={s}>{s}</option>)}</select></label>
        </div>
      </section>

      <section className="space-y-2">
        <div className="flex items-end justify-between gap-3">
          <label htmlFor="jd" className="text-sm">Job description</label>
          <label className="text-xs text-muted-foreground hover:text-foreground cursor-pointer">Upload .txt/.md<input type="file" accept=".txt,.md,text/plain" className="sr-only" onChange={(e) => loadJd(e.target.files?.[0])} /></label>
        </div>
        <textarea id="jd" value={f.description} onChange={set("description")} rows={8} className={field} placeholder="Paste the job description. It is used to draft the assessment plan and questions, which you review before anything is sent." />
      </section>

      <section className="grid gap-4 sm:grid-cols-2">
        <label className="space-y-1.5 text-sm"><span>Required skills (comma separated)</span><input value={f.required} onChange={set("required")} className={field} placeholder="Python, PostgreSQL, REST APIs" /></label>
        <label className="space-y-1.5 text-sm"><span>Optional skills</span><input value={f.optional} onChange={set("optional")} className={field} placeholder="Kafka, Kubernetes" /></label>
      </section>

      <section className="space-y-3">
        <div className="flex items-baseline justify-between">
          <h3 className="text-sm font-medium">Competencies to assess</h3>
          <span className={`text-xs tabular-nums ${total === 100 ? "text-muted-foreground" : "text-amber-400"}`}>Weights total {total}% {total !== 100 && "(must be 100%)"}</span>
        </div>
        {locked && <p className="text-xs text-muted-foreground">The rubric is approved; change weights in the blueprint editor (it creates a new version).</p>}
        <div className="grid gap-2 sm:grid-cols-2">
          {COMPETENCIES.map(([k, label]) => (
            <label key={k} className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2 text-sm">
              <span className="flex items-center gap-2"><input type="checkbox" disabled={locked} checked={(weights[k] ?? 0) > 0} onChange={(e) => setWeights({ ...weights, [k]: e.target.checked ? 10 : 0 })} />{label}</span>
              <span className="flex items-center gap-1"><input type="number" disabled={locked || !weights[k]} min={0} max={100} step={5} value={weights[k] ?? 0}
                onChange={(e) => setWeights({ ...weights, [k]: Number(e.target.value) })} className="w-16 rounded-md border bg-background px-2 py-1 text-sm text-right" aria-label={`${label} weight`} />%</span>
            </label>
          ))}
        </div>
      </section>

      <section className="grid gap-4 sm:grid-cols-3">
        <label className="space-y-1.5 text-sm"><span>Interview length</span>
          <select value={f.minutes} onChange={set("minutes")} className={field}>{[10, 15, 20, 25, 30, 40, 45, 60].map((m) => <option key={m} value={m}>{m} minutes</option>)}</select></label>
        <label className="space-y-1.5 text-sm"><span>Question difficulty</span>
          <select value={f.difficulty} onChange={set("difficulty")} className={field}><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select></label>
        <label className="space-y-1.5 text-sm"><span>Interview language</span>
          <select value={f.language} onChange={set("language")} className={field}><option value="en-IN">English (India)</option><option value="en-US">English (US)</option><option value="en-GB">English (UK)</option></select>
          <span className="block text-[11px] text-muted-foreground">Speech recognition uses the server&apos;s configured English model; other languages are not supported yet.</span></label>
      </section>

      <section className="space-y-2">
        <h3 className="text-sm font-medium">What is recorded</h3>
        <div className="grid gap-3 sm:grid-cols-3">
          {RECORDING.map((r) => (
            <label key={r.value} className={`rounded-xl border p-4 cursor-pointer space-y-2 ${f.mode === r.value ? "border-primary ring-1 ring-primary" : "hover:bg-muted/30"}`}>
              <input type="radio" name="mode" value={r.value} checked={f.mode === r.value} onChange={set("mode")} className="sr-only" />
              <span className="flex gap-1.5">{r.icon.map((I, i) => <I key={i} className="h-4 w-4" aria-hidden />)}</span>
              <span className="block text-sm font-medium">{r.label}</span>
              <span className="block text-xs text-muted-foreground">{r.detail}</span>
            </label>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">Candidates see exactly this before anything starts and must agree first. Recordings are deleted automatically under your organisation&apos;s retention setting (7 days by default, 10 at most).</p>
      </section>

      <section className="grid gap-4 sm:grid-cols-2">
        <label className="space-y-1.5 text-sm"><span>Campaign deadline</span><input type="datetime-local" value={f.deadline} onChange={set("deadline")} className={field} />
          <span className="block text-[11px] text-muted-foreground">Invitations stop working at the deadline; a summary report is emailed afterwards.</span></label>
        <label className="space-y-1.5 text-sm"><span>Each invitation expires after</span>
          <select value={f.ttl} onChange={set("ttl")} className={field}>{[2, 3, 5, 7, 10, 14, 21, 30].map((d) => <option key={d} value={d}>{d} days</option>)}</select></label>
        <label className="space-y-1.5 text-sm"><span>Support contact shown to candidates</span><input type="email" value={f.support} onChange={set("support")} className={field} placeholder="talent@company.com" /></label>
        <label className="space-y-1.5 text-sm"><span>Also send the summary report to</span><input value={f.recipients} onChange={set("recipients")} className={field} placeholder="hiring.manager@company.com" /></label>
      </section>

      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex justify-end">
        <button onClick={save} disabled={!valid || saving} className="h-10 px-6 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50 inline-flex items-center gap-2">
          {saving && <Loader2 className="h-4 w-4 animate-spin" />}Save and continue</button>
      </div>
    </div>
  );
}

type Preview = Awaited<ReturnType<typeof api.blueprintPreview>>;

function PlanStep({ iv, onChange, next }: { iv: Interview; onChange: (iv: Interview) => void; next: () => void }) {
  const [plan, setPlan] = useState<JobPlan | null>((iv.job_analysis && Object.keys(iv.job_analysis).length ? iv.job_analysis : null) as JobPlan | null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);

  useEffect(() => { api.blueprintPreview(iv.id).then(setPreview).catch(() => {}); }, [iv]);

  const act = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setError("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : "Failed"); } finally { setBusy(null); }
  };
  const update = (p: JobPlan) => { setPlan(p); setDirty(true); };

  return (
    <div className="space-y-8">
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="font-medium">Assessment plan</h3>
            <p className="text-xs text-muted-foreground">Drawn from your job description. Edit anything; the interviewer and evaluator follow the approved version.</p>
          </div>
          <button onClick={() => act("plan", async () => { setPlan(await campaignApi.generatePlan(iv.id)); setDirty(false); onChange(await api.getInterview(iv.id)); })}
            disabled={!!busy} className="h-9 px-4 rounded-lg border text-sm inline-flex items-center gap-2">
            {busy === "plan" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}{plan ? "Regenerate" : "Generate from job description"}</button>
        </div>
        {plan?.source === "job_fields" && <p className="text-xs text-amber-400">The AI model was unavailable, so this plan restates your job fields only. Add detail by hand.</p>}
        {plan && (
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="rounded-xl border p-4 space-y-3 lg:col-span-2">
              <h4 className="text-sm font-medium">Competencies: what a good answer shows</h4>
              {plan.competencies.map((c, i) => (
                <label key={c.name} className="block text-sm space-y-1"><span className="capitalize text-muted-foreground">{pretty(c.name)} · {Math.round((iv.competency_weights[c.name] ?? 0) * 100)}%</span>
                  <textarea rows={2} value={c.what_good_looks_like} className={field}
                    onChange={(e) => update({ ...plan, competencies: plan.competencies.map((x, j) => j === i ? { ...x, what_good_looks_like: e.target.value } : x) })} /></label>
              ))}
            </div>
            {PLAN_SECTIONS.map(([k, title, hint]) => (
              <div key={k} className="rounded-xl border p-4 space-y-2">
                <h4 className="text-sm font-medium">{title}</h4>
                <p className="text-xs text-muted-foreground">{hint}</p>
                <ListEditor items={(plan[k] as string[]) ?? []} onChange={(v) => update({ ...plan, [k]: v })} placeholder="Add an item" />
              </div>
            ))}
          </div>
        )}
        {plan && dirty && (
          <button onClick={() => act("save", async () => { setPlan(await campaignApi.savePlan(iv.id, plan)); setDirty(false); onChange(await api.getInterview(iv.id)); })}
            className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm">{busy === "save" ? "Saving…" : "Save plan"}</button>
        )}
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="font-medium">Interview structure and rubric</h3>
            <p className="text-xs text-muted-foreground">Core questions in order. The interviewer adapts the wording and follow-ups to each candidate, but every candidate is assessed on the same competencies and rubric.</p>
          </div>
          <div className="flex gap-2">
            <button onClick={() => act("questions", async () => { onChange(await api.generateBlueprint(iv.id)); setPreview(await api.blueprintPreview(iv.id)); })}
              disabled={!!busy} className="h-9 px-4 rounded-lg border text-sm inline-flex items-center gap-2">
              {busy === "questions" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}Draft questions from the plan</button>
            <Link href={`/dashboard/interviews/${iv.id}`} className="h-9 px-4 rounded-lg border text-sm inline-flex items-center">Edit questions and rubric</Link>
          </div>
        </div>
        {preview && (
          <div className="rounded-xl border divide-y">
            {preview.questions.map((q) => (
              <div key={q.index} className="p-3 text-sm flex gap-3">
                <span className="font-mono text-xs text-muted-foreground w-6 shrink-0">Q{q.index + 1}</span>
                <div className="flex-1"><p>{q.question}</p>
                  <p className="text-xs text-muted-foreground mt-0.5 capitalize">{pretty(q.competency)} · difficulty {q.difficulty} · up to {Math.round(q.max_time_seconds / 60)} min</p></div>
              </div>
            ))}
            <div className="p-3 text-xs text-muted-foreground">About {preview.estimated_minutes} min of core questions in a {preview.time_budget_minutes}-minute interview, up to {preview.max_followups_per_question} follow-ups each.
              {preview.warnings.map((w) => <p key={w} className="text-amber-400 mt-1">{w}</p>)}
              {preview.errors.map((w) => <p key={w} className="text-red-400 mt-1">{w}</p>)}</div>
          </div>
        )}
      </section>

      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4">
        <p className="text-sm">{iv.blueprint_status === "draft" ? "Approve the questions and rubric to open the campaign to candidates." : iv.blueprint_has_draft_changes ? "You have unpublished changes. Approve them as a new version." : `Approved: version ${iv.current_blueprint_version}.`}</p>
        <div className="flex gap-2">
          {(iv.blueprint_status === "draft" || iv.blueprint_has_draft_changes) && (
            <button disabled={!!busy || dirty || (preview?.errors.length ?? 0) > 0} onClick={() => act("approve", async () => onChange(await api.approveBlueprint(iv.id)))}
              className="h-9 px-4 rounded-lg bg-primary text-primary-foreground text-sm disabled:opacity-50">{busy === "approve" ? "Approving…" : "Approve rubric"}</button>
          )}
          <button disabled={iv.blueprint_status === "draft"} onClick={next} className="h-9 px-4 rounded-lg border text-sm disabled:opacity-50">Continue</button>
        </div>
      </div>
    </div>
  );
}

function LaunchStep({ iv }: { iv: Interview }) {
  const router = useRouter();
  const [count, setCount] = useState<number | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    campaignApi.analytics(iv.id).then((a) => { setCount(a.ready_to_invite); setProblems(a.launch_problems); }).catch((e) => setError(e.message));
  }, [iv.id]);
  const mode = RECORDING.find((r) => r.value === iv.proctoring_mode);
  return (
    <div className="space-y-6">
      <dl className="grid gap-3 sm:grid-cols-2 text-sm">
        {[["Job", `${iv.role}${iv.company ? ` at ${iv.company}` : ""}`], ["Interview", `${iv.time_budget_minutes} minutes, ${Object.keys(iv.competency_weights).length} competencies`],
          ["Recording", mode?.label ?? iv.proctoring_mode], ["Deadline", iv.deadline_at ? new Date(iv.deadline_at).toLocaleString() : "None"],
          ["Invitation validity", `${iv.invite_ttl_days ?? "Default"} days (never past the deadline)`], ["Candidates ready to invite", count ?? "…"]].map(([k, v]) => (
          <div key={k as string} className="rounded-lg border px-4 py-3"><dt className="text-xs text-muted-foreground">{k}</dt><dd className="mt-0.5 font-medium">{v}</dd></div>
        ))}
      </dl>
      {problems.length > 0 && <ul className="text-sm text-amber-400 list-disc pl-5">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
      <p className="text-xs text-muted-foreground">Launching emails a personal, single-candidate link to every imported candidate with a valid email. Each email is queued and its status is shown on the dashboard (queued, handed to the mail server, or failed). Candidates you import later are invited automatically while the campaign runs.</p>
      {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      <div className="flex gap-3">
        <button disabled={busy || problems.length > 0 || !count} onClick={async () => {
          setBusy(true); setError("");
          try { await campaignApi.launch(iv.id); router.push(`/dashboard/campaigns/${iv.id}`); } catch (e) { setError(e instanceof Error ? e.message : "Failed"); setBusy(false); }
        }} className="h-10 px-6 rounded-lg bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">
          {busy ? "Launching…" : `Launch and invite ${count ?? ""} candidate${count === 1 ? "" : "s"}`}</button>
        <Link href={`/dashboard/campaigns/${iv.id}`} className="h-10 px-4 rounded-lg border text-sm inline-flex items-center">Save as draft</Link>
      </div>
    </div>
  );
}

function Wizard() {
  const params = useSearchParams();
  const router = useRouter();
  const [iv, setIv] = useState<Interview | null>(null);
  const [step, setStep] = useState(0);
  const [loading, setLoading] = useState(!!params.get("id"));
  const id = params.get("id");

  useEffect(() => {
    if (!id) return;
    api.getInterview(id).then((x) => { setIv(x); setStep(x.blueprint_status === "draft" ? 1 : 2); }).finally(() => setLoading(false));
  }, [id]);

  const saved = useCallback((x: Interview) => {
    setIv(x);
    if (!id) router.replace(`/dashboard/campaigns/new?id=${x.id}`);
    setStep(1);
  }, [id, router]);

  const maxStep = !iv ? 0 : iv.blueprint_status === "draft" ? 1 : 3;
  return (
    <div className="min-h-screen bg-background">
      <RecruiterNav />
      <main className="max-w-5xl mx-auto px-6 py-8 space-y-8">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold">{iv ? iv.title : "Create interview campaign"}</h1>
          <p className="text-sm text-muted-foreground">Define the role, review the AI interview plan, import candidates and send invitations.</p>
        </div>
        <Stepper step={step} maxStep={maxStep} go={setStep} />
        {loading ? <div className="h-64 rounded-xl bg-muted animate-pulse" /> : (
          <div className="rounded-2xl border bg-card p-6">
            {step === 0 && <JobStep initial={iv} onSaved={saved} />}
            {step === 1 && iv && <PlanStep iv={iv} onChange={setIv} next={() => setStep(2)} />}
            {step === 2 && iv && (
              <div className="space-y-6">
                <ImportWizard campaignId={iv.id} />
                <div className="flex justify-end"><button onClick={() => setStep(3)} className="h-10 px-5 rounded-lg border text-sm">Continue to launch</button></div>
              </div>
            )}
            {step === 3 && iv && <LaunchStep iv={iv} />}
          </div>
        )}
      </main>
    </div>
  );
}

export default function NewCampaignPage() {
  return <Suspense fallback={<div className="min-h-screen" />}><Wizard /></Suspense>;
}
