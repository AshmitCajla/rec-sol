"use client";

import { useState, useEffect, useRef, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";

interface UploadResult {
  filename: string;
  status: string;
  error?: string;
  candidate_id?: string;
  name?: string;
  email?: string;
  skills?: string[];
  experience_years?: number;
  invite_link?: string;
}

interface InterviewOption {
  id: string;
  title: string;
  role: string;
  company: string;
}

interface CandidateRow {
  id: string;
  name: string;
  email: string;
  status: string;
  started_at: string | null;
  completed_at: string | null;
}

export default function CandidatesPage() {
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center bg-background"><div className="animate-pulse text-muted-foreground">Loading...</div></div>}>
      <CandidatesContent />
    </Suspense>
  );
}

function CandidatesContent() {
  const searchParams = useSearchParams();
  const preselectedInterview = searchParams.get("interview") || "";

  const [interviews, setInterviews] = useState<InterviewOption[]>([]);
  const [selectedInterview, setSelectedInterview] = useState(preselectedInterview);
  const [candidates, setCandidates] = useState<CandidateRow[]>([]);
  const [uploadResults, setUploadResults] = useState<UploadResult[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [addName, setAddName] = useState("");
  const [addEmail, setAddEmail] = useState("");
  const [addResult, setAddResult] = useState<{ name: string; invite_link: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.listInterviews().then(setInterviews).catch(() => {});
  }, []);

  useEffect(() => {
    if (selectedInterview) {
      api.listCandidates(selectedInterview).then(setCandidates).catch(() => {});
    }
  }, [selectedInterview, uploadResults]);

  const handleFiles = async (files: FileList | File[]) => {
    if (!selectedInterview) return;
    const pdfFiles = Array.from(files).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (!pdfFiles.length) return;

    setUploading(true);
    setUploadResults([]);
    try {
      const result = await api.bulkUploadResumes(selectedInterview, pdfFiles);
      setUploadResults(result.results);
    } catch (err) {
      setUploadResults([{ filename: "upload", status: "error", error: "Upload failed" }]);
    } finally {
      setUploading(false);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files);
  };

  const handleAddManual = async () => {
    if (!selectedInterview || !addName.trim()) return;
    try {
      const result = await api.addCandidateManually(selectedInterview, { name: addName, email: addEmail });
      setAddResult(result);
      setAddName("");
      setAddEmail("");
      api.listCandidates(selectedInterview).then(setCandidates);
    } catch {}
  };

  const copyLink = (link: string) => {
    const full = `${window.location.origin}${link}`;
    navigator.clipboard.writeText(full);
  };

  return (
    <div className="min-h-screen bg-background">
      <nav className="border-b border-border/40">
        <div className="max-w-5xl mx-auto px-6 py-4 flex items-center gap-4">
          <Link href="/dashboard" className="text-sm text-muted-foreground hover:text-foreground transition-colors">
            &larr; Dashboard
          </Link>
          <span className="text-sm text-muted-foreground">/</span>
          <span className="text-sm font-medium">Manage Candidates</span>
        </div>
      </nav>

      <div className="max-w-5xl mx-auto px-6 py-8 space-y-8">
        <div>
          <h1 className="text-2xl font-bold mb-2">Candidate Management</h1>
          <p className="text-muted-foreground">Upload resumes, add candidates, and generate personal invite links.</p>
        </div>

        {/* Interview selector */}
        <div className="space-y-2">
          <label className="text-sm font-medium">Select Interview</label>
          <select
            value={selectedInterview}
            onChange={(e) => { setSelectedInterview(e.target.value); setUploadResults([]); setAddResult(null); }}
            className="flex h-10 w-full max-w-md rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <option value="">Choose an interview...</option>
            {interviews.map((iv) => (
              <option key={iv.id} value={iv.id}>
                {iv.title} — {iv.role} {iv.company ? `at ${iv.company}` : ""}
              </option>
            ))}
          </select>
        </div>

        {selectedInterview && (
          <>
            {/* Bulk upload section */}
            <div className="rounded-lg border bg-card p-6 space-y-4">
              <h2 className="text-lg font-semibold flex items-center gap-2">
                <svg className="h-5 w-5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
                </svg>
                Bulk Resume Upload
              </h2>
              <p className="text-sm text-muted-foreground">
                Drop PDF resumes here. AI will extract candidate info (name, email, skills) and generate personal invite links.
              </p>

              <div
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                className={`border-2 border-dashed rounded-xl p-8 text-center cursor-pointer transition-colors ${
                  dragOver ? "border-primary bg-primary/5" : "border-border hover:border-primary/50 hover:bg-muted/30"
                }`}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".pdf"
                  className="hidden"
                  onChange={(e) => e.target.files && handleFiles(e.target.files)}
                />
                {uploading ? (
                  <div className="flex flex-col items-center gap-2">
                    <div className="h-8 w-8 border-2 border-primary border-t-transparent rounded-full animate-spin" />
                    <p className="text-sm text-muted-foreground">Parsing resumes with AI...</p>
                  </div>
                ) : (
                  <div className="flex flex-col items-center gap-2">
                    <svg className="h-10 w-10 text-muted-foreground/50" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19.5 14.25v-2.625a3.375 3.375 0 00-3.375-3.375h-1.5A1.125 1.125 0 0113.5 7.125v-1.5a3.375 3.375 0 00-3.375-3.375H8.25m6.75 12l-3-3m0 0l-3 3m3-3v6m-1.5-15H5.625c-.621 0-1.125.504-1.125 1.125v17.25c0 .621.504 1.125 1.125 1.125h12.75c.621 0 1.125-.504 1.125-1.125V11.25a9 9 0 00-9-9z" />
                    </svg>
                    <p className="text-sm font-medium">Drop PDF resumes here or click to browse</p>
                    <p className="text-xs text-muted-foreground">Supports multiple files. AI extracts name, email, and skills automatically.</p>
                  </div>
                )}
              </div>

              {/* Upload results */}
              {uploadResults.length > 0 && (
                <div className="space-y-2 mt-4">
                  <h3 className="text-sm font-medium">Results ({uploadResults.filter((r) => r.status === "success").length}/{uploadResults.length} parsed)</h3>
                  <div className="space-y-2 max-h-80 overflow-y-auto">
                    {uploadResults.map((r, i) => (
                      <div key={i} className={`rounded-lg border p-3 text-sm ${r.status === "success" ? "border-green-500/30 bg-green-500/5" : "border-destructive/30 bg-destructive/5"}`}>
                        <div className="flex items-start justify-between">
                          <div>
                            <p className="font-medium">{r.name || r.filename}</p>
                            {r.status === "success" ? (
                              <>
                                {r.email && <p className="text-xs text-muted-foreground">{r.email}</p>}
                                {r.skills && r.skills.length > 0 && (
                                  <div className="flex flex-wrap gap-1 mt-1">
                                    {r.skills.slice(0, 6).map((s, j) => (
                                      <span key={j} className="inline-flex items-center rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">{s}</span>
                                    ))}
                                    {r.skills.length > 6 && <span className="text-[10px] text-muted-foreground">+{r.skills.length - 6} more</span>}
                                  </div>
                                )}
                                {r.experience_years !== undefined && r.experience_years > 0 && (
                                  <p className="text-xs text-muted-foreground mt-1">{r.experience_years}+ years experience</p>
                                )}
                              </>
                            ) : (
                              <p className="text-xs text-destructive">{r.error}</p>
                            )}
                          </div>
                          {r.invite_link && (
                            <button onClick={() => copyLink(r.invite_link!)}
                              className="text-xs bg-primary/10 text-primary hover:bg-primary/20 px-2 py-1 rounded-md transition-colors flex-shrink-0">
                              Copy Link
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Manual add section */}
            <div className="rounded-lg border bg-card p-6 space-y-4">
              <h2 className="text-lg font-semibold">Add Candidate Manually</h2>
              <div className="flex gap-3 items-end">
                <div className="flex-1 space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Name</label>
                  <input type="text" value={addName} onChange={(e) => setAddName(e.target.value)}
                    className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    placeholder="John Doe" />
                </div>
                <div className="flex-1 space-y-1">
                  <label className="text-xs font-medium text-muted-foreground">Email</label>
                  <input type="email" value={addEmail} onChange={(e) => setAddEmail(e.target.value)}
                    className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    placeholder="john@example.com" />
                </div>
                <button onClick={handleAddManual} disabled={!addName.trim()}
                  className="h-9 px-4 rounded-md bg-primary text-primary-foreground hover:bg-primary/90 text-sm font-medium transition-colors disabled:opacity-50">
                  Add
                </button>
              </div>
              {addResult && (
                <div className="rounded-md bg-green-500/10 border border-green-500/20 p-3 flex items-center justify-between">
                  <p className="text-sm text-green-400">
                    <strong>{addResult.name}</strong> added. Invite link generated.
                  </p>
                  <button onClick={() => copyLink(addResult.invite_link)}
                    className="text-xs bg-green-500/20 text-green-400 hover:bg-green-500/30 px-2 py-1 rounded-md transition-colors">
                    Copy Link
                  </button>
                </div>
              )}
            </div>

            {/* Candidates list */}
            {candidates.length > 0 && (
              <div className="rounded-lg border bg-card overflow-hidden">
                <div className="px-6 py-4 border-b border-border/40">
                  <h2 className="text-lg font-semibold">Candidates ({candidates.length})</h2>
                </div>
                <div className="divide-y divide-border/40">
                  {candidates.map((c) => (
                    <div key={c.id} className="px-6 py-3 flex items-center justify-between">
                      <div>
                        <p className="text-sm font-medium">{c.name}</p>
                        {c.email && <p className="text-xs text-muted-foreground">{c.email}</p>}
                      </div>
                      <div className="flex items-center gap-3">
                        <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                          c.status === "completed" ? "bg-green-500/10 text-green-500"
                            : c.status === "in_progress" ? "bg-blue-500/10 text-blue-500"
                              : "bg-muted text-muted-foreground"
                        }`}>
                          {c.status === "in_progress" ? "In Progress" : c.status.charAt(0).toUpperCase() + c.status.slice(1)}
                        </span>
                        {c.completed_at && (
                          <Link href={`/dashboard/review?candidate=${c.id}`}
                            className="text-xs text-primary hover:text-primary/80 transition-colors">
                            Review
                          </Link>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
