"use client";

import { SpreadsheetImport } from "@/components/spreadsheet-import";
import { useCallback, useEffect, useRef, useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  api, STAGES, type BatchProgress, type Candidate, type EmailRecord, type FieldTrace, type Interview, type Stage,
} from "@/lib/api";

type Batch = Awaited<ReturnType<typeof api.listBatches>>[number];
type Preview = Awaited<ReturnType<typeof api.resumePreview>>;

const field = "flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm";
const PAGE = 25;
const OPEN_STATUSES = new Set(["approved", "active"]);
const STAGE_LABEL = Object.fromEntries(STAGES.map((s) => [s.value, s.label])) as Record<Stage, string>;
const STAGE_STYLE: Partial<Record<Stage, string>> = {
  needs_review: "bg-amber-500/10 text-amber-600", reviewed: "bg-sky-500/10 text-sky-600",
  invited: "bg-indigo-500/10 text-indigo-600", scheduled: "bg-indigo-500/10 text-indigo-600",
  in_progress: "bg-blue-500/10 text-blue-600", completed: "bg-teal-500/10 text-teal-600",
  evaluated: "bg-purple-500/10 text-purple-600", advanced: "bg-green-500/10 text-green-600",
  hold: "bg-orange-500/10 text-orange-600", rejected: "bg-red-500/10 text-red-600",
};
// Honest delivery labels: SMTP acceptance is not delivery, and the dev outbox sends nothing.
const EMAIL_LABEL: Record<EmailRecord["status"], string> = {
  queued: "Queued", sending: "Sending…", accepted: "Accepted by mail server (delivery not confirmed)",
  captured: "Saved to local dev outbox (not sent)", failed: "Failed",
};
const CONF_STYLE: Record<FieldTrace["confidence"], string> = {
  high: "text-green-600", medium: "text-amber-600", low: "text-red-600", missing: "text-muted-foreground",
};

export default function CandidatesPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <CandidatesContent />
    </Suspense>
  );
}

function errText(e: unknown, fallback: string) {
  return e instanceof Error ? e.message : fallback;
}

function ProfilePreview({ p }: { p: Preview }) {
  const fields = p.profile.fields || {};
  return (
    <div className="space-y-3 text-xs">
      {p.profile.flags && p.profile.flags.length > 0 && (
        <ul role="alert" className="rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 list-disc pl-6 text-amber-700 dark:text-amber-400">
          {p.profile.flags.map((f) => <li key={f}>{f}</li>)}
        </ul>
      )}
      <table className="w-full">
        <tbody>
          {Object.entries(fields).map(([k, f]) => (
            <tr key={k} className="border-t align-top">
              <td className="py-1 pr-2 capitalize text-muted-foreground w-28">{k.replace(/_/g, " ")}</td>
              <td className="py-1 pr-2">{f.value === null || f.value === "" ? "—" : String(f.value)}</td>
              <td className={`py-1 pr-2 w-16 ${CONF_STYLE[f.confidence]}`}>{f.confidence}</td>
              <td className="py-1 text-muted-foreground italic">{f.source ? `“${f.source}”` : "not found in resume"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {(p.profile.skills?.length ?? 0) > 0 && (
        <p><span className="text-muted-foreground">Skills: </span>
          {p.profile.skills!.map((s) => <span key={s.value} title={s.source ? `“${s.source}”` : "Not found verbatim in the resume"}
            className={`mr-1 inline-block rounded px-1.5 ${s.confidence === "high" ? "bg-muted" : "bg-amber-500/10 text-amber-700"}`}>{s.value}</span>)}
        </p>
      )}
      {(p.profile.projects?.length ?? 0) > 0 && (
        <div><p className="text-muted-foreground">Projects</p>
          <ul className="list-disc pl-5">{p.profile.projects!.map((pr, i) => <li key={i}><strong>{pr.name}</strong>{pr.description ? `: ${pr.description}` : ""}</li>)}</ul>
        </div>
      )}
      {(p.profile.experience?.length ?? 0) > 0 && (
        <div><p className="text-muted-foreground">Experience</p>
          <ul className="list-disc pl-5">{p.profile.experience!.map((x, i) => <li key={i}>{[x.title, x.company, x.duration].filter(Boolean).join(" · ")}</li>)}</ul>
        </div>
      )}
      {p.text && (
        <details><summary className="cursor-pointer text-primary">Extracted resume text{p.file?.ocr_used ? " (read with OCR, check carefully)" : ""}</summary>
          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-muted/40 p-2 font-sans">{p.text}</pre>
        </details>
      )}
      {p.profile.ai_parsed === false && <p className="text-amber-600">AI parsing was unavailable; only basic fields were extracted.</p>}
    </div>
  );
}

function CandidateRow({ c, interviewId, open, checked, onCheck, onChanged }: {
  c: Candidate; interviewId: string; open: boolean; checked: boolean; onCheck: (v: boolean) => void; onChanged: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [name, setName] = useState(c.name);
  const [email, setEmail] = useState(c.email || "");
  const [skills, setSkills] = useState((c.resume_skills || []).join(", "));
  const [notes, setNotes] = useState(c.accommodation_notes || "");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [emails, setEmails] = useState<EmailRecord[]>([]);
  const [schedule, setSchedule] = useState("");
  const [info, setInfo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDetail = useCallback(() => {
    api.resumePreview(c.id).then(setPreview).catch(() => setPreview(null));
    api.candidateEmails(c.id).then(setEmails).catch(() => setEmails([]));
  }, [c.id]);

  useEffect(() => {
    if (expanded) loadDetail();
  }, [expanded, loadDetail]);

  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setError(null);
    setInfo(null);
    try {
      await fn();
      if (done) setInfo(done);
      onChanged();
      if (expanded) loadDetail();
    } catch (e) {
      setError(errText(e, "Action failed"));
    }
  };

  const invite = (opts: { send_email: boolean; reminder?: boolean }) => act(async () => {
    const r = await api.inviteCandidate(c.id, { ...opts, scheduled_for: schedule ? new Date(schedule).toISOString() : null });
    const full = `${window.location.origin}${r.invite_link}`;
    if (!opts.send_email) navigator.clipboard.writeText(full).catch(() => {});
    setInfo(opts.send_email
      ? `${opts.reminder ? "Reminder" : "Invitation"} queued for ${c.email}. Any earlier link no longer works.`
      : `New link copied (expires ${new Date(r.expires_at).toLocaleDateString()}): ${full}. Any earlier link no longer works.`);
  });

  const erase = () => {
    const reason = window.prompt(
      `Erase ${c.name}'s personal data? This permanently removes their resume, transcript, evidence quotes, emails and ` +
      `proctoring events, and invalidates their links. Scores and your decision are kept without identifying text. ` +
      `This cannot be undone.\n\nReason (recorded in the audit log):`);
    if (!reason || reason.trim().length < 3) return;
    act(() => api.eraseCandidateData(c.id, reason.trim()));
  };

  if (c.erased_at) {
    return <div className="px-6 py-3 text-xs text-muted-foreground">Personal data erased on {new Date(c.erased_at).toLocaleDateString()}.</div>;
  }

  const inviteExpired = !!c.invite_expires_at && new Date(c.invite_expires_at) < new Date();
  const invited = c.stage === "invited" || c.stage === "scheduled";
  const canInvite = open && (c.stage === "reviewed" || invited);
  const lastEmail = emails[0];

  return (
    <div className="px-6 py-3 space-y-2">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 min-w-0">
          <input type="checkbox" aria-label={`Select ${c.name}`} checked={checked} onChange={(e) => onCheck(e.target.checked)} />
          <div className="min-w-0">
            <p className="text-sm font-medium flex items-center gap-2 flex-wrap">
              {c.name}
              <span className={`text-[10px] rounded px-1.5 ${STAGE_STYLE[c.stage] || "bg-muted"}`}>{STAGE_LABEL[c.stage] || c.stage}</span>
              {c.scheduled_for && <span className="text-[10px] text-muted-foreground">for {new Date(c.scheduled_for).toLocaleString()}</span>}
              {c.proctoring_accommodation && <span className="text-[10px] rounded bg-blue-500/10 text-blue-600 px-1.5">accommodation</span>}
              {inviteExpired && invited && <span className="text-[10px] rounded bg-red-500/10 text-red-600 px-1.5">invite expired</span>}
            </p>
            <p className="text-xs text-muted-foreground truncate">
              {c.email || "no email"}{c.resume_skills?.length ? ` · ${c.resume_skills.slice(0, 5).join(", ")}` : ""}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-3 shrink-0 text-xs">
          <button onClick={() => setExpanded(!expanded)} aria-expanded={expanded} className="text-primary hover:underline">
            {expanded ? "Close" : c.stage === "needs_review" ? "Review profile" : "Details"}
          </button>
          {["completed", "evaluated", "advanced", "hold", "rejected"].includes(c.stage) &&
            <Link href={`/dashboard/review?interview=${interviewId}&candidate=${c.id}`} className="text-primary hover:underline">Evaluation</Link>}
        </div>
      </div>
      {info && <p role="status" className="text-xs text-green-600 break-all">{info}</p>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      {expanded && (
        <div className="rounded-md border p-4 space-y-4 bg-muted/20">
          {preview && preview.text !== null ? <ProfilePreview p={preview} /> : <p className="text-xs text-muted-foreground">No resume on file (added manually or by share link).</p>}

          {c.status !== "completed" && (
            <div className="border-t pt-3 space-y-2">
              <p className="text-xs text-muted-foreground">Correct anything extracted wrongly. Only verified profiles are used to personalise questions; the resume never affects scoring.</p>
              <div className="grid grid-cols-2 gap-3">
                <input aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} className={field} placeholder="Name" />
                <input aria-label="Email" value={email} onChange={(e) => setEmail(e.target.value)} className={field} placeholder="Email" />
              </div>
              <input aria-label="Skills" value={skills} onChange={(e) => setSkills(e.target.value)} className={field} placeholder="Skills, comma-separated" />
              <button onClick={() => act(() => api.updateCandidate(c.id, { name, email, resume_skills: skills.split(",").map((s) => s.trim()).filter(Boolean), verified: true }), "Profile saved and verified.")}
                className="h-8 px-3 rounded-md bg-primary text-primary-foreground text-xs">{c.profile_verified_at ? "Save" : "Save and mark reviewed"}</button>
            </div>
          )}

          {c.status !== "completed" && (
            <div className="border-t pt-3 space-y-2">
              <p className="text-xs font-medium">Invitation</p>
              {!open ? <p className="text-xs text-muted-foreground">The assessment is not open to candidates.</p>
                : c.stage === "needs_review" ? <p className="text-xs text-muted-foreground">Review the profile before inviting.</p>
                : canInvite ? (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <label className="flex items-center gap-1">Interview date (optional)
                      <input type="datetime-local" value={schedule} onChange={(e) => setSchedule(e.target.value)} className="h-8 rounded border bg-background px-2" />
                    </label>
                    <button disabled={!c.email} title={c.email ? "" : "No email address"} onClick={() => invite({ send_email: true })}
                      className="h-8 px-3 rounded-md bg-primary text-primary-foreground disabled:opacity-50">{invited ? "Resend invitation" : "Email invitation"}</button>
                    {invited && <button disabled={!c.email} onClick={() => invite({ send_email: true, reminder: true })} className="h-8 px-3 rounded-md border disabled:opacity-50">Send reminder</button>}
                    <button onClick={() => invite({ send_email: false })} className="h-8 px-3 rounded-md border">Copy new link instead</button>
                  </div>
                ) : <p className="text-xs text-muted-foreground">In progress; a new link would end their current session.</p>}
              {emails.length > 0 && (
                <ul className="text-xs space-y-1">
                  {emails.map((m) => (
                    <li key={m.id} className="flex gap-2">
                      <span className="text-muted-foreground w-36">{m.created_at ? new Date(m.created_at).toLocaleString() : ""}</span>
                      <span className="capitalize w-28">{m.kind.replace(/_/g, " ")}</span>
                      <span className={m.status === "failed" ? "text-destructive" : m.status === "accepted" ? "text-green-600" : ""}>
                        {EMAIL_LABEL[m.status]}{m.status === "failed" && m.error ? `: ${m.error}` : ""}{m.attempts > 1 ? ` (${m.attempts} attempts)` : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              {lastEmail?.status === "failed" && <p className="text-xs text-destructive">The last email was not delivered to the mail server. Check the address, then resend or copy the link.</p>}
            </div>
          )}

          <div className="border-t pt-3 space-y-2">
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={c.proctoring_accommodation}
                onChange={(e) => act(() => api.updateCandidate(c.id, { proctoring_accommodation: e.target.checked, accommodation_notes: notes }))} />
              Accessibility accommodation: camera and screen sharing not required
            </label>
            <input aria-label="Accommodation notes" value={notes} onChange={(e) => setNotes(e.target.value)}
              onBlur={() => notes !== (c.accommodation_notes || "") && act(() => api.updateCandidate(c.id, { accommodation_notes: notes }))}
              className={field} placeholder="Accommodation notes (visible to recruiters only)" />
          </div>
          <div className="border-t pt-3"><button onClick={erase} className="text-xs text-destructive hover:underline">Erase personal data…</button></div>
        </div>
      )}
    </div>
  );
}

function UploadProgress({ batchId, onFinished }: { batchId: string; onFinished: () => void }) {
  const [p, setP] = useState<BatchProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const finishedRef = useRef(false);

  const poll = useCallback(() => api.batchProgress(batchId).then((r) => {
    setP(r);
    if (r.finished && !finishedRef.current) {
      finishedRef.current = true;
      onFinished();
    }
    return r.finished;
  }), [batchId, onFinished]);

  useEffect(() => {
    finishedRef.current = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const tick = () => poll().then((done) => {
      if (!done && !stopped) timer = setTimeout(tick, 1500);
    }).catch((e) => setError(errText(e, "Could not load progress")));
    tick();
    return () => { stopped = true; if (timer) clearTimeout(timer); };
  }, [poll]);

  if (error) return <p className="text-xs text-destructive">{error}</p>;
  if (!p) return <p className="text-xs text-muted-foreground">Starting…</p>;
  const pct = p.total ? Math.round((p.done / p.total) * 100) : 100;
  const problems = p.uploads.filter((u) => u.status === "failed" || u.status === "duplicate");
  return (
    <div className="space-y-2" aria-live="polite">
      <div className="flex justify-between text-xs">
        <span>{p.finished ? "Finished" : "Reading resumes in the background…"} {p.done}/{p.total}</span>
        <span className="text-muted-foreground">{p.counts.parsed} added · {p.counts.duplicate} duplicate · {p.counts.failed} failed</span>
      </div>
      <div className="h-2 rounded bg-muted overflow-hidden"><div className="h-full bg-primary transition-all" style={{ width: `${pct}%` }} /></div>
      {problems.map((u) => (
        <div key={u.id} className={`flex items-center justify-between text-xs ${u.status === "failed" ? "text-destructive" : "text-muted-foreground"}`}>
          <span>{u.filename}: {u.error}</span>
          {u.retryable && <button onClick={() => api.retryUpload(u.id).then(poll).catch((e) => setError(errText(e, "Retry failed")))} className="text-primary hover:underline">Retry</button>}
        </div>
      ))}
      {p.finished && p.counts.parsed > 0 && <p className="text-xs">New candidates are in <strong>Needs review</strong>. Check each extracted profile before inviting.</p>}
    </div>
  );
}

function CandidatesContent() {
  const searchParams = useSearchParams();
  const [interviews, setInterviews] = useState<Interview[]>([]);
  const [selected, setSelected] = useState(searchParams.get("interview") || "");
  const [batches, setBatches] = useState<Batch[]>([]);
  const [batchFilter, setBatchFilter] = useState("");
  const [stageFilter, setStageFilter] = useState("");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [total, setTotal] = useState(0);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [activeBatch, setActiveBatch] = useState<string | null>(null);
  const [rejected, setRejected] = useState<Array<{ filename: string; error?: string }>>([]);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [addName, setAddName] = useState("");
  const [addEmail, setAddEmail] = useState("");
  const [bulkSchedule, setBulkSchedule] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.listInterviews().then(setInterviews).catch(() => {});
  }, []);

  useEffect(() => {
    const t = setTimeout(() => { setSearch(query.trim()); setPage(0); }, 300);
    return () => clearTimeout(t);
  }, [query]);

  const refresh = useCallback(() => {
    if (!selected) return;
    api.searchCandidates(selected, { batchId: batchFilter || undefined, stage: stageFilter || undefined, q: search || undefined,
      limit: PAGE, offset: page * PAGE })
      .then((r) => { setCandidates(r.items); setTotal(r.total); })
      .catch((e) => setNotice({ text: errText(e, "Could not load candidates"), error: true }));
    api.listBatches(selected).then(setBatches).catch(() => {});
  }, [selected, batchFilter, stageFilter, search, page]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const interview = interviews.find((i) => i.id === selected);
  const open = !!interview && OPEN_STATUSES.has(interview.blueprint_status) && interview.current_blueprint_version !== null;

  const upload = async (files: FileList | File[]) => {
    const list = Array.from(files);
    if (!list.length || !selected) return;
    setUploading(true);
    setNotice(null);
    setRejected([]);
    try {
      const r = await api.bulkUploadResumes(selected, list);
      setRejected(r.results.filter((x) => x.status === "error"));
      setActiveBatch(r.batch_id);
      setBatchFilter(r.batch_id);
      setPage(0);
    } catch (e) {
      setNotice({ text: errText(e, "Upload failed"), error: true });
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const add = async () => {
    if (!selected || !addName.trim()) return;
    try {
      const r = await api.addCandidateManually(selected, { name: addName.trim(), email: addEmail.trim() });
      const link = `${window.location.origin}${r.invite_link}`;
      navigator.clipboard.writeText(link).catch(() => {});
      setNotice({ text: `${r.name} added and their personal link copied. Open their row to email the invitation instead.` });
      setAddName("");
      setAddEmail("");
      refresh();
    } catch (e) {
      setNotice({ text: errText(e, "Could not add candidate"), error: true });
    }
  };

  const bulkInvite = async () => {
    if (!checked.size) return;
    try {
      const r = await api.bulkInvite(selected, [...checked], bulkSchedule ? new Date(bulkSchedule).toISOString() : null);
      const skipped = r.results.filter((x) => x.status === "skipped");
      setNotice({
        text: `${r.queued} invitation${r.queued === 1 ? "" : "s"} queued.` +
          (skipped.length ? ` Skipped ${skipped.length}: ${skipped.map((s) => `${s.name || "unknown"} (${s.reason})`).join("; ")}` : ""),
        error: r.queued === 0 && skipped.length > 0,
      });
      setChecked(new Set());
      refresh();
    } catch (e) {
      setNotice({ text: errText(e, "Could not send invitations"), error: true });
    }
  };

  const skippedText = (results: Array<{ status: string; name?: string; reason?: string }>) => {
    const skipped = results.filter((x) => x.status === "skipped");
    return skipped.length ? ` Skipped ${skipped.length}: ${skipped.map((s) => `${s.name || "unknown"} (${s.reason})`).join("; ")}` : "";
  };

  const bulkRemind = async () => {
    if (!checked.size) return;
    try {
      const r = await api.bulkInvite(selected, [...checked], null, true);
      setNotice({ text: `${r.queued} reminder${r.queued === 1 ? "" : "s"} queued. Each has a new personal link.${skippedText(r.results)}`,
        error: r.queued === 0 && r.skipped > 0 });
      setChecked(new Set());
      refresh();
    } catch (e) {
      setNotice({ text: errText(e, "Could not send reminders"), error: true });
    }
  };

  const bulkDecide = async (decision: "advance" | "hold" | "reject") => {
    if (!checked.size) return;
    const label = { advance: "Shortlist", hold: "Put on hold", reject: "Reject" }[decision];
    const reason = window.prompt(`${label} ${checked.size} candidate${checked.size === 1 ? "" : "s"}. Reason (kept on each candidate's record):`);
    if (!reason || !reason.trim()) return;
    if (decision === "reject" && !window.confirm(`Reject ${checked.size} candidate${checked.size === 1 ? "" : "s"}? This is recorded as your decision. Only candidates with a completed evaluation are changed.`)) return;
    try {
      const r = await api.bulkDecision(selected, [...checked], decision, reason.trim(), decision === "reject");
      setNotice({ text: `${label}: ${r.updated} updated.${skippedText(r.results)}`, error: r.updated === 0 && r.skipped > 0 });
      setChecked(new Set());
      refresh();
    } catch (e) {
      setNotice({ text: errText(e, "Could not update candidates"), error: true });
    }
  };

  const exportSelected = async () => {
    if (!checked.size) return;
    try {
      const { blob, filename } = await api.exportCandidates(selected, [...checked]);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename.replace(/\.csv$/, "-selected.csv");
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setNotice({ text: errText(e, "Could not export"), error: true });
    }
  };

  const exportCsv = async () => {
    if (!selected) return;
    try {
      const { blob, filename } = await api.exportCandidates(selected);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setNotice({ text: errText(e, "Export failed"), error: true });
    }
  };

  // Launch: email every reviewed candidate who has not been invited yet (up to 500 per launch).
  const inviteAllReady = async () => {
    if (!selected) return;
    try {
      const ready = (await api.searchCandidates(selected, { stage: "reviewed", limit: 500, offset: 0 })).items.filter((c) => c.email);
      if (!ready.length) {
        setNotice({ text: "No reviewed candidates with an email are waiting for an invitation." });
        return;
      }
      if (!window.confirm(`Email interview invitations to ${ready.length} candidate${ready.length === 1 ? "" : "s"}?`)) return;
      const r = await api.bulkInvite(selected, ready.map((c) => c.id), null);
      const skipped = r.results.filter((x) => x.status === "skipped");
      setNotice({ text: `${r.queued} invitation${r.queued === 1 ? "" : "s"} queued for sending.` + (skipped.length ? ` ${skipped.length} skipped: ${skipped.map((x) => `${x.name || "unknown"} (${x.reason})`).join("; ")}` : "") });
      refresh();
    } catch (e) {
      setNotice({ text: errText(e, "Could not send invitations"), error: true });
    }
  };

  const pages = Math.max(1, Math.ceil(total / PAGE));
  const onBatchFinished = useCallback(() => refresh(), [refresh]);

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-5xl mx-auto px-6 py-4 flex items-center gap-4 text-sm">
          <Link href="/dashboard" className="text-muted-foreground hover:text-foreground">&larr; Dashboard</Link>
          {interview && <><span className="text-muted-foreground">/</span><Link href={`/dashboard/interviews/${interview.id}`} className="text-muted-foreground hover:text-foreground">{interview.title}</Link></>}
          <span className="text-muted-foreground">/</span>
          <span className="font-medium">Candidates</span>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-6 py-8 space-y-6">
        <div>
          <h1 className="text-2xl font-bold mb-2">Candidates</h1>
          <p className="text-muted-foreground text-sm">Import a spreadsheet or upload resumes, check the candidates, then email each person their own invitation.</p>
        </div>

        <select aria-label="Interview" value={selected} onChange={(e) => {
          setSelected(e.target.value); setBatchFilter(""); setStageFilter(""); setQuery(""); setPage(0);
          setActiveBatch(null); setRejected([]); setNotice(null); setChecked(new Set());
        }} className="flex h-10 w-full max-w-md rounded-md border border-input bg-background px-3 text-sm">
          <option value="">Choose an interview…</option>
          {interviews.map((iv) => (
            <option key={iv.id} value={iv.id}>{iv.title}{iv.blueprint_status === "draft" ? " (blueprint not approved)" : iv.blueprint_status === "completed" ? " (closed)" : ""}</option>
          ))}
        </select>

        {interview && !open && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-4 text-sm">
            {interview.blueprint_status === "completed" ? "This assessment is closed to new candidates." : "This interview's blueprint isn't approved yet, so candidates can't be added or invited."}{" "}
            <Link href={`/dashboard/interviews/${interview.id}`} className="text-primary hover:underline">Open the blueprint</Link>
          </div>
        )}

        {notice && <div role={notice.error ? "alert" : "status"} className={`rounded-md border p-3 text-sm ${notice.error ? "border-destructive/30 bg-destructive/5 text-destructive" : "bg-muted"}`}>{notice.text}</div>}

        {open && (
          <div className="grid gap-4 md:grid-cols-[2fr_1fr]">
            <div className="rounded-lg border bg-card p-5 space-y-3">
              <h2 className="font-semibold">Upload resumes</h2>
              <div
                role="button" tabIndex={0}
                onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && fileRef.current?.click()}
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); upload(e.dataTransfer.files); }}
                onClick={() => fileRef.current?.click()}
                className={`border-2 border-dashed rounded-xl p-6 text-center cursor-pointer ${dragOver ? "border-primary bg-primary/5" : "hover:border-primary/50"}`}
              >
                <input ref={fileRef} type="file" multiple accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                  className="hidden" onChange={(e) => e.target.files && upload(e.target.files)} />
                <p className="text-sm font-medium">{uploading ? "Uploading…" : "Drop PDF or Word resumes here, or click to browse"}</p>
                <p className="text-xs text-muted-foreground mt-1">Up to 50 files, 5 MB each. Scanned PDFs are read with OCR. Duplicates are detected by email and file.</p>
              </div>
              {rejected.map((r, i) => <p key={i} className="text-xs text-destructive">{r.filename}: {r.error}</p>)}
              {activeBatch && <UploadProgress key={activeBatch} batchId={activeBatch} onFinished={onBatchFinished} />}
            </div>

            <div className="rounded-lg border bg-card p-5 space-y-3">
              <h2 className="font-semibold">Add one candidate</h2>
              <input aria-label="Full name" value={addName} onChange={(e) => setAddName(e.target.value)} className={field} placeholder="Full name" />
              <input aria-label="Email" type="email" value={addEmail} onChange={(e) => setAddEmail(e.target.value)} className={field} placeholder="Email" />
              <button onClick={add} disabled={!addName.trim()} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">Add and copy link</button>
            </div>
          </div>
        )}

        {open && (
          <SpreadsheetImport interviewId={selected} onImported={(batchId) => {
            setBatchFilter(batchId); setPage(0); refresh();
          }} />
        )}

        {selected && (
          <div className="rounded-lg border bg-card overflow-hidden">
            <div className="px-6 py-4 border-b flex flex-wrap items-center gap-3">
              <h2 className="font-semibold mr-auto">Candidates ({total})</h2>
              {open && <button onClick={inviteAllReady} className="h-8 px-3 rounded-md bg-primary text-primary-foreground text-xs">Invite all ready</button>}
              <button onClick={exportCsv} className="h-8 px-3 rounded-md border text-xs hover:bg-muted">Export CSV</button>
              <input aria-label="Search" type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search name or email" className="h-8 w-48 rounded border bg-background px-2 text-xs" />
              <select aria-label="Stage" value={stageFilter} onChange={(e) => { setStageFilter(e.target.value); setPage(0); }} className="h-8 rounded border bg-background px-2 text-xs">
                <option value="">All stages</option>
                {STAGES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </select>
              {batches.length > 0 && (
                <select aria-label="Batch" value={batchFilter} onChange={(e) => { setBatchFilter(e.target.value); setPage(0); }} className="h-8 rounded border bg-background px-2 text-xs">
                  <option value="">All batches</option>
                  {batches.map((b) => <option key={b.id} value={b.id}>{b.name} ({b.candidate_count})</option>)}
                </select>
              )}
            </div>
            {checked.size > 0 && (
              <div className="px-6 py-2 border-b bg-primary/5 flex flex-wrap items-center gap-3 text-xs">
                <span>{checked.size} selected</span>
                <label className="flex items-center gap-1">Interview date (optional)
                  <input type="datetime-local" value={bulkSchedule} onChange={(e) => setBulkSchedule(e.target.value)} className="h-7 rounded border bg-background px-2" />
                </label>
                <button disabled={!open} onClick={bulkInvite} className="h-7 px-3 rounded-md bg-primary text-primary-foreground disabled:opacity-50">Email invitations</button>
                <button disabled={!open} onClick={bulkRemind} className="h-7 px-3 rounded-md border hover:bg-muted disabled:opacity-50">Send reminder</button>
                <span className="h-4 w-px bg-border" aria-hidden />
                <button onClick={() => bulkDecide("advance")} className="h-7 px-3 rounded-md border hover:bg-muted">Shortlist</button>
                <button onClick={() => bulkDecide("hold")} className="h-7 px-3 rounded-md border hover:bg-muted">Hold</button>
                <button onClick={() => bulkDecide("reject")} className="h-7 px-3 rounded-md border border-destructive/40 text-destructive hover:bg-destructive/10">Reject</button>
                <button onClick={exportSelected} className="h-7 px-3 rounded-md border hover:bg-muted">Export selected</button>
                <button onClick={() => setChecked(new Set())} className="text-muted-foreground hover:underline">Clear</button>
                <span className="text-muted-foreground w-full">Each candidate is handled separately; anyone a step does not apply to is skipped with the reason.</span>
              </div>
            )}
            <div className="divide-y">
              {candidates.map((c) => (
                <CandidateRow key={c.id} c={c} interviewId={selected} open={open}
                  checked={checked.has(c.id)} onCheck={(v) => setChecked((s) => { const n = new Set(s); if (v) n.add(c.id); else n.delete(c.id); return n; })}
                  onChanged={refresh} />
              ))}
              {candidates.length === 0 && <p className="px-6 py-6 text-sm text-muted-foreground">{search || stageFilter || batchFilter ? "No candidates match these filters." : "No candidates yet."}</p>}
            </div>
            {pages > 1 && (
              <div className="px-6 py-3 border-t flex items-center justify-between text-xs">
                <button disabled={page === 0} onClick={() => setPage(page - 1)} className="disabled:opacity-40 hover:underline">&larr; Previous</button>
                <span>Page {page + 1} of {pages}</span>
                <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)} className="disabled:opacity-40 hover:underline">Next &rarr;</button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
