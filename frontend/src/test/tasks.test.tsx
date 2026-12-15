import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import TaskList, { parseTaskQueue } from "../components/TaskList";
import { ToastContainer } from "../components/Toast";
import type { AgentTask } from "../types";
import themeCss from "../themes.css?raw";


const task = (overrides: Partial<AgentTask> = {}): AgentTask => ({
  id: "task-1",
  session_id: "session-1",
  source: "copilot",
  title: "Build the dashboard",
  summary: "Add Obsidian synchronization",
  status: "awaiting_confirmation",
  cwd: "/root/project",
  start_date: "2026-11-20",
  last_activity_date: "2026-11-20",
  last_turn_index: 0,
  created_at: "2026-11-20T08:00:00Z",
  updated_at: "2026-11-20T08:10:00Z",
  completed_at: null,
  obsidian_path: "AgentEye/Tasks/task.md",
  merged_into: null,
  achievement_status: "candidate",
  achievement_source_key: "task:task-1",
  achievement_ref: null,
  coach_status: "off",
  ...overrides,
});


describe("TaskList", () => {
  it("does not delay hover feedback on action controls", () => {
    expect(themeCss).not.toMatch(/\.view-btn:hover[^}]*transition-delay:\s*0\.4s/);
    expect(themeCss).not.toMatch(/\.copy-btn:hover[^}]*transition-delay:\s*0\.4s/);
    expect(themeCss).not.toMatch(/\.focus-btn:hover[^}]*transition-delay:\s*0\.4s/);
  });

  it("launches only the selected queued intake without a manual prompt", async () => {
    let failLaunch: (reason: Error) => void = () => {};
    const launch = vi.fn(() => new Promise<void>((_, reject) => { failLaunch = reject; }));
    const skip = vi.fn();
    render(
      <>
      <ToastContainer />
      <TaskList
        presetQueue="achievement"
        tasks={[task({
          status: "completed",
          achievement_status: "pending_intake",
          achievement_intake_state: "queued",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestAchievement={vi.fn()}
        onSkipAchievement={skip}
        onEvaluateAchievement={launch}
      />
      </>,
    );

    const workflow = within(screen.getByRole("list", { name: "Workflow progress" }));
    expect(workflow.getByRole("listitem", { name: "Task Complete completed" }))
      .toHaveClass("is-complete");
    expect(workflow.getByRole("listitem", { name: "Achievement Intake pending" }))
      .toHaveClass("is-pending");
    expect(workflow.getByRole("listitem", { name: "Coach Practice pending" }))
      .toHaveClass("is-pending");
    expect(screen.getByRole("status", { name: "Task status: Intake Pending" }))
      .toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "Task status: Completed" }))
      .not.toBeInTheDocument();
    expect(screen.queryByText("Use a prompt instead")).not.toBeInTheDocument();
    const evaluate = screen.getByRole("button", { name: "Evaluate Achievement Intake" });
    fireEvent.click(evaluate);
    expect(launch).toHaveBeenCalledExactlyOnceWith("task-1");
    expect(evaluate).toBeDisabled();
    failLaunch(new Error("Terminal unavailable"));
    expect(await screen.findByText(/Terminal unavailable/)).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Copilot intake prompt" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Evaluate Achievement Intake" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Retry queueing" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Skip Achievement Intake" }));
    expect(skip).toHaveBeenCalledExactlyOnceWith("task-1");
  });

  it("offers to retry confirmed missing intake without claiming to evaluate it", () => {
    const retry = vi.fn();
    render(
      <TaskList
        presetQueue="achievement"
        tasks={[task({
          status: "completed",
          achievement_status: "pending_intake",
          achievement_intake_state: "not_queued",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestAchievement={retry}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Retry queueing" }));
    expect(retry).toHaveBeenCalledWith("task-1");
    expect(screen.queryByText("Evaluate Achievement Intake")).not.toBeInTheDocument();
  });

  it("shows Achievement Intake immediately for a just-completed candidate", async () => {
    const evaluate = vi.fn(() => Promise.resolve());
    const skip = vi.fn();
    render(
      <TaskList
        presetQueue="achievement"
        tasks={[task({
          status: "completed",
          achievement_status: "candidate",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onEvaluateAchievement={evaluate}
        onSkipAchievement={skip}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Evaluate Achievement Intake" }));
    expect(evaluate).toHaveBeenCalledExactlyOnceWith("task-1");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Evaluate Achievement Intake" }))
        .toBeEnabled(),
    );
    expect(screen.getByRole("button", { name: "Skip Achievement Intake" })).toBeVisible();
  });
  it("opens each Today queue without hiding completed achievement or coach work", () => {
    const tasks = [
      task({ id: "pending", title: "Pending task", status: "awaiting_confirmation" }),
      task({ id: "blocked", title: "Blocked task", status: "blocked" }),
      task({
        id: "achievement",
        title: "Queued achievement",
        status: "completed",
        achievement_status: "pending_intake",
      }),
      task({
        id: "coach",
        title: "Coach confirmation",
        status: "completed",
        achievement_status: "linked",
        coach_status: "needs_confirmation",
      }),
      task({
        id: "unrelated",
        title: "Unrelated pending task",
        status: "active",
        achievement_status: "not_candidate",
      }),
    ];
    const props = {
      tasks,
      onConfirm: vi.fn(),
      onReopen: vi.fn(),
      onSplit: vi.fn(),
      onMerge: vi.fn(),
    };
    const { rerender } = render(<TaskList {...props} presetQueue="achievement" />);
    expect(screen.getByRole("heading", { name: "Queued achievement" }))
      .toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Unrelated pending task" }))
      .not.toBeInTheDocument();

    rerender(<TaskList {...props} presetQueue="pending" />);
    expect(screen.getByRole("heading", { name: "Pending task" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Blocked task" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Queued achievement" }))
      .not.toBeInTheDocument();

    rerender(<TaskList {...props} presetQueue="coach" />);
    expect(screen.getByRole("heading", { name: "Coach confirmation" }))
      .toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Status" }))
      .toHaveDisplayValue("Coach Confirmation Pending");
    expect(screen.getByRole("status", { name: "Task status: Coach Pending" }))
      .toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Queued achievement" }))
      .not.toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), {
      target: { value: "pending" },
    });
    expect(screen.getByRole("heading", { name: "Pending task" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Coach confirmation" }))
      .not.toBeInTheDocument();
  });

  it("parses deep-link queues and defaults a bare task URL to pending", () => {
    expect(parseTaskQueue("#tasks?queue=achievement")).toBe("achievement");
    expect(parseTaskQueue("#tasks?queue=coach")).toBe("coach");
    expect(parseTaskQueue("#tasks?queue=pending")).toBe("pending");
    expect(parseTaskQueue("#tasks")).toBe("pending");
    expect(parseTaskQueue("#tasks?queue=unknown")).toBe("pending");
  });

  it("lets the status filter show completed work inside the pending default queue", () => {
    render(
      <TaskList
        presetQueue="pending"
        tasks={[
          task({ id: "pending", title: "Pending task" }),
          task({
            id: "completed",
            title: "Completed task",
            status: "completed",
            completed_at: "2026-11-20T12:00:00Z",
            achievement_status: "linked",
          }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByRole("combobox", { name: /status/i }), {
      target: { value: "completed" },
    });
    expect(screen.getByRole("heading", { name: "Completed task" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Pending task" })).not.toBeInTheDocument();
  });

  it("offers action-oriented status filters and filters queued intake", () => {
    render(
      <TaskList
        presetQueue="pending"
        tasks={[
          task({
            id: "review",
            title: "Review pending task",
            achievement_status: "not_candidate",
          }),
          task({
            id: "intake",
            title: "Achievement intake task",
            status: "completed",
            achievement_status: "pending_intake",
            achievement_intake_state: "queued",
          }),
          task({
            id: "finished",
            title: "Finished task",
            status: "completed",
            achievement_status: "linked",
          }),
          task({
            id: "coach-final",
            title: "Coach confirmation task",
            status: "completed",
            achievement_status: "linked",
            coach_status: "needs_confirmation",
          }),
          task({
            id: "coach-requested",
            title: "Coach requested task",
            status: "completed",
            achievement_status: "linked",
            coach_status: "pending",
          }),
          task({ id: "blocked", title: "Blocked task", status: "blocked" }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    const filter = screen.getByRole("combobox", { name: "Status" });
    expect(filter).toHaveDisplayValue("Task Review Pending");
    expect(screen.queryByRole("option", { name: "Blocked" })).not.toBeInTheDocument();
    fireEvent.change(filter, { target: { value: "achievement_pending" } });
    expect(screen.getByRole("heading", { name: "Achievement intake task" }))
      .toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Review pending task" }))
      .not.toBeInTheDocument();

    fireEvent.change(filter, { target: { value: "completed" } });
    expect(screen.getByRole("heading", { name: "Finished task" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Achievement intake task" }))
      .not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Coach confirmation task" }))
      .not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Coach requested task" }))
      .not.toBeInTheDocument();
  });

  it("shows awaiting confirmation tasks and completes one", () => {
    const confirm = vi.fn();
    render(
      <TaskList
        tasks={[task()]}
        onConfirm={confirm}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(screen.getByText("Build the dashboard")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Task Complete" }));
    expect(confirm).toHaveBeenCalledWith("task-1");
  });

  it("shows stable session identity and groups matching prompts", () => {
    const duplicate = {
      ...task({
        id: "task-2",
        session_id: "session-2",
      }),
      repository: "porsche/personal-agent-skills",
      branch: "main",
      session_short_id: "sessio",
    } as AgentTask;
    const first = {
      ...task({
        title: "Reply exactly READY.",
        summary: "Reply exactly READY.",
      }),
      repository: "porsche/personal-agent-skills",
      branch: "main",
      session_short_id: "sessio",
    } as AgentTask;
    const second = {
      ...duplicate,
      title: "Reply exactly READY.",
      summary: "Reply exactly READY.",
    };

    render(
      <TaskList
        tasks={[first, second]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(screen.getByText("2 matching reviews")).toBeInTheDocument();
    expect(screen.getAllByText(/personal-agent-skills · main/)).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "View session" })).toHaveLength(2);
  });

  it("loads session conversation only after the card is expanded", async () => {
    const mockFetch = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({
          turns: [{
            turn_index: 4,
            user_message: "Fix the task review context",
            assistant_response: "Implemented the session drawer.",
          }],
          has_earlier: true,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({
          turns: [{
            turn_index: 3,
            user_message: "Improve the Task Review identity",
            assistant_response: "Added session metadata.",
          }],
          has_earlier: false,
        }),
      });
    vi.stubGlobal("fetch", mockFetch);

    render(
      <TaskList
        tasks={[task()]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(mockFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "View session" }));
    expect(await screen.findByRole("dialog", { name: "Session conversation" }))
      .toBeInTheDocument();
    expect(await screen.findByText("Fix the task review context")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load earlier" }));
    expect(await screen.findByText("Improve the Task Review identity")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load earlier" })).not.toBeInTheDocument();

    const dialog = screen.getByRole("dialog", { name: "Session conversation" });
    const initialLeft = dialog.style.left;
    fireEvent.pointerDown(screen.getByLabelText("Drag session conversation"), {
      clientX: 100,
      clientY: 100,
      pointerId: 1,
    });
    fireEvent.pointerMove(window, { clientX: 40, clientY: 70 });
    expect(dialog.style.left).not.toBe(initialLeft);

    await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));
    vi.unstubAllGlobals();
    const status = screen.getByRole("status", { name: "Task status: Needs review" });
    expect(status).toHaveClass("task-status-review");
  });

  it("shows and disables a task while its action is processing", () => {
    render(
      <TaskList
        tasks={[task()]}
        pendingActions={{ "task-1": "Completing task…" }}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    const confirm = screen.getByRole("button", { name: "Completing task…" });
    expect(confirm).toBeDisabled();
    expect(screen.getByRole("button", { name: "Split into new task" })).toBeDisabled();
    expect(screen.getByRole("status", { name: "Task action: Completing task…" }))
      .toHaveTextContent("Completing task…");
  });

  it("lets a completed task be reopened", () => {
    const reopen = vi.fn();
    render(
      <TaskList
        tasks={[task({ status: "completed", completed_at: "2026-11-20T09:00:00Z" })]}
        onConfirm={vi.fn()}
        onReopen={reopen}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Reopen task" }));
    expect(reopen).toHaveBeenCalledWith("task-1");
  });

  it("submits a split title", () => {
    const split = vi.fn();
    vi.stubGlobal("prompt", vi.fn().mockReturnValue("Write documentation"));
    render(
      <TaskList
        tasks={[task()]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={split}
        onMerge={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Split into new task" }));
    expect(split).toHaveBeenCalledWith("task-1", "Write documentation");
    vi.unstubAllGlobals();
  });

  it("does not retain the previous session while switching conversations", async () => {
    let resolveSecond: (value: {
      ok: boolean;
      status: number;
      json: () => Promise<unknown>;
    }) => void = () => {};
    const secondResponse = new Promise<{
      ok: boolean;
      status: number;
      json: () => Promise<unknown>;
    }>((resolve) => {
      resolveSecond = resolve;
    });
    const mockFetch = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: () => Promise.resolve({
          turns: [{
            turn_index: 0,
            user_message: "First session context",
            assistant_response: "First response",
          }],
          has_earlier: false,
        }),
      })
      .mockReturnValueOnce(secondResponse);
    vi.stubGlobal("fetch", mockFetch);

    render(
      <TaskList
        tasks={[
          task({
            id: "switch-task-1",
            session_id: "switch-session-1",
          }),
          task({
            id: "switch-task-2",
            session_id: "switch-session-2",
            title: "Second task",
            summary: "Second task summary",
          }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    fireEvent.click(screen.getAllByRole("button", { name: "View session" })[0]);
    expect(await screen.findByText("First session context")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "View session" })[1]);
    expect(screen.queryByText("First session context")).not.toBeInTheDocument();
    expect(screen.getByText("Loading conversation…")).toBeInTheDocument();

    resolveSecond({
      ok: true,
      status: 200,
      json: () => Promise.resolve({
        turns: [{
          turn_index: 0,
          user_message: "Second session context",
          assistant_response: "Second response",
        }],
        has_earlier: false,
      }),
    });
    expect(await screen.findByText("Second session context")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("merges another pending task in the same session", () => {
    const merge = vi.fn();
    render(
      <TaskList
        tasks={[task(), task({ id: "task-2", title: "Docs" })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={merge}
      />,
    );

    fireEvent.change(screen.getAllByLabelText("Merge with task")[0], {
      target: { value: "task-2" },
    });
    expect(merge).toHaveBeenCalledWith("task-1", "task-2");
  });

  it("does not offer an already merged task as a merge target", () => {
    render(
      <TaskList
        tasks={[
          task(),
          task({
            id: "task-merged",
            title: "Already merged",
            status: "merged",
            merged_into: "task-1",
          }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(screen.queryByLabelText("Merge with task")).not.toBeInTheDocument();
  });

  it("shows an empty state", () => {
    render(
      <TaskList
        tasks={[]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );
    expect(screen.getByText(/No tasks need review/)).toBeInTheDocument();
  });

  it("counts only reviewable tasks in the All Tasks total", () => {
    render(
      <TaskList
        presetQueue="all"
        tasks={[
          task({ id: "pending" }),
          task({ id: "completed", status: "completed", achievement_status: "linked" }),
          task({ id: "active", status: "active", title: "Active task" }),
          task({ id: "merged", status: "merged", title: "Merged task" }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(screen.getByText("2 of 2")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Active task" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Merged task" })).not.toBeInTheDocument();
  });

  it("keeps completed tasks after every unfinished task", () => {
    render(
      <TaskList
        tasks={[
          task({
            id: "completed-newest",
            title: "Completed newest",
            status: "completed",
            achievement_status: "linked",
            completed_at: "2026-11-20T12:00:00Z",
            updated_at: "2026-11-20T12:00:00Z",
          }),
          task({
            id: "blocked",
            title: "Blocked older",
            status: "blocked",
            updated_at: "2026-11-20T10:00:00Z",
          }),
          task({
            id: "awaiting",
            title: "Awaiting older",
            status: "awaiting_confirmation",
            updated_at: "2026-11-20T09:00:00Z",
          }),
          task({
            id: "completed-oldest",
            title: "Completed oldest",
            status: "completed",
            achievement_status: "linked",
            completed_at: "2026-11-20T08:00:00Z",
            updated_at: "2026-11-20T08:00:00Z",
          }),
        ]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(
      screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent),
    ).toEqual([
      "Blocked older",
      "Awaiting older",
      "Completed oldest",
      "Completed newest",
    ]);
    expect(screen.getAllByRole("status", { name: "Task status: Completed" }))
      .toHaveLength(2);
    expect(screen.getByRole("status", { name: "Task status: Blocked" }))
      .toHaveClass("task-status-blocked");
  });

  it("keeps candidate intake automatic and only offers skip", () => {
    const request = vi.fn();
    render(
      <TaskList
        tasks={[task({ status: "completed" })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestAchievement={request}
      />,
    );

    expect(screen.queryByRole("button", { name: "Request achievement review" }))
      .not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Skip Achievement Intake" })).toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it("shows linked achievement and asks before coach generation", () => {
    const coach = vi.fn();
    const skipCoach = vi.fn();
    render(
      <TaskList
        tasks={[task({
          status: "completed",
          achievement_status: "linked",
          achievement_ref: "### 2026-11-20 — Agent workflow",
          coach_status: "needs_confirmation",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestCoach={coach}
        onSkipCoach={skipCoach}
      />,
    );

    const workflow = within(screen.getByRole("list", { name: "Workflow progress" }));
    expect(workflow.getByRole("listitem", { name: "Task Complete completed" }))
      .toHaveClass("is-complete");
    expect(workflow.getByRole("listitem", { name: "Achievement Intake completed" }))
      .toHaveClass("is-complete");
    expect(workflow.getByRole("listitem", { name: "Coach Practice pending" }))
      .toHaveClass("is-pending");
    expect(screen.queryByRole("button", { name: "Coach Practice" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate Coach Practice" }));
    expect(coach).toHaveBeenCalledWith("task-1");
    fireEvent.click(screen.getByRole("button", { name: "Skip Coach Practice" }));
    expect(skipCoach).toHaveBeenCalledWith("task-1");
  });

  it("shows coach work as requested until generation finishes", () => {
    render(
      <TaskList
        presetQueue="all"
        tasks={[task({
          status: "completed",
          achievement_status: "linked",
          coach_status: "pending",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    expect(screen.getByRole("status", { name: "Task status: Coach Requested" }))
      .toBeInTheDocument();
  });

  it("marks non-candidate completed tasks as fully complete", () => {
    render(
      <TaskList
        presetQueue="all"
        tasks={[task({
          status: "completed",
          achievement_status: "not_candidate",
          coach_status: "off",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    const workflow = within(screen.getByRole("list", { name: "Workflow progress" }));
    for (const label of ["Task Complete", "Achievement Intake", "Coach Practice"]) {
      expect(workflow.getByRole("listitem", { name: `${label} completed` }))
        .toHaveClass("is-complete");
    }
    expect(workflow.getByText("Achievement Intake — Not Required")).toBeVisible();
    expect(workflow.getByText("Coach Practice — Not Required")).toBeVisible();
  });

  it("shows recorded and generated outcomes in completed workflow steps", () => {
    render(
      <TaskList
        presetQueue="all"
        tasks={[task({
          status: "completed",
          achievement_status: "linked",
          coach_status: "generated",
        })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
      />,
    );

    const workflow = within(screen.getByRole("list", { name: "Workflow progress" }));
    expect(workflow.getByText("Achievement Intake — Recorded")).toBeVisible();
    expect(workflow.getByText("Coach Practice — Generated")).toBeVisible();
  });

  it("allows skipping a candidate and reviewing it again later", () => {
    const review = vi.fn();
    const skip = vi.fn();
    const { rerender } = render(
      <TaskList
        tasks={[task({ status: "completed", achievement_status: "skipped" })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestAchievement={review}
        onSkipAchievement={skip}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Review achievement again" }));
    expect(review).toHaveBeenCalledWith("task-1");

    rerender(
      <TaskList
        tasks={[task({ status: "completed", achievement_status: "candidate" })]}
        onConfirm={vi.fn()}
        onReopen={vi.fn()}
        onSplit={vi.fn()}
        onMerge={vi.fn()}
        onRequestAchievement={review}
        onSkipAchievement={skip}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Skip Achievement Intake" }));
    expect(skip).toHaveBeenCalledWith("task-1");
  });
});
