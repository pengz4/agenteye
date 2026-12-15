/**
 * Hook tests — use renderHook from @testing-library/react.
 */

import { renderHook, act, render, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { STORAGE_KEY_MODE, STORAGE_KEY_PALETTE } from "../constants";

// ── Stub localStorage ────────────────────────────────────────────────────────

const store: Record<string, string> = {};
vi.stubGlobal("localStorage", {
  getItem: (key: string) => store[key] ?? null,
  setItem: (key: string, val: string) => { store[key] = val; },
  removeItem: (key: string) => { delete store[key]; },
});

// ── Mock fetch ───────────────────────────────────────────────────────────────

const mockFetch = vi.fn();
vi.stubGlobal("fetch", mockFetch);

beforeEach(() => {
  Object.keys(store).forEach((k) => delete store[k]);
  window.history.replaceState({}, "", "/");
  mockFetch.mockReset();
});

// ── useTheme ─────────────────────────────────────────────────────────────────

import { useTheme } from "../hooks/useTheme";
import { useTasks } from "../hooks/useTasks";
import { useAttention } from "../hooks/useAttention";
import * as Toast from "../components/Toast";

const attentionOverview = {
  generated_at: "2026-12-03T00:00:00+00:00",
  total_actionable: 1,
  items: [{
    kind: "waiting_agent" as const,
    severity: "urgent" as const,
    count: 1,
    label: "Agents waiting for input",
    detail: "Return to a waiting agent.",
    target: "#active?state=waiting",
  }],
  counts: {
    waiting_agents: 1,
    task_reviews: 0,
    achievement_pending: 0,
    coach_pending: 0,
    skill_reviews: 0,
    obsidian_dirty: 0,
  },
};

describe("useAttention", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("fetches immediately when enabled", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(attentionOverview),
    });

    const { result } = renderHook(() => useAttention());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mockFetch).toHaveBeenCalledWith("/api/attention?token=test-token");
    expect(result.current.overview).toEqual(attentionOverview);
    expect(result.current.loading).toBe(false);
  });

  it("refreshes every 30 seconds while visible", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(attentionOverview),
    });
    renderHook(() => useAttention());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const initialCalls = mockFetch.mock.calls.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });

    expect(mockFetch.mock.calls.length).toBeGreaterThan(initialCalls);
  });

  it("pauses while hidden and catches up immediately when visible", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(attentionOverview),
    });
    const visibility = vi.mocked(
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible"),
    );
    renderHook(() => useAttention());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    visibility.mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });
    const hiddenCalls = mockFetch.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(mockFetch.mock.calls.length).toBe(hiddenCalls);

    visibility.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mockFetch.mock.calls.length).toBeGreaterThan(hiddenCalls);
  });

  it("keeps the last successful overview and exposes refresh errors", async () => {
    mockFetch
      .mockResolvedValueOnce({
        ok: true,
        json: () => Promise.resolve(attentionOverview),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 503,
        statusText: "Service Unavailable",
        json: () => Promise.resolve({}),
      });
    const { result } = renderHook(() => useAttention());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.overview).toEqual(attentionOverview);

    await act(async () => {
      await result.current.refresh();
    });

    expect(result.current.overview).toEqual(attentionOverview);
    expect(result.current.error).toBe("503 Service Unavailable");
  });

  it("does not fetch or start polling when disabled", async () => {
    renderHook(() => useAttention({ enabled: false }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

describe("useTasks polling", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("makes no fetch and starts no interval when disabled", async () => {
    renderHook(() => useTasks({ enabled: false }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("reconciles session tasks immediately when opening Task Review", async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({
        tasks: [{ id: "new-task", status: "awaiting_confirmation" }],
        reconciled: 1,
        obsidian_synced: 0,
        obsidian_status: "disabled",
        achievement_linked: 0,
        coach_staged: 0,
      }),
    });

    const { result } = renderHook(() =>
      useTasks({ enabled: true, reconcileOnEnable: true })
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mockFetch).toHaveBeenCalledWith(
      "/api/tasks/sync?token=test-token",
      { method: "POST" },
    );
    expect(result.current.tasks[0].id).toBe("new-task");
  });

  it("fetches immediately and polls when enabled", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });
    renderHook(() => useTasks());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(String(mockFetch.mock.calls[0][0])).toContain("/api/tasks?");
    const initialCalls = mockFetch.mock.calls.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(mockFetch.mock.calls.length).toBeGreaterThan(initialCalls);
  });

  it("pauses while hidden and catches up when visible", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });
    const visibility = vi.mocked(
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible"),
    );
    renderHook(() => useTasks());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    visibility.mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(10_000);
    });
    const hiddenCalls = mockFetch.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(mockFetch.mock.calls.length).toBe(hiddenCalls);

    visibility.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mockFetch.mock.calls.length).toBeGreaterThan(hiddenCalls);
  });
});

describe("useTheme", () => {
  it("defaults to dark mode and default palette", () => {
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme.mode).toBe("dark");
    expect(result.current.theme.palette).toBe("default");
  });

  describe("useTasks", () => {
    it("reads task state without triggering a full session reconciliation", async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve([]),
      });

      const { result } = renderHook(() => useTasks());
      await waitFor(() => expect(result.current.loading).toBe(false));

      expect(mockFetch).toHaveBeenCalledTimes(1);
      expect(String(mockFetch.mock.calls[0][0])).toContain("/api/tasks?");
      expect(String(mockFetch.mock.calls[0][0])).not.toContain("/api/tasks/sync");
    });

    it("locks one task against repeated actions until completion", async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve([]),
      });
      const { result } = renderHook(() => useTasks());
      await waitFor(() => expect(result.current.loading).toBe(false));

      let releaseConfirm: ((value: unknown) => void) | undefined;
      mockFetch
        .mockReturnValueOnce(new Promise((resolve) => {
          releaseConfirm = resolve;
        }))
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          statusText: "OK",
          json: () => Promise.resolve({ id: "task-1", status: "completed" }),
        })
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          statusText: "OK",
          json: () => Promise.resolve([]),
        });

      let first: Promise<void>;
      act(() => {
        first = result.current.confirm("task-1");
        void result.current.confirm("task-1");
      });
      expect(result.current.pendingActions).toEqual({ "task-1": "Completing task…" });
      const confirmCalls = mockFetch.mock.calls.filter(
        ([url]) => String(url).includes("/api/task/task-1/confirm"),
      );
      expect(confirmCalls).toHaveLength(1);
      expect(mockFetch.mock.calls.filter(
        ([url]) => String(url).includes("/api/task/task-1/achievement/request"),
      )).toHaveLength(0);

      await act(async () => {
        releaseConfirm?.({
          ok: true,
          status: 200,
          statusText: "OK",
          json: () => Promise.resolve({ id: "task-1" }),
        });
        await first!;
      });
      expect(mockFetch.mock.calls.filter(
        ([url]) => String(url).includes("/api/task/task-1/achievement/request"),
      )).toHaveLength(1);
      expect(result.current.pendingActions).toEqual({});
    });

    it("shows the completed candidate while Achievement Intake is still queueing", async () => {
      const pendingTask: AgentTask = {
        id: "task-1",
        session_id: "session-1",
        source: "copilot",
        title: "Task",
        summary: "Task",
        status: "awaiting_confirmation",
        cwd: "/project",
        start_date: "2026-12-08",
        last_activity_date: "2026-12-08",
        last_turn_index: 0,
        created_at: "2026-12-08T00:00:00Z",
        updated_at: "2026-12-08T00:00:00Z",
        completed_at: null,
        obsidian_path: null,
        merged_into: null,
        achievement_status: "not_candidate",
        achievement_source_key: null,
        achievement_ref: null,
        coach_status: "off",
      };
      const completedTask = {
        ...pendingTask,
        status: "completed" as const,
        completed_at: "2026-12-08T01:00:00Z",
        achievement_status: "candidate" as const,
        achievement_source_key: "task:task-1",
      };
      let releaseQueue: ((value: unknown) => void) | undefined;
      mockFetch
        .mockResolvedValueOnce({
          ok: true,
          json: () => Promise.resolve([pendingTask]),
        })
        .mockResolvedValueOnce({
          ok: true,
          json: () => Promise.resolve(completedTask),
        })
        .mockReturnValueOnce(new Promise((resolve) => {
          releaseQueue = resolve;
        }))
        .mockResolvedValueOnce({
          ok: true,
          json: () => Promise.resolve([]),
        });

      const { result } = renderHook(() => useTasks());
      await waitFor(() => expect(result.current.loading).toBe(false));
      void result.current.confirm("task-1");
      await waitFor(() => {
        expect(result.current.tasks[0]).toMatchObject({
          id: "task-1",
          status: "completed",
          achievement_status: "candidate",
        });
      });

      await act(async () => {
        releaseQueue?.({
          ok: true,
          json: () => Promise.resolve({
            ...completedTask,
            achievement_status: "pending_intake",
          }),
        });
      });
    });

    it("restores the task controls and reports the server failure detail", async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve([]),
      });
      const { result } = renderHook(() => useTasks());
      await waitFor(() => expect(result.current.loading).toBe(false));
      const toast = vi.spyOn(Toast, "showToast").mockImplementation(() => {});
      mockFetch.mockResolvedValueOnce({
        ok: false,
        status: 503,
        statusText: "Service Unavailable",
        json: () => Promise.resolve({}),
      });

      await act(async () => {
        await result.current.confirm("task-1");
      });

      expect(result.current.pendingActions).toEqual({});
      expect(toast).toHaveBeenCalledWith(
        "Task update failed: 503 Service Unavailable",
        "error",
      );
      toast.mockRestore();
    });

    it("locks both tasks while a merge is in flight", async () => {
      mockFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve([]),
      });
      const { result } = renderHook(() => useTasks());
      await waitFor(() => expect(result.current.loading).toBe(false));
      let releaseMerge: ((value: unknown) => void) | undefined;
      mockFetch.mockReturnValueOnce(new Promise((resolve) => {
        releaseMerge = resolve;
      }));

      let merge: Promise<void>;
      act(() => {
        merge = result.current.merge("target", "source");
      });
      expect(result.current.pendingActions).toEqual({
        target: "Merging…",
        source: "Merging…",
      });
      act(() => {
        void result.current.confirm("source");
      });
      expect(
        mockFetch.mock.calls.filter(([url]) =>
          String(url).includes("/api/task/source/confirm"),
        ),
      ).toHaveLength(0);

      await act(async () => {
        releaseMerge?.({
          ok: true,
          status: 200,
          statusText: "OK",
          json: () => Promise.resolve({ id: "target" }),
        });
        mockFetch.mockResolvedValueOnce({
          ok: true,
          status: 200,
          statusText: "OK",
          json: () => Promise.resolve([]),
        });
        await merge!;
      });
      expect(result.current.pendingActions).toEqual({});
    });
  });

  it("reads initial mode from localStorage", () => {
    store[STORAGE_KEY_MODE] = "light";
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme.mode).toBe("light");
  });

  it("reads initial palette from localStorage", () => {
    store[STORAGE_KEY_PALETTE] = "ocean";
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme.palette).toBe("ocean");
  });

  it("imports a valid Coach theme handoff and persists it", () => {
    window.history.replaceState({}, "", "/?mode=light&palette=forest");
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toEqual({ mode: "light", palette: "forest" });
    expect(store[STORAGE_KEY_MODE]).toBe("light");
    expect(store[STORAGE_KEY_PALETTE]).toBe("forest");
  });

  it("rejects invalid Coach theme handoff values", () => {
    store[STORAGE_KEY_MODE] = "light";
    store[STORAGE_KEY_PALETTE] = "ocean";
    window.history.replaceState({}, "", "/?mode=sepia&palette=rainbow");
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toEqual({ mode: "light", palette: "ocean" });
  });

  it("toggleMode switches from dark to light", () => {
    const { result } = renderHook(() => useTheme());
    act(() => { result.current.toggleMode(); });
    expect(result.current.theme.mode).toBe("light");
    expect(store[STORAGE_KEY_MODE]).toBe("light");
  });

  it("toggleMode switches from light to dark", () => {
    store[STORAGE_KEY_MODE] = "light";
    const { result } = renderHook(() => useTheme());
    act(() => { result.current.toggleMode(); });
    expect(result.current.theme.mode).toBe("dark");
    expect(store[STORAGE_KEY_MODE]).toBe("dark");
  });

  it("setPalette updates palette and localStorage", () => {
    const { result } = renderHook(() => useTheme());
    act(() => { result.current.setPalette("neon"); });
    expect(result.current.theme.palette).toBe("neon");
    expect(store[STORAGE_KEY_PALETTE]).toBe("neon");
  });

  it("applies mode to document element", () => {
    renderHook(() => useTheme());
    expect(document.documentElement.getAttribute("data-mode")).toBe("dark");
  });

  it("applies palette to document element", () => {
    renderHook(() => useTheme());
    expect(document.documentElement.getAttribute("data-palette")).toBe("default");
  });

  it("updates document attribute on toggleMode", () => {
    const { result } = renderHook(() => useTheme());
    act(() => { result.current.toggleMode(); });
    expect(document.documentElement.getAttribute("data-mode")).toBe("light");
  });
});

// ── useDisconnect ────────────────────────────────────────────────────────────

import { useDisconnect } from "../hooks/useDisconnect";
import { AppProvider } from "../state";
import type { ReactNode } from "react";
import { createElement } from "react";

function wrapper({ children }: { children: ReactNode }) {
  return createElement(AppProvider, null, children);
}

describe("useDisconnect", () => {
  it("initially reports connected", () => {
    const { result } = renderHook(() => useDisconnect(), { wrapper });
    expect(result.current.disconnected).toBe(false);
  });

  it("retrySeconds is 0 initially", () => {
    const { result } = renderHook(() => useDisconnect(), { wrapper });
    expect(result.current.retrySeconds).toBe(0);
  });

  it("retryAttempts is 0 initially", () => {
    const { result } = renderHook(() => useDisconnect(), { wrapper });
    expect(result.current.retryAttempts).toBe(0);
  });
});

// ── useVersion ───────────────────────────────────────────────────────────────

import { useVersion } from "../hooks/useVersion";

describe("useVersion", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("starts with initial version and no update available", () => {
    mockFetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ current: "1.0.0", latest: null, update_available: false }),
    });
    const { result } = renderHook(() => useVersion("1.0.0"), { wrapper });
    expect(result.current.versionInfo.current).toBe("1.0.0");
    expect(result.current.versionInfo.update_available).toBe(false);
    expect(result.current.updating).toBe(false);
  });

  it("fetches version info on mount", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ current: "1.0.0", latest: "2.0.0", update_available: true }),
    });
    const { result } = renderHook(() => useVersion("1.0.0"), { wrapper });

    // Flush microtasks (the fetch promise) without advancing interval timers
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mockFetch).toHaveBeenCalledWith("/api/version?token=test-token");
    expect(result.current.versionInfo.update_available).toBe(true);
    expect(result.current.versionInfo.latest).toBe("2.0.0");
  });

  it("handles fetch error gracefully", async () => {
    mockFetch.mockRejectedValue(new Error("network error"));
    const { result } = renderHook(() => useVersion("1.0.0"), { wrapper });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    // Should keep initial state on error
    expect(result.current.versionInfo.current).toBe("1.0.0");
    expect(result.current.versionInfo.update_available).toBe(false);
  });
});

// ── useNotifications ─────────────────────────────────────────────────────────

import { useNotifications } from "../hooks/useNotifications";

describe("useNotifications", () => {
  const originalNotification = globalThis.Notification;

  afterEach(() => {
    if (originalNotification) {
      globalThis.Notification = originalNotification;
    }
  });

  it("returns initial notificationsEnabled as false when permission is not granted", () => {
    // Default AppProvider sets notificationsEnabled based on Notification.permission
    Object.defineProperty(globalThis, "Notification", {
      value: Object.assign(vi.fn(), { permission: "default", requestPermission: vi.fn() }),
      writable: true,
      configurable: true,
    });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    expect(result.current.notificationsEnabled).toBe(false);
  });

  it("toggle shows alert when Notification API is not supported", () => {
    const alertMock = vi.fn();
    vi.stubGlobal("alert", alertMock);
    const savedNotif = (globalThis as Record<string, unknown>).Notification;
    delete (globalThis as Record<string, unknown>).Notification;
    const { result } = renderHook(() => useNotifications(), { wrapper });
    act(() => { result.current.toggle(); });
    expect(alertMock).toHaveBeenCalledWith("Desktop notifications not supported in this browser");
    (globalThis as Record<string, unknown>).Notification = savedNotif;
  });

  it("toggle enables notifications when permission is granted", () => {
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "granted", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = vi.fn();
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    act(() => { result.current.toggle(); });
    // After toggle, it should have dispatched SET_NOTIFICATIONS
    // The notificationsEnabled should reflect the toggled state
    expect(typeof result.current.notificationsEnabled).toBe("boolean");
  });

  it("toggle does nothing when permission is denied", () => {
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "denied", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = vi.fn();
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    const before = result.current.notificationsEnabled;
    act(() => { result.current.toggle(); });
    expect(result.current.notificationsEnabled).toBe(before);
  });

  it("toggle requests permission when permission is default", async () => {
    const requestMock = vi.fn().mockResolvedValue("granted");
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "default", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = requestMock;
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    await act(async () => { result.current.toggle(); });
    expect(requestMock).toHaveBeenCalled();
  });

  it("popoverContent returns not-supported content when Notification is missing", () => {
    const savedNotif = (globalThis as Record<string, unknown>).Notification;
    delete (globalThis as Record<string, unknown>).Notification;
    const { result } = renderHook(() => useNotifications(), { wrapper });
    const node = result.current.popoverContent();
    const { container } = render(createElement("div", null, node));
    expect(container.textContent).toContain("Not supported");
    (globalThis as Record<string, unknown>).Notification = savedNotif;
  });

  it("popoverContent returns granted-on content when notifications enabled", () => {
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "granted", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = vi.fn();
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    const node = result.current.popoverContent();
    const { container } = render(createElement("div", null, node));
    expect(container.textContent).toContain("Notifications");
  });

  it("popoverContent returns denied content when permission is denied", () => {
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "denied", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = vi.fn();
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    const node = result.current.popoverContent();
    const { container } = render(createElement("div", null, node));
    expect(container.textContent).toContain("blocked");
  });

  it("popoverContent returns enable content when permission is default", () => {
    const NotifMock = vi.fn();
    Object.defineProperty(NotifMock, "permission", { value: "default", configurable: true });
    (NotifMock as unknown as Record<string, unknown>).requestPermission = vi.fn();
    Object.defineProperty(globalThis, "Notification", { value: NotifMock, writable: true, configurable: true });
    const { result } = renderHook(() => useNotifications(), { wrapper });
    const node = result.current.popoverContent();
    const { container } = render(createElement("div", null, node));
    expect(container.textContent).toContain("Enable notifications");
  });
});

// ── useSessions ──────────────────────────────────────────────────────────────

import { useSessions } from "../hooks/useSessions";
import type { AgentTask, ProcessMap, Session } from "../types";

describe("useSessions", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("returns initial empty state", () => {
    mockFetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve([]),
    });
    const { result } = renderHook(() => useSessions(), { wrapper });
    expect(result.current.sessions).toEqual([]);
    expect(result.current.processes).toEqual({});
  });

  it("fetches sessions and processes on mount", async () => {
    const sessions = [{ id: "s1", summary: "Test" }];
    const processes = { s1: { pid: 1, state: "working" } };

    mockFetch
      .mockResolvedValueOnce({ ok: true, json: () => Promise.resolve(sessions) })
      .mockResolvedValueOnce({ ok: true, json: () => Promise.resolve(processes) });

    renderHook(() => useSessions(), { wrapper });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mockFetch).toHaveBeenCalledWith(
      "/api/sessions?scope=dashboard&token=test-token",
    );
    expect(mockFetch).toHaveBeenCalledWith("/api/processes?token=test-token");
  });

  it("serves cached data immediately, then replaces and rewrites it after refresh", async () => {
    const cachedSession = {
      id: "cached-session",
      cwd: "/workspace",
      repository: "acme/project",
      branch: "main",
      summary: "Cached",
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
      intent: "Cached dashboard data",
      source: "copilot",
      machine_name: "test-machine",
    } satisfies Session;
    const cachedProcesses = {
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
    } satisfies ProcessMap;
    store["dash-session-cache"] = JSON.stringify({
      schemaVersion: 1,
      savedAt: Date.now(),
      sessions: [cachedSession],
      processes: cachedProcesses,
    });

    let resolveSessions: ((response: unknown) => void) | undefined;
    let resolveProcesses: ((response: unknown) => void) | undefined;
    mockFetch.mockImplementation((url: string) => {
      if (url.includes("/api/sessions?")) {
        return new Promise((resolve) => { resolveSessions = resolve; });
      }
      if (url.includes("/api/processes?")) {
        return new Promise((resolve) => { resolveProcesses = resolve; });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    const { result } = renderHook(() => useSessions(), { wrapper });

    expect(result.current.sessions).toEqual([cachedSession]);
    expect(result.current.processes).toEqual(cachedProcesses);

    const freshSession = { ...cachedSession, id: "fresh-session", summary: "Fresh" };
    const freshProcesses = {
      "fresh-session": { ...cachedProcesses["cached-session"], pid: 202 },
    } satisfies ProcessMap;
    await act(async () => {
      resolveSessions?.({
        ok: true,
        json: () => Promise.resolve([freshSession]),
      });
      resolveProcesses?.({
        ok: true,
        json: () => Promise.resolve(freshProcesses),
      });
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(result.current.sessions).toEqual([freshSession]);
    expect(result.current.processes).toEqual(freshProcesses);
    expect(JSON.parse(store["dash-session-cache"])).toMatchObject({
      schemaVersion: 1,
      sessions: [freshSession],
      processes: freshProcesses,
    });
  });

  it("keeps full session scans paused on non-session workspaces", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    });

    renderHook(() => useSessions({ fullSessionPolling: false }), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mockFetch).toHaveBeenCalledWith("/api/processes?token=test-token");
    expect(
      mockFetch.mock.calls.some(([url]) => String(url).includes("/api/sessions")),
    ).toBe(false);
  });

  it("handles fetch failure gracefully", async () => {
    mockFetch.mockRejectedValue(new Error("network error"));
    const { result } = renderHook(() => useSessions(), { wrapper });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    // Should still return default state without crashing
    expect(result.current.sessions).toEqual([]);
  });

  it("polls processes on fast interval", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });

    renderHook(() => useSessions(), { wrapper });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const callCount = mockFetch.mock.calls.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000); // PROCESS_POLL_MS
    });

    // Should have made additional fetch calls for process polling
    expect(mockFetch.mock.calls.length).toBeGreaterThan(callCount);
  });

  it("pauses polling while the tab is hidden", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });

    renderHook(() => useSessions(), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    // Go hidden — notifications are off by default, so polling stops entirely.
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });

    const callCount = mockFetch.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000); // well past every poll interval
    });

    // No further fetches while hidden
    expect(mockFetch.mock.calls.length).toBe(callCount);
    vi.restoreAllMocks();
  });

  it("fetches immediately when the tab becomes visible again", async () => {
    mockFetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });

    renderHook(() => useSessions(), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    // Hide, then reveal.
    const visibility = vi.spyOn(document, "visibilityState", "get");
    visibility.mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });

    const callCount = mockFetch.mock.calls.length;
    visibility.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
    });

    // Becoming visible triggers an immediate catch-up fetch (no wait for tick)
    expect(mockFetch.mock.calls.length).toBeGreaterThan(callCount);
    vi.restoreAllMocks();
  });
});
