"""Safe overview and acknowledgement helpers for the skill feedback ledger."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .constants import SKILL_FEEDBACK_ROOT

_DEFAULT_WINDOW_DAYS = 7
_DEFAULT_THRESHOLD = 5
_RECENT_ISSUE_LIMIT = 50
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{24}$")
_ALLOWED_STATUSES = {"pending", "acknowledged", "expired"}
_ALLOWED_ISSUE_TYPES = {
    "tool_failure",
    "missing_resource",
    "performance",
    "user_correction",
    "skill_selection",
}
_ACKNOWLEDGE_LOCK = threading.Lock()


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _safe_recommendation(value: Any, cutoff: datetime) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    fingerprint = str(value.get("fingerprint") or "")
    status = str(value.get("status") or "")
    if not _FINGERPRINT_RE.fullmatch(fingerprint) or status not in _ALLOWED_STATUSES:
        return None
    count = _safe_int(value.get("count"), 0)
    window_days = _safe_int(value.get("window_days"), _DEFAULT_WINDOW_DAYS)
    threshold = _safe_int(value.get("threshold"), _DEFAULT_THRESHOLD)
    if count is None or window_days is None or threshold is None:
        return None
    issue_type = str(value.get("issue_type") or "")
    if issue_type not in _ALLOWED_ISSUE_TYPES:
        return None
    last_seen = _parse_timestamp(value.get("last_seen_at"))
    first_seen = _parse_timestamp(value.get("first_seen_at"))
    if status == "pending" and (
        last_seen is None or last_seen < cutoff or max(0, count) < max(1, threshold)
    ):
        status = "expired"
    skill = _safe_identifier(value.get("skill"), "unknown-skill")
    return {
        "fingerprint": fingerprint,
        "skill": skill,
        "issue_type": issue_type,
        "summary": _generic_summary(issue_type),
        "count": max(0, count),
        "window_days": max(1, window_days),
        "threshold": max(1, threshold),
        "first_seen_at": first_seen.isoformat() if first_seen else "",
        "last_seen_at": last_seen.isoformat() if last_seen else "",
        "status": status,
        "suggested_action": (f"Review {skill} with darwin-skill after explicit confirmation."),
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _safe_int(value: Any, default: int) -> int | None:
    if value is None:
        return default
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_identifier(value: Any, fallback: str, maximum: int = 80) -> str:
    candidate = str(value or "").strip().split()[0] if str(value or "").strip() else ""
    if not candidate or len(candidate) > maximum:
        return fallback
    return candidate if re.fullmatch(r"[A-Za-z0-9_.-]+", candidate) else fallback


def _generic_summary(issue_type: str) -> str:
    return {
        "missing_resource": "A required resource was unavailable.",
        "tool_failure": "A tool failed.",
        "performance": "A tool call exceeded the slow-call threshold.",
        "user_correction": "The user corrected the skill workflow or conclusion.",
        "skill_selection": "The user corrected the selected skill.",
    }.get(issue_type, "A recurring skill issue was observed.")


def _safe_issue(value: Any, cutoff: datetime) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    timestamp = _parse_timestamp(value.get("timestamp"))
    if timestamp is None or timestamp < cutoff:
        return None
    issue_type = str(value.get("issue_type") or "")
    if issue_type not in _ALLOWED_ISSUE_TYPES:
        return None
    fingerprint = str(value.get("fingerprint") or "")
    if not _FINGERPRINT_RE.fullmatch(fingerprint):
        return None
    return {
        "timestamp": timestamp.isoformat(),
        "skill": _safe_identifier(value.get("skill"), "unknown-skill"),
        "issue_type": issue_type,
        "fingerprint": fingerprint,
        "tool_name": _safe_identifier(value.get("tool_name"), ""),
        "summary": _generic_summary(issue_type),
    }


def get_skill_feedback_overview(
    *,
    home: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return privacy-safe recommendations and rolling feedback aggregates."""
    root = (
        (home / ".copilot" / "skill-feedback") if home is not None else Path(SKILL_FEEDBACK_ROOT)
    ).expanduser()
    pending_payload = _read_json(root / "pending.json")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    cutoff = current - timedelta(days=_DEFAULT_WINDOW_DAYS)

    raw_recommendations = pending_payload.get("recommendations", [])
    if not isinstance(raw_recommendations, list):
        raw_recommendations = []
    recommendations = [
        item
        for raw in raw_recommendations
        if (item := _safe_recommendation(raw, cutoff)) is not None
    ]
    recommendations.sort(key=lambda item: item["last_seen_at"], reverse=True)
    recommendations.sort(
        key=lambda item: {
            "pending": 0,
            "acknowledged": 1,
            "expired": 2,
        }[item["status"]]
    )

    recent_issues: list[dict[str, str]] = []
    try:
        lines = (root / "issues.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in reversed(lines):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        issue = _safe_issue(value, cutoff)
        if issue is not None:
            recent_issues.append(issue)
        if len(recent_issues) >= _RECENT_ISSUE_LIMIT:
            break
    recent_issues.sort(key=lambda issue: issue["timestamp"], reverse=True)

    issue_type_counts = Counter(issue["issue_type"] for issue in recent_issues)
    status = "configured" if root.exists() else "not_configured"
    updated_at = _parse_timestamp(pending_payload.get("updated_at"))
    return {
        "status": status,
        "window_days": _DEFAULT_WINDOW_DAYS,
        "threshold": _DEFAULT_THRESHOLD,
        "updated_at": updated_at.isoformat() if updated_at else "",
        "pending_count": sum(item["status"] == "pending" for item in recommendations),
        "acknowledged_count": sum(item["status"] == "acknowledged" for item in recommendations),
        "expired_count": sum(item["status"] == "expired" for item in recommendations),
        "recent_issue_count": len(recent_issues),
        "affected_skill_count": len({issue["skill"] for issue in recent_issues}),
        "issue_type_counts": dict(sorted(issue_type_counts.items())),
        "recommendations": recommendations,
        "recent_issues": recent_issues,
    }


def acknowledge_skill_feedback(
    fingerprint: str,
    *,
    home: Path | None = None,
    now: datetime | None = None,
) -> bool:
    """Acknowledge one pending review without touching the installed skill."""
    if not _FINGERPRINT_RE.fullmatch(fingerprint):
        return False
    root = (
        (home / ".copilot" / "skill-feedback") if home is not None else Path(SKILL_FEEDBACK_ROOT)
    ).expanduser()
    path = root / "pending.json"
    current = (now or datetime.now(UTC)).astimezone(UTC)
    cutoff = current - timedelta(days=_DEFAULT_WINDOW_DAYS)
    acknowledged_at = current.isoformat()
    with _ACKNOWLEDGE_LOCK:
        payload = _read_json(path)
        recommendations = payload.get("recommendations")
        if not isinstance(recommendations, list):
            return False

        changed = False
        for item in recommendations:
            last_seen = (
                _parse_timestamp(item.get("last_seen_at")) if isinstance(item, dict) else None
            )
            count = _safe_int(item.get("count"), 0) if isinstance(item, dict) else None
            threshold = (
                _safe_int(item.get("threshold"), _DEFAULT_THRESHOLD)
                if isinstance(item, dict)
                else None
            )
            if (
                isinstance(item, dict)
                and item.get("fingerprint") == fingerprint
                and item.get("status") == "pending"
                and last_seen is not None
                and last_seen >= cutoff
                and count is not None
                and threshold is not None
                and count >= max(1, threshold)
            ):
                item["status"] = "acknowledged"
                item["acknowledged_at"] = acknowledged_at
                changed = True
        if not changed:
            return False

        payload["updated_at"] = acknowledged_at
        temporary_path: Path | None = None
        try:
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w",
                dir=root,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
                encoding="utf-8",
            ) as temporary:
                json.dump(payload, temporary, ensure_ascii=False, indent=2)
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary_path = Path(temporary.name)
            os.replace(temporary_path, path)
        except OSError:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            return False
        return True
