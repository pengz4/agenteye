/**
 * Tests for the API client — verifies each function calls the correct
 * endpoint and returns typed data.
 */

import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  fetchSessions,
  fetchProcesses,
  fetchSessionDetail,
  fetchSessionTurns,
  fetchSessionPlan,
  fetchFiles,
  fetchVersion,
  fetchServerInfo,
  focusSession,
  killSession,
  dismissSession,
  triggerUpdate,
  fetchAttention,
} from "../api/client";

// Mock global fetch
const mockFetch = vi.fn();
vi.stubGlobal("fetch", mockFetch);

beforeEach(() => {
  mockFetch.mockReset();
  window.__DASHBOARD_TOKEN__ = "test-token";
});

function jsonResponse(data: unknown, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? "OK" : "Error",
    json: () => Promise.resolve(data),
  });
}

describe("API client", () => {
  // Token is set in setup.ts as "test-token"
  const T = "?token=test-token";

  describe("GET endpoints", () => {
    it("fetchAttention calls the aggregate endpoint", async () => {
      mockFetch.mockReturnValue(jsonResponse({ items: [], counts: {} }));
      await fetchAttention();
      expect(mockFetch).toHaveBeenCalledWith(`/api/attention${T}`);
    });

    it("fetchSessions calls /api/sessions", async () => {
      mockFetch.mockReturnValue(jsonResponse([{ id: "abc" }]));
      const result = await fetchSessions();
      expect(mockFetch).toHaveBeenCalledWith(`/api/sessions${T}`);
      expect(result).toEqual([{ id: "abc" }]);
    });

    it("fetchSessions can request the dashboard scope", async () => {
      mockFetch.mockReturnValue(jsonResponse([{ id: "abc" }]));
      await fetchSessions({ scope: "dashboard" });
      expect(mockFetch).toHaveBeenCalledWith(
        `/api/sessions?scope=dashboard${T.replace("?", "&")}`,
      );
    });

    it("fetchProcesses calls /api/processes", async () => {
      mockFetch.mockReturnValue(jsonResponse({ abc: { pid: 123 } }));
      const result = await fetchProcesses();
      expect(mockFetch).toHaveBeenCalledWith(`/api/processes${T}`);
      expect(result).toEqual({ abc: { pid: 123 } });
    });

    it("fetchSessionDetail calls /api/session/:id", async () => {
      mockFetch.mockReturnValue(jsonResponse({ checkpoints: [] }));
      const result = await fetchSessionDetail("test-id");
      expect(mockFetch).toHaveBeenCalledWith(`/api/session/test-id${T}`);
      expect(result).toEqual({ checkpoints: [] });
    });

    it("fetchSessionTurns requests one bounded conversation page", async () => {
      mockFetch.mockReturnValue(jsonResponse({ turns: [], has_earlier: false }));
      const result = await fetchSessionTurns("session-1", { before: 12, limit: 8 });
      expect(mockFetch).toHaveBeenCalledWith(
        "/api/session/session-1/turns?before=12&limit=8&token=test-token",
      );
      expect(result).toEqual({ turns: [], has_earlier: false });
    });

    it("fetchSessionPlan calls /api/session/:id/plan", async () => {
      mockFetch.mockReturnValue(jsonResponse({ path: null, content: null, mtime: null, progress: null }));
      const result = await fetchSessionPlan("test-id");
      expect(mockFetch).toHaveBeenCalledWith(`/api/session/test-id/plan${T}`);
      expect(result).toEqual({ path: null, content: null, mtime: null, progress: null });
    });

    it("fetchFiles calls /api/files", async () => {
      mockFetch.mockReturnValue(jsonResponse([]));
      await fetchFiles();
      expect(mockFetch).toHaveBeenCalledWith(`/api/files${T}`);
    });

    it("fetchVersion calls /api/version", async () => {
      mockFetch.mockReturnValue(jsonResponse({ current: "1.0", update_available: false }));
      const result = await fetchVersion();
      expect(result.current).toBe("1.0");
    });

    it("fetchServerInfo calls /api/server-info", async () => {
      mockFetch.mockReturnValue(jsonResponse({ pid: 1234, port: "5112" }));
      const result = await fetchServerInfo();
      expect(result.pid).toBe(1234);
    });
  });

  describe("POST endpoints", () => {
    it("focusSession calls /api/focus/:id via POST", async () => {
      mockFetch.mockReturnValue(jsonResponse({ success: true, message: "ok" }));
      await focusSession("sid-1");
      expect(mockFetch).toHaveBeenCalledWith(`/api/focus/sid-1${T}`, { method: "POST" });
    });

    it("killSession URL-encodes the session ID", async () => {
      mockFetch.mockReturnValue(jsonResponse({ success: true, message: "killed" }));
      await killSession("path/with/slashes");
      expect(mockFetch).toHaveBeenCalledWith(
        `/api/kill/path%2Fwith%2Fslashes${T}`,
        { method: "POST" },
      );
    });

    it("triggerUpdate swallows fetch errors", async () => {
      mockFetch.mockRejectedValue(new Error("network error"));
      // Should not throw
      await expect(triggerUpdate()).resolves.toBeUndefined();
    });

    it("dismissSession URL-encodes the session ID", async () => {
      mockFetch.mockReturnValue(jsonResponse({ success: true, message: "hidden" }));
      await dismissSession("path/with/slashes");
      expect(mockFetch).toHaveBeenCalledWith(
        `/api/dismiss/path%2Fwith%2Fslashes${T}`,
        { method: "POST" },
      );
    });

    it("dismissSession throws on non-200 response", async () => {
      mockFetch.mockReturnValue(jsonResponse({}, 500));
      await expect(dismissSession("sid-1")).rejects.toThrow("500");
    });
  });

  describe("error handling", () => {
    it("refreshes an expired dashboard token after a 401 and retries once", async () => {
      window.__DASHBOARD_TOKEN__ = "expired-token";
      mockFetch
        .mockReturnValueOnce(jsonResponse({ error: "Unauthorized" }, 401))
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          text: () =>
            Promise.resolve(
              '<script>window.__DASHBOARD_TOKEN__="fresh-token";</script>',
            ),
        })
        .mockReturnValueOnce(jsonResponse([{ id: "recovered" }]));

      await expect(fetchSessions()).resolves.toEqual([{ id: "recovered" }]);
      expect(mockFetch).toHaveBeenNthCalledWith(
        1,
        "/api/sessions?token=expired-token",
      );
      expect(mockFetch).toHaveBeenNthCalledWith(2, "/");
      expect(mockFetch).toHaveBeenNthCalledWith(
        3,
        "/api/sessions?token=fresh-token",
      );
      expect(window.__DASHBOARD_TOKEN__).toBe("fresh-token");
    });

    it("throws on non-200 responses", async () => {
      mockFetch.mockReturnValue(jsonResponse({}, 503));
      await expect(fetchSessions()).rejects.toThrow("503");
    });
  });
});
