"use client";

import { useState, useEffect, Suspense } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";

interface Candidate {
  id: string;
  name: string;
  email: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
}

interface Evidence {
  competency: string;
  weight: number;
  score: number;
  evidence_quotes: string[];
  expected_elements: string[];
  missing_concepts: string[];
  explanation: string;
  confidence: string;
}

interface Evaluation {
  id: string;
  overall_recommendation: string;
  overall_score: number;
  evidence: Evidence[];
  model_provider: string;
  model_name: string;
  rubric_version: string;
  created_at: string;
}

const RECOMMENDATION_STYLES: Record<string, string> = {
  strong_advance: "bg-green-500/10 text-green-500 border-green-500/20",
  advance: "bg-blue-500/10 text-blue-500 border-blue-500/20",
  borderline: "bg-yellow-500/10 text-yellow-500 border-yellow-500/20",
  reject: "bg-red-500/10 text-red-500 border-red-500/20",
  insufficient_data: "bg-muted text-muted-foreground border-border",
};

const RECOMMENDATION_LABELS: Record<string, string> = {
  strong_advance: "Strong Advance",
  advance: "Advance",
  borderline: "Borderline",
  reject: "Reject",
  insufficient_data: "Insufficient Data",
};

function ReviewContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const interviewId = searchParams.get("interview");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [selectedCandidate, setSelectedCandidate] = useState<string | null>(null);
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null);
  const [interview, setInterview] = useState<{ title: string; role: string; company: string } | null>(null);
  const [violations, setViolations] = useState<Array<{ id: string; type: string; details: string | null; timestamp: string | null }>>([]);
  const [loading, setLoading] = useState(true);
  const [feedback, setFeedback] = useState("");

  useEffect(() => {
    if (!interviewId) return;
    const token = localStorage.getItem("access_token");
    if (!token) { router.push("/login"); return; }

    Promise.all([
      api.getInterview(interviewId),
      api.listCandidates(interviewId),
    ]).then(([iv, cands]) => {
      setInterview(iv);
      setCandidates(cands);
      if (cands.length > 0 && cands[0].status === "completed") {
        setSelectedCandidate(cands[0].id);
      }
    }).catch(() => router.push("/dashboard"))
      .finally(() => setLoading(false));
  }, [interviewId, router]);

  useEffect(() => {
    if (!selectedCandidate) return;
    setEvaluation(null);
    setViolations([]);
    api.getEvaluation(selectedCandidate)
      .then(setEvaluation)
      .catch(() => setEvaluation(null));
    api.getViolations(selectedCandidate)
      .then(setViolations)
      .catch(() => setViolations([]));
  }, [selectedCandidate]);

  const handleAddReview = async () => {
    if (!evaluation || !feedback.trim()) return;
    try {
      await api.addReview(evaluation.id, { feedback });
      setFeedback("");
      alert("Review submitted");
    } catch { /* ignore */ }
  };

  if (loading) {
    return <div className="flex min-h-screen items-center justify-center"><p className="text-muted-foreground">Loading...</p></div>;
  }

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center gap-4">
          <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          <span className="text-sm text-muted-foreground">/</span>
          <span className="text-sm font-medium">{interview?.title || "Review"}</span>
        </div>
      </nav>

      <div className="max-w-7xl mx-auto px-6 py-8">
        <div className="flex gap-8">
          <div className="w-64 shrink-0">
            <h3 className="text-sm font-semibold mb-3">Candidates</h3>
            <div className="space-y-1">
              {candidates.map((c) => (
                <button
                  key={c.id}
                  onClick={() => setSelectedCandidate(c.id)}
                  className={`w-full text-left rounded-md px-3 py-2 text-sm transition-colors ${
                    selectedCandidate === c.id ? "bg-primary/10 text-primary" : "hover:bg-muted"
                  }`}
                >
                  <div className="font-medium">{c.name}</div>
                  <div className="text-xs text-muted-foreground capitalize">{c.status.replace("_", " ")}</div>
                </button>
              ))}
              {candidates.length === 0 && (
                <p className="text-sm text-muted-foreground px-3 py-2">No candidates yet</p>
              )}
            </div>
          </div>

          <div className="flex-1 min-w-0">
            {!selectedCandidate ? (
              <div className="text-center py-16 text-muted-foreground">
                Select a candidate to view their evaluation
              </div>
            ) : !evaluation ? (
              <div className="text-center py-16 text-muted-foreground">
                No evaluation available yet. The candidate may still be interviewing.
              </div>
            ) : (
              <div className="space-y-6">
                <div className="flex items-start justify-between">
                  <div>
                    <h2 className="text-xl font-bold">Evaluation Report</h2>
                    <p className="text-sm text-muted-foreground">
                      v{evaluation.rubric_version} &middot; {evaluation.model_provider}/{evaluation.model_name}
                    </p>
                  </div>
                  <div className="text-right">
                    <div className={`inline-flex items-center rounded-full border px-3 py-1 text-sm font-medium ${
                      RECOMMENDATION_STYLES[evaluation.overall_recommendation] || ""
                    }`}>
                      {RECOMMENDATION_LABELS[evaluation.overall_recommendation] || evaluation.overall_recommendation}
                    </div>
                    <div className="text-2xl font-bold mt-1">{evaluation.overall_score?.toFixed(1)}/5.0</div>
                  </div>
                </div>

                <div className="space-y-4">
                  {evaluation.evidence.map((ev, i) => (
                    <div key={i} className="rounded-lg border bg-card p-5">
                      <div className="flex items-center justify-between mb-3">
                        <div>
                          <h3 className="font-semibold capitalize">{ev.competency.replace(/_/g, " ")}</h3>
                          <p className="text-xs text-muted-foreground">Weight: {(ev.weight * 100).toFixed(0)}%</p>
                        </div>
                        <div className="flex items-center gap-3">
                          <span className={`text-xs rounded-full px-2 py-0.5 ${
                            ev.confidence === "high" ? "bg-green-500/10 text-green-500" :
                            ev.confidence === "medium" ? "bg-yellow-500/10 text-yellow-500" :
                            "bg-red-500/10 text-red-500"
                          }`}>
                            {ev.confidence} confidence
                          </span>
                          <div className="text-xl font-bold">{ev.score}/5</div>
                        </div>
                      </div>

                      <div className="flex gap-1 mb-3">
                        {[1, 2, 3, 4, 5].map((n) => (
                          <div key={n} className={`h-1.5 flex-1 rounded-full ${n <= ev.score ? "bg-primary" : "bg-muted"}`} />
                        ))}
                      </div>

                      {ev.explanation && (
                        <p className="text-sm text-muted-foreground mb-3">{ev.explanation}</p>
                      )}

                      {ev.evidence_quotes.length > 0 && (
                        <div className="mb-3">
                          <p className="text-xs font-medium mb-1.5 text-muted-foreground uppercase tracking-wide">Evidence</p>
                          {ev.evidence_quotes.map((q, qi) => (
                            <blockquote key={qi} className="border-l-2 border-primary/30 pl-3 py-1 my-1.5 text-sm italic">
                              &ldquo;{q}&rdquo;
                            </blockquote>
                          ))}
                        </div>
                      )}

                      {ev.missing_concepts.length > 0 && (
                        <div>
                          <p className="text-xs font-medium mb-1.5 text-muted-foreground uppercase tracking-wide">Missing Concepts</p>
                          <div className="flex flex-wrap gap-1.5">
                            {ev.missing_concepts.map((c, ci) => (
                              <span key={ci} className="inline-flex items-center rounded-md bg-orange-500/10 text-orange-500 border border-orange-500/20 px-2 py-0.5 text-xs">
                                {c}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>

                {violations.length > 0 && (
                  <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-5">
                    <div className="flex items-center gap-2 mb-3">
                      <svg className="h-5 w-5 text-destructive" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L4.082 16.5c-.77.833.192 2.5 1.732 2.5z" />
                      </svg>
                      <h3 className="font-semibold text-destructive">
                        Proctoring Violations ({violations.length})
                      </h3>
                    </div>
                    <div className="space-y-2">
                      {violations.map((v) => (
                        <div key={v.id} className="flex items-start gap-3 rounded-md bg-background/50 px-3 py-2 text-sm">
                          <span className="inline-flex items-center rounded-md bg-destructive/10 text-destructive px-2 py-0.5 text-xs font-medium whitespace-nowrap">
                            {v.type.replace(/_/g, " ")}
                          </span>
                          <span className="text-muted-foreground flex-1">{v.details || "No details"}</span>
                          {v.timestamp && (
                            <span className="text-xs text-muted-foreground whitespace-nowrap">
                              {new Date(v.timestamp).toLocaleTimeString()}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="rounded-lg border bg-card p-5">
                  <h3 className="font-semibold mb-3">Recruiter Feedback</h3>
                  <textarea
                    value={feedback}
                    onChange={(e) => setFeedback(e.target.value)}
                    className="flex min-h-[80px] w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring mb-3"
                    placeholder="Add your notes or override the recommendation..."
                  />
                  <button
                    onClick={handleAddReview}
                    disabled={!feedback.trim()}
                    className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-9 px-4 text-sm font-medium transition-colors disabled:opacity-50"
                  >
                    Submit Review
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export default function ReviewPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center"><p className="text-muted-foreground">Loading...</p></div>}>
      <ReviewContent />
    </Suspense>
  );
}
