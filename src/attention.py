from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from .constants import TASK_SYNC_INTERVAL

IntakeState = Literal["queued", "waiting_to_queue", "not_queued", "unavailable"]

_ITEMS: dict[str, dict[str, str]] = {
    "waiting_agent": {
        "severity": "urgent",
        "label": "Agents waiting for input",
        "detail": "Return to a waiting agent before starting more work.",
        "target": "#active?state=waiting",
    },
    "task_review": {
        "severity": "attention",
        "label": "Tasks need review",
        "detail": "Confirm, reopen, split, or merge recent logical tasks.",
        "target": "#tasks?queue=pending",
    },
    "achievement_pending": {
        "severity": "attention",
        "label": "Achievement intake pending",
        "detail": "Review queued achievements and resume any request that still needs intake.",
        "target": "#tasks?queue=achievement",
    },
    "coach_pending": {
        "severity": "attention",
        "label": "Coach confirmations waiting",
        "detail": "Review staged coaching questions before generation.",
        "target": "#tasks?queue=coach",
    },
    "skill_review": {
        "severity": "info",
        "label": "Skill feedback needs review",
        "detail": "Review recurring skill issues and suggested improvements.",
        "target": "#skills",
    },
    "obsidian_drift": {
        "severity": "info",
        "label": "Obsidian changes need sync",
        "detail": "Review pending vault changes and commit a clean snapshot.",
        "target": "#obsidian",
    },
}

_SEVERITY_ORDER = {"urgent": 0, "attention": 1, "info": 2}
_KIND_ORDER = {kind: index for index, kind in enumerate(_ITEMS)}


def _safe_count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return max(0, int(value))


def achievement_intake_state(
    task: dict[str, Any], intake_keys: set[str] | None, now: datetime
) -> IntakeState | None:
    if task.get("achievement_status") != "pending_intake":
        return None
    key = task.get("achievement_source_key")
    if intake_keys is None or not key:
        return "unavailable"
    if key in intake_keys:
        return "queued"
    try:
        updated = datetime.fromisoformat(str(task.get("updated_at") or ""))
    except ValueError:
        return "unavailable"
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    if now - updated < timedelta(seconds=2 * TASK_SYNC_INTERVAL):
        return "waiting_to_queue"
    return "not_queued"


def _count_tasks(
    tasks: list[dict[str, Any]], intake_keys: set[str] | None, now: datetime
) -> dict[str, int]:
    return {
        "task_reviews": sum(
            task.get("status") in {"awaiting_confirmation", "blocked"} for task in tasks
        ),
        "achievement_pending": sum(
            task.get("status") == "completed"
            and task.get("achievement_status") in {"candidate", "pending_intake"}
            for task in tasks
        ),
        "coach_pending": sum(task.get("coach_status") == "needs_confirmation" for task in tasks),
    }


def _item(kind: str, count: int) -> dict[str, Any]:
    metadata = _ITEMS[kind]
    return {
        "kind": kind,
        "severity": metadata["severity"],
        "count": count,
        "label": metadata["label"],
        "detail": metadata["detail"],
        "target": metadata["target"],
    }


def build_attention_overview(
    *,
    tasks: list[dict[str, Any]],
    processes: dict[str, Any],
    skill_feedback: dict[str, Any],
    obsidian: dict[str, Any],
    now: datetime | None = None,
    intake_keys: set[str] | None = None,
) -> dict[str, Any]:
    generated_at = now or datetime.now(UTC)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    task_counts = _count_tasks(tasks, intake_keys, generated_at)
    git = obsidian.get("git", {}) if isinstance(obsidian.get("git", {}), dict) else {}
    counts = {
        "waiting_agents": sum(
            isinstance(process, dict) and process.get("state") == "waiting"
            for process in processes.values()
        ),
        "task_reviews": task_counts["task_reviews"],
        "achievement_pending": task_counts["achievement_pending"],
        "coach_pending": task_counts["coach_pending"],
        "skill_reviews": _safe_count(skill_feedback.get("pending_count")),
        "obsidian_dirty": _safe_count(git.get("dirty_count")),
    }
    count_to_kind = {
        "waiting_agents": "waiting_agent",
        "task_reviews": "task_review",
        "achievement_pending": "achievement_pending",
        "coach_pending": "coach_pending",
        "skill_reviews": "skill_review",
        "obsidian_dirty": "obsidian_drift",
    }
    items = [
        _item(kind, count)
        for count_name, kind in count_to_kind.items()
        if (count := counts[count_name]) > 0
    ]
    items.sort(key=lambda item: (_SEVERITY_ORDER[item["severity"]], _KIND_ORDER[item["kind"]]))
    return {
        "generated_at": generated_at.isoformat(),
        "total_actionable": sum(counts.values()),
        "items": items,
        "counts": counts,
    }
