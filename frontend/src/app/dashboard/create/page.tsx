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

export default function CreateInterviewPage() {
  const router = useRouter();
  const [title, setTitle] = useState("");
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [criteria, setCriteria] = useState("");
  const [timeBudget, setTimeBudget] = useState(30);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [shareLink, setShareLink] = useState("");

  const applyTemplate = (key: string) => {
    const t = TEMPLATES[key];
    setRole(t.role);
    setCriteria(t.criteria.join(", "));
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
      });
      setShareLink(result.share_link);
    } catch (err) {
      setError("Failed to create interview");
    } finally {
      setLoading(false);
    }
  };

  if (shareLink) {
    const fullLink = `${typeof window !== "undefined" ? window.location.origin : ""}${shareLink}`;
    return (
      <div className="min-h-screen flex items-center justify-center px-4">
        <div className="max-w-md w-full space-y-6 text-center">
          <div className="h-14 w-14 rounded-full bg-green-500/10 flex items-center justify-center mx-auto">
            <svg className="h-7 w-7 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
          </div>
          <h1 className="text-2xl font-bold">Interview Created!</h1>
          <p className="text-muted-foreground">Share this link with candidates:</p>
          <div className="rounded-lg border bg-muted/50 p-4">
            <code className="text-sm break-all">{fullLink}</code>
          </div>
          <button
            onClick={() => navigator.clipboard.writeText(fullLink)}
            className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-10 px-6 text-sm font-medium transition-colors"
          >
            Copy Link
          </button>
          <div>
            <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground transition-colors">
              Back to Dashboard
            </Link>
          </div>
        </div>
      </div>
    );
  }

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
        <p className="text-muted-foreground mb-8">Set up a new technical screening interview.</p>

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
              min={10}
              max={60}
              className="flex h-10 w-32 rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-10 px-6 text-sm font-medium transition-colors disabled:opacity-50"
          >
            {loading ? "Creating..." : "Create Interview"}
          </button>
        </form>
      </div>
    </div>
  );
}
