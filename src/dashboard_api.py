"""
Agent Eye — FastAPI web application.

Serves a real-time dashboard of all Copilot CLI sessions with:
  - Active vs Previous session split
  - Project-area grouping
  - Restart commands with copy buttons
  - Click-to-focus terminal windows
  - Light/dark mode and palette selector
  - Auto-generated OpenAPI docs at /docs
"""

import json
import logging
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter, OrderedDict
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .__version__ import __personal_version__, __version__
from .achievement_bridge import AchievementBridge
from .attention import achievement_intake_state, build_attention_overview
from .claude_code import (
    SESSION_ID_PREFIX as CC_PREFIX,
)
from .claude_code import (
    get_claude_session_cwd,
    get_claude_session_detail,
    get_claude_session_identities,
    get_claude_session_turns,
    get_claude_session_updates,
    get_claude_sessions,
    get_running_claude_sessions,
)
from .constants import (
    ACHIEVEMENT_INTAKE_OUTBOX,
    ACHIEVEMENT_LEDGER_PATH,
    AI_COACH_OUTBOX,
    DASHBOARD_CONFIG_PATH,
    DASHBOARD_SESSION_LIMIT,
    DASHBOARD_SESSION_WINDOW_MS,
    DEFAULT_PLAN_FILES,
    PYPI_FETCH_TIMEOUT,
    PYPI_PACKAGE_URL,
    RECENT_ACTIVITY_MAX_LEN,
    SECONDS_PER_DAY,
    SECONDS_PER_HOUR,
    SECONDS_PER_MINUTE,
    SESSION_STATE_DIR,
    SESSION_STORE_DB,
    SYNC_EXPORT_INTERVAL,
    TASK_STORE_DB,
    TASK_SYNC_INTERVAL,
    VERSION_CACHE_TTL,
)
from .control_plane import CoachStartError, inspect_control_plane, start_coach
from .grouping import get_group_name
from .memory_workbench import get_memory_overview
from .models import EventData, ProcessInfo, VersionCache
from .obsidian_sync import ObsidianSync, ObsidianSyncConfig, discover_obsidian_vault
from .obsidian_workbench import get_obsidian_attention, get_obsidian_overview
from .process_tracker import (
    focus_session_window,
    get_cached_running_sessions,
    get_recent_output,
    get_running_sessions,
    get_session_event_data,
)
from .schemas import (
    ActionResponse,
    AttentionOverviewResponse,
    AutostartStatusResponse,
    FileEntryResponse,
    MemoryOverviewResponse,
    ObsidianOverviewResponse,
    PlanResponse,
    ProcessResponse,
    ServerInfoResponse,
    SessionCountsResponse,
    SessionDetailResponse,
    SessionResponse,
    SessionTurnsResponse,
    SettingsResponse,
    SkillFeedbackOverviewResponse,
    TaskMergeRequest,
    TaskResponse,
    TaskSplitRequest,
    TaskSyncResponse,
    VersionResponse,
)
from .scout import (
    SESSION_ID_PREFIX as SCOUT_PREFIX,
)
from .scout import (
    get_running_scout_sessions,
    get_scout_session_cwd,
    get_scout_session_detail,
    get_scout_session_identities,
    get_scout_session_turns,
    get_scout_session_updates,
    get_scout_sessions,
)
from .skill_feedback_workbench import (
    acknowledge_skill_feedback,
    get_skill_feedback_overview,
)
from .sync import export_sessions, read_remote_sessions, resolve_sync_folder
from .task_store import TaskStore

logger = logging.getLogger(__name__)

# Strict pattern for session IDs — UUID-like strings, optionally prefixed for non-Copilot sources
_SESSION_ID_RE = re.compile(r"^(cc:|scout:)?[a-zA-Z0-9_-]+$")
_MAX_ASSISTANT_EVENT_CACHE = 24
_assistant_event_cache: OrderedDict[str, tuple[int, int, list[tuple[str, str]]]] = OrderedDict()

# ── App setup ────────────────────────────────────────────────────────────────

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(PKG_DIR, "static")
DIST_DIR = os.path.join(STATIC_DIR, "dist")
TEMPLATES_DIR = os.path.join(PKG_DIR, "templates")

# How the running process was launched. Set by tray_app.run() before the
# server thread starts; the autostart endpoint uses it to pick a matching
# autostart command so a "Start at Login" toggle from the dashboard restarts
# the app the same way the user is already using it.
#   "app"     - tray app with embedded webview window
#   "server"  - headless API server (no tray, no window). Also the right
#               autostart target for the tray-app-in-browser-mode fallback,
#               since there's no embedded window for the tray to host.
LAUNCH_MODE: str = "server"

DB_PATH = SESSION_STORE_DB
_version_cache = VersionCache()
_version_lock = threading.Lock()
_sync_folder = resolve_sync_folder()
_task_store: TaskStore | None = None
_task_store_path: str | None = None
_obsidian_snapshots: dict[str, tuple[str, str, str]] = {}
_task_sync_lock = threading.RLock()


def _get_achievement_bridge() -> AchievementBridge:
    cfg = _read_dashboard_config().get("achievement", {})
    if not isinstance(cfg, dict):
        cfg = {}
    ledger_path = str(cfg.get("ledger_path") or ACHIEVEMENT_LEDGER_PATH)
    intake_outbox = str(cfg.get("intake_outbox") or ACHIEVEMENT_INTAKE_OUTBOX)
    coach_outbox = str(cfg.get("coach_outbox") or AI_COACH_OUTBOX)
    return AchievementBridge(
        ledger_path=ledger_path,
        intake_outbox=intake_outbox,
        coach_outbox=coach_outbox,
    )


def _coach_mode() -> str:
    cfg = _read_dashboard_config().get("coach", {})
    if not isinstance(cfg, dict):
        return "ask"
    mode = str(cfg.get("mode") or "ask")
    return mode if mode in {"off", "ask", "auto"} else "ask"


# ── Background sync ─────────────────────────────────────────────────────────

_sync_stop = threading.Event()
_task_sync_stop = threading.Event()


def _get_task_store() -> TaskStore:
    """Return the lazily-created task store, recreating it when tests change its path."""
    global _task_store, _task_store_path
    configured_path = os.path.abspath(TASK_STORE_DB)
    if _task_store is None or _task_store_path != configured_path:
        _task_store = TaskStore(configured_path)
        _task_store_path = configured_path
    return _task_store


def _sync_loop() -> None:
    """Periodically export active sessions to the sync folder."""
    while not _sync_stop.wait(timeout=SYNC_EXPORT_INTERVAL):
        if not _sync_folder:
            continue
        try:
            sessions = _build_session_list()
            active = [s for s in sessions if s.get("is_running")]
            export_sessions(active, _sync_folder)
        except Exception:
            logger.debug("Background sync export failed", exc_info=True)


def _task_sync_loop() -> None:
    """Reconcile active CLI tasks and synchronize Obsidian in the background."""
    if not _get_task_store().list():
        try:
            with _task_sync_lock:
                _reconcile_tasks()
                _sync_tasks_to_obsidian()
                _reconcile_achievement_handoff()
        except Exception:
            logger.exception("Initial background task synchronization failed")
    while not _task_sync_stop.wait(timeout=TASK_SYNC_INTERVAL):
        try:
            with _task_sync_lock:
                _reconcile_tasks()
                _sync_tasks_to_obsidian()
                _reconcile_achievement_handoff()
        except Exception:
            logger.exception("Background task synchronization failed")


def _dashboard_session_visible(
    session: dict[str, Any],
    *,
    running_ids: set[str],
    cutoff: datetime,
) -> bool:
    session_id = str(session.get("id") or "")
    if session_id in running_ids:
        return True
    try:
        updated = datetime.fromisoformat(
            str(session.get("updated_at") or "").replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return False
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return updated >= cutoff


def _build_session_list(
    scope: Literal["all", "dashboard"] = "all",
    now: datetime | None = None,
) -> list[dict]:
    """Build the session list (shared by /api/sessions and the sync loop)."""
    result: list[dict] = []
    reference_time = now or datetime.now(UTC)
    cutoff = reference_time - timedelta(milliseconds=DASHBOARD_SESSION_WINDOW_MS)
    copilot_running = get_running_sessions()
    try:
        claude_running = get_running_claude_sessions()
    except Exception:
        logger.exception("Error loading running Claude Code sessions")
        claude_running = {}
    try:
        scout_running = get_running_scout_sessions()
    except Exception:
        logger.exception("Error loading running Scout sessions")
        scout_running = {}
    running_ids = {
        *copilot_running.keys(),
        *claude_running.keys(),
        *scout_running.keys(),
    }

    try:
        db = get_db()
        try:
            if scope == "dashboard":
                placeholders = ",".join("?" for _ in running_ids)
                running_clause = f" OR s.id IN ({placeholders})" if running_ids else ""
                running_order = (
                    f"CASE WHEN s.id IN ({placeholders}) THEN 0 ELSE 1 END, " if running_ids else ""
                )
                query = _SESSIONS_QUERY.replace(
                    "    ORDER BY s.updated_at DESC",
                    "    WHERE s.updated_at >= ?"
                    + running_clause
                    + f"\n    ORDER BY {running_order}s.updated_at DESC"
                    + "\n    LIMIT ?",
                )
                params = [
                    cutoff.isoformat(),
                    *sorted(running_ids),
                    *sorted(running_ids),
                    DASHBOARD_SESSION_LIMIT,
                ]
                rows = db.execute(query, params).fetchall()
            else:
                rows = db.execute(_SESSIONS_QUERY).fetchall()
        finally:
            db.close()

        for r in rows:
            s = dict(r)
            s["source"] = "copilot"
            proc = copilot_running.get(s["id"])
            evt = get_session_event_data(s["id"], is_running=proc is not None)
            result.append(_enrich_session(s, proc, evt))
    except FileNotFoundError:
        logger.debug("Copilot session store not found, falling back to events.jsonl")
        result.extend(
            _sessions_from_events(
                running=copilot_running,
                scope=scope,
                cutoff=cutoff,
            )
        )

    try:
        claude_sessions = get_claude_sessions(
            running=claude_running,
            updated_since=cutoff if scope == "dashboard" else None,
            limit=DASHBOARD_SESSION_LIMIT if scope == "dashboard" else None,
        )
        result.extend(claude_sessions)
    except Exception:
        logger.exception("Error loading Claude Code sessions")

    try:
        scout_sessions = get_scout_sessions(
            running=scout_running,
            updated_since=cutoff if scope == "dashboard" else None,
            limit=DASHBOARD_SESSION_LIMIT if scope == "dashboard" else None,
        )
        result.extend(scout_sessions)
    except Exception:
        logger.exception("Error loading Scout sessions")

    result = [session for session in result if not _is_internal_copilot_session(session)]
    visible_ids = {str(s.get("id")) for s in result if isinstance(s.get("id"), str)}
    hidden_ids = _get_hidden_session_ids(visible_ids=visible_ids)
    if hidden_ids:
        result = [s for s in result if s.get("id") not in hidden_ids]

    if scope == "dashboard":
        result = [
            session
            for session in result
            if _dashboard_session_visible(
                session,
                running_ids=running_ids,
                cutoff=cutoff,
            )
        ]
        running_result = [session for session in result if session.get("id") in running_ids]
        recent_result = [session for session in result if session.get("id") not in running_ids]
        running_result.sort(key=lambda session: str(session.get("updated_at") or ""), reverse=True)
        recent_result.sort(key=lambda session: str(session.get("updated_at") or ""), reverse=True)
        return (running_result + recent_result)[:DASHBOARD_SESSION_LIMIT]

    result.sort(key=lambda s: s.get("updated_at", ""), reverse=True)
    return result


@asynccontextmanager
async def _lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
    """Start background sync thread on startup, stop it on shutdown."""
    sync_thread: threading.Thread | None = None
    _sync_stop.clear()
    _task_sync_stop.clear()
    if _sync_folder:
        sync_thread = threading.Thread(target=_sync_loop, daemon=True, name="sync-export")
        sync_thread.start()
        logger.info("Background sync started (interval=%ds)", SYNC_EXPORT_INTERVAL)
    task_thread = threading.Thread(target=_task_sync_loop, daemon=True, name="task-sync")
    task_thread.start()
    logger.info("Background task sync started (interval=%ds)", TASK_SYNC_INTERVAL)

    yield

    _sync_stop.set()
    _task_sync_stop.set()
    if sync_thread is not None:
        sync_thread.join(timeout=5)
        logger.info("Background sync stopped")
    task_thread.join(timeout=5)
    logger.info("Background task sync stopped")


app = FastAPI(
    title="Agent Eye",
    version=__version__,
    description="Monitor all your GitHub Copilot CLI sessions in real-time.",
    lifespan=_lifespan,
)

# ── Security ─────────────────────────────────────────────────────────────────


# Per-instance token generated at startup; required on all /api/* requests.
#
# In normal/production use this is a fresh random token unique to each process,
# which is injected into the served HTML so only the same-origin frontend can
# call the API.
#
# For local development, the Vite dev server serves its *own* index.html (so it
# can't receive the injected token) and instead injects a fixed token of its
# own. To let that dev frontend authenticate, we allow the token to be overridden
# via the AGENTEYE_API_TOKEN env var — but ONLY when running from a source
# checkout (i.e. a ".git" directory exists at the repo root). A pip-installed
# production instance has no ".git", so it always ignores the env var and uses a
# random token. This means an AGENTEYE_API_TOKEN exported in the environment can
# never weaken a real deployment.
def _running_from_source_checkout() -> bool:
    """True when running from a dev git checkout (parent of the package dir
    contains a ``.git`` directory), False for a pip-installed package."""
    repo_root = os.path.dirname(PKG_DIR)
    return os.path.isdir(os.path.join(repo_root, ".git"))


_token_override = os.environ.get("AGENTEYE_API_TOKEN") if _running_from_source_checkout() else None
API_TOKEN: str = _token_override or secrets.token_urlsafe(32)

# CORS: only allow same-origin requests (no cross-origin API access)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],  # no cross-origin allowed
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization"],
)

# Paths that are exempt from token validation
_PUBLIC_PATH_PREFIXES = (
    "/static",
    "/assets",
    "/favicon",
    "/manifest",
    "/sw.js",
    "/docs",
    "/openapi.json",
)
_PUBLIC_API_PATHS = frozenset({"/api/server-info"})


@app.middleware("http")
async def _auth_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    """Require a valid token on /api/* requests."""
    path = request.url.path
    if path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
        token = request.query_params.get("token")
        if not token:
            auth = request.headers.get("authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:]
        if token != API_TOKEN:
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
    return await call_next(request)


# Mount /static for legacy assets (favicon, icons, etc.)
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ── Helpers ──────────────────────────────────────────────────────────────────


def _validate_session_id(session_id: str) -> str | None:
    """Return an error message if session_id is invalid, else None."""
    if not _SESSION_ID_RE.match(session_id):
        return "Invalid session ID format"
    return None


def get_db() -> sqlite3.Connection:
    """Open the session-store database in read-only mode."""
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(
            f"Session store not found at {DB_PATH}. "
            "Enable the SESSION_STORE experimental feature by adding "
            '"experimental": true to ~/.copilot/config.json, '
            "then start a new Copilot session."
        )
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _get_configured_plan_files() -> list[str]:
    """Return the configured plan filenames, or the default search list."""
    cfg = _read_dashboard_config()
    raw = cfg.get("planFiles")
    if not isinstance(raw, list):
        return list(DEFAULT_PLAN_FILES)
    plan_files = [entry.strip() for entry in raw if isinstance(entry, str) and entry.strip()]
    return plan_files or list(DEFAULT_PLAN_FILES)


def _get_copilot_session_cwd(session_id: str) -> str | None:
    """Resolve a Copilot session's working directory from the DB or events."""
    try:
        db = get_db()
    except FileNotFoundError:
        db = None

    if db is not None:
        try:
            row = db.execute("SELECT cwd FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row and row["cwd"]:
                return str(row["cwd"])
        finally:
            db.close()

    event_data = get_session_event_data(session_id)
    return event_data.cwd or None


def _resolve_session_cwd(session_id: str) -> str | None:
    """Resolve the working directory for Copilot, Claude, or Scout sessions."""
    if session_id.startswith(CC_PREFIX):
        return get_claude_session_cwd(session_id[len(CC_PREFIX) :])
    if session_id.startswith(SCOUT_PREFIX):
        return get_scout_session_cwd(session_id)
    return _get_copilot_session_cwd(session_id)


def _normalize_session_root(cwd: str | None) -> str | None:
    """Return a normalized absolute session root, or None if unusable."""
    if not cwd:
        return None
    root = os.path.abspath(cwd)
    if not os.path.isabs(root) or not os.path.isdir(root):
        return None
    return root


def _copilot_session_plan_path(session_id: str) -> str | None:
    """Return the plan file Copilot CLI keeps in the session-state directory.

    Copilot writes the session's working plan to
    ``~/.copilot/session-state/<session-id>/plan.md`` rather than the repo,
    so it takes priority over the cwd filename search.
    """
    candidate = os.path.join(SESSION_STATE_DIR, session_id, "plan.md")
    return candidate if os.path.isfile(candidate) else None


def _resolve_plan_path(cwd: str | None, plan_files: list[str]) -> str | None:
    """Return the first matching plan file inside ``cwd``."""
    root = _normalize_session_root(cwd)
    if not root:
        return None

    for plan_file in plan_files:
        normalized = os.path.normpath(plan_file)
        if os.path.isabs(plan_file) or normalized.startswith(".."):
            continue
        candidate = os.path.abspath(os.path.join(root, normalized))
        if os.path.commonpath([root, candidate]) != root:
            continue
        if os.path.isfile(candidate):
            return candidate
    return None


def _calculate_plan_progress(content: str) -> dict[str, int] | None:
    """Count Markdown checkbox items and return a done/total summary."""
    matches = re.findall(r"^\s*[-*]\s+\[([ xX])\]", content, flags=re.MULTILINE)
    total = len(matches)
    if total == 0:
        return None
    done = sum(1 for mark in matches if mark.lower() == "x")
    return {"done": done, "total": total}


def time_ago(iso_str: str | None) -> str:
    """Convert an ISO timestamp to a human-readable relative time string."""
    if not iso_str:
        return "unknown"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        now = datetime.now(UTC)
        seconds = int((now - dt).total_seconds())
        if seconds < SECONDS_PER_MINUTE:
            return f"{seconds}s ago"
        if seconds < SECONDS_PER_HOUR:
            return f"{seconds // SECONDS_PER_MINUTE}m ago"
        if seconds < SECONDS_PER_DAY:
            return f"{seconds // SECONDS_PER_HOUR}h ago"
        return f"{seconds // SECONDS_PER_DAY}d ago"
    except Exception:
        return iso_str


def get_recent_activity(session: dict) -> str:
    """Short description of recent activity from the latest checkpoint."""
    last_cp_title = session.get("last_cp_title") or ""
    last_cp_overview = session.get("last_cp_overview") or ""
    summary = session.get("summary") or ""

    if last_cp_title and last_cp_title.lower() != summary.lower():
        return last_cp_title
    if last_cp_overview:
        first_sentence = last_cp_overview.split(". ")[0]
        if len(first_sentence) > RECENT_ACTIVITY_MAX_LEN:
            return first_sentence[: RECENT_ACTIVITY_MAX_LEN - 3] + "..."
        return first_sentence
    return ""


def _extract_extra_args(cmdline: str) -> str:
    """Extract extra CLI arguments from a copilot process command line."""
    if not cmdline:
        return ""
    import shlex

    try:
        parts = shlex.split(cmdline, posix=(os.name != "nt"))
    except ValueError:
        parts = cmdline.split()

    start = 0
    for i, p in enumerate(parts):
        if "copilot" in p.lower():
            start = i + 1
            break

    extra: list[str] = []
    skip_next = False
    for p in parts[start:]:
        if skip_next:
            skip_next = False
            continue
        if p in ("--resume", "--log-dir"):
            skip_next = True
            continue
        extra.append(p)
    return " ".join(extra)


def build_restart_command(
    session: dict,
    yolo: bool = False,
    cmdline: str = "",
    agency: bool = False,
) -> str:
    """Build a restart command for a session."""
    sid = session["id"]
    cwd = session.get("cwd") or ""
    parts: list[str] = []
    if cwd:
        parts.append(f'cd "{cwd}" &&')
    prefix = "agency copilot" if agency else "copilot"
    cmd = f"{prefix} --resume {sid}"
    extra = _extract_extra_args(cmdline)
    if extra:
        cmd += " " + extra
    elif yolo:
        cmd += " --yolo"
    parts.append(cmd)
    return " ".join(parts)


# ── Session query helpers ────────────────────────────────────────────────────

_SESSIONS_QUERY = """
    SELECT
        s.id, s.cwd, s.repository, s.branch, s.summary,
        s.created_at, s.updated_at,
        (SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) as turn_count,
        (SELECT COUNT(*) FROM session_files sf WHERE sf.session_id = s.id) as file_count,
        (SELECT COUNT(*) FROM checkpoints cp WHERE cp.session_id = s.id) as checkpoint_count,
        (SELECT user_message FROM turns t WHERE t.session_id = s.id AND t.turn_index = 0) as first_msg,
        (SELECT title FROM checkpoints c WHERE c.session_id = s.id ORDER BY checkpoint_number DESC LIMIT 1) as last_cp_title,
        (SELECT overview FROM checkpoints c WHERE c.session_id = s.id ORDER BY checkpoint_number DESC LIMIT 1) as last_cp_overview
    FROM sessions s
    ORDER BY s.updated_at DESC
"""


def _enrich_session(s: dict, proc: ProcessInfo | None, evt: EventData) -> dict:
    """Enrich a raw session row with computed fields."""
    s["time_ago"] = time_ago(s["updated_at"])
    s["created_ago"] = time_ago(s["created_at"])
    is_running = proc is not None
    s["is_running"] = is_running

    if proc:
        s["state"] = proc.state
        s["waiting_context"] = proc.waiting_context
        s["bg_tasks"] = proc.bg_tasks
    else:
        s["state"] = None
        s["waiting_context"] = ""
        s["bg_tasks"] = 0

    # Backfill cwd/branch/repo from events when SQL has NULLs
    # For running sessions, always prefer live data (branch may have changed)
    if not s.get("cwd") and evt.cwd:
        s["cwd"] = evt.cwd
    if evt.branch and (not s.get("branch") or is_running):
        s["branch"] = evt.branch
    if not s.get("repository") and evt.repository:
        s["repository"] = evt.repository

    s["group"] = get_group_name(s)
    s["recent_activity"] = get_recent_activity(s)
    s["restart_cmd"] = build_restart_command(
        s,
        yolo=proc.yolo if proc else False,
        cmdline=proc.cmdline if proc else "",
        agency=proc.agency if proc else False,
    )
    s["mcp_servers"] = proc.mcp_servers if proc else evt.mcp_servers
    s["tool_calls"] = evt.tool_calls
    s["subagent_runs"] = evt.subagent_runs
    s["intent"] = evt.intent

    # Don't send large text fields to the client
    s.pop("first_msg", None)
    s.pop("last_cp_overview", None)
    s.pop("last_cp_title", None)
    return s


def _sessions_from_events(
    *,
    running: dict[str, ProcessInfo] | None = None,
    scope: Literal["all", "dashboard"] = "all",
    cutoff: datetime | None = None,
) -> list[dict]:
    """Build Copilot session list from events.jsonl when session-store.db is absent.

    Scans ``~/.copilot/session-state/*/events.jsonl`` to extract session
    metadata (cwd, branch, summary, timestamps, turn counts) so the
    dashboard still works without the experimental SESSION_STORE feature.
    """
    if not os.path.isdir(SESSION_STATE_DIR):
        return []

    running = running if running is not None else get_running_sessions()
    sessions: list[dict] = []

    for entry in os.listdir(SESSION_STATE_DIR):
        session_dir = os.path.join(SESSION_STATE_DIR, entry)
        events_file = os.path.join(session_dir, "events.jsonl")
        if not os.path.isdir(session_dir) or not os.path.isfile(events_file):
            continue

        sid = entry
        if scope == "dashboard" and cutoff is not None and sid not in running:
            try:
                modified_at = datetime.fromtimestamp(os.path.getmtime(events_file), tz=UTC)
            except OSError:
                continue
            if modified_at < cutoff:
                continue
        created_at = ""
        updated_at = ""
        cwd = ""
        branch = ""
        repository = ""
        summary = ""
        turn_count = 0

        try:
            with open(events_file, encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue

                    # Extract timestamp from every line (lightweight)
                    if '"timestamp"' in line:
                        try:
                            evt = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        ts = evt.get("timestamp", "")
                        if ts:
                            if not created_at:
                                created_at = ts
                            updated_at = ts

                        etype = evt.get("type", "")

                        if etype in ("session.start", "session.resume"):
                            ctx = evt.get("data", {}).get("context", {})
                            # Always overwrite so the latest resume context wins
                            if ctx.get("cwd"):
                                cwd = ctx["cwd"]
                            if ctx.get("branch"):
                                branch = ctx["branch"]
                            if ctx.get("repository"):
                                repository = ctx["repository"]

                        elif etype == "user.message" and not summary:
                            content = evt.get("data", {}).get("content", "")
                            if content:
                                summary = content[:200]

                        elif etype == "assistant.turn_end":
                            turn_count += 1
        except OSError as e:
            logger.debug("Error reading events for %s: %s", sid, e)
            continue

        if not created_at:
            continue

        proc = running.get(sid)
        evt = get_session_event_data(sid, is_running=proc is not None)

        s: dict = {
            "id": sid,
            "cwd": cwd,
            "repository": repository,
            "branch": branch,
            "summary": summary or "(No summary)",
            "created_at": created_at,
            "updated_at": updated_at or created_at,
            "turn_count": turn_count,
            "file_count": 0,
            "checkpoint_count": 0,
            "first_msg": None,
            "last_cp_title": None,
            "last_cp_overview": None,
            "source": "copilot",
        }
        result = _enrich_session(s, proc, evt)
        sessions.append(result)

    return sessions


# ── API Routes ───────────────────────────────────────────────────────────────

_TEMP_SESSION_RE = re.compile(r"^/tmp/tmp[a-z0-9]{8}$", re.IGNORECASE)
_INTAKE_PROMPT_PREFIX = "请使用 achievement-intake 技能。仅评估 AgentEye 队列中 source_key 为 "


def _intake_session_dir() -> Path:
    return Path.home() / ".copilot" / "agenteye" / "intake-session"


def _is_internal_copilot_session(item: dict) -> bool:
    """Identify one-shot probes and scheduled skill invocations from session metadata."""
    if item.get("source") != "copilot":
        return False

    cwd = str(item.get("cwd") or "").rstrip("/")
    turn_count = int(item.get("turn_count") or 0)
    title = str(item.get("title") or item.get("summary") or "").strip()
    no_repository = not item.get("repository") and not item.get("branch")
    normalized_title = title.casefold()

    if Path(cwd) == _intake_session_dir() or any(
        str(item.get(field) or "").startswith(_INTAKE_PROMPT_PREFIX)
        for field in ("first_msg", "title", "summary")
    ):
        return True

    if (
        _TEMP_SESSION_RE.fullmatch(cwd)
        and no_repository
        and turn_count <= 1
        and _short_lived_internal_session(item)
    ):
        return True

    if (
        cwd == str(Path.home())
        and re.fullmatch(r"Reply exactly READY\.?", title, re.IGNORECASE)
        and turn_count <= 1
        and no_repository
        and _short_lived_internal_session(item)
    ):
        return True

    if (
        cwd in {str(Path.home()), str(_intake_session_dir())}
        and no_repository
        and normalized_title.startswith(
            (
                "evaluate agenteye queue request",
                "evaluate agenteye queued request",
                "evaluate achievement intake request",
            )
        )
    ):
        return True

    skill_root = str(Path.home() / ".copilot" / "skills")
    if (
        cwd.startswith(skill_root + os.sep)
        and title.startswith(f"Read and follow {cwd}{os.sep}SKILL.md")
        and turn_count <= 1
        and no_repository
    ):
        return True
    return False


def _short_lived_internal_session(item: dict) -> bool:
    try:
        created = datetime.fromisoformat(str(item["created_at"]).replace("Z", "+00:00"))
        updated = datetime.fromisoformat(str(item["updated_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return False
    duration = (updated - created).total_seconds()
    return 0 <= duration <= 300


def _reviewable_tasks(tasks: list[dict]) -> list[dict]:
    """Exclude internal automation without deleting durable session evidence."""
    internal_ids = set(_internal_session_metadata(list(tasks)))
    return [task for task in tasks if task.get("session_id") not in internal_ids]


def _internal_session_metadata(tasks: list[dict]) -> dict[str, dict]:
    """Resolve only task-linked Copilot sessions for internal automation checks."""
    session_ids = list(
        {
            str(task["session_id"])
            for task in tasks
            if task.get("source") == "copilot" and task.get("session_id")
        }
    )
    if not session_ids:
        return {}
    try:
        db = get_db()
    except FileNotFoundError:
        return {}
    placeholders = ",".join("?" for _ in session_ids)
    try:
        rows = db.execute(
            "SELECT s.id, s.cwd, s.repository, s.branch, s.summary, "
            "s.created_at, s.updated_at, "
            "(SELECT substr(t.user_message, 1, 160) FROM turns t "
            "WHERE t.session_id = s.id AND t.turn_index = 0 LIMIT 1) AS first_msg, "
            "(SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) AS turn_count "
            f"FROM sessions s WHERE s.id IN ({placeholders})",
            session_ids,
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        db.close()
    return {
        str(row["id"]): dict(row)
        for row in rows
        if _is_internal_copilot_session({**dict(row), "source": "copilot"})
    }


def _task_source_message(session: dict) -> tuple[str, int]:
    """Use session metadata plus turn count without exporting raw turn content."""
    detail = api_session_detail(str(session["id"]))
    latest_turn_index = -1
    if isinstance(detail, dict):
        turns = detail.get("turns", [])
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            latest_turn_index = max(latest_turn_index, int(turn.get("turn_index", -1)))
    title = str(
        session.get("intent")
        or session.get("recent_activity")
        or session.get("summary")
        or "Untitled task"
    ).strip()
    turn_count = int(session.get("turn_count", 0) or 0)
    return title[:500], max(latest_turn_index, turn_count - 1, 0)


def _reconcile_tasks(sessions: list[dict] | None = None) -> list[dict]:
    """Map active CLI sessions to durable tasks and transition idle sessions."""
    store = _get_task_store()
    if sessions is None:
        sessions = _build_session_list(scope="dashboard")
    by_session = {str(session["id"]): session for session in sessions}
    reconciled: list[dict] = []

    for session in sessions:
        if not session.get("is_running") or _is_internal_copilot_session(session):
            continue
        message, turn_index = _task_source_message(session)
        reconciled.append(
            store.reconcile_session(
                session_id=str(session["id"]),
                source=str(session.get("source") or "copilot"),
                title=message,
                turn_index=turn_index,
                cwd=str(session.get("cwd") or ""),
                is_running=True,
                session_state=str(session.get("state") or "unknown"),
            )
        )

    for task in store.list():
        if task["status"] in {"completed", "awaiting_confirmation", "merged"}:
            continue
        open_session = by_session.get(task["session_id"])
        if open_session is not None and open_session.get("is_running"):
            continue
        reconciled.append(
            store.reconcile_session(
                session_id=task["session_id"],
                source=task["source"],
                title=task["summary"],
                turn_index=task["last_turn_index"],
                cwd=task["cwd"],
                is_running=False,
                session_state="unknown",
            )
        )
    return reconciled


def _obsidian_config() -> tuple[ObsidianSync | None, str, ObsidianSyncConfig | None]:
    cfg = _read_dashboard_config().get("obsidian", {})
    if not isinstance(cfg, dict) or not cfg.get("enabled", False):
        return None, "disabled", None

    configured_path = str(cfg.get("vault_path") or "").strip()
    vault_path = Path(configured_path).expanduser() if configured_path else None
    if vault_path is None:
        vault_path = discover_obsidian_vault()
    if vault_path is None:
        return None, "vault_not_configured", None
    if not vault_path.is_dir():
        return None, "vault_not_found", None

    task_folder = str(cfg.get("task_folder") or "AgentEye/Tasks")
    resolved = ObsidianSyncConfig(vault_path=vault_path, task_folder=task_folder)
    return ObsidianSync(resolved), "enabled", resolved


def _sync_tasks_to_obsidian(*, read_feedback: bool = True) -> tuple[int, str]:
    """Apply manual completion changes, then publish changed task snapshots."""
    writer, status, config = _obsidian_config()
    if writer is None or config is None:
        return 0, status

    store = _get_task_store()
    synced = 0
    with _task_sync_lock:
        for task in _reviewable_tasks(store.list()):
            if read_feedback:
                checked = writer.read_daily_task_completion(task)
                if checked is True and task["status"] != "completed":
                    task = store.confirm(task["id"])
                elif checked is False and task["status"] == "completed":
                    task = store.reopen(task["id"])

            snapshot = (
                str(task["updated_at"]),
                str(task["status"]),
                str(task["last_activity_date"]),
            )
            if _obsidian_snapshots.get(task["id"]) == snapshot and task["obsidian_path"]:
                continue
            result = writer.sync_task(task, store.activities(task["id"]))
            task = store.set_obsidian_path(task["id"], result.task_path.as_posix())
            _obsidian_snapshots[task["id"]] = snapshot
            synced += 1
    return synced, status


def _reconcile_achievement_handoff() -> tuple[int, int]:
    """Observe intake writes and stage only downstream Coach requests."""
    bridge = _get_achievement_bridge()
    links = bridge.find_links()
    store = _get_task_store()
    linked_count = 0
    coach_count = 0
    mode = _coach_mode()
    reviewable_tasks = _reviewable_tasks(store.list())

    with _task_sync_lock:
        for task in reviewable_tasks:
            source_key = task.get("achievement_source_key")
            if not source_key:
                continue
            refs = links.get(str(source_key), [])
            if refs:
                if task["achievement_status"] != "linked":
                    task = store.mark_achievement_linked(task["id"], achievement_ref=refs[0])
                    linked_count += 1
                for duplicate in _matching_achievement_duplicates(task, reviewable_tasks):
                    store.merge_achievement_duplicate(
                        duplicate["id"],
                        target_id=task["id"],
                        achievement_status="linked",
                        achievement_ref=refs[0],
                    )
                receipt = bridge.intake_result_path(task["id"])
                if receipt is not None:
                    try:
                        if receipt.read_text(encoding="utf-8").strip() == "recorded":
                            receipt.unlink()
                    except FileNotFoundError:
                        pass
            if task["status"] == "completed" and task["achievement_status"] == "pending_intake":
                receipt = bridge.intake_result_path(task["id"])
                if receipt is not None:
                    try:
                        if receipt.read_text(encoding="utf-8").strip() == "not_recorded":
                            task = store.skip_achievement(task["id"])
                            for duplicate in _matching_achievement_duplicates(
                                task, reviewable_tasks
                            ):
                                store.merge_achievement_duplicate(
                                    duplicate["id"],
                                    target_id=task["id"],
                                    achievement_status="skipped",
                                )
                            receipt.unlink(missing_ok=True)
                    except FileNotFoundError:
                        pass
                    except (OSError, UnicodeError):
                        logger.debug("Could not reconcile intake result", exc_info=True)
            if task["status"] == "completed" and task["achievement_status"] == "candidate":
                task = store.request_achievement_review(task["id"])
            if (
                task["achievement_status"] == "pending_intake"
                and task.get("achievement_source_key")
                and not bridge.has_intake_request(task["achievement_source_key"])
            ):
                try:
                    bridge.enqueue_intake(task)
                except OSError:
                    logger.warning(
                        "Could not append achievement intake request; will retry",
                        exc_info=True,
                    )
            if task["achievement_status"] != "linked":
                continue

            current_coach_status = task.get("coach_status") or "off"
            should_apply = (
                mode == "off"
                or (
                    mode == "ask"
                    and current_coach_status
                    not in {
                        "needs_confirmation",
                        "pending",
                        "generated",
                        "skipped",
                    }
                )
                or (
                    mode == "auto"
                    and current_coach_status not in {"pending", "generated", "skipped"}
                )
            )
            if not should_apply:
                continue
            coach_status = bridge.apply_coach_policy(task, mode)
            if coach_status != current_coach_status:
                store.set_coach_status(task["id"], coach_status)
                coach_count += 1
    return linked_count, coach_count


def _matching_achievement_duplicates(
    task: dict[str, Any], tasks: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    summary = " ".join(str(task.get("summary") or task.get("title") or "").split()).casefold()
    if not summary:
        return []
    return [
        candidate
        for candidate in tasks
        if candidate["id"] != task["id"]
        and candidate.get("session_id") == task.get("session_id")
        and candidate.get("status") == "completed"
        and candidate.get("achievement_status") in {"candidate", "pending_intake"}
        and " ".join(
            str(candidate.get("summary") or candidate.get("title") or "").split()
        ).casefold()
        == summary
    ]


@app.get("/api/sessions", response_model=list[SessionResponse])
def api_sessions(scope: Literal["all", "dashboard"] = "all"):
    """List all sessions with enriched metadata."""
    return _build_session_list(scope=scope)


def _recent_session_ids(active_ids: set[str] | None = None) -> set[str]:
    """Return recent visible session IDs without enriching session payloads."""
    cutoff = datetime.now(UTC) - timedelta(days=5)
    updates: dict[str, str] = {}
    try:
        db = get_db()
        try:
            try:
                rows = db.execute(
                    "SELECT s.id, s.cwd, s.repository, s.branch, s.summary, "
                    "s.created_at, s.updated_at, "
                    "(SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) AS turn_count "
                    "FROM sessions s"
                ).fetchall()
            except sqlite3.OperationalError:
                try:
                    rows = db.execute(
                        "SELECT id, cwd, repository, branch, summary, created_at, updated_at "
                        "FROM sessions"
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = db.execute("SELECT id, updated_at FROM sessions").fetchall()
            updates.update(
                {
                    str(row["id"]): str(row["updated_at"] or "")
                    for row in rows
                    if not _is_internal_copilot_session({**dict(row), "source": "copilot"})
                }
            )
        finally:
            db.close()
    except FileNotFoundError:
        if os.path.isdir(SESSION_STATE_DIR):
            try:
                for session_id in os.listdir(SESSION_STATE_DIR):
                    events_file = os.path.join(SESSION_STATE_DIR, session_id, "events.jsonl")
                    try:
                        mtime = os.path.getmtime(events_file)
                    except OSError:
                        continue
                    updates[session_id] = datetime.fromtimestamp(mtime, tz=UTC).isoformat()
            except OSError:
                pass

    updates.update(get_claude_session_updates())
    updates.update(get_scout_session_updates())
    recent: set[str] = set()
    for session_id, value in updates.items():
        try:
            updated = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            continue
        if updated >= cutoff:
            recent.add(session_id)
    if active_ids:
        recent.update(active_ids & updates.keys())
    return recent - _get_hidden_session_ids()


@app.get("/api/session-counts", response_model=SessionCountsResponse)
def api_session_counts(active_ids: str = ""):
    """Return sidebar counts from indexed session metadata."""
    supplied_active = {value.strip() for value in active_ids.split(",") if value.strip()}
    recent_ids = _recent_session_ids(supplied_active)
    active = len(supplied_active & recent_ids)
    return {"active": active, "previous": len(recent_ids - supplied_active)}


@app.get("/api/tasks", response_model=list[TaskResponse])
def api_tasks(status: str | None = None):
    """List tracked tasks, optionally filtered by lifecycle status."""
    allowed = {"active", "awaiting_confirmation", "completed", "blocked"}
    if status is not None and status not in allowed:
        return JSONResponse({"error": "Invalid task status"}, status_code=400)
    tasks = _reviewable_tasks(_get_task_store().list(status))
    tasks = _enrich_tasks_from_session_store(tasks)
    _, intake_keys = _intake_snapshot(tasks)
    now = datetime.now(UTC)
    return [
        {**task, "achievement_intake_state": achievement_intake_state(task, intake_keys, now)}
        for task in tasks
    ]


def _intake_snapshot(tasks: list[dict]) -> tuple[set[str], set[str] | None]:
    pending_keys = {
        str(task["achievement_source_key"])
        for task in tasks
        if task.get("achievement_status") == "pending_intake" and task.get("achievement_source_key")
    }
    if not pending_keys:
        return pending_keys, set()
    try:
        return pending_keys, _get_achievement_bridge().intake_request_keys()
    except OSError as exc:
        logger.warning("Could not read achievement intake outbox: %s", exc)
        return pending_keys, None


@app.get("/api/attention", response_model=AttentionOverviewResponse)
def api_attention():
    """Return a privacy-safe aggregate of work that can advance now."""
    tasks = _reviewable_tasks(_get_task_store().list())
    pending_keys, intake_keys = _intake_snapshot(tasks)
    return build_attention_overview(
        tasks=tasks,
        intake_keys=intake_keys,
        processes=_current_processes(),
        skill_feedback=get_skill_feedback_overview(),
        obsidian=get_obsidian_attention(
            _read_dashboard_config(),
            tasks=tasks,
            queued_intake=len(pending_keys & (intake_keys or set())),
        ),
    )


@app.get("/api/control-plane")
def api_control_plane(request: Request):
    """Return a safe overview of the local personal-agent runtime stack."""
    active_url = f"{request.url.scheme}://{request.url.netloc}/"
    return inspect_control_plane(
        _read_dashboard_config(),
        agenteye_version=__version__,
        personal_version=__personal_version__,
        active_agenteye_url=active_url,
    )


@app.post("/api/coach/start")
def api_start_coach():
    """Start the configured local AI Coach dashboard if it is offline."""
    try:
        return start_coach(_read_dashboard_config())
    except (CoachStartError, OSError, ValueError) as exc:
        return JSONResponse(
            {"error": "coach_start_failed", "detail": str(exc)},
            status_code=503,
        )


@app.get("/api/memory-overview", response_model=MemoryOverviewResponse)
def api_memory_overview():
    """Return a metadata-only Personal Memory workbench overview."""
    return get_memory_overview(_read_dashboard_config())


@app.get("/api/obsidian-overview", response_model=ObsidianOverviewResponse)
def api_obsidian_overview():
    """Return aggregate Vault, Git, task, and achievement status."""
    tasks = _reviewable_tasks(_get_task_store().list())
    pending_keys = {
        str(task["achievement_source_key"])
        for task in tasks
        if task.get("achievement_status") == "pending_intake" and task.get("achievement_source_key")
    }
    return get_obsidian_overview(
        _read_dashboard_config(),
        tasks=tasks,
        git_async=True,
        queued_intake=_get_achievement_bridge().queued_intake_count(pending_keys),
    )


@app.get(
    "/api/skill-feedback-overview",
    response_model=SkillFeedbackOverviewResponse,
)
def api_skill_feedback_overview():
    """Return a privacy-safe summary of recurring skill feedback."""
    return get_skill_feedback_overview()


@app.post("/api/skill-feedback/{fingerprint}/acknowledge", response_model=ActionResponse)
def api_acknowledge_skill_feedback(fingerprint: str):
    """Mark a pending recommendation reviewed without modifying the skill."""
    if not acknowledge_skill_feedback(fingerprint):
        return JSONResponse(
            {
                "success": False,
                "message": "No pending skill feedback recommendation matched.",
            },
            status_code=404,
        )
    return {
        "success": True,
        "message": "Optimization review acknowledged; skill files were not changed.",
    }


@app.post("/api/tasks/sync", response_model=TaskSyncResponse)
def api_tasks_sync():
    """Reconcile current sessions and publish changed tasks."""
    sessions = _build_session_list(scope="dashboard")
    with _task_sync_lock:
        reconciled = _reconcile_tasks(sessions)
        obsidian_synced, obsidian_status = _sync_tasks_to_obsidian()
        achievement_linked, coach_staged = _reconcile_achievement_handoff()
    return {
        "tasks": _enrich_tasks_with_sessions(
            _reviewable_tasks(_get_task_store().list()),
            sessions,
        ),
        "reconciled": len(reconciled),
        "obsidian_synced": obsidian_synced,
        "obsidian_status": obsidian_status,
        "achievement_linked": achievement_linked,
        "coach_staged": coach_staged,
    }


def _enrich_tasks_from_session_store(tasks: list[dict]) -> list[dict]:
    """Read task identity from indexed session metadata without scanning sessions."""
    sessions: list[dict] = []
    copilot_ids = [str(task["session_id"]) for task in tasks if task.get("source") == "copilot"]
    if copilot_ids:
        try:
            db = get_db()
        except FileNotFoundError:
            db = None
        if db is not None:
            placeholders = ",".join("?" for _ in copilot_ids)
            try:
                rows = db.execute(
                    f"SELECT id, repository, branch FROM sessions WHERE id IN ({placeholders})",
                    copilot_ids,
                ).fetchall()
                sessions.extend(dict(row) for row in rows)
            finally:
                db.close()

    claude_ids = {str(task["session_id"]) for task in tasks if task.get("source") == "claude"}
    scout_ids = {str(task["session_id"]) for task in tasks if task.get("source") == "scout"}
    if claude_ids:
        sessions.extend(get_claude_session_identities(claude_ids))
    if scout_ids:
        sessions.extend(get_scout_session_identities(scout_ids))

    running = get_cached_running_sessions()
    sessions_by_id = {str(session["id"]): session for session in sessions}
    for session_id in copilot_ids:
        if session_id not in running:
            continue
        session = sessions_by_id.setdefault(session_id, {"id": session_id})
        event = get_session_event_data(session_id, is_running=True)
        if event.branch:
            session["branch"] = event.branch
        if event.repository:
            session["repository"] = event.repository
    return _enrich_tasks_with_sessions(tasks, sessions)


def _enrich_tasks_with_sessions(tasks: list[dict], sessions: list[dict]) -> list[dict]:
    """Attach stable session identity to tasks without persisting conversation data."""
    sessions_by_id = {str(session["id"]): session for session in sessions}
    enriched: list[dict] = []
    for task in tasks:
        session = sessions_by_id.get(str(task["session_id"]), {})
        cwd = str(task.get("cwd") or "")
        repository = session.get("repository")
        if not repository and cwd:
            repository = Path(cwd.replace("\\", "/")).name or None
        enriched.append(
            {
                **task,
                "repository": repository,
                "branch": session.get("branch"),
                "session_short_id": re.sub(r"^(cc:|scout:)", "", str(task["session_id"]))[:6],
            }
        )
    return enriched


@app.post("/api/task/{task_id}/confirm", response_model=TaskResponse)
def api_task_confirm(task_id: str):
    with _task_sync_lock:
        try:
            task = _get_task_store().confirm(task_id)
        except KeyError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        _sync_tasks_to_obsidian(read_feedback=False)
    return task


@app.post("/api/task/{task_id}/reopen", response_model=TaskResponse)
def api_task_reopen(task_id: str):
    with _task_sync_lock:
        try:
            task = _get_task_store().reopen(task_id)
        except KeyError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        _sync_tasks_to_obsidian(read_feedback=False)
    return task


@app.post("/api/task/{task_id}/split", response_model=TaskResponse)
def api_task_split(task_id: str, request: TaskSplitRequest):
    with _task_sync_lock:
        try:
            task = _get_task_store().split(
                task_id, title=request.title, turn_index=request.turn_index
            )
        except KeyError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        _sync_tasks_to_obsidian(read_feedback=False)
    return task


@app.post("/api/task/merge", response_model=TaskResponse)
def api_task_merge(request: TaskMergeRequest):
    with _task_sync_lock:
        try:
            task = _get_task_store().merge(target_id=request.target_id, source_id=request.source_id)
        except KeyError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        _sync_tasks_to_obsidian(read_feedback=False)
    return task


@app.post("/api/task/{task_id}/achievement/request", response_model=TaskResponse)
def api_task_achievement_request(task_id: str):
    with _task_sync_lock:
        store = _get_task_store()
        try:
            task = store.request_achievement_review(task_id)
            if task["achievement_status"] != "linked":
                _get_achievement_bridge().enqueue_intake(task)
        except KeyError:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except OSError:
            logger.warning("Could not queue achievement intake request", exc_info=True)
            return JSONResponse({"error": "Could not queue intake request"}, status_code=503)
    return task


@app.post("/api/task/{task_id}/achievement/skip", response_model=TaskResponse)
def api_task_achievement_skip(task_id: str):
    try:
        return _get_task_store().skip_achievement(task_id)
    except KeyError:
        return JSONResponse({"error": "Task not found"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)


def _launch_intake_console(executable: str, prompt: str) -> None:
    args = [executable, "--allow-all", "--interactive", prompt]
    cwd = _intake_session_dir()
    cwd.mkdir(parents=True, exist_ok=True)
    options: dict[str, Any] = {"cwd": cwd}
    distro = os.environ.get("WSL_DISTRO_NAME")
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    elif sys.platform == "linux" and distro:
        tmux = shutil.which("tmux")
        if not tmux:
            raise OSError("tmux is required for the WSL intake console")
        argument_list = subprocess.list2cmdline(
            [
                "--distribution",
                distro,
                "--cd",
                str(cwd),
                "--exec",
                tmux,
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
                *args,
            ]
        )
        env = os.environ.copy()
        env["AGENTEYE_WSL_ARGS"] = argument_list
        env["WSLENV"] = ":".join(filter(None, [env.get("WSLENV"), "AGENTEYE_WSL_ARGS/w"]))
        try:
            subprocess.run(
                [
                    "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    r"Start-Process -ErrorAction Stop -FilePath C:\Windows\System32\wsl.exe "
                    "-ArgumentList $env:AGENTEYE_WSL_ARGS",
                ],
                env=env,
                check=True,
                timeout=10,
                capture_output=True,
            )
        except subprocess.SubprocessError as exc:
            raise OSError("Windows could not launch WSL") from exc
        return
    else:
        raise OSError("No supported interactive console")

    process = subprocess.Popen(args, **options)
    threading.Thread(target=process.wait, daemon=True).start()


@app.post("/api/task/{task_id}/achievement/evaluate", status_code=202)
def api_task_achievement_evaluate(task_id: str):
    store = _get_task_store()
    task = store.get(task_id)
    if task is None:
        return JSONResponse({"error": "Task not found"}, status_code=404)
    key = task.get("achievement_source_key")
    if (
        task["status"] != "completed"
        or task["achievement_status"] not in {"candidate", "pending_intake"}
        or not isinstance(key, str)
        or key != f"task:{task_id}"
        or not re.fullmatch(r"task:[0-9a-f-]+", key)
    ):
        return JSONResponse({"error": "Task is not ready for evaluation"}, status_code=409)
    try:
        bridge = _get_achievement_bridge()
        if key in bridge.find_links():
            return JSONResponse({"error": "Achievement is already recorded"}, status_code=409)
        if task["achievement_status"] == "candidate":
            task = store.request_achievement_review(task_id)
            bridge.enqueue_intake(task)
        if key not in bridge.intake_request_keys():
            return JSONResponse({"error": "Intake request is not queued"}, status_code=409)
        executable = shutil.which("copilot")
        if not executable:
            raise OSError("Copilot CLI not found")
        result_path = bridge.intake_result_path(task_id)
        assert result_path is not None
        result_path.parent.mkdir(parents=True, exist_ok=True)
        prompt = (
            f"{_INTAKE_PROMPT_PREFIX}{key} 的请求。"
            f"请从 {json.dumps(str(bridge.intake_outbox), ensure_ascii=False)} 读取指定请求。"
            "收录前请核实证据并检查成果账本是否已有对应记录。不要处理其他请求。"
            "评估完成后请选择符合事实的状态: recorded | not_recorded | review_needed。"
            "请在以下回执文件中只写所选状态名称: "
            f"{json.dumps(str(result_path), ensure_ascii=False)}。"
            "recorded 仅在账本收录成功后使用。review_needed 用于证据不足、评估中断或需用户确认。"
            "not_recorded 用于评估完成且明确不应收录。不要猜测状态。"
            "若状态为 recorded 必须同时更新 ACHIEVEMENT_LOG、对应日期的 Obsidian Daily "
            "和 Achievements Index。其他状态不要写入这些文件。"
            "对应日期必须取自队列请求的 completed_at。若 completed_at 缺失则使用 started。"
            "不要使用评估当天的日期。也不要只更新 Index 而跳过对应 Daily note。"
            "请用中文回复。需要我确认的事项和最终评估结果也请用中文说明。"
        )
        _launch_intake_console(executable, prompt)
    except OSError:
        logger.debug("Could not open interactive achievement evaluation", exc_info=True)
        return JSONResponse(
            {"error": "Could not open a Copilot terminal."},
            status_code=503,
        )
    return {"success": True}


@app.post("/api/task/{task_id}/coach/request", response_model=TaskResponse)
def api_task_coach_request(task_id: str):
    with _task_sync_lock:
        store = _get_task_store()
        task = store.get(task_id)
        if task is None:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        if task["achievement_status"] != "linked":
            return JSONResponse(
                {"error": "Coach requests require a linked achievement"}, status_code=409
            )
        mode = _coach_mode()
        if mode == "off":
            return JSONResponse({"error": "AI Coach mode is off"}, status_code=409)
        if task["coach_status"] in {"pending", "generated", "skipped"}:
            return task
        if mode == "ask" and task["coach_status"] != "needs_confirmation":
            return JSONResponse(
                {"error": "Coach practice is already requested or not awaiting approval"},
                status_code=409,
            )
        _get_achievement_bridge().apply_coach_policy(task, "auto")
        return store.set_coach_status(task_id, "pending")


@app.post("/api/task/{task_id}/coach/skip", response_model=TaskResponse)
def api_task_coach_skip(task_id: str):
    with _task_sync_lock:
        store = _get_task_store()
        task = store.get(task_id)
        if task is None:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        if task["achievement_status"] != "linked":
            return JSONResponse(
                {"error": "Coach confirmation requires a linked achievement"},
                status_code=409,
            )
        if task["coach_status"] in {"pending", "generated", "skipped"}:
            return task
        if task["coach_status"] != "needs_confirmation":
            return JSONResponse(
                {"error": "Coach practice is not awaiting confirmation"},
                status_code=409,
            )
        return store.set_coach_status(task_id, "skipped")


@app.get("/api/session/{session_id:path}/plan", response_model=PlanResponse)
def api_session_plan(session_id: str):
    """Return the first matching plan file for a session."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)

    plan_path = None
    root = None
    if not session_id.startswith(CC_PREFIX):
        plan_path = _copilot_session_plan_path(session_id)
        if plan_path:
            root = os.path.abspath(os.path.join(SESSION_STATE_DIR, session_id))
    if not plan_path:
        cwd = _resolve_session_cwd(session_id)
        plan_path = _resolve_plan_path(cwd, _get_configured_plan_files())
        root = _normalize_session_root(cwd)
    if not plan_path:
        return {"path": None, "content": None, "mtime": None, "progress": None}

    try:
        if not root or os.path.commonpath([root, plan_path]) != root:
            return {"path": None, "content": None, "mtime": None, "progress": None}
        with open(plan_path, encoding="utf-8", errors="replace") as f:
            content = f.read()
        mtime = datetime.fromtimestamp(os.path.getmtime(plan_path), tz=UTC).isoformat()
    except OSError as e:
        logger.debug("Error reading plan file %s: %s", plan_path, e)
        return JSONResponse({"error": "Unable to read plan file"}, status_code=500)

    return {
        "path": str(plan_path),
        "content": content,
        "mtime": mtime,
        "progress": _calculate_plan_progress(content),
    }


def _copilot_session_turns(session_id: str, *, before: int | None, limit: int) -> dict:
    try:
        db = get_db()
    except FileNotFoundError:
        return {"turns": [], "has_earlier": False}

    params: list[object] = [session_id]
    where = ""
    if before is not None:
        where = " AND turn_index < ?"
        params.append(before)
    params.append(limit + 1)
    try:
        rows = db.execute(
            "SELECT turn_index, user_message, assistant_response "
            "FROM turns WHERE session_id = ?"
            f"{where} ORDER BY turn_index DESC LIMIT ?",
            params,
        ).fetchall()
    finally:
        db.close()
    page = list(rows)
    has_earlier = len(page) > limit
    if has_earlier:
        page = page[:limit]
    turns = [dict(row) for row in reversed(page)]
    if any(not turn.get("assistant_response") for turn in turns):
        recovered = _copilot_assistant_responses_from_events(session_id)
        for turn in turns:
            if turn.get("assistant_response") or not turn.get("user_message"):
                continue
            matches = [
                response
                for user_message, response in recovered
                if user_message == turn["user_message"]
            ]
            if len(matches) == 1:
                turn["assistant_response"] = matches[0] or None
    return {
        "turns": turns,
        "has_earlier": has_earlier,
    }


def _copilot_assistant_responses_from_events(session_id: str) -> list[tuple[str, str]]:
    """Recover visible assistant replies missing from the session-store turns."""
    events_file = os.path.join(SESSION_STATE_DIR, session_id, "events.jsonl")
    try:
        stat = os.stat(events_file)
    except OSError:
        _assistant_event_cache.pop(events_file, None)
        return []
    cached = _assistant_event_cache.get(events_file)
    if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        _assistant_event_cache.move_to_end(events_file)
        return cached[2]

    user_order: list[str] = []
    user_content: dict[str, str] = {}
    replies: dict[str, list[str]] = {}
    try:
        with open(events_file, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if '"user.message"' not in line and '"assistant.message"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                data = event.get("data", {})
                if event.get("type") == "user.message":
                    message_id = data.get("messageId")
                    if isinstance(message_id, str):
                        user_order.append(message_id)
                        content = data.get("content")
                        if isinstance(content, str):
                            user_content[message_id] = content
                    continue
                if event.get("type") != "assistant.message":
                    continue
                originating_id = data.get("originatingMessageId")
                content = data.get("content")
                if not isinstance(originating_id, str) or not isinstance(content, str):
                    continue
                content = content.strip()
                if not content:
                    continue
                current = replies.setdefault(originating_id, [])
                if content not in current:
                    current.append(content)
    except OSError:
        return []

    responses = [
        (
            user_content.get(message_id, ""),
            "\n\n".join(replies.get(message_id, [])),
        )
        for message_id in user_order
    ]
    _assistant_event_cache[events_file] = (
        stat.st_mtime_ns,
        stat.st_size,
        responses,
    )
    while len(_assistant_event_cache) > _MAX_ASSISTANT_EVENT_CACHE:
        _assistant_event_cache.popitem(last=False)
    return responses


@app.get(
    "/api/session/{session_id:path}/turns",
    response_model=SessionTurnsResponse,
)
def api_session_turns(
    session_id: str,
    before: int | None = None,
    limit: int = Query(default=10, ge=1, le=20),
):
    """Return a bounded, chronological page of read-only conversation turns."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    if session_id.startswith(CC_PREFIX):
        return get_claude_session_turns(
            session_id[len(CC_PREFIX) :],
            before=before,
            limit=limit,
        )
    if session_id.startswith(SCOUT_PREFIX):
        return get_scout_session_turns(session_id, before=before, limit=limit)
    return _copilot_session_turns(session_id, before=before, limit=limit)


@app.get("/api/session/{session_id:path}", response_model=SessionDetailResponse)
def api_session_detail(session_id: str):
    """Get detailed info for a single session."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)

    # Route Claude Code sessions to their own reader
    if session_id.startswith(CC_PREFIX):
        raw_id = session_id[len(CC_PREFIX) :]
        return get_claude_session_detail(raw_id)
    if session_id.startswith(SCOUT_PREFIX):
        return get_scout_session_detail(session_id)

    try:
        db = get_db()
    except FileNotFoundError:
        # No DB — return what we can from events.jsonl alone
        events_file = os.path.join(SESSION_STATE_DIR, session_id, "events.jsonl")
        tool_counter: Counter = Counter()
        if os.path.exists(events_file):
            try:
                with open(events_file, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"tool.execution_start"' in line:
                            try:
                                evt = json.loads(line)
                                if evt.get("type") == "tool.execution_start":
                                    tool_name = evt.get("data", {}).get("toolName", "")
                                    if tool_name:
                                        tool_counter[tool_name] += 1
                            except Exception:
                                pass
            except Exception:
                pass
        return {
            "checkpoints": [],
            "refs": [],
            "turns": [],
            "recent_output": get_recent_output(session_id),
            "tool_counts": [{"name": k, "count": v} for k, v in tool_counter.most_common(10)],
            "files": [],
        }
    try:
        checkpoints = db.execute(
            "SELECT checkpoint_number, title, overview, next_steps "
            "FROM checkpoints WHERE session_id = ? ORDER BY checkpoint_number",
            (session_id,),
        ).fetchall()
        refs = db.execute(
            "SELECT ref_type, ref_value FROM session_refs WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        turns = db.execute(
            "SELECT turn_index, user_message, assistant_response "
            "FROM turns WHERE session_id = ? ORDER BY turn_index DESC LIMIT 10",
            (session_id,),
        ).fetchall()
        files = db.execute(
            "SELECT DISTINCT file_path FROM session_files WHERE session_id = ? ORDER BY file_path",
            (session_id,),
        ).fetchall()
    finally:
        db.close()

    # Read tool counts from events.jsonl
    events_file = os.path.join(SESSION_STATE_DIR, session_id, "events.jsonl")
    tool_counter = Counter()
    if os.path.exists(events_file):
        try:
            with open(events_file, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"tool.execution_start"' in line:
                        try:
                            evt = json.loads(line)
                            if evt.get("type") == "tool.execution_start":
                                tool_name = evt.get("data", {}).get("toolName", "")
                                if tool_name:
                                    tool_counter[tool_name] += 1
                        except Exception:
                            pass
        except Exception:
            pass
    tool_counts = [{"name": k, "count": v} for k, v in tool_counter.most_common(10)]

    return {
        "checkpoints": [dict(r) for r in checkpoints],
        "refs": [dict(r) for r in refs],
        "turns": [dict(r) for r in reversed(list(turns))],
        "recent_output": get_recent_output(session_id),
        "tool_counts": tool_counts,
        "files": [r["file_path"] for r in files],
    }


@app.get("/api/files", response_model=list[FileEntryResponse])
def api_files():
    """Return most-edited files across all sessions."""
    try:
        db = get_db()
    except FileNotFoundError:
        return []  # No file data without the DB
    try:
        rows = db.execute("""
            SELECT sf.file_path, COUNT(DISTINCT sf.session_id) as session_count,
            GROUP_CONCAT(DISTINCT sf.session_id) as session_ids
            FROM session_files sf GROUP BY sf.file_path
            ORDER BY session_count DESC LIMIT 100
        """).fetchall()
    finally:
        db.close()
    return [dict(r) for r in rows]


def _current_processes() -> dict[str, dict[str, Any]]:
    try:
        copilot = get_running_sessions()
    except OSError as exc:
        logger.debug("Error loading Copilot processes: %s", exc)
        copilot = {}
    result = {sid: asdict(info) for sid, info in copilot.items()}
    for loader in (get_running_claude_sessions, get_running_scout_sessions):
        try:
            result.update({sid: asdict(info) for sid, info in loader().items()})
        except Exception as exc:
            logger.debug("Error loading process source: %s", exc)
    return result


@app.get("/api/processes", response_model=dict[str, ProcessResponse])
def api_processes():
    """Return currently running copilot, Claude, and Scout sessions mapped by session ID."""
    return _current_processes()


@app.post("/api/kill/{session_id:path}", response_model=ActionResponse)
def api_kill(session_id: str):
    """Kill the process for a running session."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)

    # Check Copilot, Claude, and Scout running sessions
    running: dict[str, ProcessInfo] = dict(get_running_sessions())
    try:
        running.update(get_running_claude_sessions())
    except Exception:
        pass
    try:
        running.update(get_running_scout_sessions())
    except Exception:
        pass

    if session_id not in running:
        return JSONResponse(
            {"success": False, "message": "Session not found among running processes"},
            status_code=404,
        )
    info = running[session_id]
    pid = info.pid
    if not pid:
        return JSONResponse({"success": False, "message": "PID not available"}, status_code=404)
    # Only kill processes whose command line contains "copilot", "claude", or "scout"
    cmd_lower = info.cmdline.lower()
    if "copilot" not in cmd_lower and "claude" not in cmd_lower and "scout" not in cmd_lower:
        return JSONResponse(
            {"success": False, "message": "Process is not a recognized AI assistant process"},
            status_code=403,
        )
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True, capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
        return {"success": True, "message": f"Killed PID {pid}"}
    except Exception as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=500)


@app.post("/api/focus/{session_id:path}", response_model=ActionResponse)
def api_focus(session_id: str):
    """Focus the terminal window for a running session."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    success, message = focus_session_window(session_id)
    return {"success": success, "message": message}


@app.post("/api/dismiss/{session_id:path}", response_model=ActionResponse)
def api_dismiss(session_id: str):
    """Hide a session from the dashboard without deleting files on disk."""
    err = _validate_session_id(session_id)
    if err:
        return JSONResponse({"error": err}, status_code=400)

    cfg = _read_dashboard_config()
    hidden = _sanitize_hidden_session_ids(cfg.get("hidden_sessions", []))
    if session_id in hidden:
        return {"success": True, "message": "Session already dismissed."}

    hidden.append(session_id)
    cfg["hidden_sessions"] = hidden
    _write_dashboard_config(cfg)
    return {"success": True, "message": "Session dismissed."}


@app.get("/api/remote-sessions", response_model=list[SessionResponse])
def api_remote_sessions():
    """Return active sessions from other machines via the sync folder."""
    if not _sync_folder:
        return []
    try:
        return read_remote_sessions(_sync_folder)
    except Exception:
        logger.debug("Failed to read remote sessions", exc_info=True)
        return []


@app.get("/api/server-info", response_model=ServerInfoResponse)
def server_info(request: Request):
    """Return server metadata including PID."""
    from .logging_config import get_log_file, get_log_level

    # Derive port from the ASGI server scope rather than trusting the Host header
    scope = request.scope
    server = scope.get("server")
    port = str(server[1]) if server and len(server) >= 2 else "5111"
    return {
        "pid": os.getpid(),
        "port": port,
        "sync_folder": str(_sync_folder) if _sync_folder else None,
        "log_file": get_log_file(),
        "log_level": get_log_level(),
    }


@app.get("/api/version", response_model=VersionResponse)
def api_version():
    """Return current version and check PyPI for the latest release."""
    now = time.monotonic()
    with _version_lock:
        if (
            _version_cache.latest is not None
            and now - _version_cache.checked_at < VERSION_CACHE_TTL
        ):
            return {
                "current": __version__,
                "personal": __personal_version__,
                "latest": _version_cache.latest,
                "update_available": _version_cache.update_available,
            }

    try:
        with urllib.request.urlopen(PYPI_PACKAGE_URL, timeout=PYPI_FETCH_TIMEOUT) as resp:
            data = json.loads(resp.read())

        def _ver(v: str) -> tuple:
            """Parse a PEP 440-ish version into a comparable tuple."""
            m = re.match(r"(\d+(?:\.\d+)*)", v)
            if not m:
                return (0, 0, 0, 0)
            nums = tuple(int(x) for x in m.group(1).split("."))
            # Pre-release (a/b/rc) sorts before the final release
            pre = 0 if re.search(r"(a|b|rc)\d*$", v) else 1
            return (*nums, pre)

        def _is_prerelease(v: str) -> bool:
            return bool(re.search(r"(a|b|rc|dev)\d*$", v))

        if _is_prerelease(__version__):
            latest = max(data.get("releases", {}), key=_ver, default=__version__)
        else:
            latest = data["info"]["version"]

        update_available = _ver(latest) > _ver(__version__)
    except Exception:
        latest = __version__
        update_available = False

    with _version_lock:
        _version_cache.latest = latest
        _version_cache.update_available = update_available
        _version_cache.checked_at = now
    return {
        "current": __version__,
        "personal": __personal_version__,
        "latest": latest,
        "update_available": update_available,
    }


@app.post("/api/update", response_model=ActionResponse)
def api_update(request: Request):
    """Spawn a detached subprocess to pip-upgrade the package and restart."""
    scope = request.scope
    server = scope.get("server")
    port = str(server[1]) if server and len(server) >= 2 else "5111"
    server_pid = os.getpid()

    # Restart in the same mode the process was launched in (see LAUNCH_MODE),
    # mirroring the autostart logic. Started via `agenteye app` (tray app with
    # window)? Relaunch the tray app so the systray icon returns. Otherwise
    # relaunch the lighter headless background server. Without this, an in-app
    # update from the tray app would restart headless and the icon would vanish.
    if LAUNCH_MODE == "app":
        restart_args = ["app", "--hidden", "--port", port]
    else:
        restart_args = ["start", "--background", "--port", port]

    script_lines = [
        "import subprocess, sys, os, signal, time, shutil",
        "time.sleep(2)",
        # Kill the server BEFORE pip upgrade to release file locks and
        # avoid corrupting the pip cache on Windows.
        f"pid = {server_pid}",
        "try:",
        "    if sys.platform == 'win32':",
        "        subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True, check=False)",
        "    else:",
        "        os.kill(pid, signal.SIGTERM)",
        "except Exception:",
        "    pass",
        "time.sleep(1)",
        "subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-cache-dir',"
        " '--upgrade', 'agenteye-app'],"
        " check=False, capture_output=True)",
        "cmd = shutil.which('agenteye')",
        "if cmd:",
        "    kw = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}",
        "    if sys.platform == 'win32':",
        "        kw['creationflags'] = subprocess.CREATE_NO_WINDOW | 0x8",
        "    else:",
        "        kw['start_new_session'] = True",
        f"    subprocess.Popen([cmd, *{restart_args!r}], **kw)",
    ]
    script = "\n".join(script_lines)

    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True

    subprocess.Popen([sys.executable, "-c", script], **kwargs)
    return {
        "success": True,
        "message": "Update started. Server will restart shortly.",
    }


# ── Autostart ───────────────────────────────────────────────────────────────

_AUTOSTART_VALUE_NAME = "AgentEye"
_AUTOSTART_OLD_VALUE_NAME = "CopilotDashboard"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _is_autostart_enabled() -> bool:
    """Check if the HKCU Run registry value exists."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, _AUTOSTART_VALUE_NAME)
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


@app.get("/api/autostart", response_model=AutostartStatusResponse)
def api_autostart_status():
    """Check whether autostart is supported on this platform and currently enabled."""
    supported = sys.platform == "win32"
    enabled = _is_autostart_enabled() if supported else False
    return {"supported": supported, "enabled": enabled}


@app.post("/api/autostart/enable", response_model=ActionResponse)
def api_autostart_enable(request: Request):
    """Enable autostart via the Windows HKCU Run registry key.

    Picks the autostart command based on how the running process was launched
    (see ``LAUNCH_MODE``): "app" if started via ``agenteye app`` with a
    working embedded webview, otherwise "server" (the lighter, headless
    background mode, also the right target on platforms where the tray app
    falls back to opening a browser).
    """
    if sys.platform != "win32":
        return {"success": False, "message": "Autostart is only supported on Windows."}

    import winreg

    from .session_dashboard import _get_autostart_cmd_str

    scope = request.scope
    server = scope.get("server")
    port = int(server[1]) if server and len(server) >= 2 else 5111

    cmd_str = _get_autostart_cmd_str(port, mode=LAUNCH_MODE)

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            # Migrate old registry value name if present.
            try:
                winreg.DeleteValue(key, _AUTOSTART_OLD_VALUE_NAME)
            except FileNotFoundError:
                pass
            winreg.SetValueEx(key, _AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, cmd_str)
        return {"success": True, "message": "Autostart enabled."}
    except OSError as e:
        return {"success": False, "message": f"Failed: {e}"}


@app.post("/api/autostart/disable", response_model=ActionResponse)
def api_autostart_disable():
    """Disable autostart by removing the Windows HKCU Run registry value."""
    if sys.platform != "win32":
        return {"success": False, "message": "Autostart is only supported on Windows."}

    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _AUTOSTART_VALUE_NAME)
        return {"success": True, "message": "Autostart disabled."}
    except FileNotFoundError:
        return {"success": True, "message": "Autostart was already disabled."}
    except OSError as e:
        return {"success": False, "message": f"Failed: {e}"}


# ── Settings (sync toggle) ──────────────────────────────────────────────────


def _sanitize_hidden_session_ids(raw: object) -> list[str]:
    """Return valid, de-duplicated session IDs from a raw config value."""
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    for sid in raw:
        if isinstance(sid, str) and _validate_session_id(sid) is None and sid not in result:
            result.append(sid)
    return result


def _get_hidden_session_ids(visible_ids: set[str] | None = None) -> set[str]:
    """Read hidden session IDs from dashboard config, pruning stale entries if requested."""
    cfg = _read_dashboard_config()
    hidden = _sanitize_hidden_session_ids(cfg.get("hidden_sessions", []))
    if visible_ids is None:
        return set(hidden)

    pruned = [sid for sid in hidden if sid in visible_ids]
    if pruned != hidden:
        cfg["hidden_sessions"] = pruned
        _write_dashboard_config(cfg)
    return set(pruned)


def _read_dashboard_config() -> dict:
    """Read the full dashboard-config.json, returning {} on error."""
    if not os.path.exists(DASHBOARD_CONFIG_PATH):
        return {}
    try:
        with open(DASHBOARD_CONFIG_PATH, encoding="utf-8") as f:
            result: dict = json.load(f)
            return result
    except Exception:
        return {}


def _write_dashboard_config(cfg: dict) -> None:
    """Write dashboard-config.json atomically."""
    os.makedirs(os.path.dirname(DASHBOARD_CONFIG_PATH), exist_ok=True)
    tmp = DASHBOARD_CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, DASHBOARD_CONFIG_PATH)


def _reload_sync_folder() -> None:
    """Re-resolve the sync folder after a settings change."""
    global _sync_folder
    _sync_folder = resolve_sync_folder()


def _obsidian_settings(cfg: dict) -> dict:
    value = cfg.get("obsidian", {})
    if not isinstance(value, dict):
        value = {}
    enabled = bool(value.get("enabled", False))
    vault_path = str(value.get("vault_path") or "")
    task_folder = str(value.get("task_folder") or "AgentEye/Tasks")
    if enabled:
        _writer, status, _config = _obsidian_config()
    else:
        status = "disabled"
    return {
        "obsidian_enabled": enabled,
        "obsidian_vault_path": vault_path,
        "obsidian_task_folder": task_folder,
        "obsidian_status": status,
    }


def _achievement_settings(cfg: dict) -> dict:
    achievement = cfg.get("achievement", {})
    coach = cfg.get("coach", {})
    if not isinstance(achievement, dict):
        achievement = {}
    if not isinstance(coach, dict):
        coach = {}
    mode = str(coach.get("mode") or "ask")
    if mode not in {"off", "ask", "auto"}:
        mode = "ask"
    return {
        "achievement_ledger_path": str(achievement.get("ledger_path") or ACHIEVEMENT_LEDGER_PATH),
        "coach_mode": mode,
    }


@app.get("/api/settings", response_model=SettingsResponse)
def api_get_settings():
    """Return current dashboard settings."""
    from .logging_config import get_log_level

    cfg = _read_dashboard_config()
    sync_cfg = cfg.get("sync", {})
    sync_enabled = sync_cfg.get("enabled", True) if isinstance(sync_cfg, dict) else True
    mtime_threshold = cfg.get("mtime_active_threshold", 120)
    if not isinstance(mtime_threshold, (int, float)) or mtime_threshold <= 0:
        mtime_threshold = 120
    return {
        "sync_enabled": sync_enabled,
        "log_level": get_log_level(),
        "mtime_active_threshold": int(mtime_threshold),
        **_obsidian_settings(cfg),
        **_achievement_settings(cfg),
    }


@app.put("/api/settings", response_model=SettingsResponse)
async def api_put_settings(request: Request):
    """Update dashboard settings."""
    from .logging_config import get_log_level, set_log_level

    body = await request.json()
    cfg = _read_dashboard_config()

    if "sync_enabled" in body:
        if "sync" not in cfg or not isinstance(cfg.get("sync"), dict):
            cfg["sync"] = {}
        cfg["sync"]["enabled"] = bool(body["sync_enabled"])

    if "log_level" in body:
        level = str(body["log_level"]).upper()
        if level in ("DEBUG", "INFO", "WARNING", "ERROR"):
            set_log_level(level)
            if "logging" not in cfg or not isinstance(cfg.get("logging"), dict):
                cfg["logging"] = {}
            cfg["logging"]["level"] = level

    if "mtime_active_threshold" in body:
        try:
            val = int(body["mtime_active_threshold"])
            if val > 0:
                cfg["mtime_active_threshold"] = val
        except (TypeError, ValueError):
            pass

    obsidian_updates = {
        "obsidian_enabled": "enabled",
        "obsidian_vault_path": "vault_path",
        "obsidian_task_folder": "task_folder",
    }
    if any(key in body for key in obsidian_updates):
        if "obsidian" not in cfg or not isinstance(cfg.get("obsidian"), dict):
            cfg["obsidian"] = {}
        for request_key, config_key in obsidian_updates.items():
            if request_key in body:
                cfg["obsidian"][config_key] = body[request_key]
        _obsidian_snapshots.clear()

    if "achievement_ledger_path" in body:
        if "achievement" not in cfg or not isinstance(cfg.get("achievement"), dict):
            cfg["achievement"] = {}
        cfg["achievement"]["ledger_path"] = str(body["achievement_ledger_path"]).strip()

    if "coach_mode" in body:
        mode = str(body["coach_mode"])
        if mode not in {"off", "ask", "auto"}:
            return JSONResponse({"error": "coach_mode must be off, ask, or auto"}, status_code=400)
        if "coach" not in cfg or not isinstance(cfg.get("coach"), dict):
            cfg["coach"] = {}
        cfg["coach"]["mode"] = mode

    _write_dashboard_config(cfg)
    _reload_sync_folder()

    sync_cfg = cfg.get("sync", {})
    sync_enabled = sync_cfg.get("enabled", True) if isinstance(sync_cfg, dict) else True
    mtime_threshold = cfg.get("mtime_active_threshold", 120)
    if not isinstance(mtime_threshold, (int, float)) or mtime_threshold <= 0:
        mtime_threshold = 120
    return {
        "sync_enabled": sync_enabled,
        "log_level": get_log_level(),
        "mtime_active_threshold": int(mtime_threshold),
        **_obsidian_settings(cfg),
        **_achievement_settings(cfg),
    }


# ── PWA / static routes ─────────────────────────────────────────────────────


@app.get("/favicon.png", include_in_schema=False)
def favicon():
    """Serve the app favicon."""
    path = os.path.join(STATIC_DIR, "favicon.png")
    if os.path.exists(path):
        return FileResponse(path, media_type="image/png")
    return Response(status_code=404)


@app.get("/manifest.json", include_in_schema=False)
def manifest():
    """PWA web app manifest — enables 'Install app' in Chrome/Edge."""
    data = {
        "name": "Agent Eye",
        "short_name": "AgentEye",
        "description": "Monitor all your GitHub Copilot CLI sessions in real-time.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#0d1117",
        "theme_color": "#0d1117",
        "icons": [
            {"src": "/favicon.png", "sizes": "64x64", "type": "image/png"},
            {
                "src": "/static/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    return JSONResponse(data)


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """Minimal service worker required for PWA installability."""
    return Response(
        content="self.addEventListener('fetch', () => {});",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/", include_in_schema=False)
def index():
    """Serve the React SPA or fall back to the legacy template.

    Injects the API token into the page so the frontend can authenticate.
    """
    token_script = f'<script>window.__DASHBOARD_TOKEN__="{API_TOKEN}";</script>'

    # Prefer the React build if it exists
    dist_index = os.path.join(DIST_DIR, "index.html")
    if os.path.exists(dist_index):
        with open(dist_index, encoding="utf-8") as f:
            html = f.read()
        # Inject token before closing </head> tag
        html = html.replace("</head>", f"{token_script}</head>", 1)
        return HTMLResponse(html)
    # Fall back to legacy Jinja2 template
    template_path = os.path.join(TEMPLATES_DIR, "dashboard.html")
    if os.path.exists(template_path):
        with open(template_path, encoding="utf-8") as f:
            html = f.read().replace("{{ version }}", __version__)
        html = html.replace("</head>", f"{token_script}</head>", 1)
        return HTMLResponse(html)
    return HTMLResponse(
        f"<html><head>{token_script}</head><body>"
        "<h1>Agent Eye</h1><p>No frontend build found.</p></body></html>"
    )


# Serve React build assets (JS, CSS, etc.) at root level so Vite's
# relative imports work (e.g. /assets/index-abc123.js)
if os.path.isdir(DIST_DIR):
    app.mount(
        "/assets", StaticFiles(directory=os.path.join(DIST_DIR, "assets")), name="dist-assets"
    )
