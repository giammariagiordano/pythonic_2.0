from __future__ import annotations

import os
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
PLATFORM_DIR = APP_DIR.parent
ROOT_DIR = PLATFORM_DIR.parent
DATA_DIR = PLATFORM_DIR / "data"
WORKSPACE_DIR = PLATFORM_DIR / "workspace"
REPOS_DIR = WORKSPACE_DIR / "repos"
WORKTREES_DIR = WORKSPACE_DIR / "worktrees"
UPLOADS_DIR = WORKSPACE_DIR / "uploads"
DATABASE_PATH = DATA_DIR / "analysis.db"


def _default_parallel_workers() -> int:
    cpu_count = os.cpu_count() or 1
    return max(1, min(4, cpu_count // 2 or 1))


def _default_commit_workers() -> int:
    cpu_count = os.cpu_count() or 1
    return 2 if cpu_count >= 8 else 1


MAX_PARALLEL_PROJECTS = int(
    os.getenv("ANALYSIS_PLATFORM_MAX_WORKERS", str(_default_parallel_workers()))
)
MAX_COMMIT_WORKERS_PER_PROJECT = int(
    os.getenv("ANALYSIS_PLATFORM_COMMIT_WORKERS", str(_default_commit_workers()))
)
SCHEDULER_POLL_SECONDS = float(os.getenv("ANALYSIS_PLATFORM_POLL_SECONDS", "2"))
SECRET_KEY = os.getenv("ANALYSIS_PLATFORM_SECRET_KEY", "analysis-platform-dev")

EXCLUDED_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    ".mypy_cache",
    ".pytest_cache",
}

REPO_COLUMN_CANDIDATES = [
    "GitHub Repo",
    "repository",
    "repo",
    "clone_url",
    "html_url",
    "url",
    "name_with_owner",
    "full_name",
]

BRANCH_COLUMN_CANDIDATES = ["branch", "default_branch", "Branch"]


def ensure_directories() -> None:
    for path in (DATA_DIR, WORKSPACE_DIR, REPOS_DIR, WORKTREES_DIR, UPLOADS_DIR):
        path.mkdir(parents=True, exist_ok=True)
