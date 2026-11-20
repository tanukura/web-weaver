"""Git source inspection and synchronization helpers."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitSyncError(RuntimeError):
    """Raised when a Git source check or sync fails."""


@dataclass(frozen=True)
class GitState:
    """Snapshot of a Git working tree without mutating state."""

    repo_url: str
    branch: str
    local_path: str | None
    exists: bool
    current_branch: str | None = None
    commit_sha: str | None = None
    dirty: bool | None = None
    synced: bool = False
    commands: tuple[tuple[str, ...], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "repo_url": self.repo_url,
            "branch": self.branch,
            "local_path": self.local_path,
            "exists": self.exists,
            "current_branch": self.current_branch,
            "commit_sha": self.commit_sha,
            "dirty": self.dirty,
            "synced": self.synced,
            "commands": [list(c) for c in self.commands],
        }


def _run_git(cwd: Path, args: list[str], *, env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        raise GitSyncError(f"git {' '.join(args)} failed in {cwd}: {msg}")
    return proc.stdout.strip()


def inspect_git_repo(repo_url: str, branch: str, local_path: str | None) -> GitState:
    """Inspect a local Git checkout if present; safe when local_path is absent."""
    if not local_path:
        return GitState(repo_url=repo_url, branch=branch, local_path=None, exists=False)

    path = Path(local_path).expanduser()
    if not (path / ".git").exists():
        return GitState(repo_url=repo_url, branch=branch, local_path=str(path), exists=False)

    if not shutil.which("git"):
        raise GitSyncError("git executable not found on PATH")

    current_branch = _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    commit_sha = _run_git(path, ["rev-parse", "HEAD"])
    dirty_out = _run_git(path, ["status", "--porcelain"])
    return GitState(
        repo_url=repo_url,
        branch=branch,
        local_path=str(path.resolve()),
        exists=True,
        current_branch=current_branch,
        commit_sha=commit_sha,
        dirty=bool(dirty_out),
    )


def sync_git_repo(
    repo_url: str,
    branch: str,
    local_path: str | None,
    *,
    pull: bool = False,
    dry_run: bool = False,
    env: dict[str, str] | None = None,
) -> GitState:
    """Inspect and optionally fast-forward sync a local Git repository."""
    state = inspect_git_repo(repo_url, branch, local_path)
    if not state.exists or not state.local_path:
        return state

    planned_cmds: list[tuple[str, ...]] = []
    if pull:
        planned_cmds.append(("git", "fetch", "origin", branch))
        planned_cmds.append(("git", "pull", "--ff-only", "origin", branch))

    if dry_run or not pull:
        return GitState(
            repo_url=state.repo_url,
            branch=state.branch,
            local_path=state.local_path,
            exists=state.exists,
            current_branch=state.current_branch,
            commit_sha=state.commit_sha,
            dirty=state.dirty,
            synced=False,
            commands=tuple(planned_cmds),
        )

    if state.dirty:
        raise GitSyncError(
            f"Refusing to pull into dirty working tree at {state.local_path}; commit or stash changes first."
        )

    cwd = Path(state.local_path)
    for cmd in planned_cmds:
        _run_git(cwd, list(cmd[1:]), env=env)

    refreshed = inspect_git_repo(repo_url, branch, state.local_path)
    return GitState(
        repo_url=refreshed.repo_url,
        branch=refreshed.branch,
        local_path=refreshed.local_path,
        exists=refreshed.exists,
        current_branch=refreshed.current_branch,
        commit_sha=refreshed.commit_sha,
        dirty=refreshed.dirty,
        synced=True,
        commands=tuple(planned_cmds),
    )
