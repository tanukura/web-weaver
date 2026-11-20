"""Google Cloud Run build & deploy adapter."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..registry.models import CloudRunConfig


class CloudRunError(RuntimeError):
    """Raised when a gcloud Cloud Run command fails or prerequisites are missing."""


@dataclass(frozen=True)
class CloudRunPlan:
    """Exact gcloud commands planned for deploying a service."""

    service: str
    region: str
    project: str | None
    source_path: str | None
    commands: tuple[tuple[str, ...], ...]
    origin_host: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "service": self.service,
            "region": self.region,
            "project": self.project,
            "source_path": self.source_path,
            "commands": [list(c) for c in self.commands],
            "origin_host": self.origin_host,
        }


@dataclass(frozen=True)
class CloudRunResult:
    """Outcome of a Cloud Run deployment or dry-run."""

    service: str
    region: str
    service_url: str | None
    origin_host: str | None
    dry_run: bool
    commands: tuple[tuple[str, ...], ...]


def extract_origin_host(service_url: str | None) -> str | None:
    """Extract the bare hostname (e.g. ``*.run.app``) from a Cloud Run service URL."""
    if not service_url:
        return None
    cleaned = service_url.strip()
    if not cleaned:
        return None
    if "://" not in cleaned:
        return cleaned.split("/")[0]
    parsed = urlparse(cleaned)
    return parsed.netloc or None


def build_cloud_run_plan(
    config: CloudRunConfig,
    *,
    local_repo_path: str | None = None,
    project_override: str | None = None,
    tag: str = "latest",
) -> CloudRunPlan:
    """Build deterministic ``gcloud`` commands for source or Artifact Registry deploy."""
    project = project_override or config.project
    source_dir = config.source_dir
    resolved_source = None
    if local_repo_path:
        resolved_source = str((Path(local_repo_path) / source_dir).resolve())
    else:
        resolved_source = source_dir

    commands: list[tuple[str, ...]] = []
    project_flags = ["--project", project] if project else []

    if config.artifact_registry_repo:
        if not project:
            raise CloudRunError(
                "cloud_run.project must be configured when using artifact_registry_repo"
            )
        image_ref = (
            f"{config.region}-docker.pkg.dev/{project}/"
            f"{config.artifact_registry_repo}/{config.service}:{tag}"
        )
        commands.append(
            ("gcloud", "builds", "submit", resolved_source, "--tag", image_ref, *project_flags)
        )
        deploy_cmd = [
            "gcloud",
            "run",
            "deploy",
            config.service,
            "--image",
            image_ref,
            "--region",
            config.region,
            "--port",
            str(config.port),
        ]
    else:
        deploy_cmd = [
            "gcloud",
            "run",
            "deploy",
            config.service,
            "--source",
            resolved_source,
            "--region",
            config.region,
            "--port",
            str(config.port),
        ]

    if config.allow_unauthenticated:
        deploy_cmd.append("--allow-unauthenticated")
    deploy_cmd.extend(project_flags)
    commands.append(tuple(deploy_cmd))

    describe_cmd = [
        "gcloud",
        "run",
        "services",
        "describe",
        config.service,
        "--region",
        config.region,
        "--format=value(status.url)",
        *project_flags,
    ]
    commands.append(tuple(describe_cmd))

    return CloudRunPlan(
        service=config.service,
        region=config.region,
        project=project,
        source_path=resolved_source,
        commands=tuple(commands),
        origin_host=config.origin_host,
    )


def _find_gcloud() -> str:
    exe = shutil.which("gcloud")
    if not exe:
        raise CloudRunError(
            "gcloud CLI was not found on PATH. Install Google Cloud SDK and run `gcloud auth login`."
        )
    return exe


def run_cloud_run_deploy(
    config: CloudRunConfig,
    *,
    local_repo_path: str | None = None,
    project_override: str | None = None,
    dry_run: bool = False,
    env: dict[str, str] | None = None,
) -> CloudRunResult:
    """Execute (or dry-run) Cloud Run deployment and resolve the live ``*.run.app`` host."""
    plan = build_cloud_run_plan(
        config,
        local_repo_path=local_repo_path,
        project_override=project_override,
    )
    if dry_run:
        url = f"https://{plan.origin_host}" if plan.origin_host else None
        return CloudRunResult(
            service=plan.service,
            region=plan.region,
            service_url=url,
            origin_host=plan.origin_host,
            dry_run=True,
            commands=plan.commands,
        )

    if not local_repo_path or not Path(local_repo_path).is_dir():
        raise CloudRunError(
            f"Local repository checkout is required for Cloud Run source deploy (got {local_repo_path!r})"
        )

    gcloud_bin = _find_gcloud()
    service_url: str | None = None

    for cmd in plan.commands:
        executable_cmd = [gcloud_bin, *cmd[1:]]
        proc = subprocess.run(
            executable_cmd,
            cwd=local_repo_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()
            raise CloudRunError(f"Command {' '.join(cmd)} failed: {err_msg}")
        if "describe" in cmd:
            service_url = proc.stdout.strip() or None

    resolved_origin = extract_origin_host(service_url) or plan.origin_host
    return CloudRunResult(
        service=plan.service,
        region=plan.region,
        service_url=service_url or (f"https://{resolved_origin}" if resolved_origin else None),
        origin_host=resolved_origin,
        dry_run=False,
        commands=plan.commands,
    )
