from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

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
        "label": "Achievements ready for intake",
        "detail": "Review candidate achievements and finish pending intake.",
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


def _count_tasks(tasks: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "task_reviews": sum(
            task.get("status") in {"awaiting_confirmation", "blocked"} for task in tasks
        ),
        "achievement_pending": sum(
            task.get("achievement_status") in {"candidate", "pending_intake"} for task in tasks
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
) -> dict[str, Any]:
    task_counts = _count_tasks(tasks)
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
    generated_at = now or datetime.now(UTC)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)

    return {
        "generated_at": generated_at.isoformat(),
        "total_actionable": sum(counts.values()),
        "items": items,
        "counts": counts,
    }
