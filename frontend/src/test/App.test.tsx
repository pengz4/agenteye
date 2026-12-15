import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, it, expect, vi } from "vitest";
import App from "../components/App";

describe("App", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("filters Active to waiting sessions from a Today deep link", async () => {
    const fetchMock = vi.fn((url: string) => {
      const target = String(url);
      let payload: unknown = {};
      if (target.includes("/api/attention")) {
        payload = {
          generated_at: "2026-12-03T00:00:00Z",
          total_actionable: 1,
          items: [{
            kind: "waiting_agent",
            severity: "urgent",
            count: 1,
            label: "Agents waiting for input",
            detail: "Return before starting more work.",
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
      } else if (target.includes("/api/sessions")) {
        payload = [
          {
            id: "waiting",
            cwd: "/waiting",
            repository: "acme/waiting",
            branch: "main",
            summary: "Waiting session",
            created_at: "2026-12-03T00:00:00Z",
            updated_at: "2026-12-03T00:01:00Z",
            created_ago: "1 minute ago",
            time_ago: "now",
            turn_count: 1,
            file_count: 0,
            checkpoint_count: 0,
            is_running: true,
            state: "waiting",
            waiting_context: "",
            bg_tasks: 0,
            group: "waiting",
            recent_activity: null,
            restart_cmd: "",
            mcp_servers: [],
            tool_calls: 0,
            subagent_runs: 0,
            intent: "",
            source: "copilot",
            machine_name: "",
          },
          {
            id: "working",
            cwd: "/working",
            repository: "acme/working",
            branch: "main",
            summary: "Working session",
            created_at: "2026-12-03T00:00:00Z",
            updated_at: "2026-12-03T00:01:00Z",
            created_ago: "1 minute ago",
            time_ago: "now",
            turn_count: 1,
            file_count: 0,
            checkpoint_count: 0,
            is_running: true,
            state: "working",
            waiting_context: "",
            bg_tasks: 0,
            group: "working",
            recent_activity: null,
            restart_cmd: "",
            mcp_servers: [],
            tool_calls: 0,
            subagent_runs: 0,
            intent: "",
            source: "copilot",
            machine_name: "",
          },
        ];
      } else if (target.includes("/api/processes")) {
        payload = {
          waiting: { pid: 1, state: "waiting" },
          working: { pid: 2, state: "working" },
        };
      } else if (target.includes("/api/remote-sessions")) {
        payload = [];
      } else if (target.includes("/api/session-counts")) {
        payload = { active: 2, previous: 0 };
      } else if (target.includes("/api/server-info")) {
        payload = { pid: 1, port: "5112" };
      } else if (target.includes("/api/version")) {
        payload = {
          current: "1.0.0",
          personal: "1.0.0",
          latest: null,
          update_available: false,
        };
      } else if (target.includes("/api/control-plane")) {
        payload = { runtimes: [] };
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

    const navigation = within(screen.getByRole("navigation", { name: "Workspace navigation" }));
    expect(await navigation.findByRole("button", { name: "Active2" })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /Open queue/ }));
    const activePanel = document.querySelector(".tab-panel.active") as HTMLElement;
    expect(await within(activePanel).findAllByText("Waiting session")).not.toHaveLength(0);
    expect(within(activePanel).queryByText("Working session")).not.toBeInTheDocument();
    expect(await navigation.findByRole("button", { name: "Active2" })).toBeInTheDocument();
    expect(window.location.hash).toBe("#active?state=waiting");
    vi.unstubAllGlobals();
  });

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
      } else if (String(url).includes("/api/tasks/sync")) {
        payload = {
          tasks: [],
          reconciled: 0,
          obsidian_synced: 0,
          obsidian_status: "disabled",
          achievement_linked: 0,
          coach_staged: 0,
        };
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

  it("resets Task Review to the same deep-linked queue on every navigation", async () => {
    window.history.replaceState(null, "", "/#tasks?queue=pending");
    const pendingTask = {
      id: "pending",
      session_id: "session-pending",
      source: "copilot",
      title: "Pending task",
      summary: "Pending task",
      status: "awaiting_confirmation",
      cwd: "/root",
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
      id: "completed",
      session_id: "session-completed",
      title: "Completed task",
      summary: "Completed task",
      status: "completed",
      completed_at: "2026-12-08T01:00:00Z",
    };
    const tasks = [pendingTask, completedTask];
    const fetchMock = vi.fn((url: string) => {
      const target = String(url);
      let payload: unknown = {};
      if (target.includes("/api/tasks/sync")) {
        payload = {
          tasks,
          reconciled: 0,
          obsidian_synced: 0,
          obsidian_status: "disabled",
          achievement_linked: 0,
          coach_staged: 0,
        };
      } else if (target.includes("/api/tasks")) {
        payload = tasks;
      } else if (target.includes("/api/attention")) {
        payload = {
          total_actionable: 1,
          items: [],
          counts: {
            waiting_agents: 0,
            task_reviews: 1,
            achievement_pending: 0,
            coach_pending: 0,
            skill_reviews: 0,
            obsidian_dirty: 0,
          },
        };
      } else if (target.includes("/api/session-counts")) {
        payload = { active: 0, previous: 0 };
      } else if (
        target.includes("/api/sessions") ||
        target.includes("/api/remote-sessions")
      ) {
        payload = [];
      } else if (target.includes("/api/processes")) {
        payload = {};
      } else if (target.includes("/api/control-plane")) {
        payload = { runtimes: [] };
      } else if (target.includes("/api/server-info")) {
        payload = { pid: 1, port: "5112" };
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

    expect(await screen.findByRole("heading", { name: "Pending task" }))
      .toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), {
      target: { value: "completed" },
    });
    fireEvent.change(screen.getByRole("searchbox", { name: "Search task reviews" }), {
      target: { value: "task" },
    });
    expect(screen.getByRole("heading", { name: "Completed task" })).toBeInTheDocument();

    window.dispatchEvent(new Event("agenteye:navigate"));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Pending task" })).toBeInTheDocument();
    });
    expect(screen.queryByRole("heading", { name: "Completed task" }))
      .not.toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search task reviews" }))
      .toHaveValue("task");
    vi.unstubAllGlobals();
  });

  it("removes session search and widgets from Task Review", async () => {
    const fetchMock = vi.fn((url: string) => {
      let payload: unknown = {};
      if (String(url).includes("/api/attention")) {
        payload = {
          total_actionable: 0, items: [],
          counts: { waiting_agents: 0, task_reviews: 0, achievement_pending: 0, coach_pending: 0 },
        };
      } else if (String(url).includes("/api/session-counts")) {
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
      } else if (String(url).includes("/api/tasks/sync")) {
        payload = {
          tasks: [],
          reconciled: 0,
          obsidian_synced: 0,
          obsidian_status: "disabled",
          achievement_linked: 0,
          coach_staged: 0,
        };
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
