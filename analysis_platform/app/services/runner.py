from __future__ import annotations

import copy
import csv
import io
import json
import math
import re
import shutil
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..config import (
    BRANCH_COLUMN_CANDIDATES,
    MAX_COMMIT_WORKERS_PER_PROJECT,
    MAX_PARALLEL_PROJECTS,
    REPO_COLUMN_CANDIDATES,
    REPOS_DIR,
    SCHEDULER_POLL_SECONDS,
    UPLOADS_DIR,
    WORKTREES_DIR,
)
from ..database import (
    execute,
    execute_many,
    fetch_all,
    fetch_one,
    insert_commit_result,
    load_commit_stats,
    mark_recoverable_projects_as_queued,
    update_project,
    utcnow,
)
from ..models import ParsedProject
from .adapters import (
    ML_SMELL_NAMES,
    PYTHONIC_ZERO_TEMPLATE,
    REFACTORABLE_ZERO_TEMPLATE,
    analyze_snapshot,
    canonicalize_ml_smell_name,
)
from .git_tools import (
    checkout_branch,
    checkout_commit,
    detect_default_branch,
    ensure_repo_cloned,
    ensure_worktree,
    get_commit_metadata,
    list_changed_python_files,
    list_commit_hashes,
    normalize_repo_url,
    remove_worktree,
    slugify,
)

CONTROL_METRIC_KEYS = [
    "files",
    "loc",
    "nloc",
    "comment_lines",
    "functions",
    "classes",
    "complexity",
]

BASE_EXPORT_COLUMNS = [
    "run_id",
    "run_name",
    "project_id",
    "project_name",
    "project_status",
    "repo_url",
    "branch",
    "commit_index",
    "commit_hash",
    "committed_at",
    "author_name",
    "message",
]


class AnalysisScheduler:
    def __init__(self) -> None:
        self.executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL_PROJECTS)
        self._stop_event = threading.Event()
        self._loop_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._futures: dict[int, Future[Any]] = {}

    def start(self) -> None:
        mark_recoverable_projects_as_queued()
        if self._loop_thread and self._loop_thread.is_alive():
            return
        self._loop_thread = threading.Thread(target=self._loop, daemon=True)
        self._loop_thread.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            self._cleanup_finished_jobs()
            self._schedule_new_jobs()
            self._refresh_run_statuses()
            time.sleep(SCHEDULER_POLL_SECONDS)

    def _cleanup_finished_jobs(self) -> None:
        with self._lock:
            finished = [project_id for project_id, future in self._futures.items() if future.done()]
            for project_id in finished:
                self._futures.pop(project_id, None)

    def _schedule_new_jobs(self) -> None:
        with self._lock:
            available_slots = MAX_PARALLEL_PROJECTS - len(self._futures)
            if available_slots <= 0:
                return
            queued_projects = fetch_all(
                """
                SELECT id
                FROM projects
                WHERE status = 'QUEUED'
                ORDER BY id ASC
                LIMIT ?
                """,
                (available_slots,),
            )
            for project in queued_projects:
                project_id = int(project["id"])
                update_project(project_id, status="RUNNING", last_error=None)
                self._futures[project_id] = self.executor.submit(self._run_project, project_id)

    def _run_project(self, project_id: int) -> None:
        project = fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if project is None:
            return

        repo_path = REPOS_DIR / f"{project['slug']}-{project_id}"
        branch = project["branch"]

        try:
            ensure_repo_cloned(project["repo_url"], repo_path)
            update_project(project_id, clone_path=str(repo_path))
            if not branch:
                branch = detect_default_branch(repo_path)
                update_project(project_id, branch=branch)

            commit_hashes = list_commit_hashes(repo_path, branch)
            update_project(project_id, total_commits=len(commit_hashes))

            processed_rows = fetch_all(
                "SELECT commit_hash, commit_index FROM commit_results WHERE project_id = ?",
                (project_id,),
            )
            processed_hashes = {row["commit_hash"] for row in processed_rows}
            analyzed_commits = len(processed_hashes)
            update_project(project_id, analyzed_commits=analyzed_commits)

            remaining_commits = [
                (index, commit_hash, commit_hashes[index - 2] if index > 1 else None)
                for index, commit_hash in enumerate(commit_hashes, start=1)
                if commit_hash not in processed_hashes
            ]
            initial_max_index = max((int(row["commit_index"]) for row in processed_rows), default=0)
            progress = {
                "processed_hashes": set(processed_hashes),
                "count": analyzed_commits,
                "max_index": initial_max_index,
                "last_commit_hash": project.get("last_commit_hash"),
            }
            progress_lock = threading.Lock()
            stop_requested = threading.Event()
            worker_count = max(1, min(MAX_COMMIT_WORKERS_PER_PROJECT, len(remaining_commits) or 1))

            if worker_count == 1:
                self._analyze_commit_chunk(
                    project_id=project_id,
                    source_repo_path=repo_path,
                    worktree_path=repo_path,
                    branch=branch,
                    commit_items=remaining_commits,
                    progress=progress,
                    progress_lock=progress_lock,
                    stop_requested=stop_requested,
                    create_worktree=False,
                )
            else:
                chunks = _split_commit_items(remaining_commits, worker_count)
                with ThreadPoolExecutor(max_workers=worker_count) as commit_executor:
                    futures = [
                        commit_executor.submit(
                            self._analyze_commit_chunk,
                            project_id,
                            repo_path,
                            WORKTREES_DIR / f"{project['slug']}-{project_id}-worker-{chunk_index}",
                            branch,
                            chunk,
                            progress,
                            progress_lock,
                            stop_requested,
                            True,
                        )
                        for chunk_index, chunk in enumerate(chunks, start=1)
                        if chunk
                    ]
                    first_error: Exception | None = None
                    for future in futures:
                        try:
                            future.result()
                        except Exception as exc:
                            stop_requested.set()
                            if first_error is None:
                                first_error = exc
                    if first_error is not None:
                        raise first_error

            checkout_branch(repo_path, branch)
            current_state = fetch_one("SELECT pause_requested, cancel_requested FROM projects WHERE id = ?", (project_id,))
            if current_state is None:
                return
            if current_state["cancel_requested"]:
                update_project(project_id, status="CANCELLED", pause_requested=0, cancel_requested=0)
                return
            if current_state["pause_requested"]:
                update_project(project_id, status="PAUSED")
                return
            update_project(project_id, status="COMPLETED", pause_requested=0, cancel_requested=0)
        except Exception as exc:
            update_project(project_id, status="FAILED", last_error=_format_exception_message(exc))

    def _analyze_commit_chunk(
        self,
        project_id: int,
        source_repo_path: Path,
        worktree_path: Path,
        branch: str,
        commit_items: list[tuple[int, str, str | None]],
        progress: dict[str, Any],
        progress_lock: threading.Lock,
        stop_requested: threading.Event,
        create_worktree: bool,
    ) -> None:
        if not commit_items:
            return

        active_repo_path = worktree_path
        file_cache: dict[str, dict[str, Any]] = {}
        previous_commit_hash: str | None = None
        previous_snapshot: dict[str, Any] | None = None

        if create_worktree:
            ensure_worktree(source_repo_path, worktree_path, branch)

        try:
            for index, commit_hash, global_previous_commit_hash in commit_items:
                if stop_requested.is_set():
                    return
                current_state = fetch_one(
                    "SELECT pause_requested, cancel_requested FROM projects WHERE id = ?",
                    (project_id,),
                )
                if current_state is None:
                    stop_requested.set()
                    return
                if current_state["pause_requested"] or current_state["cancel_requested"]:
                    stop_requested.set()
                    return

                checkout_commit(active_repo_path, commit_hash)
                metadata = get_commit_metadata(active_repo_path, commit_hash)
                changed_python_files = None
                can_reuse_previous = previous_snapshot is not None and previous_commit_hash == global_previous_commit_hash
                if global_previous_commit_hash is not None:
                    changed_python_files = list_changed_python_files(
                        active_repo_path,
                        global_previous_commit_hash,
                        commit_hash,
                    )

                if can_reuse_previous and changed_python_files == []:
                    snapshot = copy.deepcopy(previous_snapshot)
                    snapshot.setdefault("metadata", {})
                    snapshot["metadata"]["execution_mode"] = "reused_non_python_commit"
                else:
                    snapshot = analyze_snapshot(active_repo_path, file_cache=file_cache).to_dict()
                    snapshot.setdefault("metadata", {})
                    snapshot["metadata"]["execution_mode"] = (
                        "full" if global_previous_commit_hash is None else "incremental"
                    )
                    if changed_python_files is not None:
                        snapshot["metadata"]["changed_python_files"] = len(changed_python_files)

                insert_commit_result(
                    project_id=project_id,
                    commit_hash=commit_hash,
                    commit_index=index,
                    committed_at=metadata["committed_at"],
                    author_name=metadata["author_name"],
                    message=metadata["message"],
                    stats=snapshot,
                )

                with progress_lock:
                    progress["processed_hashes"].add(commit_hash)
                    progress["count"] = len(progress["processed_hashes"])
                    if index >= progress["max_index"]:
                        progress["max_index"] = index
                        progress["last_commit_hash"] = commit_hash
                    analyzed_commits = int(progress["count"])
                    last_commit_hash = progress["last_commit_hash"]

                update_project(
                    project_id,
                    analyzed_commits=analyzed_commits,
                    last_commit_hash=last_commit_hash,
                )
                previous_commit_hash = commit_hash
                previous_snapshot = snapshot
        finally:
            if create_worktree:
                remove_worktree(source_repo_path, worktree_path)

    def _refresh_run_statuses(self) -> None:
        runs = fetch_all("SELECT id FROM analysis_runs ORDER BY id ASC")
        for run in runs:
            statuses = fetch_all(
                "SELECT status FROM projects WHERE analysis_run_id = ?",
                (run["id"],),
            )
            project_statuses = {row["status"] for row in statuses}
            if not project_statuses:
                continue
            if project_statuses == {"COMPLETED"}:
                run_status = "COMPLETED"
            elif "FAILED" in project_statuses:
                run_status = "PARTIAL_FAILURE"
            elif "RUNNING" in project_statuses:
                run_status = "RUNNING"
            elif project_statuses <= {"PAUSED", "COMPLETED"} and "PAUSED" in project_statuses:
                run_status = "PAUSED"
            else:
                run_status = "ACTIVE"
            execute(
                "UPDATE analysis_runs SET status = ?, updated_at = ? WHERE id = ?",
                (run_status, utcnow(), run["id"]),
            )


def parse_projects_csv(csv_path: Path) -> list[ParsedProject]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("The uploaded CSV has no header.")
        repo_column = next((col for col in REPO_COLUMN_CANDIDATES if col in reader.fieldnames), None)
        if repo_column is None:
            raise ValueError(
                "The CSV must contain a repository column such as 'GitHub Repo' or 'repository'."
            )
        branch_column = next((col for col in BRANCH_COLUMN_CANDIDATES if col in reader.fieldnames), None)

        parsed: list[ParsedProject] = []
        for idx, row in enumerate(reader, start=1):
            repo_value = str(row.get(repo_column, "")).strip()
            if not repo_value:
                continue
            repo_url = normalize_repo_url(repo_value)
            name = repo_url.rstrip("/").split("/")[-1].replace(".git", "")
            branch = None
            if branch_column:
                branch = str(row.get(branch_column, "")).strip() or None
            parsed.append(
                ParsedProject(
                    name=name or f"project-{idx}",
                    repo_url=repo_url,
                    branch=branch,
                )
            )
    return parsed


def _format_exception_message(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = (exc.stderr or "").strip()
        stdout = (exc.output or "").strip()
        details = stderr or stdout
        if details:
            return f"{exc.cmd!r} failed with exit code {exc.returncode}: {details}"
        return f"{exc.cmd!r} failed with exit code {exc.returncode}"
    return str(exc)


def _split_commit_items(
    commit_items: list[tuple[int, str, str | None]],
    worker_count: int,
) -> list[list[tuple[int, str, str | None]]]:
    if worker_count <= 1 or len(commit_items) <= 1:
        return [commit_items]
    chunk_size = max(1, math.ceil(len(commit_items) / worker_count))
    return [commit_items[start : start + chunk_size] for start in range(0, len(commit_items), chunk_size)]


def _normalize_ml_smell_counts(counts: dict[str, Any]) -> Counter[str]:
    normalized: Counter[str] = Counter()
    for smell_name, value in (counts or {}).items():
        normalized[canonicalize_ml_smell_name(str(smell_name))] += int(value or 0)
    return normalized


def create_run_from_csv(csv_path: Path) -> int:
    projects = parse_projects_csv(csv_path)
    if not projects:
        raise ValueError("No valid repositories were found in the uploaded CSV.")

    now = utcnow()
    run_id = execute(
        """
        INSERT INTO analysis_runs (name, csv_path, status, created_at, updated_at)
        VALUES (?, ?, 'ACTIVE', ?, ?)
        """,
        (csv_path.stem, str(csv_path), now, now),
    )
    rows = [
        (
            run_id,
            project.name,
            slugify(project.name),
            project.repo_url,
            project.branch,
            "QUEUED",
            now,
            now,
        )
        for project in projects
    ]
    execute_many(
        """
        INSERT INTO projects (
            analysis_run_id, name, slug, repo_url, branch, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return run_id


def parse_projects_directory(directory_path: Path) -> list[ParsedProject]:
    root = directory_path.expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError("The provided path does not exist or is not a directory.")

    candidates: list[Path] = []
    if (root / ".git").is_dir():
        candidates.append(root)
    else:
        for child in sorted(root.iterdir()):
            if child.is_dir() and (child / ".git").is_dir():
                candidates.append(child)

    if not candidates:
        raise ValueError(
            "No Git repositories were found in the provided directory. "
            "Use a folder that contains project directories with a .git subdirectory."
        )

    return [
        ParsedProject(
            name=repo_dir.name,
            repo_url=str(repo_dir),
            branch=None,
        )
        for repo_dir in candidates
    ]


def create_run_from_directory(directory_path: Path) -> int:
    projects = parse_projects_directory(directory_path)
    now = utcnow()
    run_name = f"{directory_path.expanduser().resolve().name}_local"
    run_id = execute(
        """
        INSERT INTO analysis_runs (name, csv_path, status, created_at, updated_at)
        VALUES (?, ?, 'ACTIVE', ?, ?)
        """,
        (run_name, str(directory_path.expanduser().resolve()), now, now),
    )
    rows = [
        (
            run_id,
            project.name,
            slugify(project.name),
            project.repo_url,
            project.branch,
            "QUEUED",
            now,
            now,
        )
        for project in projects
    ]
    execute_many(
        """
        INSERT INTO projects (
            analysis_run_id, name, slug, repo_url, branch, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return run_id


def list_runs_with_projects() -> list[dict[str, Any]]:
    runs = fetch_all("SELECT * FROM analysis_runs ORDER BY id DESC")
    for run in runs:
        run["projects"] = fetch_all(
            """
            SELECT *
            FROM projects
            WHERE analysis_run_id = ?
            ORDER BY id ASC
            """,
            (run["id"],),
        )
    return runs


def _slug_column(value: str) -> str:
    lowered = re.sub(r"[^a-zA-Z0-9]+", "_", value).strip("_").lower()
    return re.sub(r"_+", "_", lowered)


def _flatten_commit_row(
    run: dict[str, Any],
    project: dict[str, Any],
    commit: dict[str, Any],
) -> dict[str, Any]:
    stats = commit["stats"]
    row: dict[str, Any] = {
        "run_id": run["id"],
        "run_name": run["name"],
        "project_id": project["id"],
        "project_name": project["name"],
        "project_status": project["status"],
        "repo_url": project["repo_url"],
        "branch": project["branch"] or "",
        "commit_index": commit["commit_index"],
        "commit_hash": commit["commit_hash"],
        "committed_at": commit["committed_at"] or "",
        "author_name": commit["author_name"] or "",
        "message": commit["message"] or "",
    }

    for smell_name, value in _normalize_ml_smell_counts(stats.get("ml_smells", {})).items():
        row[f"ml_smell__{_slug_column(smell_name)}"] = value
    for idiom_name, value in stats.get("pythonic", {}).items():
        row[f"pythonic_idiom__{_slug_column(idiom_name)}"] = value
    for idiom_name, value in stats.get("refactorable_pythonic", {}).items():
        row[f"refactorable_idiom__{_slug_column(idiom_name)}"] = value
    for smell_name, value in stats.get("python_specific_smells", {}).items():
        row[f"python_specific_smell__{_slug_column(smell_name)}"] = value
    for metric_name, value in stats.get("control_metrics", {}).items():
        row[f"control__{_slug_column(metric_name)}"] = value

    summary = stats.get("summary", {})
    for key, value in summary.items():
        row[f"summary__{_slug_column(key)}"] = value

    return row


def _default_export_columns() -> list[str]:
    columns = list(BASE_EXPORT_COLUMNS)
    columns.extend(f"ml_smell__{_slug_column(name)}" for name in ML_SMELL_NAMES)
    columns.extend(f"pythonic_idiom__{_slug_column(name)}" for name in PYTHONIC_ZERO_TEMPLATE)
    columns.extend(f"refactorable_idiom__{_slug_column(name)}" for name in REFACTORABLE_ZERO_TEMPLATE)
    columns.extend(f"control__{_slug_column(name)}" for name in CONTROL_METRIC_KEYS)
    columns.extend(
        [
            "summary__pythonic_total",
            "summary__refactorable_total",
            "summary__ml_smell_total",
            "summary__python_specific_total",
        ]
    )
    return columns


def _normalize_rows(rows: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    discovered_columns = list(_default_export_columns())
    seen = set(discovered_columns)
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                discovered_columns.append(key)
    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        normalized_rows.append({column: row.get(column, 0 if "__" in column else "") for column in discovered_columns})
    return discovered_columns, normalized_rows


def build_project_observation_table(project_id: int) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    project = fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")
    run = fetch_one("SELECT * FROM analysis_runs WHERE id = ?", (project["analysis_run_id"],))
    if run is None:
        raise ValueError(f"Run for project {project_id} was not found.")

    commits = load_commit_stats(project_id)
    rows = [_flatten_commit_row(run, project, commit) for commit in commits]
    columns, normalized_rows = _normalize_rows(rows)
    return project, columns, normalized_rows


def build_run_observation_table(run_id: int) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    run = fetch_one("SELECT * FROM analysis_runs WHERE id = ?", (run_id,))
    if run is None:
        raise ValueError(f"Run {run_id} was not found.")
    projects = fetch_all("SELECT * FROM projects WHERE analysis_run_id = ? ORDER BY id ASC", (run_id,))
    rows: list[dict[str, Any]] = []
    for project in projects:
        commits = load_commit_stats(project["id"])
        rows.extend(_flatten_commit_row(run, project, commit) for commit in commits)
    columns, normalized_rows = _normalize_rows(rows)
    return run, columns, normalized_rows


def build_csv_content(columns: list[str], rows: list[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def aggregate_project_dashboard(project_id: int) -> dict[str, Any]:
    project = fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")

    commits = load_commit_stats(project_id)
    totals = {
        "pythonic": Counter(),
        "refactorable_pythonic": Counter(),
        "ml_smells": Counter(),
        "python_specific_smells": Counter(),
    }
    trend = []
    latest_metrics: dict[str, Any] = {}
    latest_metadata: dict[str, Any] = {}

    for commit in commits:
        stats = commit["stats"]
        totals["pythonic"].update(stats.get("pythonic", {}))
        totals["refactorable_pythonic"].update(stats.get("refactorable_pythonic", {}))
        totals["ml_smells"].update(_normalize_ml_smell_counts(stats.get("ml_smells", {})))
        totals["python_specific_smells"].update(stats.get("python_specific_smells", {}))
        latest_metrics = stats.get("control_metrics", {})
        latest_metadata = stats.get("metadata", {})
        trend.append(
            {
                "commit_hash": commit["commit_hash"],
                "commit_index": commit["commit_index"],
                "committed_at": commit["committed_at"],
                "message": commit["message"],
                "summary": stats.get("summary", {}),
                "control_metrics": stats.get("control_metrics", {}),
            }
        )

    _, granular_columns, granular_rows = build_project_observation_table(project_id)

    return {
        "project": project,
        "totals": {key: dict(counter) for key, counter in totals.items()},
        "commits": trend,
        "latest_metrics": latest_metrics,
        "latest_metadata": latest_metadata,
        "granular_columns": granular_columns,
        "granular_rows": granular_rows,
    }


def set_project_pause(project_id: int) -> None:
    project = fetch_one("SELECT status FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")
    status = project["status"]
    if status == "RUNNING":
        update_project(project_id, pause_requested=1, status="PAUSING")
    elif status in {"QUEUED", "FAILED"}:
        update_project(project_id, status="PAUSED", pause_requested=1)


def resume_project(project_id: int) -> None:
    project = fetch_one("SELECT status, cancel_requested FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")
    if project["status"] in {"PAUSED", "FAILED", "CANCELLED"}:
        update_project(project_id, status="QUEUED", pause_requested=0, cancel_requested=0, last_error=None)


def cancel_project(project_id: int) -> None:
    project = fetch_one("SELECT status FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")
    if project["status"] == "RUNNING":
        update_project(project_id, cancel_requested=1)
    elif project["status"] in {"QUEUED", "PAUSED", "FAILED"}:
        update_project(project_id, status="CANCELLED", cancel_requested=1)


def _safe_delete_path(path_value: str | None, expected_root: Path) -> None:
    if not path_value:
        return
    path = Path(path_value).resolve()
    try:
        path.relative_to(expected_root.resolve())
    except ValueError:
        return
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink(missing_ok=True)


def delete_project(project_id: int) -> None:
    project = fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))
    if project is None:
        raise ValueError(f"Project {project_id} was not found.")
    if project["status"] in {"RUNNING", "PAUSING"}:
        raise ValueError("Pause or cancel the project before deleting it.")

    _safe_delete_path(project.get("clone_path"), REPOS_DIR)
    execute("DELETE FROM projects WHERE id = ?", (project_id,))


def delete_run(run_id: int) -> None:
    run = fetch_one("SELECT * FROM analysis_runs WHERE id = ?", (run_id,))
    if run is None:
        raise ValueError(f"Run {run_id} was not found.")

    projects = fetch_all("SELECT * FROM projects WHERE analysis_run_id = ?", (run_id,))
    blocking_projects = [project["name"] for project in projects if project["status"] in {"RUNNING", "PAUSING"}]
    if blocking_projects:
        raise ValueError("Pause or cancel the running projects before deleting this run.")

    for project in projects:
        _safe_delete_path(project.get("clone_path"), REPOS_DIR)

    _safe_delete_path(run.get("csv_path"), UPLOADS_DIR)
    execute("DELETE FROM analysis_runs WHERE id = ?", (run_id,))
