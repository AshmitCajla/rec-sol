export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  token?: string | null;
}

function recruiterToken(): string | null {
  return typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
}

async function errorMessage(res: Response): Promise<string> {
  const text = await res.text();
  try {
    const detail = JSON.parse(text).detail;
    if (typeof detail === "string") return detail;
    if (detail?.errors) return `${detail.message}: ${detail.errors.join("; ")}`;
    return JSON.stringify(detail);
  } catch {
    return text || res.statusText;
  }
}

async function send(path: string, options: RequestOptions, token: string | null): Promise<Response> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetch(`${API_URL}${path}`, {
    method: options.method || "GET",
    headers,
    body: options.body instanceof FormData ? options.body : options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
}

async function tryRefresh(): Promise<string | null> {
  const refreshToken = localStorage.getItem("refresh_token");
  if (!refreshToken) return null;
  const res = await fetch(`${API_URL}/api/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  if (!res.ok) return null;
  const data = await res.json();
  localStorage.setItem("access_token", data.access_token);
  localStorage.setItem("refresh_token", data.refresh_token);
  return data.access_token;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return (await authedFetch(path, options)).json();
}

async function requestPage<T>(path: string, options: RequestOptions = {}): Promise<{ items: T[]; total: number }> {
  const res = await authedFetch(path, options);
  const items = (await res.json()) as T[];
  return { items, total: Number(res.headers.get("x-total-count") ?? items.length) };
}

async function authedFetch(path: string, options: RequestOptions = {}): Promise<Response> {
  const usesRecruiterAuth = options.token === undefined;
  const token = usesRecruiterAuth ? recruiterToken() : (options.token ?? null);
  let res = await send(path, options, token);

  if (res.status === 401 && usesRecruiterAuth && token) {
    const fresh = await tryRefresh();
    if (!fresh) {
      localStorage.removeItem("access_token");
      localStorage.removeItem("refresh_token");
      // Plain module (not a component), so router.push is unavailable; a full reload also clears state.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/login");
      throw new ApiError(401, "Session expired");
    }
    res = await send(path, options, fresh);
  }
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  return res;
}

// Candidate session tokens live in sessionStorage, scoped to one tab and one candidate.
export const candidateSession = {
  save(candidateId: string, token: string) {
    sessionStorage.setItem(`cand_token:${candidateId}`, token);
  },
  get(candidateId: string): string | null {
    return typeof window !== "undefined" ? sessionStorage.getItem(`cand_token:${candidateId}`) : null;
  },
};

export interface Question {
  question: string;
  competency: string;
  difficulty: number;
  expected_concepts: string[];
  evaluation_rubric: string;
  allowed_followups: string[];
  max_time_seconds: number;
  weight?: number;
  expected_answer?: string;
}

export type BlueprintStatus = "draft" | "approved" | "active" | "completed";
export type Stage = "needs_review" | "reviewed" | "invited" | "scheduled" | "in_progress" | "completed" | "evaluated"
  | "advanced" | "hold" | "rejected";
export const STAGES: { value: Stage; label: string }[] = [
  { value: "needs_review", label: "Needs review" }, { value: "reviewed", label: "Reviewed" },
  { value: "invited", label: "Invited" }, { value: "scheduled", label: "Scheduled" },
  { value: "in_progress", label: "In progress" }, { value: "completed", label: "Completed" },
  { value: "evaluated", label: "Evaluated" }, { value: "advanced", label: "Advanced" },
  { value: "hold", label: "On hold" }, { value: "rejected", label: "Rejected" },
];

export interface JobFields {
  description?: string | null;
  seniority?: string | null;
  required_skills?: string[];
  optional_skills?: string[];
  min_years_experience?: number | null;
  difficulty?: "easy" | "medium" | "hard";
  assessment_expectations?: string | null;
}

export interface FieldTrace { value: unknown; confidence: "high" | "medium" | "low" | "missing"; source: string | null }
export interface ResumeProfile {
  fields?: Record<string, FieldTrace>;
  skills?: Array<FieldTrace & { value: string }>;
  experience?: Array<Record<string, unknown>>;
  education?: Array<Record<string, unknown>>;
  projects?: Array<{ name: string; description: string; technologies: string[]; contribution: string; source: string | null; confidence: string }>;
  achievements?: string[];
  flags?: string[];
  ai_parsed?: boolean;
}
export interface UploadItem {
  id: string; filename: string; file_type: string; status: "queued" | "processing" | "parsed" | "duplicate" | "failed";
  attempts: number; error: string | null; ocr_used: boolean; ai_parsed: boolean | null; candidate_id: string | null;
  retryable: boolean;
}
export interface BatchProgress {
  id: string; name: string; total: number; done: number; finished: boolean;
  counts: Record<string, number>; uploads: UploadItem[];
}
export interface EmailRecord {
  id: string; kind: string; to: string; status: "queued" | "sending" | "accepted" | "captured" | "failed";
  attempts: number; error: string | null; backend: string | null; created_at: string | null; sent_at: string | null;
}
export interface InviteResult {
  candidate_id: string; invite_link: string; expires_at: string; stage: Stage; email_id: string | null;
  email_status: string | null;
}

export interface Interview extends JobFields {
  id: string;
  title: string;
  role: string;
  company: string;
  status: string;
  criteria: string[];
  question_bank: Question[];
  competency_weights: Record<string, number>;
  time_budget_minutes: number;
  candidate_count: number;
  completed_count: number;
  created_at: string;
  blueprint_status: BlueprintStatus;
  blueprint_has_draft_changes: boolean;
  current_blueprint_version: number | null;
  competency_descriptions: Record<string, string>;
  required_coverage: number;
  blueprint_approved_at: string | null;
  proctoring_mode: "strict" | "standard" | "off";
  max_uses: number;
  uses_count: number;
  share_link?: string | null;
}

export interface Candidate {
  id: string;
  name: string;
  email: string | null;
  status: string;
  batch_id: string | null;
  profile_verified_at: string | null;
  proctoring_accommodation: boolean;
  accommodation_notes: string | null;
  resume_skills: string[] | null;
  started_at: string | null;
  completed_at: string | null;
  invite_expires_at?: string | null;
  erased_at?: string | null;
  stage: Stage;
  invited_at?: string | null;
  scheduled_for?: string | null;
  blueprint_version_id?: string | null;
  resume_profile?: ResumeProfile;
}

export interface Evidence {
  competency: string;
  weight: number;
  score: number | null;
  status: "assessed" | "not_assessed" | "attempted_unscored";
  attempts?: number | null;
  evidence_quotes: string[];
  evidence_sources?: Array<{ quote: string; message_id: string | null; sequence_number: number | null; question: string | null }>;
  rubric_criteria?: string[];
  expected_elements: string[];
  missing_concepts: string[];
  explanation: string | null;
  confidence: string;
}

export interface AssessmentOverride {
  id: string; competency: string | null; ai_score: number | null; ai_status: string | null; override_score: number | null;
  ai_recommendation: string | null; override_recommendation: string | null; reason: string; created_at: string;
}

export interface AdjustedView {
  has_overrides: boolean;
  competencies: Record<string, { score: number | null; status: string; overridden: boolean; reason: string | null; ai_score: number | null; ai_status: string }>;
  overall_score: number | null;
  coverage: number;
  computed_recommendation: string;
  recommendation: string | null;
  recommendation_reason: string | null;
}

export interface TimelineEvent { at: string | null; kind: "proctoring" | "state"; type: string; details: string | null }

export interface Evaluation {
  id: string;
  overall_recommendation: string;
  overall_score: number | null;
  coverage: number | null;
  summary: string | null;
  model_provider: string;
  model_name: string;
  rubric_version: string;
  prompt_version: string | null;
  version: number;
  evidence: Evidence[];
  created_at: string;
  blueprint_version_id?: string | null;
  flags?: string[];
  assessment_complete?: boolean;
  overrides?: AssessmentOverride[];
  adjusted?: AdjustedView | null;
}

export interface ProctoringPolicy {
  mode: "strict" | "standard" | "off";
  accommodated: boolean;
  required: Array<"camera" | "screen">;
  pauses_on_signal_loss: boolean;
  monitored: string[];
  blocks_copy_paste_in_page: boolean;
  transmitted: string[];
  recorded?: string[];
  records_camera?: boolean;
  not_recorded: string[];
  cannot_detect: string[];
}

export interface CandidateEntry {
  candidate_id: string;
  session_token: string;
  candidate_name: string;
  title: string;
  role: string;
  company: string;
  time_budget_minutes: number;
  proctoring_mode: "strict" | "standard" | "off";
  proctoring_accommodation?: boolean;
  proctoring_policy?: ProctoringPolicy;
}

export interface PublicInterview {
  id: string;
  title: string;
  role: string;
  company: string;
  time_budget_minutes: number;
  proctoring_mode: "strict" | "standard" | "off";
}

export interface RecordingSegment {
  kind: "session" | "screen";
  segment: string;
  mime: string;
  chunks: number;
  bytes: number;
  started_at: string;
  ended_at: string;
  complete: boolean;
}

export interface DashboardPerson {
  id: string;
  name: string;
  interview_id: string;
  interview_title: string;
  stage: Stage;
  started_at: string | null;
  completed_at: string | null;
  recommendation: string | null;
  score: number | null;
  coverage: number | null;
}

export interface DashboardSummary {
  stages: Partial<Record<Stage, number>>;
  completed_last_7_days: number;
  awaiting_decision: DashboardPerson[];
  awaiting_decision_total: number;
  live_now: DashboardPerson[];
  per_interview: Record<string, { stages: Partial<Record<Stage, number>>; recommendations: Record<string, number>; avg_score: number | null }>;
}

export const api = {
  dashboard: () => request<DashboardSummary>("/api/dashboard"),
  listRecordings: (candidateId: string) => request<RecordingSegment[]>(`/api/candidates/${candidateId}/recordings`),
  fetchRecording: async (candidateId: string, kind: string, segment: string): Promise<Blob> =>
    (await authedFetch(`/api/candidates/${candidateId}/recordings/${kind}/${segment}`)).blob(),
  uploadRecordingChunk: async (candidateId: string, token: string, kind: string, segment: number, seq: number,
                               blob: Blob, mime: string): Promise<void> => {
    const res = await fetch(`${API_URL}/api/candidates/${candidateId}/recordings/${kind}/${segment}/${seq}`, {
      method: "POST", body: blob, headers: { Authorization: `Bearer ${token}`, "Content-Type": mime },
    });
    if (!res.ok) throw new ApiError(res.status, `Recording upload failed (${res.status})`);
  },
  register: (data: { email: string; name: string; password: string; organization_name?: string }) =>
    request<{ access_token: string; refresh_token: string }>("/api/auth/register", { method: "POST", body: data, token: null }),
  login: (data: { email: string; password: string }) =>
    request<{ access_token: string; refresh_token: string }>("/api/auth/login", { method: "POST", body: data, token: null }),
  me: () => request<{ id: string; email: string; name: string; org_id: string; role: string }>("/api/auth/me"),

  createInterview: (data: JobFields & {
    title: string; role: string; company?: string; criteria?: string[]; time_budget_minutes?: number;
    competency_weights?: { competency: string; weight: number }[]; proctoring_mode?: string;
  }) => request<Interview>("/api/interviews", { method: "POST", body: data }),
  listInterviews: () => request<Interview[]>("/api/interviews"),
  getInterview: (id: string) => request<Interview>(`/api/interviews/${id}`),
  updateInterview: (id: string, data: Partial<JobFields & {
    title: string; role: string; company: string;
    question_bank: Question[]; competency_weights: { competency: string; weight: number }[];
    competency_descriptions: Record<string, string>; required_coverage: number;
    proctoring_mode: string; time_budget_minutes: number;
  }>) => request<Interview>(`/api/interviews/${id}`, { method: "PATCH", body: data }),
  validateBlueprint: (id: string) => request<{ valid: boolean; errors: string[] }>(`/api/interviews/${id}/blueprint/validation`),
  generateBlueprint: (id: string) => request<Interview>(`/api/interviews/${id}/blueprint/generate`, { method: "POST" }),
  approveBlueprint: (id: string) => request<Interview>(`/api/interviews/${id}/blueprint/approve`, { method: "POST" }),
  blueprintPreview: (id: string) => request<{
    questions: Array<{ index: number; question: string; competency: string; difficulty: number; max_time_seconds: number; weight: number }>;
    competencies: Record<string, { weight: number; description: string; questions: number; seconds: number }>;
    estimated_minutes: number; time_budget_minutes: number; required_coverage: number;
    max_followups_per_question: number; warnings: string[]; errors: string[];
  }>(`/api/interviews/${id}/blueprint/preview`),
  blueprintVersions: (id: string) => request<Array<{
    id: string; version: number; rubric_version: string; approved_at: string | null; questions: number;
    candidates: number; current: boolean;
  }>>(`/api/interviews/${id}/blueprint/versions`),
  completeAssessment: (id: string) => request<Interview>(`/api/interviews/${id}/blueprint/complete`, { method: "POST" }),
  regenerateLink: (id: string) => request<{ share_link: string }>(`/api/interviews/${id}/regenerate-link`, { method: "POST" }),

  listCandidates: (interviewId: string, batchId?: string) =>
    request<Candidate[]>(`/api/interviews/${interviewId}/candidates${batchId ? `?batch_id=${batchId}` : ""}`),
  searchCandidates: (interviewId: string, f: { batchId?: string; stage?: string; q?: string; limit?: number; offset?: number }) => {
    const p = new URLSearchParams();
    if (f.batchId) p.set("batch_id", f.batchId);
    if (f.stage) p.set("stage", f.stage);
    if (f.q) p.set("q", f.q);
    p.set("limit", String(f.limit ?? 25));
    p.set("offset", String(f.offset ?? 0));
    return requestPage<Candidate>(`/api/interviews/${interviewId}/candidates?${p}`);
  },
  batchProgress: (batchId: string) => request<BatchProgress>(`/api/batches/${batchId}`),
  retryUpload: (uploadId: string) => request<UploadItem>(`/api/resume-uploads/${uploadId}/retry`, { method: "POST" }),
  resumePreview: (candidateId: string) => request<{
    text: string | null; profile: ResumeProfile; verified: boolean;
    file: { filename: string; file_type: string; ocr_used: boolean } | null;
  }>(`/api/candidates/${candidateId}/resume`),
  inviteCandidate: (candidateId: string, data: { send_email?: boolean; scheduled_for?: string | null; reminder?: boolean }) =>
    request<InviteResult>(`/api/candidates/${candidateId}/invitations`, { method: "POST", body: data }),
  bulkInvite: (interviewId: string, candidateIds: string[], scheduledFor?: string | null) =>
    request<{ queued: number; skipped: number; results: Array<{ candidate_id: string; name?: string; status: string; reason?: string }> }>(
      `/api/interviews/${interviewId}/invitations`, { method: "POST", body: { candidate_ids: candidateIds, scheduled_for: scheduledFor || null } }),
  candidateEmails: (candidateId: string) => request<EmailRecord[]>(`/api/candidates/${candidateId}/emails`),
  listBatches: (interviewId: string) =>
    request<Array<{ id: string; name: string; source: string; created_at: string; candidate_count: number }>>(
      `/api/interviews/${interviewId}/batches`),
  updateCandidate: (id: string, data: Partial<{
    name: string; email: string; resume_skills: string[]; verified: boolean;
    proctoring_accommodation: boolean; accommodation_notes: string;
  }>) => request<Candidate>(`/api/candidates/${id}`, { method: "PATCH", body: data }),
  regenerateInvite: (id: string) =>
    request<{ invite_link: string; expires_at: string }>(`/api/candidates/${id}/invite`, { method: "POST" }),
  eraseCandidateData: (id: string, reason: string) =>
    request<{ status: string; erased_at: string }>(`/api/candidates/${id}/personal-data`, { method: "DELETE", body: { reason } }),
  addCandidateManually: (interviewId: string, data: { name: string; email?: string }) =>
    request<{ candidate_id: string; name: string; email: string; invite_link: string }>(
      `/api/interviews/${interviewId}/candidates/add`, { method: "POST", body: data }),
  bulkUploadResumes: (interviewId: string, files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return request<{
      batch_id: string; uploaded: number;
      results: Array<{ filename: string; status: "queued" | "error"; error?: string; upload_id?: string; file_type?: string }>;
    }>(`/api/interviews/${interviewId}/candidates/bulk`, { method: "POST", body: form });
  },

  getTranscript: (candidateId: string) =>
    request<Array<{ role: string; content: string; kind: string | null; competency: string | null; timestamp: string }>>(
      `/api/candidates/${candidateId}/transcript`),
  getViolations: (candidateId: string) =>
    request<Array<{ id: string; type: string; details: string | null; timestamp: string | null }>>(
      `/api/candidates/${candidateId}/violations`),
  getEvaluation: (candidateId: string) => request<Evaluation>(`/api/candidates/${candidateId}/evaluation`),
  getCandidate: (candidateId: string) => request<Candidate>(`/api/candidates/${candidateId}`),
  getTimeline: (candidateId: string) =>
    request<{ events: TimelineEvent[]; state_log_truncated: boolean; policy?: ProctoringPolicy; paused_seconds?: number }>(
      `/api/candidates/${candidateId}/timeline`),
  overrideAssessment: (evaluationId: string, data: { competency?: string; score?: number; recommendation?: string; reason: string }) =>
    request<Evaluation>(`/api/evaluations/${evaluationId}/overrides`, { method: "POST", body: data }),
  requestEvaluation: (candidateId: string) => request<{ status: string }>(`/api/candidates/${candidateId}/evaluate`, { method: "POST" }),
  getComparison: (interviewId: string) =>
    request<{
      competencies: Record<string, number | null>;
      rubric_version: string | null;
      blueprint_version?: number | null;
      warnings: Array<{ code: string; message: string; versions?: string[] }>;
      candidates: Array<{
        candidate_id: string; name: string; evaluation_id: string; overall_score: number | null; coverage: number | null;
        recommendation: string | null; decision: string | null; rubric_version: string | null; current_rubric: boolean;
        assessment_complete?: boolean; blueprint_version?: number | null; flags?: string[];
        adjusted_overall_score?: number | null; recruiter_recommendation?: string | null;
        strengths?: string[]; missing_evidence?: string[];
        scores: Record<string, {
          score: number | null; status: string; confidence: string; verified_quotes?: number; attempts?: number | null;
          missing_concepts?: string[]; adjusted_score?: number | null;
        }>;
      }>;
    }>(`/api/interviews/${interviewId}/comparison`),
  addReview: (evaluationId: string, data: { decision?: string; override_recommendation?: string; feedback: string }) =>
    request<{ id: string }>(`/api/evaluations/${evaluationId}/review`, { method: "POST", body: data }),
  listReviews: (evaluationId: string) =>
    request<Array<{ id: string; decision: string | null; feedback: string; override_recommendation: string | null; created_at: string }>>(
      `/api/evaluations/${evaluationId}/reviews`),

  // Candidate-facing
  getInterviewByToken: (token: string) => request<PublicInterview>(`/api/interviews/by-token/${token}`, { token: null }),
  registerViaShareLink: (token: string, data: { name: string; email?: string }) =>
    request<CandidateEntry>(`/api/interviews/by-token/${token}/candidates`, { method: "POST", body: data, token: null }),
  getInvite: (inviteToken: string) =>
    request<PublicInterview & { candidate_name: string; candidate_email: string; has_resume: boolean; resuming: boolean }>(
      `/api/candidates/by-invite/${inviteToken}`, { token: null }),
  startInviteSession: (inviteToken: string) =>
    request<CandidateEntry>(`/api/candidates/by-invite/${inviteToken}/session`, { method: "POST", token: null }),
  giveConsent: (candidateId: string, token: string) =>
    request<{ status: string }>(`/api/candidates/${candidateId}/consent`, { method: "POST", token }),
  logViolation: (candidateId: string, token: string, type: string, details?: string) =>
    request<{ status: string }>(`/api/candidates/${candidateId}/violations`, { method: "POST", body: { type, details }, token }),
  getOwnConversation: (candidateId: string, token: string) =>
    request<{ state: string; paused_reason: string | null; messages: Array<{ role: string; content: string; kind: string | null }> }>(
      `/api/candidates/${candidateId}/conversation`, { token }),
};

export function getWsUrl(candidateId: string): string {
  return `${API_URL.replace(/^http/, "ws")}/ws/interview/${candidateId}`;
}
