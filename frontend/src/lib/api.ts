const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const token = typeof window !== "undefined" ? localStorage.getItem("access_token") : null;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...options.headers,
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${API_URL}${path}`, {
    method: options.method || "GET",
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });

  if (res.status === 401 && token) {
    const refreshToken = localStorage.getItem("refresh_token");
    if (refreshToken) {
      try {
        const refreshRes = await fetch(`${API_URL}/api/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: refreshToken }),
        });
        if (refreshRes.ok) {
          const data = await refreshRes.json();
          localStorage.setItem("access_token", data.access_token);
          localStorage.setItem("refresh_token", data.refresh_token);
          headers["Authorization"] = `Bearer ${data.access_token}`;
          const retryRes = await fetch(`${API_URL}${path}`, {
            method: options.method || "GET",
            headers,
            body: options.body ? JSON.stringify(options.body) : undefined,
          });
          if (!retryRes.ok) throw new Error(await retryRes.text());
          return retryRes.json();
        }
      } catch {
        localStorage.removeItem("access_token");
        localStorage.removeItem("refresh_token");
        window.location.href = "/login";
      }
    }
  }

  if (!res.ok) {
    const error = await res.text();
    throw new Error(error);
  }
  return res.json();
}

export const api = {
  register: (data: { email: string; name: string; password: string; organization_name?: string; role?: string }) =>
    request<{ access_token: string; refresh_token: string }>(
      `/api/auth/register`,
      { method: "POST", body: data }
    ),

  login: (data: { email: string; password: string }) =>
    request<{ access_token: string; refresh_token: string }>("/api/auth/login", { method: "POST", body: data }),

  me: () => request<{ id: string; email: string; name: string; org_id: string; role: string }>("/api/auth/me"),

  createInterview: (data: {
    title: string; role: string; company?: string; criteria?: string[];
    time_budget_minutes?: number; question_bank?: unknown[]; competency_weights?: unknown[];
  }) => request<{ id: string; share_link: string }>("/api/interviews", { method: "POST", body: data }),

  listInterviews: () => request<Array<{
    id: string; title: string; role: string; company: string; status: string;
    candidate_count: number; completed_count: number; created_at: string;
    time_budget_minutes: number; competency_weights: Record<string, number>;
  }>>("/api/interviews"),

  getInterview: (id: string) => request<{
    id: string; title: string; role: string; company: string; status: string;
    criteria: string[]; question_bank: unknown[]; competency_weights: Record<string, number>;
    time_budget_minutes: number; candidate_count: number; completed_count: number; created_at: string;
  }>(`/api/interviews/${id}`),

  getInterviewByToken: (token: string) =>
    request<{ id: string; title: string; role: string; company: string; time_budget_minutes: number }>(
      `/api/interviews/by-token/${token}`
    ),

  listCandidates: (interviewId: string) =>
    request<Array<{
      id: string; name: string; email: string; status: string;
      started_at: string | null; completed_at: string | null;
    }>>(`/api/interviews/${interviewId}/candidates`),

  registerCandidate: (interviewId: string, data: { name: string; email?: string }) =>
    request<{ id: string; access_token: string }>(`/api/interviews/${interviewId}/candidates`, { method: "POST", body: data }),

  giveConsent: (candidateId: string) =>
    request(`/api/candidates/${candidateId}/consent`, { method: "POST" }),

  getConversation: (candidateId: string) =>
    request<{
      id: string; state: string; messages: Array<{ role: string; content: string; sequence_number: number; timestamp: string }>;
    }>(`/api/candidates/${candidateId}/conversation`),

  getEvaluation: (candidateId: string) =>
    request<{
      id: string; overall_recommendation: string; overall_score: number;
      model_provider: string; model_name: string; rubric_version: string; version: number;
      evidence: Array<{
        competency: string; weight: number; score: number;
        evidence_quotes: string[]; expected_elements: string[];
        missing_concepts: string[]; explanation: string; confidence: string;
      }>;
      created_at: string;
    }>(`/api/candidates/${candidateId}/evaluation`),

  listEvaluations: (interviewId: string) =>
    request<Array<{
      id: string; candidate_id: string; overall_recommendation: string; overall_score: number;
      evidence: Array<{ competency: string; score: number; confidence: string }>;
      created_at: string;
    }>>(`/api/interviews/${interviewId}/evaluations`),

  addReview: (evaluationId: string, data: { override_recommendation?: string; feedback: string }) =>
    request(`/api/evaluations/${evaluationId}/review`, { method: "POST", body: data }),

  regenerateLink: (interviewId: string) =>
    request<{ share_link: string }>(`/api/interviews/${interviewId}/regenerate-link`, { method: "POST" }),

  getViolations: (candidateId: string) =>
    request<Array<{ id: string; type: string; details: string | null; timestamp: string | null }>>(
      `/api/candidates/${candidateId}/violations`
    ),

  getCandidateByInvite: (inviteToken: string) =>
    request<{
      candidate_id: string; candidate_name: string; candidate_email: string;
      interview_id: string; title: string; role: string; company: string;
      time_budget_minutes: number; has_resume: boolean;
    }>(`/api/candidates/by-invite/${inviteToken}`),

  bulkUploadResumes: async (interviewId: string, files: File[]) => {
    const token = typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
    const formData = new FormData();
    files.forEach((f) => formData.append("files", f));
    const res = await fetch(`${API_URL}/api/interviews/${interviewId}/candidates/bulk`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json() as Promise<{
      uploaded: number;
      results: Array<{
        filename: string; status: string; error?: string;
        candidate_id?: string; name?: string; email?: string;
        skills?: string[]; experience_years?: number; invite_link?: string;
      }>;
    }>;
  },

  addCandidateManually: (interviewId: string, data: { name: string; email?: string }) =>
    request<{ candidate_id: string; name: string; email: string; invite_link: string }>(
      `/api/interviews/${interviewId}/candidates/add`,
      { method: "POST", body: data }
    ),
};

export function getWsUrl(candidateId: string): string {
  const base = API_URL.replace("http", "ws");
  return `${base}/ws/interview/${candidateId}`;
}
