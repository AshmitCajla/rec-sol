"use client";

import { Suspense, use, useEffect, useState } from "react";
import { api, candidateSession, type CandidateEntry, type PublicInterview } from "@/lib/api";
import { InterviewRoom } from "@/components/interview-room";

function ShareLinkPageContent({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const [interview, setInterview] = useState<PublicInterview | null>(null);
  const [entry, setEntry] = useState<CandidateEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api.getInterviewByToken(token).then(setInterview).catch((e) => setError(e.message || "Interview not found"));
  }, [token]);

  const register = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const session = await api.registerViaShareLink(token, { name: name.trim(), email: email.trim() });
      candidateSession.save(session.candidate_id, session.session_token);
      setEntry(session);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed");
      setSubmitting(false);
    }
  };

  if (entry) return <InterviewRoom entry={entry} />;

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="max-w-md w-full space-y-6">
        {!interview ? (
          <p className="text-center text-muted-foreground">{error || "Loading…"}</p>
        ) : (
          <>
            <div className="text-center">
              <h1 className="text-2xl font-bold">{interview.title}</h1>
              <p className="text-muted-foreground mt-1">
                {interview.role}{interview.company ? ` at ${interview.company}` : ""} · about {interview.time_budget_minutes} minutes
              </p>
            </div>
            <form onSubmit={register} className="space-y-4">
              <input required maxLength={255} value={name} onChange={(e) => setName(e.target.value)} placeholder="Full name"
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 text-sm" />
              <input type="email" maxLength={255} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Email"
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 text-sm" />
              {error && <p className="text-sm text-destructive">{error}</p>}
              <button disabled={submitting || !name.trim()}
                className="w-full h-11 rounded-md bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">
                {submitting ? "Starting…" : "Continue"}
              </button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}

export default function ShareLinkPage({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <ShareLinkPageContent params={params} />
    </Suspense>
  );
}
