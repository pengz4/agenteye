import sqlite3
from pathlib import Path
from unittest.mock import patch

from src.task_store import TaskStore

ACTIVE_SESSION = {
    "id": "session-1",
    "cwd": "/project",
    "repository": None,
    "branch": None,
    "summary": "First dashboard request",
    "created_at": "2026-11-20T08:00:00Z",
    "updated_at": "2026-11-20T08:00:00Z",
    "is_running": True,
    "state": "working",
    "source": "copilot",
    "turn_count": 1,
    "intent": "",
}


def _session_detail():
    return {
        "turns": [
            {
                "turn_index": 0,
                "user_message": "Build an Obsidian task dashboard",
                "assistant_response": None,
            }
        ],
        "checkpoints": [],
        "refs": [],
        "recent_output": [],
        "tool_counts": [],
        "files": [],
    }


def test_task_sync_creates_task_from_latest_user_turn(client, tmp_path):
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[ACTIVE_SESSION]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        response = client.post("/api/tasks/sync")

    assert response.status_code == 200
    task = response.json()["tasks"][0]
    assert task["session_id"] == "session-1"
    assert task["title"] == "First dashboard request"
    assert task["summary"] == "First dashboard request"
    assert "Build an Obsidian task dashboard" not in str(task)
    assert task["status"] == "active"
    assert task["last_turn_index"] == 0


def test_task_sync_ignores_internal_copilot_sessions(client, tmp_path):
    sessions = [
        {
            **ACTIVE_SESSION,
            "id": "temp-probe",
            "cwd": "/tmp/tmp3ejzfy3a",
            "summary": "Use the MCP list_views tool and report only success.",
            "created_at": "2026-11-20T08:00:00Z",
            "updated_at": "2026-11-20T08:00:06Z",
            "turn_count": 1,
        },
        {
            **ACTIVE_SESSION,
            "id": "root-probe",
            "cwd": "/root",
            "summary": "Reply exactly READY.",
            "created_at": "2026-11-20T08:00:00Z",
            "updated_at": "2026-11-20T08:00:07Z",
            "turn_count": 1,
        },
        {
            **ACTIVE_SESSION,
            "id": "skill-run",
            "cwd": "/root/.copilot/skills/daily-outlook-todo",
            "summary": (
                "Read and follow /root/.copilot/skills/daily-outlook-todo/SKILL.md "
                "for date 2026-11-20."
            ),
            "turn_count": 1,
        },
        {
            **ACTIVE_SESSION,
            "id": "real-session",
            "cwd": "/tmp/tmp-real-project",
            "summary": "Fix the temporary checkout",
            "turn_count": 1,
        },
    ]
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=sessions),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        response = client.post("/api/tasks/sync")

    assert response.status_code == 200
    assert [task["session_id"] for task in response.json()["tasks"]] == ["real-session"]


def test_task_list_hides_existing_internal_sessions(client, tmp_path):
    tasks_path = tmp_path / "tasks.db"
    store = TaskStore(tasks_path)
    store.reconcile_session(
        session_id="temp-probe",
        source="copilot",
        title="Read /tmp/tmp123456/input.txt and create /tmp/tmp123456/output.txt",
        turn_index=0,
        cwd="/tmp/tmp123456",
        is_running=False,
        session_state="idle",
    )
    store.reconcile_session(
        session_id="skill-run",
        source="copilot",
        title=(
            "Read and follow /root/.copilot/skills/daily-outlook-todo/SKILL.md for date 2026-11-20."
        ),
        turn_index=0,
        cwd="/root/.copilot/skills/daily-outlook-todo",
        is_running=False,
        session_state="idle",
    )
    store.reconcile_session(
        session_id="root-probe",
        source="copilot",
        title="Reply exactly READY.",
        turn_index=0,
        cwd="/root",
        is_running=False,
        session_state="idle",
    )
    store.reconcile_session(
        session_id="real-session",
        source="copilot",
        title="Fix the temporary checkout",
        turn_index=0,
        cwd="/tmp/tmp-real-project",
        is_running=False,
        session_state="idle",
    )
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tasks_path)),
        patch(
            "src.dashboard_api._internal_session_metadata",
            return_value={
                "temp-probe": {"id": "temp-probe"},
                "skill-run": {"id": "skill-run"},
                "root-probe": {"id": "root-probe"},
            },
        ),
    ):
        response = client.get("/api/tasks")

    assert response.status_code == 200
    assert [task["session_id"] for task in response.json()] == ["real-session"]


def test_internal_existing_task_still_reaches_terminal_state(client, tmp_path):
    tasks_path = tmp_path / "tasks.db"
    store = TaskStore(tasks_path)
    task = store.reconcile_session(
        session_id="temp-probe",
        source="copilot",
        title="Temporary MCP probe",
        turn_index=0,
        cwd="/tmp/tmp3ejzfy3a",
        is_running=True,
        session_state="working",
    )
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tasks_path)),
        patch("src.dashboard_api._build_session_list", return_value=[]),
        patch(
            "src.dashboard_api._internal_session_metadata",
            return_value={"temp-probe": {"id": "temp-probe"}},
        ),
    ):
        response = client.post("/api/tasks/sync")

    assert response.status_code == 200
    assert response.json()["tasks"] == []
    assert store.get(task["id"])["status"] == "awaiting_confirmation"


def test_task_sync_enriches_session_identity(client, tmp_path):
    session = {
        **ACTIVE_SESSION,
        "repository": "porsche/personal-agent-skills",
        "branch": "main",
    }
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        response = client.post("/api/tasks/sync")

    task = response.json()["tasks"][0]
    assert task["repository"] == "porsche/personal-agent-skills"
    assert task["branch"] == "main"
    assert task["session_short_id"] == "sessio"


def test_idle_task_is_listed_as_awaiting_confirmation(client, tmp_path):
    idle = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[idle]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        client.post("/api/tasks/sync")
        response = client.get("/api/tasks?status=awaiting_confirmation")

    assert response.status_code == 200
    assert len(response.json()) == 1


def test_task_list_does_not_rebuild_all_sessions(client, tmp_path):
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch(
            "src.dashboard_api._build_session_list",
            side_effect=AssertionError("task list must stay read-only and cheap"),
        ),
    ):
        response = client.get("/api/tasks")

    assert response.status_code == 200
    assert response.json() == []


def test_task_list_preserves_claude_identity_without_full_rebuild(client, tmp_path):
    tasks_path = tmp_path / "tasks.db"
    store = TaskStore(tasks_path)
    store.reconcile_session(
        session_id="cc:claude-1",
        source="claude",
        title="Claude review",
        turn_index=1,
        cwd="/work/my-project",
        is_running=True,
        session_state="idle",
    )
    claude_session = {
        "id": "cc:claude-1",
        "repository": "owner/my-project",
        "branch": "feature/task-context",
    }
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tasks_path)),
        patch(
            "src.dashboard_api.get_claude_session_identities",
            return_value=[claude_session],
        ),
        patch(
            "src.dashboard_api._build_session_list",
            side_effect=AssertionError("task list must not scan every session"),
        ),
    ):
        response = client.get("/api/tasks")

    assert response.status_code == 200
    assert response.json()[0]["repository"] == "owner/my-project"
    assert response.json()[0]["branch"] == "feature/task-context"


def test_session_counts_are_available_without_building_session_list(client):
    with (
        patch(
            "src.dashboard_api._recent_session_ids",
            return_value={"running", "recent-a", "recent-b"},
        ),
        patch(
            "src.dashboard_api._build_session_list",
            side_effect=AssertionError("counts must not scan every session"),
        ),
    ):
        response = client.get(
            "/api/session-counts",
            params={"active_ids": "running,unknown"},
        )

    assert response.status_code == 200
    assert response.json() == {"active": 1, "previous": 2}


def test_session_counts_keep_old_running_sessions(client, tmp_path):
    db_path = tmp_path / "session-store.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            updated_at TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO sessions VALUES (?, ?)",
        ("old-running", "2026-01-01T00:00:00Z"),
    )
    conn.commit()
    conn.close()
    with (
        patch("src.dashboard_api.DB_PATH", str(db_path)),
        patch("src.dashboard_api.get_claude_session_updates", return_value={}),
        patch("src.dashboard_api.get_scout_session_updates", return_value={}),
        patch("src.dashboard_api._get_hidden_session_ids", return_value=set()),
    ):
        response = client.get(
            "/api/session-counts",
            params={"active_ids": "old-running"},
        )

    assert response.json() == {"active": 1, "previous": 0}


def test_session_counts_fall_back_to_event_directories(client, tmp_path):
    state_dir = tmp_path / "session-state"
    session_dir = state_dir / "recent-events"
    session_dir.mkdir(parents=True)
    (session_dir / "events.jsonl").write_text("{}", encoding="utf-8")
    with (
        patch("src.dashboard_api.DB_PATH", str(tmp_path / "missing.db")),
        patch("src.dashboard_api.SESSION_STATE_DIR", str(state_dir)),
        patch("src.dashboard_api.get_claude_session_updates", return_value={}),
        patch("src.dashboard_api.get_scout_session_updates", return_value={}),
        patch("src.dashboard_api._get_hidden_session_ids", return_value=set()),
    ):
        response = client.get("/api/session-counts")

    assert response.json() == {"active": 0, "previous": 1}


def test_confirm_reopen_split_and_merge_task_actions(client, tmp_path):
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[ACTIVE_SESSION]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        original = client.post("/api/tasks/sync").json()["tasks"][0]
        confirmed = client.post(f"/api/task/{original['id']}/confirm")
        reopened = client.post(f"/api/task/{original['id']}/reopen")
        split = client.post(
            f"/api/task/{original['id']}/split",
            json={"title": "Write Obsidian docs", "turn_index": 1},
        )
        merged = client.post(
            "/api/task/merge",
            json={"target_id": original["id"], "source_id": split.json()["id"]},
        )

    assert confirmed.json()["status"] == "completed"
    assert reopened.json()["status"] == "active"
    assert split.status_code == 200
    assert merged.json()["id"] == original["id"]


def test_reconcile_tasks_uses_dashboard_session_scope():
    from src.dashboard_api import _reconcile_tasks

    with (
        patch("src.dashboard_api._build_session_list", return_value=[]) as build,
        patch("src.dashboard_api._get_task_store") as store,
    ):
        store.return_value.list.return_value = []
        assert _reconcile_tasks() == []
        build.assert_called_once_with(scope="dashboard")


def test_obsidian_settings_are_persisted(client, tmp_path):
    config_path = tmp_path / "dashboard-config.json"
    with patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)):
        response = client.put(
            "/api/settings",
            json={
                "obsidian_enabled": True,
                "obsidian_vault_path": "/tmp/My Vault",
                "obsidian_task_folder": "AgentEye/Tasks",
            },
        )
        current = client.get("/api/settings")

    assert response.status_code == 200
    assert response.json()["obsidian_enabled"] is True
    assert current.json()["obsidian_vault_path"] == "/tmp/My Vault"
    assert current.json()["obsidian_task_folder"] == "AgentEye/Tasks"


def test_task_actions_return_404_for_unknown_id(client, tmp_path):
    with patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")):
        response = client.post("/api/task/missing/confirm")

    assert response.status_code == 404


def test_obsidian_checkbox_confirms_task(client, tmp_path):
    config_path = tmp_path / "dashboard-config.json"
    vault = tmp_path / "Vault"
    (vault / ".obsidian").mkdir(parents=True)
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        client.put(
            "/api/settings",
            json={
                "obsidian_enabled": True,
                "obsidian_vault_path": str(vault),
                "obsidian_task_folder": "AgentEye/Tasks",
            },
        )
        initial = client.post("/api/tasks/sync").json()["tasks"][0]
        daily = vault / f"{initial['last_activity_date']}.md"
        content = daily.read_text(encoding="utf-8")
        daily.write_text(
            content.replace(
                f"<!-- agenteye-task:{initial['id']} -->",
                f"<!-- agenteye-task:{initial['id']} -->",
            ).replace("- [ ] <!-- agenteye-task:", "- [x] <!-- agenteye-task:", 1),
            encoding="utf-8",
        )

        completed = client.post("/api/tasks/sync").json()["tasks"][0]

    assert completed["status"] == "completed"


def test_dashboard_confirmation_is_published_before_obsidian_feedback(client, tmp_path):
    config_path = tmp_path / "dashboard-config.json"
    vault = tmp_path / "Vault"
    (vault / ".obsidian").mkdir(parents=True)
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        client.put(
            "/api/settings",
            json={"obsidian_enabled": True, "obsidian_vault_path": str(vault)},
        )
        task = client.post("/api/tasks/sync").json()["tasks"][0]

        confirmed = client.post(f"/api/task/{task['id']}/confirm").json()
        stored = client.get("/api/tasks").json()[0]
        daily = (vault / f"{task['last_activity_date']}.md").read_text(encoding="utf-8")

    assert confirmed["status"] == "completed"
    assert stored["status"] == "completed"
    assert "- [x]" in daily


def test_dashboard_reopen_remains_active_on_next_idle_sync(client, tmp_path):
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post(f"/api/task/{task['id']}/confirm")
        client.post(f"/api/task/{task['id']}/reopen")

        reopened = client.post("/api/tasks/sync").json()["tasks"][0]

    assert reopened["status"] == "active"


def test_merged_tombstone_does_not_overwrite_target_after_session_closes(client, tmp_path):
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[ACTIVE_SESSION]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        original = client.post("/api/tasks/sync").json()["tasks"][0]
        split = client.post(
            f"/api/task/{original['id']}/split",
            json={"title": "Docs", "turn_index": 1},
        ).json()
        client.post(
            "/api/task/merge",
            json={"target_id": original["id"], "source_id": split["id"]},
        )
        from src.dashboard_api import _get_task_store

        store = _get_task_store()
        store.reconcile_session(
            session_id="session-1",
            source="copilot",
            title="Current target summary",
            turn_index=2,
            cwd="/project",
            is_running=True,
            session_state="working",
        )

    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch("src.dashboard_api._build_session_list", return_value=[]),
    ):
        client.post("/api/tasks/sync")
        target = client.get("/api/tasks").json()
        surviving = next(task for task in target if task["id"] == original["id"])

    assert surviving["summary"] == "Current target summary"


def test_task_sync_links_existing_achievement_and_applies_coach_ask_mode(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    ledger = tmp_path / "ACHIEVEMENT_LOG.md"
    outbox = tmp_path / "intake.jsonl"
    coach_outbox = tmp_path / "coach.jsonl"
    config_path = tmp_path / "dashboard-config.json"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(ledger)),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(outbox)),
        patch("src.dashboard_api.AI_COACH_OUTBOX", str(coach_outbox)),
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        task = client.post(f"/api/task/{task['id']}/confirm").json()
        ledger.write_text(
            f"""
### 2026-11-20 — Built dashboard
- Evidence: verified API and UI; `{task["achievement_source_key"]}`
""",
            encoding="utf-8",
        )

        linked = client.post("/api/tasks/sync").json()["tasks"][0]

    assert linked["achievement_status"] == "linked"
    assert linked["achievement_ref"] == "### 2026-11-20 — Built dashboard"
    assert linked["coach_status"] == "needs_confirmation"
    assert not outbox.exists()
    assert not coach_outbox.exists()


def test_achievement_request_is_idempotent_and_skip_only_changes_intake_state(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    outbox = tmp_path / "intake.jsonl"
    ledger = tmp_path / "ACHIEVEMENT_LOG.md"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(ledger)),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(outbox)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        task = client.post(f"/api/task/{task['id']}/confirm").json()
        first = client.post(f"/api/task/{task['id']}/achievement/request")
        second = client.post(f"/api/task/{task['id']}/achievement/request")
        skipped = client.post(f"/api/task/{task['id']}/achievement/skip")

    assert first.status_code == second.status_code == 200
    assert second.json()["achievement_status"] == "pending_intake"
    assert skipped.json()["achievement_status"] == "skipped"
    assert skipped.json()["status"] == "completed"
    assert len(outbox.read_text(encoding="utf-8").splitlines()) == 1


def test_coach_mode_auto_creates_one_downstream_request(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    ledger = tmp_path / "ACHIEVEMENT_LOG.md"
    coach_outbox = tmp_path / "coach.jsonl"
    config_path = tmp_path / "dashboard-config.json"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(ledger)),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(tmp_path / "intake.jsonl")),
        patch("src.dashboard_api.AI_COACH_OUTBOX", str(coach_outbox)),
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        client.put("/api/settings", json={"coach_mode": "auto"})
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        task = client.post(f"/api/task/{task['id']}/confirm").json()
        ledger.write_text(
            f"### 2026-11-20 — AI agent workflow\n- Evidence: `{task['achievement_source_key']}`\n",
            encoding="utf-8",
        )
        linked = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post("/api/tasks/sync")

    assert linked["coach_status"] == "pending"
    assert len(coach_outbox.read_text(encoding="utf-8").splitlines()) == 1


def test_settings_reject_invalid_coach_mode(client, tmp_path):
    config_path = tmp_path / "dashboard-config.json"
    with patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)):
        response = client.put("/api/settings", json={"coach_mode": "sometimes"})

    assert response.status_code == 400


def test_control_plane_endpoint_returns_runtime_overview(client, tmp_path):
    with patch(
        "src.dashboard_api.inspect_control_plane",
        return_value={"runtimes": [{"name": "Agent Eye", "status": "reachable"}]},
    ):
        response = client.get("/api/control-plane")

    assert response.status_code == 200
    assert response.json()["runtimes"][0]["name"] == "Agent Eye"


def test_start_coach_endpoint_uses_configured_runtime(client):
    expected = {
        "started": True,
        "status": "reachable",
        "url": "http://127.0.0.1:8765/",
    }
    with patch("src.dashboard_api.start_coach", return_value=expected):
        response = client.post("/api/coach/start")

    assert response.status_code == 200
    assert response.json() == expected


def test_completed_candidate_is_queued_for_intake_automatically(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    outbox = tmp_path / "intake.jsonl"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(tmp_path / "ledger.md")),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(outbox)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post(f"/api/task/{task['id']}/confirm")
        queued = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post("/api/tasks/sync")

    assert queued["achievement_status"] == "pending_intake"
    assert len(outbox.read_text(encoding="utf-8").splitlines()) == 1


def test_coach_off_mode_rejects_direct_request(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    ledger = tmp_path / "ACHIEVEMENT_LOG.md"
    coach_outbox = tmp_path / "coach.jsonl"
    config_path = tmp_path / "dashboard-config.json"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(ledger)),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(tmp_path / "intake.jsonl")),
        patch("src.dashboard_api.AI_COACH_OUTBOX", str(coach_outbox)),
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        client.put("/api/settings", json={"coach_mode": "off"})
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        task = client.post(f"/api/task/{task['id']}/confirm").json()
        ledger.write_text(
            f"### 2026-11-20 — Linked\n- Evidence: `{task['achievement_source_key']}`\n",
            encoding="utf-8",
        )
        linked = client.post("/api/tasks/sync").json()["tasks"][0]
        response = client.post(f"/api/task/{task['id']}/coach/request")

    assert linked["coach_status"] == "off"
    assert response.status_code == 409
    assert not coach_outbox.exists()


def test_pending_intake_request_is_retried_after_outbox_failure(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    outbox = tmp_path / "intake.jsonl"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(tmp_path / "ledger.md")),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(outbox)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
        patch(
            "src.dashboard_api.AchievementBridge.enqueue_intake",
            side_effect=[OSError("disk full"), True],
        ),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post(f"/api/task/{task['id']}/confirm")
        first = client.post("/api/tasks/sync")
        second = client.post("/api/tasks/sync")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["tasks"][0]["achievement_status"] == "pending_intake"


def test_coach_skip_closes_confirmation_without_generating_practice(client):
    task_id = "aabb-1234"
    task = {
        "id": task_id,
        "session_id": "session-1",
        "source": "copilot",
        "title": "Practice candidate",
        "summary": "Practice candidate",
        "cwd": "/project",
        "start_date": "2026-12-08",
        "last_activity_date": "2026-12-08",
        "last_turn_index": 0,
        "created_at": "2026-12-08T00:00:00+00:00",
        "updated_at": "2026-12-08T00:00:00+00:00",
        "status": "completed",
        "achievement_status": "linked",
        "coach_status": "needs_confirmation",
    }
    with patch("src.dashboard_api._get_task_store") as store:
        store.return_value.get.return_value = task
        store.return_value.set_coach_status.return_value = {
            **task,
            "coach_status": "skipped",
        }
        response = client.post(f"/api/task/{task_id}/coach/skip")

    assert response.status_code == 200
    assert response.json()["coach_status"] == "skipped"
    store.return_value.set_coach_status.assert_called_once_with(task_id, "skipped")


def test_manual_queue_retry_failure_preserves_pending_timestamp(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch(
            "src.dashboard_api._read_dashboard_config",
            return_value={
                "achievement": {
                    "ledger_path": str(tmp_path / "ledger.md"),
                    "intake_outbox": str(tmp_path / "intake.jsonl"),
                }
            },
        ),
        patch(
            "src.dashboard_api._build_session_list",
            return_value=[{**ACTIVE_SESSION, "state": "idle"}],
        ),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
        patch(
            "src.dashboard_api.AchievementBridge.enqueue_intake", side_effect=OSError("disk full")
        ),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        client.post(f"/api/task/{task['id']}/confirm")
        route = f"/api/task/{task['id']}/achievement/request"
        assert client.post(route).status_code == 503
        pending = client.get("/api/tasks").json()[0]
        assert client.post(route).status_code == 503
        retried = client.get("/api/tasks").json()[0]

    assert retried["achievement_status"] == "pending_intake"
    assert retried["updated_at"] == pending["updated_at"]


def test_intake_evaluation_session_does_not_create_review_tasks(tmp_path):
    from src.dashboard_api import _reconcile_tasks

    with patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")):
        assert (
            _reconcile_tasks(
                [
                    {
                        **ACTIVE_SESSION,
                        "cwd": str(Path.home() / ".copilot" / "agenteye" / "intake-session"),
                        "state": "idle",
                        "turn_count": 5,
                    }
                ]
            )
            == []
        )


def test_negative_intake_receipt_closes_only_selected_pending_task(tmp_path):
    from src.dashboard_api import _reconcile_achievement_handoff

    outbox = tmp_path / "intake.jsonl"
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch(
            "src.dashboard_api._read_dashboard_config",
            return_value={
                "achievement": {
                    "intake_outbox": str(outbox),
                    "ledger_path": str(tmp_path / "ledger"),
                }
            },
        ),
    ):
        from src.dashboard_api import _get_task_store

        store = _get_task_store()
        ids = []
        for session_id in ("first", "second"):
            task = store.reconcile_session(
                session_id=session_id,
                source="copilot",
                title="Task",
                turn_index=0,
                cwd="/project",
                is_running=False,
                session_state="idle",
            )
            store.confirm(task["id"])
            ids.append(store.request_achievement_review(task["id"])["id"])
        results = tmp_path / "intake.jsonl.results"
        results.mkdir()
        receipt = results / f"{ids[0]}.txt"
        receipt.write_text("not_recorded\n", encoding="utf-8")
        (results / f"{ids[1]}.txt").write_text("review_needed\n", encoding="utf-8")

        _reconcile_achievement_handoff()
        assert store.get(ids[0])["achievement_status"] == "skipped"
        assert store.get(ids[1])["achievement_status"] == "pending_intake"
        assert not receipt.exists()


def test_recorded_intake_receipt_waits_for_ledger_receipt(tmp_path):
    from src.dashboard_api import _reconcile_achievement_handoff

    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch(
            "src.dashboard_api._read_dashboard_config",
            return_value={
                "achievement": {
                    "intake_outbox": str(tmp_path / "intake.jsonl"),
                    "ledger_path": str(tmp_path / "ledger"),
                }
            },
        ),
    ):
        from src.dashboard_api import _get_achievement_bridge, _get_task_store

        store = _get_task_store()
        task = store.reconcile_session(
            session_id="first",
            source="copilot",
            title="Task",
            turn_index=0,
            cwd="/project",
            is_running=False,
            session_state="idle",
        )
        task = store.request_achievement_review(store.confirm(task["id"])["id"])
        bridge = _get_achievement_bridge()
        receipt = bridge.intake_result_path(task["id"])
        assert receipt is not None
        receipt.parent.mkdir(parents=True)
        receipt.write_text("recorded\n", encoding="utf-8")

        _reconcile_achievement_handoff()
        assert store.get(task["id"])["achievement_status"] == "pending_intake"
        assert receipt.exists()

        bridge.ledger_path.write_text(
            f"### Recorded\n`{task['achievement_source_key']}`\n", encoding="utf-8"
        )
        _reconcile_achievement_handoff()
        assert store.get(task["id"])["achievement_status"] == "linked"
        assert not receipt.exists()


def test_linked_achievement_collapses_matching_completed_task_duplicates(tmp_path):
    from src.dashboard_api import _reconcile_achievement_handoff

    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch(
            "src.dashboard_api._read_dashboard_config",
            return_value={
                "achievement": {
                    "intake_outbox": str(tmp_path / "intake.jsonl"),
                    "ledger_path": str(tmp_path / "ledger"),
                }
            },
        ),
    ):
        from src.dashboard_api import _get_achievement_bridge, _get_task_store

        store = _get_task_store()
        tasks = []
        for turn in (0, 10):
            task = store.reconcile_session(
                session_id="same-session",
                source="copilot",
                title="Same logical work",
                turn_index=turn,
                cwd="/project",
                is_running=False,
                session_state="idle",
            )
            task = store.request_achievement_review(store.confirm(task["id"])["id"])
            tasks.append(task)
        bridge = _get_achievement_bridge()
        bridge.ledger_path.write_text(
            f"### Recorded\n`{tasks[1]['achievement_source_key']}`\n",
            encoding="utf-8",
        )
        store.mark_achievement_linked(
            tasks[1]["id"],
            achievement_ref="### Recorded",
        )

        _reconcile_achievement_handoff()
        latest = store.get(tasks[1]["id"])
        older = store.get(tasks[0]["id"])

        assert latest["achievement_status"] == "linked"
        assert older["status"] == "merged"
        assert older["merged_into"] == latest["id"]
        assert older["achievement_status"] == "linked"


def test_not_recorded_result_closes_matching_completed_task_duplicates(tmp_path):
    from src.dashboard_api import _reconcile_achievement_handoff

    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(tmp_path / "tasks.db")),
        patch(
            "src.dashboard_api._read_dashboard_config",
            return_value={
                "achievement": {
                    "intake_outbox": str(tmp_path / "intake.jsonl"),
                    "ledger_path": str(tmp_path / "ledger"),
                }
            },
        ),
    ):
        from src.dashboard_api import _get_achievement_bridge, _get_task_store

        store = _get_task_store()
        tasks = []
        for turn in (0, 10):
            task = store.reconcile_session(
                session_id="same-session",
                source="copilot",
                title="Same unverified work",
                turn_index=turn,
                cwd="/project",
                is_running=False,
                session_state="idle",
            )
            task = store.request_achievement_review(store.confirm(task["id"])["id"])
            tasks.append(task)
        bridge = _get_achievement_bridge()
        receipt = bridge.intake_result_path(tasks[1]["id"])
        assert receipt is not None
        receipt.parent.mkdir(parents=True)
        receipt.write_text("not_recorded\n", encoding="utf-8")

        _reconcile_achievement_handoff()

        assert store.get(tasks[1]["id"])["achievement_status"] == "skipped"
        assert store.get(tasks[0]["id"])["achievement_status"] == "skipped"


def test_evaluation_launches_only_the_selected_queued_task(client, tmp_path):
    task_id = "aabb-1234"
    source_key = f"task:{task_id}"
    task = {
        "id": task_id,
        "status": "completed",
        "achievement_status": "pending_intake",
        "achievement_source_key": source_key,
        "summary": "PRIVATE TASK TEXT",
    }
    with (
        patch("src.dashboard_api._get_task_store") as store,
        patch("src.dashboard_api._get_achievement_bridge") as bridge,
        patch("shutil.which", return_value="/usr/local/bin/copilot"),
        patch("src.dashboard_api._launch_intake_console", create=True) as launch,
    ):
        store.return_value.get.return_value = task
        bridge.return_value.intake_request_keys.return_value = {source_key, "task:bbbb"}
        bridge.return_value.find_links.return_value = {}
        bridge.return_value.intake_outbox = tmp_path / "intake.jsonl"
        bridge.return_value.intake_result_path.return_value = tmp_path / "result.txt"
        route = f"/api/task/{task_id}/achievement/evaluate"
        response = client.post(route)
        assert response.status_code == 202
        prompt = launch.call_args.args[1]
        assert "achievement-intake" in prompt and source_key in prompt
        assert "请用中文回复" in prompt
        assert "Obsidian Daily" in prompt
        assert "Achievements Index" in prompt
        assert "completed_at" in prompt
        assert "started" in prompt
        assert "不要使用评估当天" in prompt
        assert "recorded | not_recorded | review_needed" in prompt
        assert "请选择" in prompt
        assert "只有证据充分且最终判定不应收录时" not in prompt
        assert "task:bbbb" not in prompt and task["summary"] not in prompt
        bridge.return_value.enqueue_intake.assert_not_called()

        bridge.return_value.find_links.return_value = {source_key: ["existing entry"]}
        assert client.post(route).status_code == 409
        bridge.return_value.find_links.return_value = {}
        bridge.return_value.intake_request_keys.return_value = set()
        assert client.post(route).status_code == 409
        launch.assert_called_once()


def test_evaluation_queues_a_completed_candidate_before_launching(client):
    candidate = {
        "id": "aabb-1234",
        "status": "completed",
        "achievement_status": "candidate",
        "achievement_source_key": "task:aabb-1234",
    }
    pending = {**candidate, "achievement_status": "pending_intake"}
    with (
        patch("src.dashboard_api._get_task_store") as store,
        patch("src.dashboard_api._get_achievement_bridge") as bridge,
        patch("shutil.which", return_value="/usr/local/bin/copilot"),
        patch("src.dashboard_api._launch_intake_console", create=True) as launch,
    ):
        store.return_value.get.return_value = candidate
        store.return_value.request_achievement_review.return_value = pending
        bridge.return_value.find_links.return_value = {}
        bridge.return_value.intake_request_keys.return_value = {"task:aabb-1234"}
        bridge.return_value.enqueue_intake.return_value = True

        response = client.post("/api/task/aabb-1234/achievement/evaluate")

    assert response.status_code == 202
    store.return_value.request_achievement_review.assert_called_once_with("aabb-1234")
    bridge.return_value.enqueue_intake.assert_called_once_with(pending)
    launch.assert_called_once()


def test_intake_console_launch_enables_allow_all(monkeypatch):
    import subprocess

    from src.dashboard_api import _launch_intake_console

    monkeypatch.setattr("src.dashboard_api.sys.platform", "linux")
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    executable = "/usr/local/bin/copilot"
    prompt = "Evaluate task:aabb-1234 only."
    with (
        patch("src.dashboard_api.Path.mkdir"),
        patch("src.dashboard_api.shutil.which", return_value="/usr/bin/tmux"),
        patch("src.dashboard_api.subprocess.run") as run,
    ):
        _launch_intake_console(executable, prompt)

    assert run.call_args.kwargs["env"]["AGENTEYE_WSL_ARGS"] == subprocess.list2cmdline(
        [
            "--distribution",
            "Ubuntu",
            "--cd",
            str(Path.home() / ".copilot" / "agenteye" / "intake-session"),
            "--exec",
            "/usr/bin/tmux",
            "-L",
            "agenteye-intake",
            "-f",
            "/dev/null",
            "new-session",
            "--",
            "/bin/sh",
            "-c",
            'tmux -L agenteye-intake set-option destroy-unattached on && exec "$@"',
            "agenteye-intake",
            executable,
            "--allow-all",
            "--interactive",
            prompt,
        ],
    )


def test_coach_request_is_idempotent_after_success(client, tmp_path):
    task_db = tmp_path / "tasks.db"
    ledger = tmp_path / "ACHIEVEMENT_LOG.md"
    coach_outbox = tmp_path / "coach.jsonl"
    config_path = tmp_path / "dashboard-config.json"
    idle_session = {**ACTIVE_SESSION, "state": "idle"}
    with (
        patch("src.dashboard_api.TASK_STORE_DB", str(task_db)),
        patch("src.dashboard_api.ACHIEVEMENT_LEDGER_PATH", str(ledger)),
        patch("src.dashboard_api.ACHIEVEMENT_INTAKE_OUTBOX", str(tmp_path / "intake.jsonl")),
        patch("src.dashboard_api.AI_COACH_OUTBOX", str(coach_outbox)),
        patch("src.dashboard_api.DASHBOARD_CONFIG_PATH", str(config_path)),
        patch("src.dashboard_api._build_session_list", return_value=[idle_session]),
        patch("src.dashboard_api.api_session_detail", side_effect=lambda _sid: _session_detail()),
    ):
        task = client.post("/api/tasks/sync").json()["tasks"][0]
        task = client.post(f"/api/task/{task['id']}/confirm").json()
        ledger.write_text(
            f"### 2026-11-20 — Linked\n- Evidence: `{task['achievement_source_key']}`\n",
            encoding="utf-8",
        )
        client.post("/api/tasks/sync")
        first = client.post(f"/api/task/{task['id']}/coach/request")
        second = client.post(f"/api/task/{task['id']}/coach/request")

    assert first.status_code == second.status_code == 200
    assert second.json()["coach_status"] == "pending"
    assert len(coach_outbox.read_text(encoding="utf-8").splitlines()) == 1
