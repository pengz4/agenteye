import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import App from "../components/App";

describe("App", () => {
  it("renders the dashboard header", () => {
    render(<App />);
    expect(screen.getByText("Agent Eye")).toBeInTheDocument();
  });

  it("shows the personal AgentEye build version", async () => {
    window.__DASHBOARD_TOKEN__ = "test-token";
    const fetchMock = vi.fn((url: string) => {
      let payload: unknown = {};
      if (String(url).includes("/api/version")) {
        payload = {
          current: "1.3.0",
          personal: "1.3.0-personal.8",
          latest: null,
          update_available: false,
        };
      } else if (String(url).includes("/api/control-plane")) {
        payload = { runtimes: [] };
      } else if (
        String(url).includes("/api/sessions")
        || String(url).includes("/api/remote-sessions")
      ) {
        payload = [];
      } else if (String(url).includes("/api/processes")) {
        payload = {};
      } else if (String(url).includes("/api/session-counts")) {
        payload = { active: 4, previous: 12 };
      } else if (String(url).includes("/api/tasks")) {
        payload = [];
      } else if (String(url).includes("/api/server-info")) {
        payload = { pid: 1, port: "5112", sync_folder: null, log_file: "", log_level: "INFO" };
      } else if (String(url).includes("/api/settings")) {
        payload = {
          sync_enabled: false,
          log_level: "INFO",
          mtime_active_threshold: 120,
        };
      } else if (String(url).includes("/api/autostart")) {
        payload = { supported: false, enabled: false };
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve(payload),
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("v1.3.0-personal.8")).toBeInTheDocument();
    });
    vi.unstubAllGlobals();
  });

  it("shows the Today tab and heading by default", () => {
    render(<App />);
    expect(
      within(screen.getByRole("navigation", { name: "Workspace navigation" }))
        .getByRole("button", { name: /Today/ }),
    ).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { name: "Today" })).toBeInTheDocument();
  });

  it("uses a focused workspace sidebar and page heading", () => {
    render(<App />);
    const navigation = screen.getByRole("navigation", {
      name: "Workspace navigation",
    });
    expect(within(navigation).getByRole("button", { name: /Task Review/ })).toBeInTheDocument();
    expect(within(navigation).getByRole("button", { name: /Skill Review/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Today" })).toBeInTheDocument();
  });

  it("opens the Skill Review workspace panel", async () => {
    const fetchMock = vi.fn((url: string) => {
      let payload: unknown = {};
      if (String(url).includes("/api/skill-feedback-overview")) {
        payload = {
          status: "configured",
          window_days: 7,
          threshold: 5,
          updated_at: "2026-11-30T08:00:00Z",
          pending_count: 0,
          acknowledged_count: 0,
          expired_count: 0,
          recent_issue_count: 0,
          affected_skill_count: 0,
          issue_type_counts: {},
          recommendations: [],
          recent_issues: [],
        };
      } else if (String(url).includes("/api/session-counts")) {
        payload = { active: 0, previous: 0 };
      } else if (
        String(url).includes("/api/sessions")
        || String(url).includes("/api/remote-sessions")
      ) {
        payload = [];
      } else if (String(url).includes("/api/processes")) {
        payload = {};
      } else if (String(url).includes("/api/control-plane")) {
        payload = { runtimes: [] };
      } else if (String(url).includes("/api/tasks")) {
        payload = [];
      } else if (String(url).includes("/api/server-info")) {
        payload = { pid: 1, port: "5112", sync_folder: null, log_file: "", log_level: "INFO" };
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve(payload),
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(
      screen.getByRole("navigation", { name: "Workspace navigation" })
        .querySelector('[data-tab="skills"]') as HTMLElement,
    );

    expect(screen.getByRole("heading", { name: "Skill Review" })).toBeInTheDocument();
    expect(await screen.findByText("Skill Feedback Health")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("removes session search and widgets from Task Review", async () => {
    const fetchMock = vi.fn((url: string) => {
      let payload: unknown = {};
      if (String(url).includes("/api/session-counts")) {
        payload = { active: 4, previous: 12 };
      } else if (
        String(url).includes("/api/sessions")
        || String(url).includes("/api/remote-sessions")
      ) {
        payload = [];
      } else if (String(url).includes("/api/processes")) {
        payload = {};
      } else if (String(url).includes("/api/control-plane")) {
        payload = { runtimes: [] };
      } else if (String(url).includes("/api/tasks")) {
        payload = [];
      } else if (String(url).includes("/api/server-info")) {
        payload = { pid: 1, port: "5112", sync_folder: null, log_file: "", log_level: "INFO" };
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        statusText: "OK",
        json: () => Promise.resolve(payload),
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(
      screen.getByRole("navigation", { name: "Workspace navigation" })
        .querySelector('[data-tab="tasks"]') as HTMLElement,
    );
    expect(screen.getByRole("heading", { name: "Task Review" })).toBeInTheDocument();
    const navigation = screen.getByRole("navigation", { name: "Workspace navigation" });
    await waitFor(() => {
      expect(within(navigation).getByRole("button", { name: "Active4" }))
        .toBeInTheDocument();
      expect(within(navigation).getByRole("button", { name: "Previous12" }))
        .toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /Notifications/ }),
    ).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/Filter sessions/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Stats/ })).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
