import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from src.attention import build_attention_overview


def _task(**overrides):
    task = {
        "id": "task-1",
        "title": "PRIVATE task title",
        "summary": "PRIVATE task summary",
        "status": "completed",
        "achievement_status": "not_candidate",
        "coach_status": "off",
        "cwd": "/private/project",
        "repository": "private/repository",
        "session_id": "session-1",
    }
    task.update(overrides)
    return task


def _overview(**overrides):
    values = {
        "tasks": [],
        "processes": {},
        "skill_feedback": {},
        "obsidian": {},
        "now": datetime(2026, 12, 3, tzinfo=UTC),
    }
    values.update(overrides)
    return build_attention_overview(**values)


def _pending(**overrides):
    task = _task(
        achievement_status="pending_intake",
        achievement_source_key="task:abc",
        updated_at="2026-12-02T23:00:00+00:00",
    )
    return {**task, **overrides}


def test_attention_aggregates_counts_and_fixed_deep_links():
    result = _overview(
        tasks=[
            _task(status="awaiting_confirmation"),
            _pending(id="task-2"),
            _task(id="task-3", coach_status="needs_confirmation"),
        ],
        processes={
            "session-1": {"state": "waiting", "waiting_context": "PRIVATE prompt"},
            "session-2": {"state": "working"},
        },
        skill_feedback={"pending_count": 1, "recent_issues": [{"summary": "PRIVATE"}]},
        obsidian={"git": {"dirty_count": 4, "path": "/private/vault"}},
        intake_keys=set(),
    )

    assert result["generated_at"] == "2026-12-03T00:00:00+00:00"
    assert result["total_actionable"] == 9
    assert result["counts"] == {
        "waiting_agents": 1,
        "task_reviews": 1,
        "achievement_pending": 1,
        "coach_pending": 1,
        "skill_reviews": 1,
        "obsidian_dirty": 4,
    }
    assert {item["kind"]: item["target"] for item in result["items"]} == {
        "waiting_agent": "#active?state=waiting",
        "task_review": "#tasks?queue=pending",
        "achievement_pending": "#tasks?queue=achievement",
        "coach_pending": "#tasks?queue=coach",
        "skill_review": "#skills",
        "obsidian_drift": "#obsidian",
    }


def test_attention_counts_blocked_and_awaiting_tasks_but_not_completed_review():
    result = _overview(
        tasks=[
            _task(status="blocked"),
            _task(id="task-2", status="awaiting_confirmation"),
            _task(id="task-3", status="completed"),
        ]
    )

    assert result["counts"]["task_reviews"] == 2


def test_attention_counts_all_achievement_intake_pending_work():
    result = _overview(
        tasks=[
            _task(achievement_status="candidate"),
            _pending(),
            _pending(id="queued", achievement_source_key="task:aaa"),
            _pending(id="fresh", updated_at="2026-12-02T23:59:30+00:00"),
            _pending(id="reopened", status="active"),
            _task(id="task-3", achievement_status="linked"),
            _task(id="task-4", achievement_status="skipped"),
            _task(id="task-5", achievement_status="not_candidate"),
        ],
        intake_keys={"task:aaa"},
    )

    assert result["counts"]["achievement_pending"] == 4
    assert result["total_actionable"] == 4
    assert "task:abc" not in json.dumps(result)


def test_attention_marks_waiting_agent_urgent_and_omits_zero_count_items():
    result = _overview(
        tasks=[_task(status="awaiting_confirmation")],
        processes={"session-1": {"state": "waiting"}},
    )

    assert result["items"][0] == {
        "kind": "waiting_agent",
        "severity": "urgent",
        "count": 1,
        "label": "Agents waiting for input",
        "detail": "Return to a waiting agent before starting more work.",
        "target": "#active?state=waiting",
    }
    assert [item["kind"] for item in result["items"]] == ["waiting_agent", "task_review"]


def test_attention_response_contains_no_source_payloads():
    result = _overview(
        tasks=[_task(status="blocked")],
        processes={"session-1": {"state": "waiting", "summary": "PRIVATE session"}},
        skill_feedback={"pending_count": 1, "summary": "PRIVATE skill event"},
        obsidian={"git": {"dirty_count": 1}, "path": "/private/obsidian/vault"},
    )

    serialized = json.dumps(result)
    for private_value in (
        "PRIVATE task title",
        "PRIVATE task summary",
        "/private/project",
        "private/repository",
        "session-1",
        "PRIVATE session",
        "PRIVATE skill event",
        "/private/obsidian/vault",
    ):
        assert private_value not in serialized


def test_attention_sorting_is_stable_across_input_order():
    inputs = {
        "processes": {"b": {"state": "waiting"}, "a": {"state": "waiting"}},
        "tasks": [
            _task(id="coach", coach_status="needs_confirmation"),
            _pending(id="achievement"),
            _task(id="review", status="blocked"),
        ],
        "skill_feedback": {"pending_count": 1},
        "obsidian": {"git": {"dirty_count": 1}},
        "intake_keys": set(),
    }

    first = _overview(**inputs)
    second = _overview(
        processes=dict(reversed(list(inputs["processes"].items()))),
        tasks=list(reversed(inputs["tasks"])),
        skill_feedback=inputs["skill_feedback"],
        obsidian=inputs["obsidian"],
        intake_keys=inputs["intake_keys"],
    )

    expected = [
        "waiting_agent",
        "task_review",
        "achievement_pending",
        "coach_pending",
        "skill_review",
        "obsidian_drift",
    ]
    assert [item["kind"] for item in first["items"]] == expected
    assert [item["kind"] for item in second["items"]] == expected
    assert first == second


def test_attention_endpoint_aggregates_existing_sources_without_task_payloads(client):
    task = _task(status="awaiting_confirmation")
    store = MagicMock()
    store.list.return_value = [task]
    bridge = MagicMock()
    bridge.queued_intake_count.return_value = 0

    with (
        patch("src.dashboard_api._get_task_store", return_value=store),
        patch("src.dashboard_api._reviewable_tasks", return_value=[task]),
        patch(
            "src.dashboard_api._current_processes",
            return_value={"session-1": {"state": "waiting"}},
        ),
        patch(
            "src.dashboard_api.get_skill_feedback_overview",
            return_value={"pending_count": 1},
        ),
        patch(
            "src.dashboard_api.get_obsidian_attention",
            return_value={"git": {"dirty_count": 2}},
        ),
        patch("src.dashboard_api._get_achievement_bridge", return_value=bridge),
    ):
        response = client.get("/api/attention")

    assert response.status_code == 200
    assert response.json()["counts"] == {
        "waiting_agents": 1,
        "task_reviews": 1,
        "achievement_pending": 0,
        "coach_pending": 0,
        "skill_reviews": 1,
        "obsidian_dirty": 2,
    }
    assert task["title"] not in response.text
    assert task["summary"] not in response.text
    assert task["cwd"] not in response.text


def test_attention_endpoint_returns_valid_empty_aggregate_with_missing_feedback(client, tmp_path):
    store = MagicMock()
    store.list.return_value = []
    bridge = MagicMock()
    bridge.queued_intake_count.return_value = 0

    with (
        patch("src.dashboard_api._get_task_store", return_value=store),
        patch("src.dashboard_api._reviewable_tasks", return_value=[]),
        patch("src.dashboard_api._current_processes", return_value={}),
        patch(
            "src.skill_feedback_workbench.SKILL_FEEDBACK_ROOT",
            str(tmp_path / "missing-feedback"),
        ),
        patch(
            "src.dashboard_api.get_obsidian_attention",
            return_value={"git": {"dirty_count": 0}},
        ),
        patch("src.dashboard_api._get_achievement_bridge", return_value=bridge),
    ):
        response = client.get("/api/attention")

    assert response.status_code == 200
    assert response.json()["total_actionable"] == 0
    assert response.json()["items"] == []
    assert response.json()["counts"]["skill_reviews"] == 0


def test_attention_endpoint_survives_copilot_process_source_failure(client):
    store = MagicMock()
    store.list.return_value = []
    bridge = MagicMock()
    bridge.queued_intake_count.return_value = 0

    with (
        patch("src.dashboard_api._get_task_store", return_value=store),
        patch("src.dashboard_api._reviewable_tasks", return_value=[]),
        patch("src.dashboard_api.get_running_sessions", side_effect=OSError("process scan failed")),
        patch("src.dashboard_api.get_running_claude_sessions", return_value={}),
        patch("src.dashboard_api.get_running_scout_sessions", return_value={}),
        patch(
            "src.dashboard_api.get_skill_feedback_overview",
            return_value={"pending_count": 0},
        ),
        patch(
            "src.dashboard_api.get_obsidian_attention",
            return_value={"git": {"dirty_count": 0}},
        ),
        patch("src.dashboard_api._get_achievement_bridge", return_value=bridge),
    ):
        response = client.get("/api/attention")

    assert response.status_code == 200
    assert response.json()["counts"]["waiting_agents"] == 0


def test_attention_endpoint_survives_unreadable_achievement_outbox(client):
    store = MagicMock()
    store.list.return_value = [_pending()]
    bridge = MagicMock()
    bridge.intake_request_keys.side_effect = OSError("unreadable outbox")

    with (
        patch("src.dashboard_api._get_task_store", return_value=store),
        patch("src.dashboard_api._reviewable_tasks", return_value=store.list.return_value),
        patch("src.dashboard_api._current_processes", return_value={}),
        patch(
            "src.dashboard_api.get_skill_feedback_overview",
            return_value={"pending_count": 0},
        ),
        patch(
            "src.dashboard_api.get_obsidian_attention",
            return_value={"git": {"dirty_count": 0}},
        ),
        patch("src.dashboard_api._get_achievement_bridge", return_value=bridge),
    ):
        response = client.get("/api/attention")

    assert response.status_code == 200
    assert response.json()["counts"]["achievement_pending"] == 1


def test_queued_intake_is_visible_in_tasks_and_actionable_in_today(client):
    store = MagicMock()
    store.list.return_value = [
        _pending(
            **{
                "source": "copilot",
                "start_date": "2026-12-02",
                "last_activity_date": "2026-12-02",
                "last_turn_index": 0,
                "created_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
            }
        )
    ]
    with (
        patch("src.dashboard_api._get_task_store", return_value=store),
        patch("src.dashboard_api._reviewable_tasks", side_effect=lambda tasks: tasks),
        patch(
            "src.dashboard_api._enrich_tasks_from_session_store", side_effect=lambda tasks: tasks
        ),
        patch("src.dashboard_api._get_achievement_bridge") as bridge,
        patch("src.dashboard_api._current_processes", return_value={}),
        patch("src.dashboard_api.get_skill_feedback_overview", return_value={}),
        patch("src.dashboard_api.get_obsidian_attention", return_value={}),
    ):
        bridge.return_value.intake_request_keys.return_value = {"task:abc"}
        tasks = client.get("/api/tasks")
        attention = client.get("/api/attention")

    assert tasks.json()[0]["achievement_intake_state"] == "queued"
    assert attention.json()["counts"]["achievement_pending"] == 1
    assert attention.json()["total_actionable"] == 1
    assert "task:abc" not in attention.text


def test_refreshing_obsidian_summary_keeps_last_cached_dirty_count():
    result = _overview(obsidian={"git": {"status": "refreshing", "dirty_count": 4}})

    assert result["counts"]["obsidian_dirty"] == 4
    assert result["items"][0]["kind"] == "obsidian_drift"
