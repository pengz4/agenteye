import { useMemo, useState } from "react";
import { evaluateAchievement } from "../api";
import type { AgentTask } from "../types";
import SessionConversationOverlay from "./SessionConversationOverlay";
import { showToast } from "./Toast";

interface TaskListProps {
  tasks: AgentTask[];
  presetQueue?: TaskQueue;
  statusFilter?: TaskStatusFilter;
  onStatusFilterChange?: (status: TaskStatusFilter) => void;
  pendingActions?: Record<string, string>;
  onConfirm: (id: string) => void;
  onReopen: (id: string) => void;
  onSplit: (id: string, title: string) => void;
  onMerge: (targetId: string, sourceId: string) => void;
  onRequestAchievement?: (id: string) => void;
  onEvaluateAchievement?: (id: string) => Promise<void>;
  onSkipAchievement?: (id: string) => void;
  onRequestCoach?: (id: string) => void;
  onSkipCoach?: (id: string) => void;
}

export type TaskQueue = "pending" | "achievement" | "coach" | "all";
export type TaskStatusFilter =
  | "pending"
  | "achievement_pending"
  | "coach_pending"
  | "completed"
  | "all";

export function taskStatusForQueue(queue: TaskQueue): TaskStatusFilter {
  if (queue === "pending") return "pending";
  if (queue === "achievement") return "achievement_pending";
  if (queue === "coach") return "coach_pending";
  return "all";
}

export function parseTaskQueue(hash = window.location.hash): TaskQueue {
  const value = new URLSearchParams(hash.split("?")[1] ?? "").get("queue");
  return value === "achievement" || value === "coach" || value === "all"
    ? value
    : "pending";
}

const TASK_STATUS: Record<
  AgentTask["status"],
  { label: string; tone: "review" | "blocked" | "completed" | "active" | "neutral" }
> = {
  active: { label: "Active", tone: "active" },
  awaiting_confirmation: { label: "Needs review", tone: "review" },
  blocked: { label: "Blocked", tone: "blocked" },
  completed: { label: "Completed", tone: "completed" },
  merged: { label: "Merged", tone: "neutral" },
};

function IntakeEvaluation({ launch }: { launch: () => Promise<void> }) {
  const [launching, setLaunching] = useState(false);
  const start = async () => {
    setLaunching(true);
    try {
      await launch();
      showToast("Copilot launch requested. Continue in the terminal.", "success");
    } catch (caught) {
      showToast(caught instanceof Error ? caught.message : "Could not open Copilot", "error");
    } finally {
      setLaunching(false);
    }
  };
  return (
    <button type="button" className="view-btn" disabled={launching} onClick={() => void start()}>
      {launching ? "Opening Copilot…" : "Evaluate Achievement Intake"}
    </button>
  );
}

function WorkflowProgress({ task }: { task: AgentTask }) {
  const taskComplete = task.status === "completed";
  const intakeNotRequired = taskComplete && task.achievement_status === "not_candidate";
  const intakeComplete = intakeNotRequired ||
    ["linked", "skipped"].includes(task.achievement_status);
  const coachComplete = intakeComplete && (
    intakeNotRequired ||
    task.coach_status === "off" ||
    task.coach_status === "generated" ||
    task.coach_status === "skipped"
  );
  const achievementOutcome =
    task.achievement_status === "linked" ? "Recorded"
      : task.achievement_status === "skipped" ? "Not Recorded"
        : intakeNotRequired ? "Not Required"
          : "";
  const coachOutcome =
    task.coach_status === "generated" ? "Generated"
      : task.coach_status === "skipped" ? "Skipped"
        : coachComplete ? "Not Required"
          : "";
  const steps = [
    { label: "Task Complete", complete: taskComplete, outcome: "" },
    { label: "Achievement Intake", complete: intakeComplete, outcome: achievementOutcome },
    { label: "Coach Practice", complete: coachComplete, outcome: coachOutcome },
  ];
  return (
    <ul className="task-workflow-progress" aria-label="Workflow progress">
      {steps.map((step) => (
        <li
          key={step.label}
          className={step.complete ? "is-complete" : "is-pending"}
          aria-label={`${step.label} ${step.complete ? "completed" : "pending"}`}
        >
          <span aria-hidden="true">·</span>
          {step.label}{step.complete && step.outcome ? ` — ${step.outcome}` : ""}
        </li>
      ))}
    </ul>
  );
}

const GENERIC_PROMPTS = [
  /^reply\s+exactly\s+ready\.?$/i,
  /^(continue|go ahead|please continue|resume|yes|ok|okay|done)\.?$/i,
  /^(继续|可以|好的|确认|执行|开始|好)[。！!？?]*$/u,
];

function isGenericPrompt(value: string): boolean {
  const normalized = value.trim();
  return GENERIC_PROMPTS.some((pattern) => pattern.test(normalized));
}

function projectName(task: AgentTask): string {
  if (task.repository) return task.repository.split("/").pop() || task.repository;
  return task.cwd.split(/[\\/]/).filter(Boolean).pop() || "Unknown project";
}

function displayTitle(task: AgentTask): string {
  const title = task.title.trim();
  const summary = task.summary?.trim() || "";
  if (title && !isGenericPrompt(title)) return title;
  if (summary && !isGenericPrompt(summary)) return summary;
  return `${projectName(task)} review`;
}

function identityParts(task: AgentTask): string {
  const project = projectName(task);
  const branch = task.branch ? ` · ${task.branch}` : "";
  const rawSessionId = task.session_id.replace(/^(cc:|scout:)/, "");
  const session = task.session_short_id || rawSessionId.slice(0, 6);
  return `${task.source} · ${project}${branch} · session ${session}`;
}

function groupKey(task: AgentTask): string {
  return (task.summary || task.title)
    .trim()
    .replace(/\s+/g, " ")
    .toLocaleLowerCase();
}

function TaskCard({
  task,
  tasks,
  pendingActions = {},
  onConfirm,
  onReopen,
  onSplit,
  onMerge,
  onRequestAchievement,
  onEvaluateAchievement = evaluateAchievement,
  onSkipAchievement,
  onRequestCoach,
  onSkipCoach,
  onViewSession,
}: TaskListProps & { task: AgentTask; onViewSession: (task: AgentTask) => void }) {
  const pendingLabel = pendingActions[task.id];
  const isPending = Boolean(pendingLabel);
  const status = task.coach_status === "needs_confirmation"
    ? { label: "Coach Pending", tone: "review" as const }
    : task.coach_status === "pending"
      ? { label: "Coach Requested", tone: "review" as const }
    : task.status === "completed" && (
        task.achievement_status === "candidate" ||
        task.achievement_status === "pending_intake"
      )
      ? { label: "Intake Pending", tone: "review" as const }
      : TASK_STATUS[task.status];
  const mergeOptions = tasks.filter(
    (candidate) =>
      candidate.id !== task.id &&
      candidate.session_id === task.session_id &&
      (candidate.status === "awaiting_confirmation" ||
        candidate.status === "blocked"),
  );
  const split = () => {
    const title = window.prompt("Title for the new task");
    if (title?.trim()) onSplit(task.id, title.trim());
  };
  const title = displayTitle(task);
  const latestPrompt = task.summary || task.title;

  return (
    <article className="session-card task-review-card">
      <div className="task-review-card-head">
        <div className="task-review-content">
          <div className="task-review-identity">{identityParts(task)}</div>
          <h3>{title}</h3>
          {latestPrompt && (
            <p className="task-review-prompt">
              <span>{isGenericPrompt(latestPrompt) ? "Latest prompt" : "Summary"}</span>
              {latestPrompt}
            </p>
          )}
          <div className="task-review-meta">
            <span>Started {task.start_date}</span>
            <span>Turn {task.last_turn_index + 1}</span>
            <span>Updated {new Date(task.updated_at).toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            })}</span>
          </div>
          {task.obsidian_path && (
            <div className="task-review-reference">
              Obsidian: {task.obsidian_path}
            </div>
          )}
          <WorkflowProgress task={task} />
          {task.achievement_status === "skipped" && (
            <div className="task-review-reference">Achievement skipped</div>
          )}
          {task.coach_status === "pending" && (
            <div className="task-review-note is-warn">AI Coach practice pending</div>
          )}
        </div>
        <span
          className={`task-status-pill task-status-${status.tone}`}
          role="status"
          aria-label={`Task status: ${status.label}`}
        >
          <span className="task-status-dot" aria-hidden="true" />
          {status.label}
        </span>
      </div>

      <div className="task-review-actions">
        {isPending && (
          <div
            className="task-pending-status"
            role="status"
            aria-label={`Task action: ${pendingLabel}`}
            aria-live="polite"
          >
            <span className="task-pending-spinner" aria-hidden="true" />
            {pendingLabel}
          </div>
        )}
        <button
          className="view-btn"
          aria-label="View session"
          onClick={() => onViewSession(task)}
        >
          View session
        </button>
        {task.status === "completed" ? (
          <button
            className="view-btn"
            aria-label="Reopen task"
            onClick={() => onReopen(task.id)}
            disabled={isPending}
          >
            {pendingLabel || "Reopen"}
          </button>
        ) : (
          <button
            className="view-btn"
            aria-label={pendingLabel || "Task Complete"}
            onClick={() => onConfirm(task.id)}
            disabled={isPending}
          >
            {pendingLabel || "Task Complete"}
          </button>
        )}
        <button
          className="view-btn"
          aria-label="Split into new task"
          onClick={split}
          disabled={isPending}
        >
          Split
        </button>
        {mergeOptions.length > 0 && (
          <select
            className="palette-select"
            aria-label="Merge with task"
            defaultValue=""
            disabled={isPending}
            onChange={(event) => {
              if (event.target.value) onMerge(task.id, event.target.value);
            }}
          >
            <option value="" disabled>Merge with…</option>
            {mergeOptions.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {displayTitle(candidate)}
              </option>
            ))}
          </select>
        )}
        {task.status === "completed" &&
          (task.achievement_status === "candidate" ||
            task.achievement_status === "pending_intake") && (
          <button
            className="view-btn"
            aria-label="Skip Achievement Intake"
            onClick={() => onSkipAchievement?.(task.id)}
            disabled={isPending}
          >
            Skip Achievement Intake
          </button>
        )}
        {task.status === "completed" &&
          (task.achievement_status === "candidate" ||
            task.achievement_intake_state === "queued") &&
          task.achievement_source_key && (
            <IntakeEvaluation launch={() => onEvaluateAchievement(task.id)} />
          )}
        {task.status === "completed" && task.achievement_intake_state === "not_queued" &&
          onRequestAchievement && (
            <button type="button" className="view-btn" disabled={isPending}
              onClick={() => onRequestAchievement(task.id)}>
              Retry queueing
            </button>
          )}
        {task.status === "completed" && task.achievement_status === "skipped" && (
          <button
            className="view-btn"
            aria-label="Review achievement again"
            onClick={() => onRequestAchievement?.(task.id)}
            disabled={isPending}
          >
            Review Again
          </button>
        )}
        {task.achievement_status === "linked" &&
          task.coach_status === "needs_confirmation" && (
            <>
              <button
                className="view-btn"
                aria-label="Generate Coach Practice"
                onClick={() => onRequestCoach?.(task.id)}
                disabled={isPending}
              >
                Generate Coach Practice
              </button>
              <button
                className="view-btn"
                aria-label="Skip Coach Practice"
                onClick={() => onSkipCoach?.(task.id)}
                disabled={isPending}
              >
                Skip Coach Practice
              </button>
            </>
          )}
      </div>
    </article>
  );
}

export default function TaskList(props: TaskListProps) {
  const key = props.statusFilter === undefined
    ? props.presetQueue ?? "all"
    : "controlled";
  return <TaskListContent key={key} {...props} />;
}

function TaskListContent(props: TaskListProps) {
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("all");
  const [localStatus, setLocalStatus] = useState<TaskStatusFilter>(
    () => taskStatusForQueue(props.presetQueue ?? "all"),
  );
  const status = props.statusFilter ?? localStatus;
  const setStatus = (next: TaskStatusFilter) => {
    if (props.statusFilter === undefined) setLocalStatus(next);
    props.onStatusFilterChange?.(next);
  };
  const [conversationTask, setConversationTask] = useState<AgentTask | null>(null);

  const reviewableTasks = useMemo(
    () => props.tasks.filter((task) =>
      task.status === "awaiting_confirmation" ||
      task.status === "blocked" ||
      task.status === "completed"
    ),
    [props.tasks],
  );

  const visible = useMemo(
    () =>
      reviewableTasks
        .filter((task) => {
          if (status === "all") return true;
          if (status === "pending") {
            return task.status === "awaiting_confirmation" || task.status === "blocked";
          }
          if (status === "achievement_pending") {
            return task.achievement_status === "candidate" ||
              task.achievement_status === "pending_intake";
          }
          if (status === "coach_pending") {
            return task.coach_status === "needs_confirmation";
          }
          if (status === "completed") {
            return task.status === "completed" &&
              task.achievement_status !== "candidate" &&
              task.achievement_status !== "pending_intake" &&
              task.coach_status !== "needs_confirmation" &&
              task.coach_status !== "pending";
          }
          return task.status === status;
        })
        .filter((task) => source === "all" || task.source === source)
        .filter((task) => {
          const needle = query.trim().toLocaleLowerCase();
          if (!needle) return true;
          return [
            displayTitle(task),
            task.title,
            task.summary,
            task.repository,
            task.branch,
            task.session_id,
            task.cwd,
          ].some((value) => String(value || "").toLocaleLowerCase().includes(needle));
        })
        .sort((a, b) => {
          const aCompleted = a.status === "completed";
          const bCompleted = b.status === "completed";
          if (aCompleted !== bCompleted) return aCompleted ? 1 : -1;
          return aCompleted
            ? a.updated_at.localeCompare(b.updated_at)
            : b.updated_at.localeCompare(a.updated_at);
        }),
    [reviewableTasks, query, source, status],
  );

  const groups = useMemo(() => {
    const result = new Map<string, AgentTask[]>();
    visible.forEach((task) => {
      const key = `${task.status}:${groupKey(task)}`;
      const existing = result.get(key) || [];
      existing.push(task);
      result.set(key, existing);
    });
    return [...result.values()];
  }, [visible]);

  const availableSources = [...new Set(props.tasks.map((task) => task.source))];

  return (
    <>
      <div className="task-review-toolbar">
        <label className="task-review-search">
          <span>Search reviews</span>
          <input
            type="search"
            aria-label="Search task reviews"
            placeholder="Task, project, branch, or session…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <label>
          <span>Status</span>
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value as TaskStatusFilter)}
          >
            <option value="pending">Task Review Pending</option>
            <option value="achievement_pending">Achievement Intake Pending</option>
            <option value="coach_pending">Coach Confirmation Pending</option>
            <option value="completed">Completed</option>
            <option value="all">All Tasks</option>
          </select>
        </label>
        <label>
          <span>Agent</span>
          <select value={source} onChange={(event) => setSource(event.target.value)}>
            <option value="all">All agents</option>
            {availableSources.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <strong className="task-review-count">{visible.length} of {reviewableTasks.length}</strong>
      </div>

      {visible.length === 0 ? (
        <div className="empty-state">No tasks need review.</div>
      ) : (
        <div className="task-review-list">
          {groups.map((group) => (
            <section
              className={`task-review-group ${group.length > 1 ? "is-duplicate" : ""}`}
              key={group.map((task) => task.id).join(":")}
            >
              {group.length > 1 && (
                <div className="task-review-group-head">
                  <strong>{group.length} matching reviews</strong>
                  <span>{group[0].summary || group[0].title}</span>
                </div>
              )}
              {group.map((task) => (
                <TaskCard
                  key={task.id}
                  task={task}
                  {...props}
                  onViewSession={setConversationTask}
                />
              ))}
            </section>
          ))}
        </div>
      )}

      {conversationTask && (
        <SessionConversationOverlay
          key={conversationTask.id}
          task={conversationTask}
          title={displayTitle(conversationTask)}
          onClose={() => setConversationTask(null)}
        />
      )}
    </>
  );
}
