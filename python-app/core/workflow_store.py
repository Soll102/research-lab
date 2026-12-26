"""SQLite WAL persistence store for the Release v1.0 13-step research workflow.

Pure persistence module: no PySide6, no HTTP clients, no benchmark imports.
Stores validated WorkflowState snapshots with indexed metadata for fast listing
plus an append-only privacy-safe event log.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator

from .workflow_v1 import StepId, WorkflowState


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    current_step TEXT NOT NULL,
    is_finished INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    state_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_workspace_updated
    ON workflow_runs (workspace_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_project_updated
    ON workflow_runs (project_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS workflow_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step_id TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES workflow_runs (run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_workflow_events_run
    ON workflow_events (run_id, event_id ASC);
"""


@dataclass(frozen=True)
class WorkflowRunRow:
    """Lightweight summary row for fast Runs list rendering without loading payloads."""

    run_id: str
    workspace_id: str
    project_id: str
    title: str
    current_step: StepId
    is_finished: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkflowEventRow:
    event_id: int
    run_id: str
    step_id: str
    event_kind: str
    detail: str
    created_at: str


class WorkflowStore:
    """Thread-safe, Windows-friendly SQLite WAL store for 13-step workflow runs."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    def save_state(self, state: WorkflowState, *, event_kind: str = "", event_detail: str = "") -> None:
        """Atomically persist a validated WorkflowState and optional lifecycle event."""
        payload = state.model_dump_json()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (
                    run_id, workspace_id, project_id, title, current_step,
                    is_finished, created_at, updated_at, state_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    workspace_id = excluded.workspace_id,
                    project_id = excluded.project_id,
                    title = excluded.title,
                    current_step = excluded.current_step,
                    is_finished = excluded.is_finished,
                    updated_at = excluded.updated_at,
                    state_json = excluded.state_json
                """,
                (
                    state.run_id,
                    state.workspace_id,
                    state.project_id,
                    state.title,
                    state.current_step.value,
                    1 if state.is_finished() else 0,
                    state.created_at,
                    state.updated_at,
                    payload,
                ),
            )
            if event_kind:
                conn.execute(
                    """
                    INSERT INTO workflow_events (run_id, step_id, event_kind, detail, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        state.run_id,
                        state.current_step.value,
                        event_kind,
                        event_detail[:500],
                        _utc_now(),
                    ),
                )

    def load_state(self, run_id: str) -> WorkflowState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM workflow_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return WorkflowState.model_validate_json(row["state_json"])

    def list_runs(
        self,
        *,
        workspace_id: str | None = None,
        project_id: str | None = None,
        query: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> list[WorkflowRunRow]:
        clauses: list[str] = []
        params: list[object] = []
        if workspace_id:
            clauses.append("workspace_id = ?")
            params.append(workspace_id)
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if query.strip():
            clauses.append("(title LIKE ? OR run_id LIKE ?)")
            like = f"%{query.strip()}%"
            params.extend([like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT run_id, workspace_id, project_id, title, current_step,
                   is_finished, created_at, updated_at
            FROM workflow_runs
            {where}
            ORDER BY updated_at DESC, run_id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([max(1, int(limit)), max(0, int(offset))])
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            WorkflowRunRow(
                run_id=row["run_id"],
                workspace_id=row["workspace_id"],
                project_id=row["project_id"],
                title=row["title"],
                current_step=StepId(row["current_step"]),
                is_finished=bool(row["is_finished"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def count_runs(self, *, workspace_id: str | None = None) -> int:
        with self._connect() as conn:
            if workspace_id:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM workflow_runs WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS n FROM workflow_runs").fetchone()
        return int(row["n"]) if row else 0

    def list_events(self, run_id: str) -> list[WorkflowEventRow]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, run_id, step_id, event_kind, detail, created_at
                FROM workflow_events
                WHERE run_id = ?
                ORDER BY event_id ASC
                """,
                (run_id,),
            ).fetchall()
        return [
            WorkflowEventRow(
                event_id=int(row["event_id"]),
                run_id=row["run_id"],
                step_id=row["step_id"],
                event_kind=row["event_kind"],
                detail=row["detail"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def delete_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM workflow_runs WHERE run_id = ?", (run_id,))
        return cur.rowcount > 0
