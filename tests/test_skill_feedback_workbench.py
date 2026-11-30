import json
from datetime import UTC, datetime
from unittest.mock import patch

from src.skill_feedback_workbench import (
    acknowledge_skill_feedback,
    get_skill_feedback_overview,
)


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_overview_returns_safe_rolling_feedback_summary(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    fingerprint = "a" * 24
    events = [
        {
            "timestamp": "2026-11-30T08:00:00+00:00",
            "session_id": "private-session-1",
            "skill": "systematic-debugging",
            "issue_type": "tool_failure",
            "fingerprint": fingerprint,
            "tool_name": "bash /private/company/project",
            "summary": "Bash failed for /private/company/project session private-session-1.",
            "cwd": "/private/company/project",
        },
        {
            "timestamp": "2026-11-29T08:00:00+00:00",
            "session_id": "private-session-2",
            "skill": "systematic-debugging",
            "issue_type": "performance",
            "fingerprint": fingerprint,
            "tool_name": "rg",
            "summary": "rg exceeded the slow-call threshold.",
            "cwd": "",
        },
        {
            "timestamp": "2026-11-01T08:00:00+00:00",
            "session_id": "old-session",
            "skill": "old-skill",
            "issue_type": "tool_failure",
            "fingerprint": "b" * 24,
            "tool_name": "view",
            "summary": "Old issue.",
            "cwd": "",
        },
    ]
    root.mkdir(parents=True)
    (root / "issues.jsonl").write_text(
        "\n".join(json.dumps(event) for event in events) + "\n{not-json}\n",
        encoding="utf-8",
    )
    _write_json(
        root / "pending.json",
        {
            "updated_at": "2026-11-30T08:05:00+00:00",
            "recommendations": [
                {
                    "fingerprint": fingerprint,
                    "skill": "systematic-debugging",
                    "issue_type": "tool_failure",
                    "summary": "Bash failed for session private-session-1.",
                    "count": 5,
                    "window_days": 7,
                    "threshold": 5,
                    "first_seen_at": "2026-11-25T08:00:00+00:00",
                    "last_seen_at": "2026-11-30T08:00:00+00:00",
                    "status": "pending",
                    "suggested_action": ("Review /private/company/project with darwin-skill."),
                },
                {
                    "fingerprint": "b" * 24,
                    "skill": "old-skill",
                    "issue_type": "tool_failure",
                    "summary": "Old issue.",
                    "count": 5,
                    "window_days": 7,
                    "threshold": 5,
                    "first_seen_at": "2026-11-01T08:00:00+00:00",
                    "last_seen_at": "2026-11-02T08:00:00+00:00",
                    "status": "expired",
                    "suggested_action": "Review old-skill.",
                },
                {
                    "fingerprint": "c" * 24,
                    "skill": "broken-skill",
                    "issue_type": "tool_failure",
                    "summary": "Damaged recommendation.",
                    "count": "not-a-number",
                    "window_days": {},
                    "threshold": [],
                    "status": "pending",
                },
                {
                    "fingerprint": "d" * 24,
                    "skill": "stale-skill",
                    "issue_type": "tool_failure",
                    "summary": "Old pending issue.",
                    "count": 5,
                    "window_days": 7,
                    "threshold": 5,
                    "first_seen_at": "2026-11-01T08:00:00+00:00",
                    "last_seen_at": "2026-11-02T08:00:00+00:00",
                    "status": "pending",
                    "suggested_action": "Review stale-skill.",
                },
            ],
        },
    )

    result = get_skill_feedback_overview(
        home=home,
        now=datetime(2026, 11, 30, 12, tzinfo=UTC),
    )

    serialized = json.dumps(result)
    assert result["status"] == "configured"
    assert result["pending_count"] == 1
    assert result["expired_count"] == 2
    assert result["recent_issue_count"] == 2
    assert result["affected_skill_count"] == 1
    assert result["issue_type_counts"] == {"performance": 1, "tool_failure": 1}
    assert [item["status"] for item in result["recommendations"]] == [
        "pending",
        "expired",
        "expired",
    ]
    assert "private-session" not in serialized
    assert "/private/company/project" not in serialized
    assert "old-session" not in serialized
    assert "old-skill" not in [item["skill"] for item in result["recent_issues"]]
    assert "Bash failed." not in serialized
    assert result["recent_issues"][0]["summary"] == "A tool failed."
    assert result["recent_issues"][0]["tool_name"] == "bash"


def test_overview_is_explicit_when_feedback_ledger_is_not_configured(tmp_path):
    result = get_skill_feedback_overview(
        home=tmp_path,
        now=datetime(2026, 11, 30, 12, tzinfo=UTC),
    )

    assert result["status"] == "not_configured"
    assert result["pending_count"] == 0
    assert result["recent_issues"] == []


def test_overview_ignores_non_list_recommendation_payload(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    _write_json(root / "pending.json", {"recommendations": None})

    result = get_skill_feedback_overview(home=home)

    assert result["status"] == "configured"
    assert result["recommendations"] == []
    assert result["pending_count"] == 0


def test_acknowledge_updates_only_matching_pending_recommendation(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    target = "a" * 24
    other = "b" * 24
    _write_json(
        root / "pending.json",
        {
            "updated_at": "2026-11-30T08:05:00+00:00",
            "recommendations": [
                {
                    "fingerprint": target,
                    "skill": "a-skill",
                    "count": 5,
                    "threshold": 5,
                    "last_seen_at": "2026-11-30T08:00:00+00:00",
                    "status": "pending",
                },
                {
                    "fingerprint": other,
                    "skill": "b-skill",
                    "count": 5,
                    "threshold": 5,
                    "last_seen_at": "2026-11-30T08:00:00+00:00",
                    "status": "pending",
                },
            ],
        },
    )

    changed = acknowledge_skill_feedback(
        target,
        home=home,
        now=datetime(2026, 11, 30, 12, tzinfo=UTC),
    )

    payload = json.loads((root / "pending.json").read_text(encoding="utf-8"))
    assert changed is True
    assert payload["recommendations"][0]["status"] == "acknowledged"
    assert payload["recommendations"][0]["acknowledged_at"] == ("2026-11-30T12:00:00+00:00")
    assert payload["recommendations"][1]["status"] == "pending"
    assert payload["updated_at"] == "2026-11-30T12:00:00+00:00"


def test_acknowledge_rejects_invalid_or_non_pending_fingerprints(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    _write_json(
        root / "pending.json",
        {
            "recommendations": [
                {"fingerprint": "b" * 24, "status": "expired"},
            ]
        },
    )

    assert acknowledge_skill_feedback("../pending", home=home) is False
    assert acknowledge_skill_feedback("b" * 24, home=home) is False


def test_acknowledge_rejects_recommendation_outside_active_window(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    fingerprint = "c" * 24
    _write_json(
        root / "pending.json",
        {
            "recommendations": [
                {
                    "fingerprint": fingerprint,
                    "count": 5,
                    "window_days": 7,
                    "threshold": 5,
                    "last_seen_at": "2026-11-01T08:00:00+00:00",
                    "status": "pending",
                }
            ]
        },
    )

    assert (
        acknowledge_skill_feedback(
            fingerprint,
            home=home,
            now=datetime(2026, 11, 30, 12, tzinfo=UTC),
        )
        is False
    )


def test_acknowledge_rejects_recommendation_below_threshold(tmp_path):
    home = tmp_path / "home"
    root = home / ".copilot" / "skill-feedback"
    fingerprint = "d" * 24
    _write_json(
        root / "pending.json",
        {
            "recommendations": [
                {
                    "fingerprint": fingerprint,
                    "count": 4,
                    "threshold": 5,
                    "last_seen_at": "2026-11-30T08:00:00+00:00",
                    "status": "pending",
                }
            ]
        },
    )

    assert (
        acknowledge_skill_feedback(
            fingerprint,
            home=home,
            now=datetime(2026, 11, 30, 12, tzinfo=UTC),
        )
        is False
    )


def test_skill_feedback_dashboard_routes_expose_overview_and_acknowledgement(client):
    overview = {
        "status": "configured",
        "window_days": 7,
        "threshold": 5,
        "updated_at": "2026-11-30T08:05:00+00:00",
        "pending_count": 1,
        "acknowledged_count": 0,
        "expired_count": 0,
        "recent_issue_count": 5,
        "affected_skill_count": 1,
        "issue_type_counts": {"tool_failure": 5},
        "recommendations": [],
        "recent_issues": [],
    }
    with patch(
        "src.dashboard_api.get_skill_feedback_overview",
        return_value=overview,
    ):
        response = client.get("/api/skill-feedback-overview")

    assert response.status_code == 200
    assert response.json() == overview

    with patch(
        "src.dashboard_api.acknowledge_skill_feedback",
        return_value=True,
    ):
        response = client.post(f"/api/skill-feedback/{'a' * 24}/acknowledge")

    assert response.status_code == 200
    assert response.json()["success"] is True
