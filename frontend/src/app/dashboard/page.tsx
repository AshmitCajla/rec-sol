"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { api, type Interview } from "@/lib/api";

interface User {
  id: string;
  name: string;
  email: string;
  role: string;
}

export default function DashboardPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [interviews, setInterviews] = useState<Interview[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const token = localStorage.getItem("access_token");
    if (!token) {
      router.push("/login");
      return;
    }
    Promise.all([api.me(), api.listInterviews()])
      .then(([userData, interviewData]) => {
        setUser(userData);
        setInterviews(interviewData);
      })
      .catch(() => router.push("/login"))
      .finally(() => setLoading(false));
  }, [router]);

  const totalCandidates = interviews.reduce((sum, i) => sum + i.candidate_count, 0);
  const completedCandidates = interviews.reduce((sum, i) => sum + i.completed_count, 0);
  const activeInterviews = interviews.filter((i) => i.status === "active").length;

  const handleLogout = () => {
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
    router.push("/login");
  };

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <div className="animate-pulse text-muted-foreground">Loading dashboard...</div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40 bg-background/95 backdrop-blur">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="h-8 w-8 rounded-lg bg-primary flex items-center justify-center">
              <span className="text-primary-foreground font-bold text-sm">R</span>
            </div>
            <span className="font-semibold">Rec-sol</span>
          </div>
          <div className="flex items-center gap-4">
            <span className="text-sm text-muted-foreground">{user?.name}</span>
            <button onClick={handleLogout} className="text-sm text-muted-foreground hover:text-foreground transition-colors">
              Sign Out
            </button>
          </div>
        </div>
      </nav>

      <div className="max-w-7xl mx-auto px-6 py-8">
        <div className="flex items-center justify-between mb-8">
          <div>
            <h1 className="text-2xl font-bold">Dashboard</h1>
            <p className="text-muted-foreground text-sm mt-1">Manage your technical screening interviews</p>
          </div>
          <div className="flex items-center gap-3">
            <Link
              href="/dashboard/candidates"
              className="inline-flex items-center justify-center rounded-md border border-input hover:bg-muted h-10 px-6 text-sm font-medium transition-colors"
            >
              Manage Candidates
            </Link>
            <Link
              href="/dashboard/create"
              className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-10 px-6 text-sm font-medium transition-colors"
            >
              + New Interview
            </Link>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-4 mb-8">
          {[
            { label: "Total Interviews", value: interviews.length },
            { label: "Active", value: activeInterviews },
            { label: "Total Candidates", value: totalCandidates },
            { label: "Completed", value: completedCandidates },
          ].map((stat) => (
            <div key={stat.label} className="rounded-lg border bg-card p-4">
              <p className="text-sm text-muted-foreground">{stat.label}</p>
              <p className="text-2xl font-bold mt-1">{stat.value}</p>
            </div>
          ))}
        </div>

        <div className="rounded-lg border bg-card">
          <div className="p-4 border-b border-border/40">
            <h2 className="font-semibold">Interviews</h2>
          </div>
          {interviews.length === 0 ? (
            <div className="p-8 text-center text-muted-foreground">
              <p className="mb-4">No interviews yet. Create your first one to start screening candidates.</p>
              <Link
                href="/dashboard/create"
                className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground hover:bg-primary/90 h-9 px-4 text-sm font-medium transition-colors"
              >
                Create Interview
              </Link>
            </div>
          ) : (
            <div className="divide-y divide-border/40">
              {interviews.map((interview) => (
                <Link
                  key={interview.id}
                  href={`/dashboard/interviews/${interview.id}`}
                  className="flex items-center justify-between p-4 hover:bg-muted/50 transition-colors"
                >
                  <div className="flex-1">
                    <div className="flex items-center gap-2">
                      <h3 className="font-medium">{interview.title}</h3>
                      <span
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${
                          interview.status === "active"
                            ? "bg-green-500/10 text-green-500"
                            : "bg-muted text-muted-foreground"
                        }`}
                      >
                        {interview.status}
                      </span>
                      {interview.blueprint_status === "draft" && (
                        <span className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium bg-amber-500/10 text-amber-500">
                          blueprint needs approval
                        </span>
                      )}
                      {interview.blueprint_status === "completed" && (
                        <span className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium bg-muted text-muted-foreground">
                          closed to new candidates
                        </span>
                      )}
                      {interview.blueprint_has_draft_changes && (
                        <span className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium bg-amber-500/10 text-amber-500">
                          unpublished blueprint changes
                        </span>
                      )}
                    </div>
                    <p className="text-sm text-muted-foreground mt-0.5">
                      {interview.role} {interview.company ? `at ${interview.company}` : ""} &middot;{" "}
                      {interview.time_budget_minutes} min
                    </p>
                  </div>
                  <div className="text-right">
                    <p className="text-sm font-medium">
                      {interview.completed_count}/{interview.candidate_count} completed
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {new Date(interview.created_at).toLocaleDateString()}
                    </p>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
