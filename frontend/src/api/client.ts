/**
 * Typed API client for the Agent Eye backend.
 *
 * Each function maps 1:1 to a FastAPI route in dashboard_api.py.
 * All responses are typed to match the Pydantic models (src/schemas.py).
 *
 * All /api/* requests include a per-instance auth token injected by the
 * server into window.__DASHBOARD_TOKEN__ at page load.
 */

import type {
  Session,
  SessionDetail,
  SessionPlan,
  SessionTurnsPage,
  SessionCounts,
  ProcessMap,
  FileFrequency,
  VersionInfo,
  ServerInfo,
  AutostartStatus,
  DashboardSettings,
  AgentTask,
  TaskSyncResult,
  ControlPlaneOverview,
  MemoryOverview,
  ObsidianOverview,
  SkillFeedbackOverview,
  AttentionOverview,
} from "../types";

/** Read the auth token injected by the server into the HTML page. */
function getToken(): string {
  return window.__DASHBOARD_TOKEN__ ?? "";
}

/** Append the auth token as a query parameter. */
function withToken(url: string): string {
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(getToken())}`;
}

let tokenRefresh: Promise<void> | null = null;

async function refreshDashboardToken(): Promise<void> {
  if (tokenRefresh) return tokenRefresh;
  tokenRefresh = (async () => {
    const response = await fetch("/");
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    const html = await response.text();
    const match = html.match(/window\.__DASHBOARD_TOKEN__\s*=\s*"([^"]+)"/);
    if (!match?.[1]) throw new Error("Dashboard token was not present");
    window.__DASHBOARD_TOKEN__ = match[1];
  })();
  try {
    await tokenRefresh;
  } finally {
    tokenRefresh = null;
  }
}

function fetchAuthenticated(url: string, init?: RequestInit): Promise<Response> {
  const target = withToken(url);
  return init === undefined ? fetch(target) : fetch(target, init);
}

async function request(url: string, init?: RequestInit): Promise<Response> {
  let response = await fetchAuthenticated(url, init);
  if (response.status === 401) {
    await refreshDashboardToken();
    response = await fetchAuthenticated(url, init);
  }
  return response;
}

/** Generic GET helper — throws on non-2xx responses. */
async function get<T>(url: string): Promise<T> {
  const resp = await request(url);
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json() as Promise<T>;
}

/** Generic POST helper — throws on non-2xx responses. */
async function post<T>(url: string): Promise<T> {
  const resp = await request(url, { method: "POST" });
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json() as Promise<T>;
}

/** Generic PUT+JSON helper — throws on non-2xx responses. */
async function put<T>(url: string, body: unknown): Promise<T> {
  const resp = await request(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json() as Promise<T>;
}

/** Generic POST+JSON helper — throws on non-2xx responses. */
async function postJson<T>(url: string, body: unknown): Promise<T> {
  const resp = await request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return resp.json() as Promise<T>;
}

// ── Task tracking ───────────────────────────────────────────────────────────

export function fetchTasks(): Promise<AgentTask[]> {
  return get<AgentTask[]>("/api/tasks");
}

export function fetchAttention(): Promise<AttentionOverview> {
  return get<AttentionOverview>("/api/attention");
}

export function syncTasks(): Promise<TaskSyncResult> {
  return post<TaskSyncResult>("/api/tasks/sync");
}

export function fetchControlPlane(): Promise<ControlPlaneOverview> {
  return get<ControlPlaneOverview>("/api/control-plane");
}

export function startCoach(): Promise<{
  started: boolean;
  status: string;
  url: string;
}> {
  return post("/api/coach/start");
}

export function fetchMemoryOverview(): Promise<MemoryOverview> {
  return get<MemoryOverview>("/api/memory-overview");
}

export function fetchObsidianOverview(): Promise<ObsidianOverview> {
  return get<ObsidianOverview>("/api/obsidian-overview");
}

export function fetchSkillFeedbackOverview(): Promise<SkillFeedbackOverview> {
  return get<SkillFeedbackOverview>("/api/skill-feedback-overview");
}

export function acknowledgeSkillFeedback(
  fingerprint: string,
): Promise<{ success: boolean; message: string }> {
  return post(
    `/api/skill-feedback/${encodeURIComponent(fingerprint)}/acknowledge`,
  );
}

export function confirmTask(id: string): Promise<AgentTask> {
  return post<AgentTask>(`/api/task/${encodeURIComponent(id)}/confirm`);
}

export function reopenTask(id: string): Promise<AgentTask> {
  return post<AgentTask>(`/api/task/${encodeURIComponent(id)}/reopen`);
}

export function splitTask(
  id: string,
  title: string,
): Promise<AgentTask> {
  return postJson<AgentTask>(`/api/task/${encodeURIComponent(id)}/split`, {
    title,
  });
}

export function mergeTasks(
  targetId: string,
  sourceId: string,
): Promise<AgentTask> {
  return postJson<AgentTask>("/api/task/merge", {
    target_id: targetId,
    source_id: sourceId,
  });
}

export async function evaluateAchievement(id: string): Promise<void> {
  const response = await request(`/api/task/${encodeURIComponent(id)}/achievement/evaluate`, {
    method: "POST",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.error ?? `Could not open Copilot (${response.status})`);
  }
}

export function requestAchievementReview(id: string): Promise<AgentTask> {
  return post<AgentTask>(
    `/api/task/${encodeURIComponent(id)}/achievement/request`,
  );
}

export function skipAchievement(id: string): Promise<AgentTask> {
  return post<AgentTask>(
    `/api/task/${encodeURIComponent(id)}/achievement/skip`,
  );
}

export function requestCoachPractice(id: string): Promise<AgentTask> {
  return post<AgentTask>(`/api/task/${encodeURIComponent(id)}/coach/request`);
}

export function skipCoachPractice(id: string): Promise<AgentTask> {
  return post<AgentTask>(`/api/task/${encodeURIComponent(id)}/coach/skip`);
}

// ── Session data ─────────────────────────────────────────────────────────────

/** Fetch all sessions with enriched metadata (groups, restart cmds, etc.). */
export function fetchSessions(
  options: { scope?: "all" | "dashboard" } = {},
): Promise<Session[]> {
  const query = options.scope ? `?scope=${options.scope}` : "";
  return get<Session[]>(`/api/sessions${query}`);
}

export function fetchSessionCounts(activeIds: string[]): Promise<SessionCounts> {
  const params = new URLSearchParams();
  params.set("active_ids", [...activeIds].sort().join(","));
  return get<SessionCounts>(`/api/session-counts?${params.toString()}`);
}

/** Fetch detailed info for a single session (checkpoints, turns, refs). */
export function fetchSessionDetail(id: string): Promise<SessionDetail> {
  return get<SessionDetail>(`/api/session/${id}`);
}

/** Fetch one bounded page of conversation turns for an on-demand recall view. */
export function fetchSessionTurns(
  id: string,
  options: { before?: number; limit?: number } = {},
): Promise<SessionTurnsPage> {
  const params = new URLSearchParams();
  if (options.before !== undefined) params.set("before", String(options.before));
  params.set("limit", String(options.limit ?? 10));
  return get<SessionTurnsPage>(
    `/api/session/${encodeURIComponent(id)}/turns?${params.toString()}`,
  );
}

/** Fetch the rendered plan metadata/content for a single session. */
export function fetchSessionPlan(id: string): Promise<SessionPlan> {
  return get<SessionPlan>(`/api/session/${id}/plan`);
}

/** Fetch files most frequently edited across recent sessions. */
export function fetchFiles(): Promise<FileFrequency[]> {
  return get<FileFrequency[]>("/api/files");
}

// ── Process tracking ─────────────────────────────────────────────────────────

/** Fetch currently-running Copilot processes, keyed by session ID. */
export function fetchProcesses(): Promise<ProcessMap> {
  return get<ProcessMap>("/api/processes");
}

/** Bring a session's terminal window to the foreground (Windows only). */
export function focusSession(
  id: string,
): Promise<{ success: boolean; message: string }> {
  return post(`/api/focus/${id}`);
}

/** Kill a running session's process. */
export function killSession(
  id: string,
): Promise<{ success: boolean; message: string }> {
  return post(`/api/kill/${encodeURIComponent(id)}`);
}

/** Hide a session from the dashboard list without deleting session files. */
export function dismissSession(
  id: string,
): Promise<{ success: boolean; message: string }> {
  return post(`/api/dismiss/${encodeURIComponent(id)}`);
}

// ── Remote sessions (cross-machine sync) ─────────────────────────────────────

/** Fetch active sessions from other machines via the sync folder. */
export function fetchRemoteSessions(): Promise<Session[]> {
  return get<Session[]>("/api/remote-sessions");
}

// ── Server management ────────────────────────────────────────────────────────

/** Check for a newer version on PyPI. */
export function fetchVersion(): Promise<VersionInfo> {
  return get<VersionInfo>("/api/version");
}

/** Get the dashboard server's PID and port. */
export function fetchServerInfo(): Promise<ServerInfo> {
  return get<ServerInfo>("/api/server-info");
}

/**
 * Trigger a self-update via pip. The server dies mid-response while
 * upgrading itself, so fetch errors are expected and swallowed.
 */
export async function triggerUpdate(): Promise<void> {
  try {
    await fetch(withToken("/api/update"), { method: "POST" });
  } catch {
    // Server dies mid-response during self-update — this is expected
  }
}

// ── Autostart ────────────────────────────────────────────────────────────────

/** Check whether autostart is supported and currently enabled. */
export function fetchAutostartStatus(): Promise<AutostartStatus> {
  return get<AutostartStatus>("/api/autostart");
}

/** Enable autostart via the backend (Windows Task Scheduler). */
export function enableAutostart(): Promise<{ success: boolean; message: string }> {
  return post("/api/autostart/enable");
}

/** Disable autostart via the backend. */
export function disableAutostart(): Promise<{ success: boolean; message: string }> {
  return post("/api/autostart/disable");
}

// ── Settings ─────────────────────────────────────────────────────────────────

/** Fetch current dashboard settings (sync toggle, etc.). */
export function fetchSettings(): Promise<DashboardSettings> {
  return get<DashboardSettings>("/api/settings");
}

/** Update dashboard settings. */
export function updateSettings(
  patch: Partial<DashboardSettings>,
): Promise<DashboardSettings> {
  return put<DashboardSettings>("/api/settings", patch);
}
