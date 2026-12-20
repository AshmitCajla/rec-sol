"use client";

import { Suspense, use, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, auth } from "@/lib/api";

function JoinTeam({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const router = useRouter();
  const [info, setInfo] = useState<{ organization: string; email: string; role: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.teamInviteInfo(token).then(setInfo).catch((e) => setError(e instanceof Error ? e.message : "This invitation is not valid."));
  }, [token]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api.acceptTeamInvite(token, { name, password });
      auth.set(r.access_token);
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not join");
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-sm space-y-6">
        {error ? (
          <div className="text-center space-y-2"><h1 className="text-xl font-semibold">Invitation not available</h1><p className="text-sm text-muted-foreground">{error}</p></div>
        ) : !info ? (
          <p className="text-center text-muted-foreground animate-pulse">Checking your invitation…</p>
        ) : (
          <>
            <div className="text-center">
              <h1 className="text-2xl font-bold">Join {info.organization}</h1>
              <p className="text-sm text-muted-foreground mt-1">You were invited as {info.role === "admin" ? "an admin" : "a recruiter"} ({info.email}).</p>
            </div>
            <form onSubmit={submit} className="space-y-4">
              <div className="space-y-2">
                <label htmlFor="name" className="text-sm font-medium">Your name</label>
                <input id="name" required value={name} onChange={(e) => setName(e.target.value)} className="h-10 w-full rounded-md border bg-background px-3 text-sm" />
              </div>
              <div className="space-y-2">
                <label htmlFor="pw" className="text-sm font-medium">Choose a password</label>
                <input id="pw" type="password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} className="h-10 w-full rounded-md border bg-background px-3 text-sm" />
              </div>
              <button disabled={busy} className="w-full h-10 rounded-md bg-primary text-primary-foreground text-sm font-medium disabled:opacity-50">{busy ? "Joining…" : "Join team"}</button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}

export default function JoinTeamPage({ params }: { params: Promise<{ token: string }> }) {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <JoinTeam params={params} />
    </Suspense>
  );
}
