"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";

const TEMPLATES: Record<string, { role: string; criteria: string[]; weights: { competency: string; weight: number }[] }> = {
  backend: {
    role: "Backend Developer",
    criteria: ["API design", "Database knowledge", "System architecture", "Performance optimization"],
    weights: [
      { competency: "technical_fundamentals", weight: 0.3 },
      { competency: "problem_solving", weight: 0.25 },
      { competency: "practical_implementation", weight: 0.25 },
      { competency: "communication", weight: 0.1 },
      { competency: "role_specific", weight: 0.1 },
    ],
  },
  frontend: {
    role: "Frontend Developer",
    criteria: ["React/component architecture", "CSS/responsive design", "State management", "Performance"],
    weights: [
      { competency: "technical_fundamentals", weight: 0.25 },
      { competency: "problem_solving", weight: 0.2 },
      { competency: "practical_implementation", weight: 0.3 },
      { competency: "communication", weight: 0.15 },
      { competency: "role_specific", weight: 0.1 },
    ],
  },
  fullstack: {
    role: "Full Stack Developer",
    criteria: ["Frontend skills", "Backend skills", "Database design", "DevOps awareness"],
    weights: [
      { competency: "technical_fundamentals", weight: 0.25 },
      { competency: "problem_solving", weight: 0.25 },
      { competency: "practical_implementation", weight: 0.25 },
      { competency: "communication", weight: 0.15 },
      { competency: "role_specific", weight: 0.1 },
    ],
  },
  ml: {
    role: "ML Engineer",
    criteria: ["ML fundamentals", "Data pipeline design", "Model evaluation", "Production ML"],
    weights: [
      { competency: "technical_fundamentals", weight: 0.3 },
      { competency: "problem_solving", weight: 0.25 },
      { competency: "practical_implementation", weight: 0.2 },
      { competency: "communication", weight: 0.1 },
      { competency: "role_specific", weight: 0.15 },
    ],
  },
};

const field = "flex w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const splitList = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export default function CreateInterviewPage() {
  const router = useRouter();
  const [title, setTitle] = useState("");
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [criteria, setCriteria] = useState("");
  const [description, setDescription] = useState("");
  const [seniority, setSeniority] = useState("");
  const [requiredSkills, setRequiredSkills] = useState("");
  const [optionalSkills, setOptionalSkills] = useState("");
  const [years, setYears] = useState("");
  const [difficulty, setDifficulty] = useState<"easy" | "medium" | "hard">("medium");
  const [expectations, setExpectations] = useState("");
  const [timeBudget, setTimeBudget] = useState(30);
  const [proctoringMode, setProctoringMode] = useState<"strict" | "standard" | "off">("standard");
  const [weights, setWeights] = useState<{ competency: string; weight: number }[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const applyTemplate = (key: string) => {
    const t = TEMPLATES[key];
    setRole(t.role);
    setCriteria(t.criteria.join(", "));
    setWeights(t.weights);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");
    try {
      const result = await api.createInterview({
        title,
        role,
        company,
        criteria: criteria.split(",").map((c) => c.trim()).filter(Boolean),
        time_budget_minutes: timeBudget,
        proctoring_mode: proctoringMode,
        description: description.trim() || null,
        seniority: seniority || null,
        required_skills: splitList(requiredSkills),
        optional_skills: splitList(optionalSkills),
        min_years_experience: years === "" ? null : Number(years),
        difficulty,
        assessment_expectations: expectations.trim() || null,
        ...(weights ? { competency_weights: weights } : {}),
      });
      if (result.share_link) sessionStorage.setItem(`share_link:${result.id}`, result.share_link);
      router.push(`/dashboard/interviews/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create interview");
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-3xl mx-auto px-6 py-4 flex items-center gap-4">
          <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground transition-colors">
            &larr; Dashboard
          </Link>
          <span className="text-sm text-muted-foreground">/</span>
          <span className="text-sm font-medium">New Interview</span>
        </div>
      </nav>

      <div className="max-w-3xl mx-auto px-6 py-8">
        <h1 className="text-2xl font-bold mb-2">Create Interview</h1>
        <p className="text-muted-foreground mb-8">Step 1 of 2. Next you review and approve the assessment blueprint before inviting candidates.</p>

        <div className="mb-6">
          <p className="text-sm font-medium mb-3">Quick Templates</p>
          <div className="flex flex-wrap gap-2">
            {Object.entries(TEMPLATES).map(([key, t]) => (
              <button
                key={key}
                onClick={() => applyTemplate(key)}
                className="inline-flex items-center rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-muted transition-colors"
              >
                {t.role}
              </button>
            ))}
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-6">
          {error && (
            <div className="rounded-md bg-destructive/10 border border-destructive/20 px-3 py-2 text-sm text-destructive">
              {error}
            </div>
          )}

          <div className="space-y-2">
            <label className="text-sm font-medium">Interview Title</label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              placeholder="Senior Backend Developer - Q1 2025"
              required
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <label className="text-sm font-medium">Role</label>
              <input
                type="text"
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                placeholder="Backend Developer"
                required
              />
            </div>
            <div className="space-y-2">
              <label className="text-sm font-medium">Company</label>
              <input
                type="text"
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                placeholder="Acme Corp"
              />
            </div>
          </div>

          <div className="space-y-2">
            <label htmlFor="jd" className="text-sm font-medium">Job description</label>
            <textarea id="jd" value={description} onChange={(e) => setDescription(e.target.value)} rows={4} className={field}
              placeholder="Paste the job description. It guides the questions the AI drafts for you to review." />
          </div>

          <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
            <div className="space-y-2">
              <label htmlFor="sen" className="text-sm font-medium">Seniority</label>
              <select id="sen" value={seniority} onChange={(e) => setSeniority(e.target.value)} className={`${field} h-10`}>
                <option value="">Not specified</option>
                {["intern", "junior", "mid", "senior", "staff", "principal"].map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </div>
            <div className="space-y-2">
              <label htmlFor="yrs" className="text-sm font-medium">Min. years experience</label>
              <input id="yrs" type="number" min={0} max={50} value={years} onChange={(e) => setYears(e.target.value)} className={`${field} h-10`} />
            </div>
            <div className="space-y-2">
              <label htmlFor="diff" className="text-sm font-medium">Difficulty</label>
              <select id="diff" value={difficulty} onChange={(e) => setDifficulty(e.target.value as "easy" | "medium" | "hard")} className={`${field} h-10`}>
                <option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <label htmlFor="req" className="text-sm font-medium">Required skills</label>
              <input id="req" value={requiredSkills} onChange={(e) => setRequiredSkills(e.target.value)} className={`${field} h-10`} placeholder="Comma-separated: Python, PostgreSQL" />
            </div>
            <div className="space-y-2">
              <label htmlFor="opt" className="text-sm font-medium">Nice-to-have skills</label>
              <input id="opt" value={optionalSkills} onChange={(e) => setOptionalSkills(e.target.value)} className={`${field} h-10`} placeholder="Kafka, Kubernetes" />
            </div>
          </div>

          <div className="space-y-2">
            <label htmlFor="exp" className="text-sm font-medium">What a strong candidate should demonstrate</label>
            <textarea id="exp" value={expectations} onChange={(e) => setExpectations(e.target.value)} rows={2} className={field}
              placeholder="e.g. Can reason about trade-offs in data modelling and explain how they'd debug a slow query." />
          </div>

          <div className="space-y-2">
            <label className="text-sm font-medium">Evaluation Criteria</label>
            <textarea
              value={criteria}
              onChange={(e) => setCriteria(e.target.value)}
              className="flex min-h-[80px] w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              placeholder="Comma-separated: API design, Database knowledge, System architecture"
            />
          </div>

          <div className="space-y-2">
            <label className="text-sm font-medium">Time Budget (minutes)</label>
            <input
              type="number"
              value={timeBudget}
              onChange={(e) => setTimeBudget(Number(e.target.value))}
              min={5}
              max={120}
              className="flex h-10 w-32 rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>

          <div className="space-y-2">
            <label className="text-sm font-medium">Proctoring</label>
            <select
              value={proctoringMode}
              onChange={(e) => setProctoringMode(e.target.value as "strict" | "standard" | "off")}
              className="flex h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
            >
              <option value="standard">Standard: camera required; tab, focus, fullscreen and copy/paste events logged</option>
              <option value="strict">Strict: camera and entire-screen share required; copy/paste blocked in the page</option>
              <option value="off">Off: nothing required or logged</option>
            </select>
            <p className="text-xs text-muted-foreground">
              Browsers can detect, not block, tab or app switching, and cannot see other devices. Camera video and screen
              contents are never recorded. Losing a required device pauses the interview (the clock stops) until it is back.
              Events are signals to review, never proof and never part of the score. Individual candidates can be given an
              accommodation, which removes device requirements and in-page blocking.
            </p>
          </div>

          {weights && (
            <p className="text-xs text-muted-foreground">
              Competency weights from template: {weights.map((w) => `${w.competency.replace(/_/g, " ")} ${Math.round(w.weight * 100)}%`).join(" · ")}
            </p>
          )}

          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-10 px-6 text-sm font-medium transition-colors disabled:opacity-50"
          >
            {loading ? "Creating..." : "Create and review blueprint"}
          </button>
        </form>
      </div>
    </div>
  );
}
