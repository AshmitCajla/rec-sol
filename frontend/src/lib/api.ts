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

// Recruiter auth. The access token lives only in memory (never localStorage), so an XSS payload cannot read a
// long-lived credential from storage. The refresh token is an httpOnly cookie set by the API on /api/auth; it is
// exchanged for a new access token on page load and after a 401. The X-Requested-With header is required by the
// API for cookie refresh, which a cross-site form post cannot set.
let accessToken: string | null = null;
let refreshing: Promise<string | null> | null = null;
const AUTH_HEADERS = { "X-Requested-With": "rec-sol" };
// Same-origin in the browser (see next.config.ts): the refresh cookie is first-party, so Safari keeps the session.
const AUTH_BASE = typeof window === "undefined" ? API_URL : "";

export const auth = {
  set(token: string | null) {
    accessToken = token;
  },
  get(): string | null {
    return accessToken;
  },
  /** Restore a session from the refresh cookie. Resolves to null when not signed in. */
  ensure(): Promise<string | null> {
    if (accessToken) return Promise.resolve(accessToken);
    return tryRefresh();
  },
  async logout(everywhere = false): Promise<void> {
    try {
      if (everywhere && accessToken) {
        await fetch(`${AUTH_BASE}/api/auth/logout-all`, {
          method: "POST", credentials: "include", headers: { Authorization: `Bearer ${accessToken}`, ...AUTH_HEADERS },
        });
      } else {
        await fetch(`${AUTH_BASE}/api/auth/logout`, { method: "POST", credentials: "include", headers: AUTH_HEADERS });
      }
    } finally {
      accessToken = null;
    }
  },
};

async function errorMessage(res: Response): Promise<string> {
  const text = await res.text();
  try {
    const detail = JSON.parse(text).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d: { msg?: string }) => d.msg ?? "Invalid value").join("; ");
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
  return fetch(`${path.startsWith("/api/auth/") ? AUTH_BASE : API_URL}${path}`, {
    method: options.method || "GET",
    headers,
    // Auth endpoints set or read the refresh cookie; everything else is bearer-only.
    credentials: path.startsWith("/api/auth/") ? "include" : "omit",
    body: options.body instanceof FormData ? options.body : options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
}

function tryRefresh(): Promise<string | null> {
  // One refresh at a time: parallel 401s share it.
  refreshing ??= (async () => {
    try {
      const res = await fetch(`${AUTH_BASE}/api/auth/refresh`, { method: "POST", credentials: "include", headers: AUTH_HEADERS });
      if (!res.ok) return null;
      const data = await res.json();
      accessToken = data.access_token;
      return accessToken;
    } catch {
      return null;
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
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
  let token = usesRecruiterAuth ? accessToken : (options.token ?? null);
  if (usesRecruiterAuth && !token) token = await tryRefresh();
  let res = await send(path, options, token);

  if (res.status === 401 && usesRecruiterAuth) {
    const fresh = await tryRefresh();
    if (!fresh) {
      accessToken = null;
      if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
        // Plain module (not a component), so router.push is unavailable; a full reload also clears state.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname)}`);
      }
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
  | "advanced" | "hold" | "rejected" | "withdrawn";
export const STAGES: { value: Stage; label: string }[] = [
  { value: "needs_review", label: "Needs review" }, { value: "reviewed", label: "Reviewed" },
  { value: "invited", label: "Invited" }, { value: "scheduled", label: "Scheduled" },
  { value: "in_progress", label: "In progress" }, { value: "completed", label: "Completed" },
  { value: "evaluated", label: "Evaluated" }, { value: "advanced", label: "Advanced" },
  { value: "hold", label: "On hold" }, { value: "rejected", label: "Rejected" },
  { value: "withdrawn", label: "Withdrawn" },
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

export interface InterviewTemplate {
  id: string; name: string; description: string | null; version: number; role: string | null; seniority: string | null;
  time_budget_minutes: number | null; question_mode: string | null; language: string | null; questions: number;
  competencies: string[]; payload: Record<string, unknown>; source_interview_id: string | null;
  created_at: string | null; updated_at: string | null;
}

export interface ReminderRules {
  enabled: boolean; first_after_hours: number; every_hours: number; max_reminders: number;
  deadline_hours_before: number | null; include_started: boolean;
}

export interface CampaignSettings {
  department?: string | null; location?: string | null; language?: string; invite_expiry_days?: number | null;
  reminder_rules?: Partial<ReminderRules>; expires_at?: string | null;
}

export interface Interview extends JobFields, CampaignSettings {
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
  consent_disclosure?: ConsentDisclosure;
  consent_given?: boolean;
}

export interface PublicInterview {
  id: string;
  title: string;
  role: string;
  company: string;
  time_budget_minutes: number;
  proctoring_mode: "strict" | "standard" | "off";
}

export interface CampaignReport {
  interview: { id: string; title: string; role: string };
  generated_at: string;
  totals: { candidates: number; invited: number; started: number; completed: number; in_progress: number; pending: number;
    expired: number; withdrawn: number; evaluations_pending: number; shortlisted: number; on_hold: number; rejected: number;
    needs_review: number };
  rates: { invite_to_start: number | null; completion: number | null };
  invitation_emails: { queued: number; accepted_by_mail_server: number; captured_not_sent: number; failed: number };
  average_duration_minutes: number | null;
  score_distribution: Array<{ range: string; count: number }>;
  recommendations: Record<string, number>;
  competencies: Array<{ competency: string; average: number | null; assessed: number; not_assessed: number }>;
  completions_by_day: Array<{ date: string; count: number }>;
  leaders: Array<{ candidate_id: string; name: string; score: number; recommendation: string | null; coverage: number | null }>;
}

export interface RecordingStorageStatus {
  backend: string; state: "durable" | "ephemeral" | "local_dev" | "disabled" | "error" | "key_mismatch";
  durable: boolean; recording_active: boolean; reachable: boolean; encrypted: boolean; detail: string;
  retention_days: number;
}

export type ImportField = "name" | "first_name" | "last_name" | "email" | "phone" | "experience" | "college" | "resume"
  | "location" | "current_company" | "linkedin";
export type ImportMapping = Partial<Record<ImportField, number | null>>;
export interface ImportPreview {
  headers: string[];
  fields: ImportField[];
  suggested_mapping: ImportMapping;
  mapping: ImportMapping;
  counts: { total: number; valid: number; warning: number; duplicate: number; invalid: number; importable: number };
  rows: Array<{ row: number; status: "valid" | "warning" | "duplicate" | "invalid"; issues: string[];
    values: { name: string; email: string; phone: string; experience: string; experience_years: number | null; college: string; resume: string } }>;
}

export interface RecordingSegment {
  id: string;
  kind: "session" | "screen";
  segment: string;
  mime: string;
  status: "recording" | "complete" | "partial" | "deleted";
  chunks: number;
  bytes: number;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number | null;
  retention_days: number;
  expires_at: string;
  deleted_at: string | null;
  deletion_reason: string | null;
  complete: boolean;
}

export interface ConsentDisclosure {
  policy_version: string;
  ai_interviewer: boolean;
  recording_enabled: boolean;
  recorded_streams: string[];
  camera_used: boolean;
  screen_shared: boolean;
  microphone_transcribed: boolean;
  access: string;
  purpose: string;
  media_retention_days: number;
  transcript_retention_days: number;
  providers: Array<{ name: string; purpose: string }>;
  on_withdrawal: "delete" | "retain";
  on_consent_withdrawal: "delete";
  monitoring: boolean;
  accommodated: boolean;
  spoken_text: string;
  sha256: string;
}

export interface OrgInfo {
  id: string;
  name: string;
  recording: {
    retention_days: number; max_retention_days: number; deployment_max_days: number; live_segments: number;
    live_bytes: number; next_expiry: string | null; storage_backend: string; encrypted_at_rest: boolean;
    on_withdrawal: string;
    storage?: RecordingStorageStatus;
  };
  retention: { transcript_days: number; resume_days: number; proctoring_days: number };
  providers: Array<{ name: string; purpose: string }>;
  consent_policy_version: string;
}

export interface Member {
  id: string; email: string; name: string; role: "admin" | "recruiter"; is_active: boolean;
  last_login_at: string | null; created_at: string | null;
}
export interface TeamInvite {
  id: string; email: string; role: "admin" | "recruiter"; status: "pending" | "accepted" | "revoked" | "expired";
  expires_at: string; created_at: string | null; invite_link?: string;
}
export interface AuditEntry {
  id: string; action: string; target_type: string | null; target_id: string | null; actor: string | null;
  meta: Record<string, unknown>; at: string | null;
}

export interface OrgCandidate {
  id: string; name: string; email: string | null; interview_id: string; interview_title: string; stage: Stage;
  created_at: string | null; started_at: string | null; completed_at: string | null; scheduled_for: string | null;
  score: number | null; recommendation: string | null; coverage: number | null; termination_reason: string | null;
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
  active_jobs: number;
  total_candidates: number;
  withdrawn: number;
  endings: Record<string, number>;
  pending_evaluation: number;
  recommendations: Record<string, number>;
  competency_averages: Array<{ competency: string; avg_score: number; n: number }>;
  scheduled: Array<DashboardPerson & { scheduled_for: string }>;
  recent_activity: Array<{ action: string; target_type: string | null; target_id: string | null; at: string | null; by: string | null }>;
  stages: Partial<Record<Stage, number>>;
  completed_last_7_days: number;
  awaiting_decision: DashboardPerson[];
  awaiting_decision_total: number;
  live_now: DashboardPerson[];
  per_interview: Record<string, { stages: Partial<Record<Stage, number>>; recommendations: Record<string, number>; avg_score: number | null }>;
}

export const api = {
  dashboard: () => request<DashboardSummary>("/api/dashboard"),
  orgCandidates: (f: { q?: string; stage?: string; interviewId?: string; recommendation?: string; sort?: string;
                        order?: "asc" | "desc"; limit?: number; offset?: number }) => {
    const p = new URLSearchParams();
    if (f.q) p.set("q", f.q);
    if (f.stage) p.set("stage", f.stage);
    if (f.interviewId) p.set("interview_id", f.interviewId);
    if (f.recommendation) p.set("recommendation", f.recommendation);
    p.set("sort", f.sort ?? "created");
    p.set("order", f.order ?? "desc");
    p.set("limit", String(f.limit ?? 25));
    p.set("offset", String(f.offset ?? 0));
    return request<{ total: number; limit: number; offset: number; items: OrgCandidate[] }>(`/api/candidates?${p}`);
  },
  listRecordings: (candidateId: string) => request<RecordingSegment[]>(`/api/candidates/${candidateId}/recordings`),
  /** A short-lived signed URL for one segment. It is fetched by the <video> element directly; never stored. */
  recordingPlayback: async (candidateId: string, segmentId: string): Promise<{ url: string; expires_at: string; mime: string }> => {
    const r = await request<{ url: string; expires_at: string; mime: string }>(
      `/api/candidates/${candidateId}/recordings/${segmentId}/playback`, { method: "POST" });
    return { ...r, url: r.url.startsWith("http") ? r.url : `${API_URL}${r.url}` };
  },
  uploadRecordingChunk: async (candidateId: string, token: string, kind: string, segment: number, seq: number,
                               blob: Blob, mime: string, startedAt?: string): Promise<void> => {
    const headers: Record<string, string> = { Authorization: `Bearer ${token}`, "Content-Type": mime };
    if (startedAt) headers["X-Segment-Started-At"] = startedAt;
    const res = await fetch(`${API_URL}/api/candidates/${candidateId}/recordings/${kind}/${segment}/${seq}`, {
      method: "POST", body: blob, headers,
    });
    if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  },
  completeRecording: async (candidateId: string, token: string, kind: string, segment: number, finalSeq: number | null) => {
    const res = await fetch(`${API_URL}/api/candidates/${candidateId}/recordings/${kind}/${segment}/complete`, {
      method: "POST", body: JSON.stringify({ final_seq: finalSeq }),
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" }, keepalive: true,
    });
    if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
    return res.json() as Promise<{ status: string }>;
  },

  org: () => request<OrgInfo>("/api/org"),
  updateOrgSettings: (data: { name?: string; recording_retention_days?: number }) =>
    request<OrgInfo>("/api/org/settings", { method: "PATCH", body: data }),
  members: () => request<Member[]>("/api/org/members"),
  updateMember: (id: string, data: { role?: "admin" | "recruiter"; is_active?: boolean }) =>
    request<Member>(`/api/org/members/${id}`, { method: "PATCH", body: data }),
  teamInvites: () => request<TeamInvite[]>("/api/org/invitations"),
  inviteMember: (data: { email: string; role: "admin" | "recruiter" }) =>
    request<TeamInvite>("/api/org/invitations", { method: "POST", body: data }),
  revokeInvite: (id: string) => request<TeamInvite>(`/api/org/invitations/${id}`, { method: "DELETE" }),
  auditLog: (limit = 50, offset = 0) => request<AuditEntry[]>(`/api/org/audit?limit=${limit}&offset=${offset}`),
  teamInviteInfo: (token: string) =>
    request<{ organization: string; email: string; role: string }>(`/api/auth/team-invite/${token}`, { token: null }),
  acceptTeamInvite: (token: string, data: { name: string; password: string }) =>
    request<{ access_token: string }>(`/api/auth/team-invite/${token}/accept`, { method: "POST", body: data, token: null }),
  register: (data: { email: string; name: string; password: string; organization_name?: string }) =>
    request<{ access_token: string }>("/api/auth/register", { method: "POST", body: data, token: null }),
  login: (data: { email: string; password: string }) =>
    request<{ access_token: string }>("/api/auth/login", { method: "POST", body: data, token: null }),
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
    proctoring_mode: string; time_budget_minutes: number; status: string;
  } & CampaignSettings>) => request<Interview>(`/api/interviews/${id}`, { method: "PATCH", body: data }),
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
  bulkInvite: (interviewId: string, candidateIds: string[], scheduledFor?: string | null, reminder = false) =>
    request<{ queued: number; skipped: number; results: Array<{ candidate_id: string; name?: string; status: string; reason?: string }> }>(
      `/api/interviews/${interviewId}/invitations`, { method: "POST", body: { candidate_ids: candidateIds, scheduled_for: scheduledFor || null, reminder } }),
  bulkDecision: (interviewId: string, candidateIds: string[], decision: "advance" | "hold" | "reject", feedback: string, confirm = false) =>
    request<{ updated: number; skipped: number; results: Array<{ candidate_id: string; name?: string; status: string; reason?: string; stage?: string }> }>(
      `/api/interviews/${interviewId}/decisions`, { method: "POST", body: { candidate_ids: candidateIds, decision, feedback, confirm } }),
  listTemplates: () => request<InterviewTemplate[]>("/api/templates"),
  createTemplate: (data: { name: string; description?: string; interview_id?: string; payload?: Record<string, unknown> }) =>
    request<InterviewTemplate>("/api/templates", { method: "POST", body: data }),
  updateTemplate: (id: string, data: { name?: string; description?: string | null; interview_id?: string; payload?: Record<string, unknown> }) =>
    request<InterviewTemplate>(`/api/templates/${id}`, { method: "PATCH", body: data }),
  duplicateTemplate: (id: string) => request<InterviewTemplate>(`/api/templates/${id}/duplicate`, { method: "POST" }),
  archiveTemplate: (id: string) => request<{ status: string }>(`/api/templates/${id}`, { method: "DELETE" }),
  interviewFromTemplate: (id: string, data: { title: string; company?: string; role?: string; location?: string; expires_at?: string }) =>
    request<Interview>(`/api/templates/${id}/interviews`, { method: "POST", body: data }),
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
  campaignReport: (interviewId: string) => request<CampaignReport>(`/api/interviews/${interviewId}/report`),
  sendSummaryEmail: (interviewId: string) =>
    request<{ email_id: string; status: string; to: string }>(`/api/interviews/${interviewId}/report/email`, { method: "POST" }),
  summaryEmails: (interviewId: string) => request<Array<{ id: string; to: string; status: string; error: string | null;
    created_at: string | null; sent_at: string | null }>>(`/api/interviews/${interviewId}/report/emails`),
  previewImport: (interviewId: string, file: File, mapping?: ImportMapping) => {
    const form = new FormData();
    form.append("file", file);
    if (mapping) form.append("mapping", JSON.stringify(mapping));
    return request<ImportPreview>(`/api/interviews/${interviewId}/imports/preview`, { method: "POST", body: form });
  },
  commitImport: (interviewId: string, file: File, mapping: ImportMapping, includeWarnings: boolean) => {
    const form = new FormData();
    form.append("file", file);
    form.append("mapping", JSON.stringify(mapping));
    form.append("include_warnings", String(includeWarnings));
    return request<{
      batch_id: string; created: number; counts: ImportPreview["counts"];
      skipped: Array<{ row: number; name: string; status: string; reasons: string[] }>;
      candidates: Array<{ row: number; candidate_id: string; name: string }>;
    }>(`/api/interviews/${interviewId}/imports/commit`, { method: "POST", body: form });
  },
  exportCandidates: async (interviewId: string, ids?: string[]): Promise<{ blob: Blob; filename: string }> => {
    const res = await authedFetch(`/api/interviews/${interviewId}/candidates/export${ids?.length ? `?ids=${ids.join(",")}` : ""}`);
    const cd = res.headers.get("content-disposition") || "";
    return { blob: await res.blob(), filename: /filename="([^"]+)"/.exec(cd)?.[1] || "candidates.csv" };
  },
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
        strengths?: string[]; missing_evidence?: string[]; weaknesses?: string[];
        scores: Record<string, {
          score: number | null; status: string; confidence: string; verified_quotes?: number; attempts?: number | null;
          missing_concepts?: string[]; adjusted_score?: number | null; evidence_quote?: string | null;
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
  giveConsent: (candidateId: string, token: string, decision: "granted" | "declined" = "granted",
                method: "button" | "verbal" | "typed" = "button", utterance?: string) =>
    request<{ status: string; phase?: string }>(`/api/candidates/${candidateId}/consent`,
      { method: "POST", token, body: { decision, method, utterance } }),
  logViolation: (candidateId: string, token: string, type: string, details?: string) =>
    request<{ status: string }>(`/api/candidates/${candidateId}/violations`, { method: "POST", body: { type, details }, token }),
  getOwnConversation: (candidateId: string, token: string) =>
    request<{ state: string; phase: string; paused_reason: string | null; termination_reason: string | null;
      messages: Array<{ role: string; content: string; kind: string | null; at: string | null }> }>(
      `/api/candidates/${candidateId}/conversation`, { token }),
};

export function getWsUrl(candidateId: string): string {
  return `${API_URL.replace(/^http/, "ws")}/ws/interview/${candidateId}`;
}
