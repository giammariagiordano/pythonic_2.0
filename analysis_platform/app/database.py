from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DATABASE_PATH, ensure_directories


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_connection() -> sqlite3.Connection:
    ensure_directories()
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = _get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS analysis_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                csv_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_run_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                slug TEXT NOT NULL,
                repo_url TEXT NOT NULL,
                branch TEXT,
                status TEXT NOT NULL DEFAULT 'QUEUED',
                pause_requested INTEGER NOT NULL DEFAULT 0,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                clone_path TEXT,
                total_commits INTEGER NOT NULL DEFAULT 0,
                analyzed_commits INTEGER NOT NULL DEFAULT 0,
                last_commit_hash TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (analysis_run_id) REFERENCES analysis_runs(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS commit_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                commit_hash TEXT NOT NULL,
                commit_index INTEGER NOT NULL,
                committed_at TEXT,
                author_name TEXT,
                message TEXT,
                stats_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
                UNIQUE (project_id, commit_hash)
            );

            CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status);
            CREATE INDEX IF NOT EXISTS idx_projects_run ON projects(analysis_run_id);
            CREATE INDEX IF NOT EXISTS idx_commit_results_project ON commit_results(project_id);
            """
        )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def execute(query: str, params: tuple[Any, ...] = ()) -> int:
    with get_connection() as conn:
        cur = conn.execute(query, params)
        return cur.lastrowid


def execute_many(query: str, rows: list[tuple[Any, ...]]) -> None:
    with get_connection() as conn:
        conn.executemany(query, rows)


def fetch_one(query: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(query, params).fetchone()
        return row_to_dict(row)


def fetch_all(query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
        return [row_to_dict(row) for row in rows]


def mark_recoverable_projects_as_queued() -> None:
    with get_connection() as conn:
        now = utcnow()
        conn.execute(
            """
            UPDATE projects
            SET status = 'QUEUED',
                updated_at = ?,
                last_error = COALESCE(last_error, 'Recovered after application restart.')
            WHERE status IN ('RUNNING', 'PAUSING')
            """,
            (now,),
        )


def update_project(project_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = utcnow()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    values = list(fields.values()) + [project_id]
    execute(f"UPDATE projects SET {assignments} WHERE id = ?", tuple(values))


def insert_commit_result(
    project_id: int,
    commit_hash: str,
    commit_index: int,
    committed_at: str | None,
    author_name: str | None,
    message: str | None,
    stats: dict[str, Any],
) -> None:
    execute(
        """
        INSERT OR REPLACE INTO commit_results (
            project_id, commit_hash, commit_index, committed_at, author_name, message, stats_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            commit_hash,
            commit_index,
            committed_at,
            author_name,
            message,
            json.dumps(stats, sort_keys=True),
            utcnow(),
        ),
    )


def load_commit_stats(project_id: int) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT commit_hash, commit_index, committed_at, author_name, message, stats_json
        FROM commit_results
        WHERE project_id = ?
        ORDER BY commit_index ASC
        """,
        (project_id,),
    )
    for row in rows:
        row["stats"] = json.loads(row.pop("stats_json"))
    return rows


def database_path() -> Path:
    return DATABASE_PATH
