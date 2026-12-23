import axios from "axios";
import { getToken } from "./auth";

export const api = axios.create({
  // Production builds set VITE_API_URL (e.g. "/api" behind Caddy); local dev
  // falls back to the uvicorn dev server.
  baseURL: import.meta.env.VITE_API_URL ?? "http://localhost:8000/api",
});

// Attach the JWT (stored after Google sign-in) to every request.
api.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

export type RepoRole = "owner" | "learner";

export interface Repo {
  id: string;
  github_full_name: string;
  index_status: "pending" | "cloning" | "parsing" | "embedding" | "ready" | "failed";
  /** owner = connected it (mentor); learner = joined with an invite code. */
  role: RepoRole;
  default_branch: string;
}

/** Link to a file (optionally a line range) on GitHub, for source chips and key files. */
export function githubFileUrl(repo: Pick<Repo, "github_full_name" | "default_branch">, path: string, start?: number, end?: number): string {
  const lines = start ? `#L${start}${end && end !== start ? `-L${end}` : ""}` : "";
  return `https://github.com/${repo.github_full_name}/blob/${repo.default_branch || "main"}/${path}${lines}`;
}

/** Pulls FastAPI's `detail` message out of an axios error. */
export function errorDetail(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string" && detail ? detail : fallback;
}

export interface RepoStatus {
  id: string;
  index_status: Repo["index_status"];
  last_indexed_commit_sha: string | null;
}

export interface Source {
  file_path: string;
  start_line: number;
  end_line: number;
  symbol_name: string | null;
}

export interface AskResponse {
  answer: string;
  sources: Source[];
}

export interface ArchitectureNode {
  id: string;
  label: string;
  description: string;
  type: string;
}

export interface ArchitectureEdge {
  source: string;
  target: string;
  label: string;
}

export interface ArchitectureGraph {
  nodes: ArchitectureNode[];
  edges: ArchitectureEdge[];
}

export interface DriftItem {
  description: string;
  severity: "high" | "medium" | "low";
  file: string | null;
}

export interface PlanInfo {
  plan: "free" | "pro" | "team";
  queries_this_month: number;
}

export const PLAN_QUERY_LIMITS: Record<PlanInfo["plan"], number> = {
  free: 50,
  pro: 500,
  team: 2000,
};

/**
 * The browser navigates here (not an XHR): the backend sets a state cookie
 * and redirects to Google, and Google redirects back to the backend.
 */
export function googleLoginUrl(): string {
  return `${api.defaults.baseURL}/auth/google/login`;
}

export type UserRole = "student" | "developer" | "team_lead" | "maintainer" | "other";
export type ExperienceLevel = "beginner" | "intermediate" | "senior";
export type Goal = "learn_codebase" | "onboard_team" | "review_code" | "other";
export type TeamSize = "just_me" | "2-10" | "11-50" | "51-200" | "200+";

/** Answers from the first-sign-in onboarding form. */
export interface Profile {
  name: string;
  role: UserRole;
  experience_level: ExperienceLevel;
  languages: string[];
  goal: Goal;
  team_name: string | null;
  team_size: TeamSize;
}

export interface Me {
  id: string;
  email: string | null;
  name: string;
  avatar_url: string | null;
  plan: PlanInfo["plan"];
  role: UserRole | null;
  experience_level: ExperienceLevel | null;
  languages: string[];
  goal: Goal | null;
  team_name: string | null;
  team_size: TeamSize | null;
  /** False until the onboarding form at /welcome has been submitted. */
  profile_completed: boolean;
  /** Listed in the server's ADMIN_EMAILS: may open the AI health page. */
  is_admin: boolean;
}

export async function fetchMe(): Promise<Me> {
  const { data } = await api.get<Me>("/me");
  return data;
}

export async function saveProfile(profile: Profile): Promise<Me> {
  const { data } = await api.put<Me>("/me/profile", profile);
  return data;
}

export async function fetchRepos(): Promise<Repo[]> {
  const { data } = await api.get<Repo[]>("/repos");
  return data;
}

export async function connectRepo(githubFullName: string, githubUrl: string): Promise<Repo> {
  const { data } = await api.post<Repo>("/repos", {
    github_full_name: githubFullName,
    github_url: githubUrl,
  });
  return data;
}

export async function deleteRepo(repoId: string): Promise<void> {
  await api.delete(`/repos/${repoId}`);
}

export async function reindexRepo(repoId: string): Promise<Repo> {
  const { data } = await api.post<Repo>(`/repos/${repoId}/reindex`);
  return data;
}

export async function fetchRepoStatus(repoId: string): Promise<RepoStatus> {
  const { data } = await api.get<RepoStatus>(`/repos/${repoId}/status`);
  return data;
}

export async function fetchArchitecture(repoId: string): Promise<ArchitectureGraph> {
  const { data } = await api.get<ArchitectureGraph>(`/repos/${repoId}/architecture`);
  return data;
}

export async function fetchDrift(repoId: string): Promise<DriftItem[]> {
  const { data } = await api.get<{ drifts: DriftItem[] }>(`/repos/${repoId}/drift`);
  return data.drifts;
}

export type ThinkingLevel = "low" | "medium" | "high";

export interface Attachment {
  filename: string;
  mime_type: string;
  data: string; // base64-encoded file contents, no data: URL prefix
}

export interface HistoryTurn {
  question: string;
  answer: string;
}

export async function askQuestion(
  repoId: string,
  question: string,
  thinkingLevel?: ThinkingLevel,
  attachments?: Attachment[],
  history?: HistoryTurn[]
): Promise<AskResponse> {
  const { data } = await api.post<AskResponse>("/query/ask", {
    repo_id: repoId,
    question,
    thinking_level: thinkingLevel,
    attachments,
    history,
  });
  return data;
}

export async function fetchPlan(): Promise<PlanInfo> {
  const { data } = await api.get<PlanInfo>("/billing/plan");
  return data;
}

export interface CommunityPost {
  id: string;
  content: string;
  created_at: string;
  author_username: string;
  author_avatar_url: string | null;
}

export async function fetchCommunityPosts(repoId: string): Promise<CommunityPost[]> {
  const { data } = await api.get<CommunityPost[]>(`/community/${repoId}/posts`);
  return data;
}

export async function createCommunityPost(repoId: string, content: string): Promise<CommunityPost> {
  const { data } = await api.post<CommunityPost>(`/community/${repoId}/posts`, { content });
  return data;
}

export async function startCheckout(plan: "pro" | "team"): Promise<string> {
  const { data } = await api.post<{ checkout_url: string }>("/billing/checkout", { plan });
  return data.checkout_url;
}

// ---------- Onboarding (learning path, lessons, quizzes, team) ----------

export interface LessonSummary {
  id: string;
  title: string;
  summary: string;
  objectives: string[];
  key_files: string[];
  exercise: string;
  completed: boolean;
  quiz_score: number | null;
  quiz_total: number | null;
  /** False until the lesson's explanation and quiz have been written. */
  prepared: boolean;
}

export interface ModuleSummary {
  id: string;
  title: string;
  summary: string;
  lessons: LessonSummary[];
}

export interface LearningPathResponse {
  status: "ready" | "not_generated";
  role: RepoRole;
  repo_status: Repo["index_status"];
  notes: string | null;
  can_generate: boolean;
  path: {
    id: string;
    overview: string;
    generated_at: string | null;
    commit_sha: string | null;
    modules: ModuleSummary[];
  } | null;
  completed_count: number;
  lesson_count: number;
  prepared_count: number;
  /** True while lessons are still being written in the background. */
  preparing: boolean;
}

export interface LessonDetail {
  lesson: LessonSummary;
  module_title: string;
  explanation: string;
  key_points: string[];
  quiz: { question: string; options: string[] }[];
  sources: Source[];
}

export interface QuizResult {
  score: number;
  total: number;
  passed: boolean;
  best_score: number;
  completed: boolean;
  results: { correct: boolean; selected_index: number | null; answer_index: number; explanation: string }[];
}

export interface TeamMember {
  user_id: string;
  username: string;
  avatar_url: string | null;
  joined_at: string | null;
  completed_count: number;
  lesson_count: number;
  quiz_score: number;
  quiz_total: number;
  questions_asked: number;
  last_active: string | null;
}

export interface TeamInfo {
  invite_code: string | null;
  notes: string | null;
  repo_status: Repo["index_status"];
  has_path: boolean;
  lesson_count: number;
  members: TeamMember[];
  lesson_stats: { lesson_id: string; title: string; completed_count: number; attempts: number; average_score_pct: number | null }[];
  recent_questions: { username: string; question: string; created_at: string | null }[];
}

export async function fetchLearningPath(repoId: string): Promise<LearningPathResponse> {
  const { data } = await api.get<LearningPathResponse>(`/onboarding/${repoId}/path`);
  return data;
}

export async function generateLearningPath(repoId: string, force = false): Promise<LearningPathResponse> {
  const { data } = await api.post<LearningPathResponse>(`/onboarding/${repoId}/path/generate`, null, {
    params: force ? { force: true } : undefined,
  });
  return data;
}

export async function fetchLesson(repoId: string, lessonId: string): Promise<LessonDetail> {
  const { data } = await api.get<LessonDetail>(`/onboarding/${repoId}/lessons/${lessonId}`);
  return data;
}

export async function submitQuiz(repoId: string, lessonId: string, answers: (number | null)[]): Promise<QuizResult> {
  const { data } = await api.post<QuizResult>(`/onboarding/${repoId}/lessons/${lessonId}/quiz`, { answers });
  return data;
}

export async function setLessonComplete(repoId: string, lessonId: string, completed: boolean): Promise<LessonSummary> {
  const { data } = await api.post<LessonSummary>(`/onboarding/${repoId}/lessons/${lessonId}/progress`, { completed });
  return data;
}

export async function joinRepo(inviteCode: string): Promise<Repo> {
  const { data } = await api.post<Repo>("/onboarding/join", { invite_code: inviteCode });
  return data;
}

export async function leaveRepo(repoId: string): Promise<void> {
  await api.delete(`/onboarding/${repoId}/membership`);
}

export async function fetchTeam(repoId: string): Promise<TeamInfo> {
  const { data } = await api.get<TeamInfo>(`/onboarding/${repoId}/team`);
  return data;
}

export async function rotateInvite(repoId: string): Promise<string | null> {
  const { data } = await api.post<{ invite_code: string | null }>(`/onboarding/${repoId}/invite`);
  return data.invite_code;
}

export async function disableInvite(repoId: string): Promise<void> {
  await api.delete(`/onboarding/${repoId}/invite`);
}

export async function saveOnboardingNotes(repoId: string, notes: string): Promise<string | null> {
  const { data } = await api.put<{ notes: string | null }>(`/onboarding/${repoId}/notes`, { notes });
  return data.notes;
}

// ---------- AI health (MongoDB AI call log) ----------

export interface AiMetrics {
  calls: number;
  errors: number;
  /** 0..1 */
  error_rate: number;
  /** Median latency of successful calls; null when none succeeded. */
  p50_ms: number | null;
  /** 95th-percentile latency of successful calls. */
  p95_ms: number | null;
  tokens_in: number;
  tokens_out: number;
  /** Replies cut off by the token limit. */
  truncated: number;
}

export interface AiStats {
  /** False when the server has no MONGODB_URL: nothing is being logged. */
  enabled: boolean;
  days: number;
  bucket: "hour" | "day" | null;
  since: string | null;
  summary: AiMetrics | null;
  /** "chat" and "embedding" kept apart: their latencies differ by 10-100x. */
  by_kind: (AiMetrics & { kind: string })[];
  by_model: (AiMetrics & { model: string | null; kind: string | null })[];
  by_feature: (AiMetrics & { feature: string; kind: string | null })[];
  over_time: (AiMetrics & { start: string; by_kind: Record<string, AiMetrics> })[];
  error_types: { error_type: string; count: number }[];
  recent_errors: {
    at: string;
    kind: string | null;
    feature: string | null;
    model: string | null;
    error_type: string | null;
    error: string | null;
    latency_ms: number | null;
  }[];
}

export async function fetchAiStats(days: number): Promise<AiStats> {
  const { data } = await api.get<AiStats>("/ai-stats", { params: { days } });
  return data;
}
