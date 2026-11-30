import {
  SESSION_CACHE_MAX_CHARS,
  SESSION_CACHE_MAX_ENTRIES,
  SESSION_CACHE_SCHEMA_VERSION,
  SESSION_CACHE_TTL_MS,
  STORAGE_KEY_SESSION_CACHE,
} from "../constants";
import type { ProcessInfo, ProcessMap, Session } from "../types";

export interface SessionCache {
  sessions: Session[];
  processes: ProcessMap;
}

interface StoredSessionCache extends SessionCache {
  schemaVersion: number;
  savedAt: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isSession(value: unknown): value is Session {
  if (!isRecord(value)) return false;
  return (
    typeof value.id === "string" &&
    isNullableString(value.cwd) &&
    isNullableString(value.repository) &&
    isNullableString(value.branch) &&
    isNullableString(value.summary) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string" &&
    typeof value.created_ago === "string" &&
    typeof value.time_ago === "string" &&
    typeof value.turn_count === "number" &&
    typeof value.file_count === "number" &&
    typeof value.checkpoint_count === "number" &&
    typeof value.is_running === "boolean" &&
    isNullableString(value.state) &&
    typeof value.waiting_context === "string" &&
    typeof value.bg_tasks === "number" &&
    typeof value.group === "string" &&
    isNullableString(value.recent_activity) &&
    typeof value.restart_cmd === "string" &&
    isStringArray(value.mcp_servers) &&
    typeof value.tool_calls === "number" &&
    typeof value.subagent_runs === "number" &&
    typeof value.intent === "string" &&
    ["copilot", "claude", "scout"].includes(value.source as string) &&
    typeof value.machine_name === "string"
  );
}

function isProcessInfo(value: unknown): value is ProcessInfo {
  if (!isRecord(value)) return false;
  return (
    typeof value.pid === "number" &&
    typeof value.parent_pid === "number" &&
    typeof value.terminal_pid === "number" &&
    typeof value.terminal_name === "string" &&
    typeof value.cmdline === "string" &&
    typeof value.yolo === "boolean" &&
    ["waiting", "working", "thinking", "idle", "unknown"].includes(value.state as string) &&
    typeof value.waiting_context === "string" &&
    typeof value.bg_tasks === "number" &&
    Array.isArray(value.bg_task_list) &&
    value.bg_task_list.every(
      (task) =>
        isRecord(task) &&
        typeof task.agent_name === "string" &&
        typeof task.description === "string",
    ) &&
    isStringArray(value.mcp_servers) &&
    typeof value.window_title === "string"
  );
}

function isProcessMap(value: unknown): value is ProcessMap {
  return (
    isRecord(value) &&
    Object.values(value).every((process) => isProcessInfo(process))
  );
}

export function readSessionCache(now = Date.now()): SessionCache | null {
  let raw: string | null;
  try {
    raw = localStorage.getItem(STORAGE_KEY_SESSION_CACHE);
  } catch {
    return null;
  }
  if (!raw || raw.length > SESSION_CACHE_MAX_CHARS) return null;

  try {
    const value = JSON.parse(raw) as unknown;
    if (!isRecord(value)) return null;
    if (
      value.schemaVersion !== SESSION_CACHE_SCHEMA_VERSION ||
      typeof value.savedAt !== "number" ||
      !Number.isFinite(value.savedAt) ||
      value.savedAt > now ||
      now - value.savedAt > SESSION_CACHE_TTL_MS ||
      !Array.isArray(value.sessions) ||
      value.sessions.length > SESSION_CACHE_MAX_ENTRIES ||
      !value.sessions.every(isSession) ||
      !isProcessMap(value.processes) ||
      Object.keys(value.processes).length > SESSION_CACHE_MAX_ENTRIES
    ) {
      return null;
    }
    return {
      sessions: value.sessions,
      processes: value.processes,
    };
  } catch {
    return null;
  }
}

export function writeSessionCache(
  sessions: Session[],
  processes: ProcessMap,
): void {
  if (
    sessions.length > SESSION_CACHE_MAX_ENTRIES ||
    Object.keys(processes).length > SESSION_CACHE_MAX_ENTRIES
  ) {
    try {
      localStorage.removeItem(STORAGE_KEY_SESSION_CACHE);
    } catch {
      // A cache is optional; a blocked storage area must not break live data.
    }
    return;
  }

  const value: StoredSessionCache = {
    schemaVersion: SESSION_CACHE_SCHEMA_VERSION,
    savedAt: Date.now(),
    sessions,
    processes,
  };

  try {
    const raw = JSON.stringify(value);
    if (raw.length > SESSION_CACHE_MAX_CHARS) {
      localStorage.removeItem(STORAGE_KEY_SESSION_CACHE);
      return;
    }
    localStorage.setItem(STORAGE_KEY_SESSION_CACHE, raw);
  } catch {
    // Quota and privacy-mode failures should leave the live dashboard usable.
  }
}
