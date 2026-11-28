"""Path and runtime configuration helpers for savage-web."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def find_repo_root(start: Path | None = None) -> Path:
    """Resolve the savage-web repository root via env override or marker search."""
    env_root = (os.environ.get("SAVAGE_WEB_ROOT") or "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()

    candidates = [start.resolve()] if start else []
    candidates.extend([Path.cwd().resolve(), Path(__file__).resolve().parent.parent.parent])

    for base in candidates:
        for parent in (base, *base.parents):
            if (parent / "registry" / "assets.json").is_file() and (parent / "pyproject.toml").is_file():
                return parent
    return Path(__file__).resolve().parent.parent.parent


def default_state_dir() -> Path:
    """Return the per-user non-secret local state directory (outside git)."""
    env_state = (os.environ.get("SAVAGE_WEB_STATE_DIR") or "").strip()
    if env_state:
        return Path(env_state).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        xdg = os.environ.get("XDG_STATE_HOME")
        root = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return root / "savage-web"


@dataclass(frozen=True)
class PlatformPaths:
    """Resolved workspace and state paths for savage-web."""

    repo_root: Path
    registry_file: Path
    schemas_dir: Path
    templates_dir: Path
    state_dir: Path
    deploy_log_file: Path
    credential_policies_file: Path = None  # type: ignore[assignment]
    workflow_log_file: Path = None  # type: ignore[assignment]
    canvas_graph_file: Path = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.credential_policies_file is None:
            object.__setattr__(
                self, "credential_policies_file", self.state_dir / "credential_policies.json"
            )
        if self.workflow_log_file is None:
            object.__setattr__(
                self, "workflow_log_file", self.state_dir / "workflow_runs.jsonl"
            )
        if self.canvas_graph_file is None:
            object.__setattr__(
                self, "canvas_graph_file", self.state_dir / "canvas_graph.json"
            )

    @classmethod
    def discover(cls, repo_root: Path | None = None, state_dir: Path | None = None) -> PlatformPaths:
        root = (repo_root or find_repo_root()).resolve()
        state = (state_dir or default_state_dir()).resolve()
        return cls(
            repo_root=root,
            registry_file=root / "registry" / "assets.json",
            schemas_dir=root / "schemas",
            templates_dir=root / "templates",
            state_dir=state,
            deploy_log_file=state / "deployments.jsonl",
            credential_policies_file=state / "credential_policies.json",
            workflow_log_file=state / "workflow_runs.jsonl",
            canvas_graph_file=state / "canvas_graph.json",
        )
