"use client";

import { useCallback, useEffect, useRef, useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { api, type Candidate, type Interview } from "@/lib/api";

type UploadResult = Awaited<ReturnType<typeof api.bulkUploadResumes>>["results"][number];
type Batch = Awaited<ReturnType<typeof api.listBatches>>[number];

const field = "flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm";

export default function CandidatesPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center text-muted-foreground">Loading…</div>}>
      <CandidatesContent />
    </Suspense>
  );
}

function CandidateRow({ c, interviewId, onChanged }: { c: Candidate; interviewId: string; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(c.name);
  const [email, setEmail] = useState(c.email || "");
  const [skills, setSkills] = useState((c.resume_skills || []).join(", "));
  const [notes, setNotes] = useState(c.accommodation_notes || "");
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const save = async (data: Parameters<typeof api.updateCandidate>[1]) => {
    setError(null);
    try {
      await api.updateCandidate(c.id, data);
      setEditing(false);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
    }
  };

  const newInvite = async () => {
    try {
      const r = await api.regenerateInvite(c.id);
      const full = `${window.location.origin}${r.invite_link}`;
      setLink(`${full} · expires ${new Date(r.expires_at).toLocaleDateString()}`);
      navigator.clipboard.writeText(full).catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    }
  };

  const erase = async () => {
    const reason = window.prompt(
      `Erase ${c.name}'s personal data? This permanently removes their resume, transcript, evidence quotes and ` +
      `proctoring events, and invalidates their links. Scores and your decision are kept without identifying text. ` +
      `This cannot be undone.\n\nReason (recorded in the audit log):`);
    if (!reason || reason.trim().length < 3) return;
    try {
      await api.eraseCandidateData(c.id, reason.trim());
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erase failed");
    }
  };

  if (c.erased_at) {
    return (
      <div className="px-6 py-3 text-xs text-muted-foreground">
        Personal data erased on {new Date(c.erased_at).toLocaleDateString()}.
      </div>
    );
  }

  const inviteExpired = !!c.invite_expires_at && new Date(c.invite_expires_at) < new Date();
  const statusStyle = c.status === "completed" ? "bg-green-500/10 text-green-500"
    : c.status === "in_progress" ? "bg-blue-500/10 text-blue-500" : "bg-muted text-muted-foreground";

  return (
    <div className="px-6 py-3 space-y-2">
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0">
          <p className="text-sm font-medium flex items-center gap-2">
            {c.name}
            {c.profile_verified_at
              ? <span className="text-[10px] rounded bg-green-500/10 text-green-500 px-1.5">verified</span>
              : <span className="text-[10px] rounded bg-amber-500/10 text-amber-500 px-1.5">needs review</span>}
            {c.proctoring_accommodation && <span className="text-[10px] rounded bg-blue-500/10 text-blue-500 px-1.5">accommodation</span>}
            {inviteExpired && c.status !== "completed" && <span className="text-[10px] rounded bg-red-500/10 text-red-500 px-1.5">invite expired</span>}
          </p>
          <p className="text-xs text-muted-foreground truncate">
            {c.email || "no email"}{c.resume_skills?.length ? ` · ${c.resume_skills.slice(0, 5).join(", ")}` : ""}
          </p>
        </div>
        <div className="flex items-center gap-3 shrink-0 text-xs">
          <span className={`px-2 py-0.5 rounded-full font-medium ${statusStyle}`}>{c.status.replace("_", " ")}</span>
          {c.status !== "completed" && <button onClick={() => setEditing(!editing)} className="text-primary hover:underline">{editing ? "Close" : "Review"}</button>}
          {c.status !== "completed" && <button onClick={newInvite} className="text-primary hover:underline">New invite link</button>}
          {c.status === "completed" && <Link href={`/dashboard/review?interview=${interviewId}&candidate=${c.id}`} className="text-primary hover:underline">View evaluation</Link>}
          <button onClick={erase} className="text-destructive hover:underline">Erase data</button>
        </div>
      </div>
      {link && <p className="text-xs text-green-500 break-all">Copied: {link} (previous link no longer works)</p>}
      {error && <p className="text-xs text-destructive">{error}</p>}
      {editing && (
        <div className="rounded-md border p-3 space-y-3 bg-muted/20">
          <p className="text-xs text-muted-foreground">
            Check what was extracted from the resume. Only verified profiles are used to personalise questions, and the resume never affects scoring.
          </p>
          <div className="grid grid-cols-2 gap-3">
            <input value={name} onChange={(e) => setName(e.target.value)} className={field} placeholder="Name" />
            <input value={email} onChange={(e) => setEmail(e.target.value)} className={field} placeholder="Email" />
          </div>
          <input value={skills} onChange={(e) => setSkills(e.target.value)} className={field} placeholder="Skills, comma-separated" />
          <div className="flex items-center gap-2">
            <button onClick={() => save({ name, email, resume_skills: skills.split(",").map((s) => s.trim()).filter(Boolean), verified: true })}
              className="h-8 px-3 rounded-md bg-primary text-primary-foreground text-xs">Save and mark verified</button>
          </div>
          <div className="border-t pt-3 space-y-2">
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={c.proctoring_accommodation}
                onChange={(e) => save({ proctoring_accommodation: e.target.checked, accommodation_notes: notes })} />
              Accessibility accommodation: camera and screen sharing not required
            </label>
            <input value={notes} onChange={(e) => setNotes(e.target.value)} onBlur={() => notes !== (c.accommodation_notes || "") && save({ accommodation_notes: notes })}
              className={field} placeholder="Accommodation notes (visible to recruiters only)" />
          </div>
        </div>
      )}
    </div>
  );
}

function CandidatesContent() {
  const searchParams = useSearchParams();
  const [interviews, setInterviews] = useState<Interview[]>([]);
  const [selected, setSelected] = useState(searchParams.get("interview") || "");
  const [batches, setBatches] = useState<Batch[]>([]);
  const [batchFilter, setBatchFilter] = useState("");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [addName, setAddName] = useState("");
  const [addEmail, setAddEmail] = useState("");
  const [added, setAdded] = useState<{ name: string; link: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.listInterviews().then(setInterviews).catch(() => {});
  }, []);

  const refresh = useCallback(() => {
    if (!selected) return;
    api.listCandidates(selected, batchFilter || undefined).then(setCandidates).catch(() => {});
    api.listBatches(selected).then(setBatches).catch(() => {});
  }, [selected, batchFilter]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const interview = interviews.find((i) => i.id === selected);
  const approved = interview?.blueprint_status === "approved";

  const upload = async (files: FileList | File[]) => {
    const pdfs = Array.from(files).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (!pdfs.length || !selected) return;
    setUploading(true);
    setUploadError(null);
    setResults([]);
    try {
      const r = await api.bulkUploadResumes(selected, pdfs);
      setResults(r.results);
      setBatchFilter(r.batch_id);
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const add = async () => {
    if (!selected || !addName.trim()) return;
    try {
      const r = await api.addCandidateManually(selected, { name: addName.trim(), email: addEmail.trim() });
      setAdded({ name: r.name, link: `${window.location.origin}${r.invite_link}` });
      setAddName("");
      setAddEmail("");
      refresh();
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : "Could not add candidate");
    }
  };

  const copy = (link: string) => navigator.clipboard.writeText(link.startsWith("http") ? link : `${window.location.origin}${link}`);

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

      <div className="max-w-5xl mx-auto px-6 py-8 space-y-8">
        <div>
          <h1 className="text-2xl font-bold mb-2">Candidates</h1>
          <p className="text-muted-foreground text-sm">Upload resumes or add candidates, check the extracted details, then send each person their own invite link.</p>
        </div>

        <select value={selected} onChange={(e) => { setSelected(e.target.value); setBatchFilter(""); setResults([]); setAdded(null); }}
          className="flex h-10 w-full max-w-md rounded-md border border-input bg-background px-3 text-sm">
          <option value="">Choose an interview…</option>
          {interviews.map((iv) => (
            <option key={iv.id} value={iv.id}>{iv.title}{iv.blueprint_status !== "approved" ? " (blueprint not approved)" : ""}</option>
          ))}
        </select>

        {interview && !approved && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/5 p-4 text-sm">
            This interview&apos;s blueprint isn&apos;t approved yet, so candidates can&apos;t be invited.{" "}
            <Link href={`/dashboard/interviews/${interview.id}`} className="text-primary hover:underline">Review the blueprint</Link>
          </div>
        )}

        {uploadError && <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">{uploadError}</div>}

        {approved && (
          <>
            <div className="rounded-lg border bg-card p-6 space-y-4">
              <h2 className="text-lg font-semibold">Upload resumes</h2>
              <div
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); upload(e.dataTransfer.files); }}
                onClick={() => fileRef.current?.click()}
                className={`border-2 border-dashed rounded-xl p-8 text-center cursor-pointer ${dragOver ? "border-primary bg-primary/5" : "hover:border-primary/50"}`}
              >
                <input ref={fileRef} type="file" multiple accept=".pdf,application/pdf" className="hidden"
                  onChange={(e) => e.target.files && upload(e.target.files)} />
                <p className="text-sm font-medium">{uploading ? "Reading resumes…" : "Drop PDF resumes here or click to browse"}</p>
                <p className="text-xs text-muted-foreground mt-1">Up to 50 PDFs, 5 MB each. Text-based PDFs only (scans aren&apos;t supported). Each upload becomes a batch.</p>
              </div>
              {results.length > 0 && (
                <div className="space-y-2">
                  <p className="text-sm font-medium">{results.filter((r) => r.status === "success").length} of {results.length} added. Review each profile below before sending invites.</p>
                  {results.filter((r) => r.status !== "success").map((r, i) => (
                    <p key={i} className="text-xs text-destructive">{r.filename}: {r.error}</p>
                  ))}
                  {results.filter((r) => r.status === "success").map((r, i) => (
                    <div key={i} className="flex items-center justify-between text-xs rounded border px-3 py-2">
                      <span>{r.name} {r.ai_parsed === false && <span className="text-amber-500">(basic extraction, check carefully)</span>}</span>
                      {r.invite_link && <button onClick={() => copy(r.invite_link!)} className="text-primary hover:underline">Copy invite</button>}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-lg border bg-card p-6 space-y-3">
              <h2 className="text-lg font-semibold">Add one candidate</h2>
              <div className="flex gap-3">
                <input value={addName} onChange={(e) => setAddName(e.target.value)} className={field} placeholder="Full name" />
                <input type="email" value={addEmail} onChange={(e) => setAddEmail(e.target.value)} className={field} placeholder="Email" />
                <button onClick={add} disabled={!addName.trim()} className="h-9 px-4 rounded-md bg-primary text-primary-foreground text-sm disabled:opacity-50">Add</button>
              </div>
              {added && (
                <div className="flex items-center justify-between rounded-md bg-green-500/10 p-3 text-sm">
                  <span><strong>{added.name}</strong> added.</span>
                  <button onClick={() => copy(added.link)} className="text-xs text-primary hover:underline">Copy invite link</button>
                </div>
              )}
            </div>
          </>
        )}

        {selected && (
          <div className="rounded-lg border bg-card overflow-hidden">
            <div className="px-6 py-4 border-b flex items-center justify-between gap-4">
              <h2 className="text-lg font-semibold">Candidates ({candidates.length})</h2>
              {batches.length > 0 && (
                <select value={batchFilter} onChange={(e) => setBatchFilter(e.target.value)} className="h-8 rounded border bg-background px-2 text-xs">
                  <option value="">All batches</option>
                  {batches.map((b) => <option key={b.id} value={b.id}>{b.name} ({b.candidate_count})</option>)}
                </select>
              )}
            </div>
            <div className="divide-y">
              {candidates.map((c) => <CandidateRow key={`${c.id}-${c.profile_verified_at}-${c.proctoring_accommodation}`} c={c} interviewId={selected} onChanged={refresh} />)}
              {candidates.length === 0 && <p className="px-6 py-6 text-sm text-muted-foreground">No candidates yet.</p>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
