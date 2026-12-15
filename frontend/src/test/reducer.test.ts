/**
 * Tests for the AppContext reducer — pure function, no React rendering needed.
 */

import { describe, it, expect, beforeEach, vi } from "vitest";
import { appReducer, initialState, isDisconnected } from "../state/AppContext";
import type { AppState } from "../state/AppContext";
import type { ProcessMap, Session } from "../types";
import {
  STORAGE_KEY_STARRED,
  STORAGE_KEY_VIEW,
} from "../constants";

const SESSION_CACHE_KEY = "dash-session-cache";

function makeSession(overrides: Partial<Session> = {}): Session {
  return {
    id: "cached-session",
    cwd: "/workspace",
    repository: "acme/project",
    branch: "main",
    summary: "Cached session",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:05:00Z",
    created_ago: "5 minutes ago",
    time_ago: "just now",
    turn_count: 4,
    file_count: 2,
    checkpoint_count: 1,
    is_running: true,
    state: "working",
    waiting_context: "",
    bg_tasks: 0,
    group: "acme/project",
    recent_activity: null,
    restart_cmd: "copilot resume",
    mcp_servers: [],
    tool_calls: 6,
    subagent_runs: 0,
    intent: "Cache dashboard data",
    source: "copilot",
    machine_name: "test-machine",
    ...overrides,
  };
}

function makeProcesses(): ProcessMap {
  return {
    "cached-session": {
      pid: 101,
      parent_pid: 1,
      terminal_pid: 102,
      terminal_name: "test",
      cmdline: "copilot",
      yolo: false,
      state: "working",
      waiting_context: "",
      bg_tasks: 0,
      bg_task_list: [],
      mcp_servers: [],
      window_title: "Copilot",
    },
  };
}

// Mock localStorage for initialState
const store: Record<string, string> = {};
vi.stubGlobal("localStorage", {
  getItem: (key: string) => store[key] ?? null,
  setItem: (key: string, val: string) => { store[key] = val; },
  removeItem: (key: string) => { delete store[key]; },
});

let state: AppState;

beforeEach(() => {
  Object.keys(store).forEach((k) => delete store[k]);
  window.history.replaceState(null, "", "/");
  state = initialState();
});

describe("initialState()", () => {
  it("defaults to tile view and dark mode prefs", () => {
    expect(state.currentView).toBe("tile");
    expect(state.currentTab).toBe("today");
    expect(state.sessions).toEqual([]);
    expect(state.consecutiveFailures).toBe(0);
  });

  it("defaults to Today when the URL hash is empty", () => {
    window.history.replaceState(null, "", "/");
    expect(initialState().currentTab).toBe("today");
  });

  it("starts on the workspace encoded in the URL hash", () => {
    window.history.replaceState(null, "", "/#tasks");
    expect(initialState().currentTab).toBe("tasks");
  });

  it("reads starred sessions from localStorage", () => {
    store[STORAGE_KEY_STARRED] = '["abc","def"]';
    const s = initialState();
    expect(s.starredSessions.has("abc")).toBe(true);
    expect(s.starredSessions.has("def")).toBe(true);
  });

  it("reads view preference from localStorage", () => {
    store[STORAGE_KEY_VIEW] = "list";
    const s = initialState();
    expect(s.currentView).toBe("list");
  });

  it("defaults groupBy to none", () => {
    expect(state.groupBy).toBe("none");
  });

  it("reads groupBy preference from localStorage", () => {
    store["dash-group-by"] = "machine";
    const s = initialState();
    expect(s.groupBy).toBe("machine");
  });

  it("ignores invalid groupBy in localStorage", () => {
    store["dash-group-by"] = "invalid";
    const s = initialState();
    expect(s.groupBy).toBe("none");
  });

  it("defaults sortMode to default", () => {
    expect(state.sortMode).toBe("default");
    expect(state.statusChangedAt).toEqual({});
  });

  it("reads sortMode preference from localStorage", () => {
    store["dash-sort"] = "status_changed";
    const s = initialState();
    expect(s.sortMode).toBe("status_changed");
  });

  it("ignores invalid sortMode in localStorage", () => {
    store["dash-sort"] = "bogus";
    const s = initialState();
    expect(s.sortMode).toBe("default");
  });

  it("reads statusChangedAt from localStorage, dropping non-numeric values", () => {
    store["dash-status-changed"] = JSON.stringify({ a: 123, b: "nope", c: 456 });
    const s = initialState();
    expect(s.statusChangedAt).toEqual({ a: 123, c: 456 });
  });

  it("seeds sessions and processes synchronously from a valid cache", () => {
    store[SESSION_CACHE_KEY] = JSON.stringify({
      schemaVersion: 1,
      savedAt: Date.now(),
      sessions: [makeSession()],
      processes: makeProcesses(),
    });

    const s = initialState();

    expect(s.sessions).toEqual([makeSession()]);
    expect(s.processes).toEqual(makeProcesses());
    expect(s.sessionsLoaded).toBe(true);
  });

  it.each([
    ["corrupt JSON", "{"],
    [
      "an expired snapshot",
      JSON.stringify({
        schemaVersion: 1,
        savedAt: Date.now() - 16 * 60 * 1_000,
        sessions: [makeSession()],
        processes: makeProcesses(),
      }),
    ],
    [
      "an incompatible schema",
      JSON.stringify({
        schemaVersion: 2,
        savedAt: Date.now(),
        sessions: [makeSession()],
        processes: makeProcesses(),
      }),
    ],
    ["an oversized value", "x".repeat(1_000_001)],
  ])("ignores %s", (_label, raw) => {
    store[SESSION_CACHE_KEY] = raw;

    const s = initialState();

    expect(s.sessions).toEqual([]);
    expect(s.processes).toEqual({});
    expect(s.sessionsLoaded).toBe(false);
  });
});

describe("appReducer", () => {
  it("SET_TAB changes current tab", () => {
    const next = appReducer(state, { type: "SET_TAB", tab: "timeline" });
    expect(next.currentTab).toBe("timeline");
  });

  it("SET_VIEW changes view", () => {
    const next = appReducer(state, { type: "SET_VIEW", view: "list" });
    expect(next.currentView).toBe("list");
  });

  it("SET_SORT_MODE changes sort mode", () => {
    const next = appReducer(state, { type: "SET_SORT_MODE", sortMode: "status_changed" });
    expect(next.sortMode).toBe("status_changed");
  });

  it("RECORD_STATUS_CHANGES merges changes and prunes absent sessions", () => {
    state = { ...state, statusChangedAt: { old: 1, keep: 2 } };
    const next = appReducer(state, {
      type: "RECORD_STATUS_CHANGES",
      changes: { keep: 99, fresh: 50 },
      presentIds: ["keep", "fresh"],
    });
    // "old" pruned (not present), "keep" updated, "fresh" added
    expect(next.statusChangedAt).toEqual({ keep: 99, fresh: 50 });
  });

  it("SET_SEARCH updates filter", () => {
    const next = appReducer(state, { type: "SET_SEARCH", filter: "auth" });
    expect(next.searchFilter).toBe("auth");
  });

  it("TOGGLE_EXPAND adds session ID, clears previous", () => {
    let next = appReducer(state, { type: "TOGGLE_EXPAND", sessionId: "a" });
    expect(next.expandedSessionIds.has("a")).toBe(true);
    next = appReducer(next, { type: "TOGGLE_EXPAND", sessionId: "b" });
    expect(next.expandedSessionIds.has("a")).toBe(false);
    expect(next.expandedSessionIds.has("b")).toBe(true);
  });

  it("TOGGLE_EXPAND collapses when same ID toggled", () => {
    let next = appReducer(state, { type: "TOGGLE_EXPAND", sessionId: "a" });
    next = appReducer(next, { type: "TOGGLE_EXPAND", sessionId: "a" });
    expect(next.expandedSessionIds.size).toBe(0);
  });

  it("TOGGLE_GROUP toggles group collapsed state", () => {
    let next = appReducer(state, { type: "TOGGLE_GROUP", groupId: "g1" });
    expect(next.collapsedGroups.has("g1")).toBe(true);
    next = appReducer(next, { type: "TOGGLE_GROUP", groupId: "g1" });
    expect(next.collapsedGroups.has("g1")).toBe(false);
  });

  it("TOGGLE_STAR toggles starred sessions", () => {
    let next = appReducer(state, { type: "TOGGLE_STAR", sessionId: "s1" });
    expect(next.starredSessions.has("s1")).toBe(true);

    next = appReducer(next, { type: "TOGGLE_STAR", sessionId: "s1" });
    expect(next.starredSessions.has("s1")).toBe(false);
  });

  it("RECORD_FETCH_SUCCESS resets failure counter", () => {
    state = { ...state, consecutiveFailures: 5 };
    const next = appReducer(state, { type: "RECORD_FETCH_SUCCESS" });
    expect(next.consecutiveFailures).toBe(0);
  });

  it("RECORD_FETCH_FAILURE increments failure counter", () => {
    const next = appReducer(state, { type: "RECORD_FETCH_FAILURE" });
    expect(next.consecutiveFailures).toBe(1);
  });

  it("SET_SERVER_PID stores pid", () => {
    const next = appReducer(state, { type: "SET_SERVER_PID", pid: 9999 });
    expect(next.serverPid).toBe(9999);
  });

  it("SET_GROUP_BY changes groupBy", () => {
    const next = appReducer(state, { type: "SET_GROUP_BY", groupBy: "project" });
    expect(next.groupBy).toBe("project");
  });

  it("SET_GROUP_BY to machine", () => {
    const next = appReducer(state, { type: "SET_GROUP_BY", groupBy: "machine" });
    expect(next.groupBy).toBe("machine");
  });

  it("SET_GROUP_BY back to none", () => {
    let next = appReducer(state, { type: "SET_GROUP_BY", groupBy: "project" });
    next = appReducer(next, { type: "SET_GROUP_BY", groupBy: "none" });
    expect(next.groupBy).toBe("none");
  });

  it("SET_UPDATING sets updating and target", () => {
    const next = appReducer(state, {
      type: "SET_UPDATING",
      updating: true,
      target: "2.1.0",
    });
    expect(next.updating).toBe(true);
    expect(next.updateTarget).toBe("2.1.0");
  });

  it("SET_UPDATING clears target when updating is false", () => {
    let next = appReducer(state, {
      type: "SET_UPDATING",
      updating: true,
      target: "2.1.0",
    });
    next = appReducer(next, { type: "SET_UPDATING", updating: false });
    expect(next.updating).toBe(false);
    expect(next.updateTarget).toBeNull();
  });
});

describe("isDisconnected()", () => {
  it("returns false when failures < 2", () => {
    expect(isDisconnected({ ...state, consecutiveFailures: 1 })).toBe(false);
  });

  it("returns true when failures >= 2", () => {
    expect(isDisconnected({ ...state, consecutiveFailures: 2 })).toBe(true);
    expect(isDisconnected({ ...state, consecutiveFailures: 5 })).toBe(true);
  });
});
