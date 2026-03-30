from __future__ import annotations

import re
import subprocess
from pathlib import Path


def normalize_repo_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("Repository URL is empty.")
    local_path = Path(raw).expanduser()
    if local_path.exists() and local_path.is_dir():
        return str(local_path.resolve())
    if raw.startswith(("http://", "https://")):
        return raw[:-1] if raw.endswith("/") else raw
    if raw.startswith("git@github.com:"):
        owner_repo = raw.split("git@github.com:", 1)[1]
        owner_repo = owner_repo[:-4] if owner_repo.endswith(".git") else owner_repo
        return f"https://github.com/{owner_repo}"
    if "/" in raw and "github.com" not in raw:
        return f"https://github.com/{raw.strip('/')}"
    return raw


def slugify(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower() or "project"


def run_git(args: list[str], repo_path: Path | None = None) -> str:
    cmd = ["git"]
    if repo_path is not None:
        cmd.extend(["-C", str(repo_path)])
    cmd.extend(args)
    completed = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        raise subprocess.CalledProcessError(
            completed.returncode,
            cmd,
            output=completed.stdout,
            stderr=completed.stderr,
        )
    return completed.stdout.strip()


def ensure_repo_cloned(repo_url: str, clone_path: Path) -> None:
    if (clone_path / ".git").exists():
        return
    clone_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "--quiet", repo_url, str(clone_path)],
        check=True,
        capture_output=True,
        text=True,
    )


def ensure_worktree(repo_path: Path, worktree_path: Path, ref: str) -> None:
    if worktree_path.exists():
        run_git(["worktree", "remove", "--force", str(worktree_path)], repo_path)
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    run_git(["worktree", "add", "--force", "--detach", str(worktree_path), ref], repo_path)


def remove_worktree(repo_path: Path, worktree_path: Path) -> None:
    if worktree_path.exists():
        run_git(["worktree", "remove", "--force", str(worktree_path)], repo_path)


def detect_default_branch(repo_path: Path) -> str:
    try:
        ref = run_git(["symbolic-ref", "refs/remotes/origin/HEAD"], repo_path)
        return ref.rsplit("/", 1)[-1]
    except subprocess.CalledProcessError:
        branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_path)
        return branch if branch != "HEAD" else "main"


def list_commit_hashes(repo_path: Path, branch: str) -> list[str]:
    output = run_git(["rev-list", "--reverse", branch], repo_path)
    return [line for line in output.splitlines() if line.strip()]


def _clean_checkout_state(repo_path: Path) -> None:
    # These clones are managed by the platform only, so we can safely purge
    # untracked and ignored files before retrying a checkout.
    run_git(["clean", "-fdx"], repo_path)


def checkout_commit(repo_path: Path, commit_hash: str) -> None:
    try:
        run_git(["checkout", "--force", commit_hash], repo_path)
    except subprocess.CalledProcessError:
        _clean_checkout_state(repo_path)
        run_git(["checkout", "--force", commit_hash], repo_path)


def checkout_branch(repo_path: Path, branch: str) -> None:
    try:
        run_git(["checkout", "--force", branch], repo_path)
    except subprocess.CalledProcessError:
        _clean_checkout_state(repo_path)
        run_git(["checkout", "--force", branch], repo_path)


def get_commit_metadata(repo_path: Path, commit_hash: str) -> dict[str, str]:
    fmt = "%H%x1f%aI%x1f%an%x1f%s"
    output = run_git(["show", "-s", f"--format={fmt}", commit_hash], repo_path)
    pieces = output.split("\x1f")
    return {
        "commit_hash": pieces[0] if len(pieces) > 0 else commit_hash,
        "committed_at": pieces[1] if len(pieces) > 1 else "",
        "author_name": pieces[2] if len(pieces) > 2 else "",
        "message": pieces[3] if len(pieces) > 3 else "",
    }


def list_changed_python_files(repo_path: Path, old_commit: str, new_commit: str) -> list[str]:
    output = run_git(
        ["diff", "--name-only", old_commit, new_commit, "--", "*.py"],
        repo_path,
    )
    return [line.strip() for line in output.splitlines() if line.strip()]
