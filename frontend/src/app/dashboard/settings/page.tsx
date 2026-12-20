"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, auth, ApiError, type AuditEntry, type Member, type OrgInfo, type TeamInvite } from "@/lib/api";
import { RecruiterNav } from "@/components/recruiter-nav";

function Section({ title, desc, children }: { title: string; desc?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border bg-card p-5 space-y-4">
      <div>
        <h2 className="font-semibold">{title}</h2>
        {desc && <p className="text-sm text-muted-foreground">{desc}</p>}
      </div>
      {children}
    </section>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const [org, setOrg] = useState<OrgInfo | null>(null);
  const [me, setMe] = useState<{ id: string; role: string } | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<TeamInvite[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [days, setDays] = useState(7);
  const [orgName, setOrgName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<"recruiter" | "admin">("recruiter");
  const [link, setLink] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isAdmin = me?.role === "admin";

  const load = useCallback(async () => {
    try {
      const [o, u, m] = await Promise.all([api.org(), api.me(), api.members()]);
      setOrg(o);
      setMe(u);
      setMembers(m);
      setDays(o.recording.retention_days);
      setOrgName(o.name);
      if (u.role === "admin") {
        const [i, a] = await Promise.all([api.teamInvites(), api.auditLog(50)]);
        setInvites(i);
        setAudit(a);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load settings");
    }
  }, []);

  useEffect(() => {
    // Initial load; later reloads run from event handlers.
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null);
    try {
      await fn();
      setMsg({ ok: true, text: ok });
      await load();
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : "Something went wrong" });
    }
  };

  if (error) return <div className="min-h-screen"><RecruiterNav /><p className="p-8 text-destructive">{error}</p></div>;
  if (!org) return <div className="min-h-screen"><RecruiterNav /><div className="max-w-4xl mx-auto p-8 space-y-4">{[0, 1, 2].map((i) => <div key={i} className="h-40 rounded-xl bg-muted animate-pulse" />)}</div></div>;
  const r = org.recording;

  return (
    <div className="min-h-screen bg-background">
      <RecruiterNav />
      <main className="max-w-4xl mx-auto px-6 py-8 space-y-6">
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
        {msg && <p role="status" className={`text-sm ${msg.ok ? "text-emerald-600" : "text-destructive"}`}>{msg.text}</p>}
        {!isAdmin && <p className="text-sm text-muted-foreground">You are a recruiter. Only an admin can change these settings.</p>}

        <Section title="Organisation">
          <div className="flex gap-2">
            <label htmlFor="org" className="sr-only">Organisation name</label>
            <input id="org" value={orgName} disabled={!isAdmin} onChange={(e) => setOrgName(e.target.value)} className="h-9 flex-1 rounded-md border bg-background px-3 text-sm" />
            {isAdmin && <button onClick={() => run(() => api.updateOrgSettings({ name: orgName }), "Name saved")} className="h-9 px-4 rounded-md border text-sm hover:bg-muted">Save</button>}
          </div>
        </Section>

        <Section title="Recording retention" desc="Interview recordings are deleted permanently and automatically after this many days, including partial and failed uploads.">
          {r.storage && (
            <div role="status" className={`rounded-md border px-3 py-2 text-sm ${r.storage.state === "durable" ? "border-emerald-500/30 bg-emerald-500/5" : r.storage.state === "local_dev" ? "border-border bg-muted/40" : "border-amber-500/40 bg-amber-500/10"}`}>
              <strong>{r.storage.state === "durable" ? "Recording storage: durable" : r.storage.state === "ephemeral" ? "Recording storage: demo only" : r.storage.state === "local_dev" ? "Recording storage: development" : r.storage.state === "disabled" ? "Recording is off" : r.storage.state === "key_mismatch" ? "Recording is off: encryption key changed" : "Recording storage unreachable"}</strong>
              <span className="text-muted-foreground"> · {r.storage.detail}</span>
            </div>
          )}
          <div className="flex items-center gap-4">
            <input type="range" min={1} max={r.max_retention_days} value={days} disabled={!isAdmin} aria-label="Retention in days"
              onChange={(e) => setDays(Number(e.target.value))} className="flex-1" />
            <span className="w-20 text-sm tabular-nums">{days} day{days === 1 ? "" : "s"}</span>
            {isAdmin && <button disabled={days === r.retention_days} onClick={() => run(() => api.updateOrgSettings({ recording_retention_days: days }), "Retention saved. It applies to new recordings.")}
              className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">Save</button>}
          </div>
          <dl className="grid sm:grid-cols-2 gap-x-6 gap-y-1 text-sm">
            <dt className="text-muted-foreground">Maximum allowed</dt><dd>{r.max_retention_days} days (hard limit {r.deployment_max_days})</dd>
            <dt className="text-muted-foreground">Stored now</dt><dd>{r.live_segments} recording part{r.live_segments === 1 ? "" : "s"}, {(r.live_bytes / 1024 / 1024).toFixed(1)} MB</dd>
            <dt className="text-muted-foreground">Next automatic deletion</dt><dd>{r.next_expiry ? new Date(r.next_expiry).toLocaleString() : "Nothing stored"}</dd>
            <dt className="text-muted-foreground">Storage</dt><dd>{r.storage_backend === "s3" ? "S3 (private bucket)" : "Server disk"}{r.encrypted_at_rest ? ", encrypted at rest" : ", NOT encrypted (development only)"}</dd>
            <dt className="text-muted-foreground">When a candidate leaves early</dt><dd>{r.on_withdrawal === "delete" ? "Recording deleted at once" : "Recording kept until it expires"}</dd>
            <dt className="text-muted-foreground">Transcripts / resumes kept</dt><dd>{org.retention.transcript_days} / {org.retention.resume_days} days</dd>
          </dl>
          <p className="text-xs text-muted-foreground">Retention changes apply to recordings made after the change. Deletions are recorded in the audit log below.</p>
        </Section>

        <Section title="Service providers" desc="Shown to candidates in the consent explanation.">
          <ul className="text-sm space-y-1">{org.providers.map((p) => <li key={p.name}><strong>{p.name}</strong>: <span className="text-muted-foreground">{p.purpose}</span></li>)}</ul>
          <p className="text-xs text-muted-foreground">Consent policy version {org.consent_policy_version}.</p>
        </Section>

        <Section title="Team" desc="Changing someone's role or deactivating them signs them out everywhere at once.">
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground"><tr><th className="py-1 font-medium">Name</th><th className="font-medium">Role</th><th className="font-medium">Status</th><th /></tr></thead>
            <tbody className="divide-y">
              {members.map((m) => (
                <tr key={m.id}>
                  <td className="py-2">{m.name}<p className="text-xs text-muted-foreground">{m.email}</p></td>
                  <td>{isAdmin && m.id !== me?.id ? (
                    <select aria-label={`Role of ${m.name}`} value={m.role} onChange={(e) => run(() => api.updateMember(m.id, { role: e.target.value as "admin" | "recruiter" }), "Role changed")}
                      className="h-8 rounded border bg-background px-2 text-xs"><option value="recruiter">Recruiter</option><option value="admin">Admin</option></select>
                  ) : <span className="capitalize">{m.role}</span>}</td>
                  <td className={m.is_active ? "" : "text-muted-foreground"}>{m.is_active ? "Active" : "Deactivated"}</td>
                  <td className="text-right">{isAdmin && m.id !== me?.id && (
                    <button onClick={() => run(() => api.updateMember(m.id, { is_active: !m.is_active }), m.is_active ? "Deactivated" : "Reactivated")}
                      className="text-xs text-primary hover:underline">{m.is_active ? "Deactivate" : "Reactivate"}</button>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {isAdmin && (
            <form className="flex flex-wrap gap-2 pt-2" onSubmit={(e) => {
              e.preventDefault();
              void run(async () => { const i = await api.inviteMember({ email, role }); setLink(`${window.location.origin}${i.invite_link}`); setEmail(""); }, "Invitation created");
            }}>
              <label htmlFor="inv" className="sr-only">Email to invite</label>
              <input id="inv" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="colleague@company.com" className="h-9 flex-1 rounded-md border bg-background px-3 text-sm" />
              <select aria-label="Role" value={role} onChange={(e) => setRole(e.target.value as "admin" | "recruiter")} className="h-9 rounded-md border bg-background px-2 text-sm">
                <option value="recruiter">Recruiter</option><option value="admin">Admin</option>
              </select>
              <button className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm">Invite</button>
            </form>
          )}
          {link && <div className="rounded-md bg-muted p-3 text-sm space-y-1"><p>Send this one-time link to your colleague. It is shown only once and expires in 7 days.</p>
            <div className="flex gap-2"><code className="flex-1 truncate text-xs">{link}</code><button onClick={() => navigator.clipboard?.writeText(link)} className="text-xs text-primary">Copy</button></div></div>}
          {invites.filter((i) => i.status === "pending").length > 0 && (
            <ul className="text-sm space-y-1">
              {invites.filter((i) => i.status === "pending").map((i) => (
                <li key={i.id} className="flex justify-between"><span>{i.email} <span className="text-xs text-muted-foreground">({i.role}, expires {new Date(i.expires_at).toLocaleDateString()})</span></span>
                  <button onClick={() => run(() => api.revokeInvite(i.id), "Invitation revoked")} className="text-xs text-destructive hover:underline">Revoke</button></li>
              ))}
            </ul>
          )}
        </Section>

        <Section title="Your sessions">
          <button onClick={() => void auth.logout(true).finally(() => router.push("/login"))} className="h-9 px-4 rounded-md border text-sm hover:bg-muted">Sign out on all devices</button>
        </Section>

        {isAdmin && (
          <Section title="Audit log" desc="Who did what, most recent first. Includes recording playback and deletions.">
            {audit.length ? (
              <ul className="divide-y text-sm">
                {audit.map((a) => (
                  <li key={a.id} className="py-1.5 flex justify-between gap-3">
                    <span className="truncate">{a.action.replace(/_/g, " ")}{a.target_type ? <span className="text-muted-foreground"> · {a.target_type}</span> : null}</span>
                    <span className="text-xs text-muted-foreground shrink-0">{a.actor ?? "—"} · {a.at ? new Date(a.at).toLocaleString() : ""}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted-foreground">No entries yet.</p>}
          </Section>
        )}
      </main>
    </div>
  );
}
