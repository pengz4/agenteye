import { useCallback, useEffect, useRef, useState } from "react";
import {
  confirmTask,
  fetchTasks,
  mergeTasks,
  requestAchievementReview,
  requestCoachPractice,
  skipCoachPractice,
  reopenTask,
  skipAchievement,
  splitTask,
  syncTasks,
} from "../api";
import type { AgentTask } from "../types";
import { showToast } from "../components/Toast";


const TASK_POLL_MS = 5000;

export function useTasks(
  {
    enabled = true,
    reconcileOnEnable = false,
  }: { enabled?: boolean; reconcileOnEnable?: boolean } = {},
) {
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pendingActions, setPendingActions] = useState<Record<string, string>>({});
  const pendingTaskIds = useRef(new Set<string>());

  const refresh = useCallback(async (reconcile = false) => {
    try {
      const nextTasks = reconcile
        ? (await syncTasks()).tasks
        : await fetchTasks();
      setTasks(nextTasks);
      setError(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Task sync failed");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }

    let timer: ReturnType<typeof window.setInterval> | null = null;
    const stop = () => {
      if (timer !== null) {
        window.clearInterval(timer);
        timer = null;
      }
    };
    const start = () => {
      if (timer === null) {
        timer = window.setInterval(() => void refresh(false), TASK_POLL_MS);
      }
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void refresh(false);
        start();
      } else {
        stop();
      }
    };

    setLoading(true);
    void refresh(reconcileOnEnable);
    if (document.visibilityState === "visible") start();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      stop();
    };
  }, [enabled, reconcileOnEnable, refresh]);

  const runAction = useCallback(async (
    id: string,
    label: string,
    action: () => Promise<AgentTask>,
    success: string,
    relatedIds: string[] = [],
  ) => {
    const lockedIds = [...new Set([id, ...relatedIds])];
    if (lockedIds.some((taskId) => pendingTaskIds.current.has(taskId))) return;
    lockedIds.forEach((taskId) => pendingTaskIds.current.add(taskId));
    setPendingActions((current) => ({
      ...current,
      ...Object.fromEntries(lockedIds.map((taskId) => [taskId, label])),
    }));
    try {
      await action();
      await refresh();
      showToast(success, "success");
    } catch (caught) {
      const detail = caught instanceof Error ? `: ${caught.message}` : "";
      showToast(`Task update failed${detail}`, "error");
    } finally {
      lockedIds.forEach((taskId) => pendingTaskIds.current.delete(taskId));
      setPendingActions((current) => {
        const next = { ...current };
        lockedIds.forEach((taskId) => delete next[taskId]);
        return next;
      });
    }
  }, [refresh]);

  return {
    tasks,
    refresh,
    loading,
    error,
    pendingActions,
    reviewCount: tasks.filter((task) =>
      task.status === "awaiting_confirmation" ||
      task.status === "blocked"
    ).length,
    confirm: (id: string) =>
      runAction(id, "Completing task…", async () => {
        const completed = await confirmTask(id);
        setTasks((current) => current.map((task) =>
          task.id === id ? { ...task, ...completed } : task
        ));
        try {
          return await requestAchievementReview(id);
        } catch {
          showToast(
            "Task completed. Achievement intake will retry automatically.",
            "info",
          );
          return completed;
        }
      }, "Task completed and queued for achievement intake"),
    reopen: (id: string) =>
      runAction(id, "Reopening…", () => reopenTask(id), "Task reopened"),
    split: (id: string, title: string) =>
      runAction(id, "Splitting…", () => splitTask(id, title), "Task split"),
    merge: (targetId: string, sourceId: string) =>
      runAction(
        targetId,
        "Merging…",
        () => mergeTasks(targetId, sourceId),
        "Tasks merged",
        [sourceId],
      ),
    requestAchievement: (id: string) =>
      runAction(
        id,
        "Requesting review…",
        () => requestAchievementReview(id),
        "Achievement request queued for evaluation",
      ),
    skipAchievement: (id: string) =>
      runAction(id, "Skipping…", () => skipAchievement(id), "Achievement skipped"),
    requestCoach: (id: string) =>
      runAction(
        id,
        "Generating practice…",
        () => requestCoachPractice(id),
        "Coach practice requested",
      ),
    skipCoach: (id: string) =>
      runAction(id, "Skipping…", () => skipCoachPractice(id), "Coach practice skipped"),
  };
}
