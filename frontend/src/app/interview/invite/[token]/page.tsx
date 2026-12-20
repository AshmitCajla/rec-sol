"use client";

import { Suspense, use, useEffect, useState } from "react";
import { api, candidateSession, type CandidateEntry } from "@/lib/api";
import { InterviewRoom } from "@/components/interview-room";

type Invite = Awaited<ReturnType<typeof api.getInvite>>;

function InvitePageContent({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const [invite, setInvite] = useState<Invite | null>(null);
  const [entry, setEntry] = useState<CandidateEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    api.getInvite(token).then(setInvite).catch((e) => setError(e.message || "Invite not found"));
  }, [token]);

  const start = async () => {
    setStarting(true);
    try {
      const session = await api.startInviteSession(token);
      candidateSession.save(session.candidate_id, session.session_token);
      setEntry(session);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the interview");
      setStarting(false);
    }
  };

  if (entry) return <InterviewRoom entry={entry} />;

  return (
    <div className="flex min-h-screen items-center justify-center bg-background px-4">
      <div className="max-w-md w-full space-y-6 text-center">
        {error ? (
          <>
            <h1 className="text-xl font-bold">This link can&apos;t be used</h1>
            <p className="text-muted-foreground">{error}</p>
          </>
        ) : !invite ? (
          <p className="text-muted-foreground animate-pulse">Loading your interview…</p>
        ) : (
          <>
            <div>
              <h1 className="text-2xl font-bold">{invite.title}</h1>
              <p className="text-muted-foreground mt-1">{invite.role}{invite.company ? ` at ${invite.company}` : ""}</p>
            </div>
            <p>Welcome, <strong>{invite.candidate_name}</strong>.</p>
            <p className="text-sm text-muted-foreground">
              {invite.resuming
                ? "You started this interview earlier. You can pick up where you left off."
                : `The interview takes about ${invite.time_budget_minutes} minutes. Find a quiet place before you begin.`}
            </p>
            <button onClick={start} disabled={starting}
              className="w-full h-11 rounded-md bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 disabled:opacity-50">
              {starting ? "Starting…" : invite.resuming ? "Resume interview" : "Continue"}
            </button>
            <p className="text-xs text-muted-foreground">Not {invite.candidate_name}? Don&apos;t continue; contact the recruiter who sent this link.</p>
          </>
        )}
      </div>
    </div>
  );
}

export default function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <InvitePageContent params={params} />
    </Suspense>
  );
}
