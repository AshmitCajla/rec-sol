import { API_URL, ApiError, auth, authedFetch, request } from "@/lib/api";

export interface CampaignSummary {
  id: string; title: string; role: string; department: string | null; location: string | null; status: string | null;
  campaign_status: "draft" | "launched" | "closed"; blueprint_status: string; deadline_at: string | null;
  launched_at: string | null; created_at: string | null; candidates: number; completed: number; in_progress: number;
  awaiting_evaluation: number;
}

export interface CompetencyStat {
  competency: string; label: string; weight: number; assessed: number; not_assessed: number; average: number | null;
  gap: number; adequate: number; strong: number;
}

export interface Analytics {
  campaign_status: string; launched_at: string | null; deadline_at: string | null;
  totals: Record<string, number>;
  rates: { completion_rate: number | null; invitation_to_start: number | null; start_to_completion: number | null; link_open_rate: number | null };
  evaluated: number; small_sample: boolean;
  duration: { count: number; average_minutes: number | null; median_minutes: number | null };
  score_distribution: Array<{ label: string; min: number; count: number }>;
  competencies: CompetencyStat[];
  missing_concepts: Array<{ concept: string; count: number }>;
  funnel: Array<{ key: string; label: string; count: number }>;
  timeline: Array<{ date: string; started: number; completed: number; withdrawn: number }>;
  comparison: Array<{ id: string; name: string; score: number | null; recommendation: string | null; scores: Record<string, number | null> }>;
  stages: Record<string, number>;
  launch_problems: string[];
  ready_to_invite: number;
}

export interface CampaignCandidate {
  id: string; name: string; email: string | null; phone: string | null; college: string | null; experience: string | null;
  experience_years: number | null; has_resume: boolean; source: string; stage: string; status: string; erased: boolean;
  invited_at: string | null; link_opened_at: string | null; started_at: string | null; completed_at: string | null;
  expired_at: string | null; invite_expires_at: string | null; termination_reason: string | null;
  duration_seconds: number | null; email_status: string | null; email_error: string | null;
  evaluation_id: string | null; score: number | null; coverage: number | null; recommendation: string | null;
  recruiter_override: string | null; flags: string[];
  competency_scores: Record<string, { score: number | null; status: string; missing: string[] }>;
  decision: string | null; decision_overrides_ai: boolean; decided_at: string | null;
}

export interface ImportState {
  id: string; interview_id: string; filename: string; file_type: string;
  status: "uploaded" | "parsing" | "mapping" | "validating" | "ready" | "importing" | "imported" | "failed" | "cancelled" | "expired";
  sheet_name: string | null; header_row: number; headers: string[]; detected_mapping: Record<string, number>;
  mapping: Record<string, number>; mapping_problems: string[]; total_rows: number;
  counts: Record<string, number> & { sample?: string[][] }; warnings: string[]; error: string | null; file_stored: boolean;
  created_at: string | null; completed_at: string | null; fields: string[];
  attachments?: Array<{ filename: string; matched_row: number | null; file_type: string }>;
}

export interface ImportRow {
  row: number; status: string; values: Record<string, string | number | null>; errors: string[]; warnings: string[];
  duplicate_of: string | null; resume_ref: string | null; candidate_id: string | null;
}

export interface ReportSnapshot {
  job_title: string; campaign_ref: string; trigger: string; trigger_label: string; generated_at: string;
  totals: Record<string, number>; rates: Analytics["rates"]; average_duration_minutes: number | null; evaluated: number;
  score_distribution: Analytics["score_distribution"];
  top_candidates: Array<{ name: string; score: number; coverage: number | null; recommendation: string }>;
  needs_human_review: Array<{ name: string; reason: string }>;
  skill_gaps: Array<{ label: string; detail: string }>;
}

export interface CampaignReport {
  id: string; trigger: string; trigger_label: string; created_at: string | null; snapshot: ReportSnapshot;
  emails: Array<{ id: string; to: string; status: string; error: string | null; sent_at: string | null; attempts: number }>;
}

export interface JobPlan {
  source?: string; model?: string | null; generated_at?: string; edited_by_recruiter?: boolean;
  competencies: Array<{ name: string; what_good_looks_like: string }>;
  knowledge_areas: string[]; problem_solving: string[]; communication: string[]; experience_expectations: string[];
  claims_to_verify: string[];
}

export interface CandidateReport {
  candidate: { id: string; name: string; stage: string; status: string };
  evaluation: null | { id: string; version: number; overall_score: number | null; coverage: number | null;
    recommendation: string | null; summary: string | null; flags: string[]; model: string | null; rubric_version: string | null };
  recruiter_override: null | { recommendation: string; reason: string; at: string | null };
  competencies: Array<{ competency: string; label: string; weight: number; score: number | null; status: string;
    confidence: string | null; evidence: Array<{ quote: string; sequence_number?: number; question?: string }>;
    inference: string | null; missing_concepts: string[] }>;
  strengths: Array<{ competency: string; score: number; quote: string | null }>;
  weaknesses: Array<{ competency: string; score: number; missing_concepts: string[]; quote: string | null }>;
  missing_evidence: Array<{ competency: string; detail: string }>;
  resume_claims: Array<{ claim: string; kind: string; status: "discussed" | "not_discussed"; question: string | null; answer: string | null }>;
  important_questions: Array<{ question: string; kind: string; competency: string | null; sequence_number: number;
    answers: Array<{ text: string; sequence_number: number }> }>;
  human_follow_up: string[];
  termination_reason: string | null;
  legend: Record<string, string>;
}

export interface Decision {
  id: string; decision: string; from_stage: string | null; to_stage: string; ai_recommendation: string | null;
  overrides_ai: boolean; reason: string | null; by: string; at: string | null;
}

export interface OpsHealth {
  window_hours: number; interview_failures: number; stt_failures: number; empty_transcripts: number;
  llm_turn_latency_ms: { p50: number | null; p95: number | null; turns: number };
  email_failures: number; email_backlog_over_5_min: number; recording_uploads_incomplete: number;
  evaluations_waiting_over_1h: number; retention_deletions_overdue: number; import_failures: number; imports_stuck: number;
  queues: Record<string, number>; note: string;
}

const form = (fields: Record<string, File | File[]>) => {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) (Array.isArray(v) ? v : [v]).forEach((file) => f.append(k, file));
  return f;
};

export const campaignApi = {
  list: () => request<CampaignSummary[]>("/api/campaigns"),
  analytics: (id: string) => request<Analytics>(`/api/campaigns/${id}/analytics`),
  candidates: (id: string, f: { q?: string; status?: string; stage?: string; recommendation?: string; sort?: string; order?: string } = {}) => {
    const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]);
    return request<{ competencies: string[]; total: number; items: CampaignCandidate[] }>(`/api/campaigns/${id}/candidates?${p}`);
  },
  launch: (id: string) => request<{ status: string; invitations_to_queue: number }>(`/api/campaigns/${id}/launch`, { method: "POST" }),
  close: (id: string, deleteRecordings: boolean, reason = "") =>
    request<{ status: string; recording_segments_deleted: number }>(`/api/campaigns/${id}/close`,
      { method: "POST", body: { delete_recordings: deleteRecordings, reason } }),
  retryFailed: (id: string) => request<{ queued: number }>(`/api/campaigns/${id}/invitations/retry-failed`, { method: "POST" }),
  remind: (id: string) => request<{ queued: number }>(`/api/campaigns/${id}/reminders`, { method: "POST" }),
  reports: (id: string) => request<CampaignReport[]>(`/api/campaigns/${id}/reports`),
  previewReport: (id: string) => request<{ subject: string; html: string; snapshot: ReportSnapshot }>(`/api/campaigns/${id}/reports/preview`),
  sendReport: (id: string) => request<CampaignReport>(`/api/campaigns/${id}/reports`, { method: "POST" }),
  resendReport: (id: string, reportId: string) => request<CampaignReport>(`/api/campaigns/${id}/reports/${reportId}/resend`, { method: "POST" }),
  generatePlan: (id: string) => request<JobPlan>(`/api/campaigns/${id}/analysis/generate`, { method: "POST" }),
  savePlan: (id: string, plan: JobPlan) => request<JobPlan>(`/api/campaigns/${id}/analysis`, { method: "PUT", body: plan }),
  health: () => request<OpsHealth>("/api/campaigns/ops/health"),

  imports: (id: string) => request<ImportState[]>(`/api/campaigns/${id}/imports`),
  createImport: (id: string, file: File, resumes: File[]) =>
    request<ImportState>(`/api/campaigns/${id}/imports`, { method: "POST", body: form({ file, resumes }) }),
  getImport: (importId: string) => request<ImportState>(`/api/imports/${importId}`),
  setMapping: (importId: string, mapping: Record<string, number>) =>
    request<ImportState>(`/api/imports/${importId}/mapping`, { method: "PUT", body: { mapping } }),
  addResumes: (importId: string, resumes: File[]) =>
    request<ImportState>(`/api/imports/${importId}/attachments`, { method: "POST", body: form({ resumes }) }),
  importRows: (importId: string, status?: string, offset = 0, limit = 100) =>
    request<{ total: number; items: ImportRow[] }>(`/api/imports/${importId}/rows?${new URLSearchParams({
      ...(status ? { status } : {}), offset: String(offset), limit: String(limit) })}`),
  confirmImport: (importId: string) => request<ImportState>(`/api/imports/${importId}/confirm`, { method: "POST" }),
  cancelImport: (importId: string) => request<ImportState>(`/api/imports/${importId}/cancel`, { method: "POST" }),

  report: (candidateId: string) => request<CandidateReport>(`/api/candidates/${candidateId}/report`),
  decisions: (candidateId: string) => request<Decision[]>(`/api/candidates/${candidateId}/decisions`),
  decide: (candidateId: string, decision: string, reason: string) =>
    request<{ stage: string; overrides_ai: boolean }>(`/api/candidates/${candidateId}/decisions`, { method: "POST", body: { decision, reason } }),
  notes: (candidateId: string) => request<Array<{ id: string; body: string; by: string; at: string | null }>>(`/api/candidates/${candidateId}/notes`),
  addNote: (candidateId: string, body: string) => request<{ id: string }>(`/api/candidates/${candidateId}/notes`, { method: "POST", body: { body } }),
  events: (candidateId: string) => request<Array<{ at: string; kind: string; detail: string | null }>>(`/api/candidates/${candidateId}/events`),
  accessLog: (candidateId: string) =>
    request<Array<{ at: string | null; action: string; by: string; detail: Record<string, unknown> }>>(`/api/candidates/${candidateId}/access-log`),
};

/** Download an authenticated file (export, row report) without putting the token in a URL. */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const res = await authedFetch(path);
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") || "";
  const name = /filename="([^"]+)"/.exec(cd)?.[1] || fallbackName;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const templateUrl = `${API_URL}/api/imports/template.csv`;
export { ApiError, auth };
