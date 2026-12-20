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
  return res.json();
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
}

export interface Interview {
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
  blueprint_status: "draft" | "approved";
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
}

export interface Evidence {
  competency: string;
  weight: number;
  score: number | null;
  status: "assessed" | "not_assessed";
  evidence_quotes: string[];
  expected_elements: string[];
  missing_concepts: string[];
  explanation: string | null;
  confidence: string;
}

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
}

export interface PublicInterview {
  id: string;
  title: string;
  role: string;
  company: string;
  time_budget_minutes: number;
  proctoring_mode: "strict" | "standard" | "off";
}

export const api = {
  register: (data: { email: string; name: string; password: string; organization_name?: string }) =>
    request<{ access_token: string; refresh_token: string }>("/api/auth/register", { method: "POST", body: data, token: null }),
  login: (data: { email: string; password: string }) =>
    request<{ access_token: string; refresh_token: string }>("/api/auth/login", { method: "POST", body: data, token: null }),
  me: () => request<{ id: string; email: string; name: string; org_id: string; role: string }>("/api/auth/me"),

  createInterview: (data: {
    title: string; role: string; company?: string; criteria?: string[]; time_budget_minutes?: number;
    competency_weights?: { competency: string; weight: number }[]; proctoring_mode?: string;
  }) => request<Interview>("/api/interviews", { method: "POST", body: data }),
  listInterviews: () => request<Interview[]>("/api/interviews"),
  getInterview: (id: string) => request<Interview>(`/api/interviews/${id}`),
  updateInterview: (id: string, data: Partial<{
    question_bank: Question[]; competency_weights: { competency: string; weight: number }[];
    proctoring_mode: string; time_budget_minutes: number;
  }>) => request<Interview>(`/api/interviews/${id}`, { method: "PATCH", body: data }),
  validateBlueprint: (id: string) => request<{ valid: boolean; errors: string[] }>(`/api/interviews/${id}/blueprint/validation`),
  generateBlueprint: (id: string) => request<Interview>(`/api/interviews/${id}/blueprint/generate`, { method: "POST" }),
  approveBlueprint: (id: string) => request<Interview>(`/api/interviews/${id}/blueprint/approve`, { method: "POST" }),
  regenerateLink: (id: string) => request<{ share_link: string }>(`/api/interviews/${id}/regenerate-link`, { method: "POST" }),

  listCandidates: (interviewId: string, batchId?: string) =>
    request<Candidate[]>(`/api/interviews/${interviewId}/candidates${batchId ? `?batch_id=${batchId}` : ""}`),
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
      results: Array<{
        filename: string; status: "success" | "error" | "duplicate"; error?: string; candidate_id?: string;
        name?: string; email?: string; skills?: string[]; experience_years?: number; invite_link?: string;
        ai_parsed?: boolean;
      }>;
    }>(`/api/interviews/${interviewId}/candidates/bulk`, { method: "POST", body: form });
  },

  getTranscript: (candidateId: string) =>
    request<Array<{ role: string; content: string; kind: string | null; competency: string | null; timestamp: string }>>(
      `/api/candidates/${candidateId}/transcript`),
  getViolations: (candidateId: string) =>
    request<Array<{ id: string; type: string; details: string | null; timestamp: string | null }>>(
      `/api/candidates/${candidateId}/violations`),
  getEvaluation: (candidateId: string) => request<Evaluation>(`/api/candidates/${candidateId}/evaluation`),
  requestEvaluation: (candidateId: string) => request<{ status: string }>(`/api/candidates/${candidateId}/evaluate`, { method: "POST" }),
  getComparison: (interviewId: string) =>
    request<{
      competencies: Record<string, number>;
      rubric_version: string | null;
      warnings: Array<{ code: string; message: string; versions: string[] }>;
      candidates: Array<{
        candidate_id: string; name: string; evaluation_id: string; overall_score: number | null; coverage: number | null;
        recommendation: string | null; decision: string | null; rubric_version: string | null; current_rubric: boolean;
        scores: Record<string, { score: number | null; status: string; confidence: string }>;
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
