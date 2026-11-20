"""End-to-end Git -> Google Cloud Run -> Cloudflare deployment orchestrator."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import PlatformPaths
from ..contracts.hooks import ControlPlaneEvent, DeploymentHook, NullDeploymentHook
from ..credentials.store import KeyringVault
from ..credentials.workflow import ephemeral_env
from ..registry.models import AssetRecord
from ..registry.store import RegistryStore
from .cloud_run import build_cloud_run_plan, run_cloud_run_deploy
from .cloudflare import CloudflareClient, CloudflareError, build_cloudflare_plan
from .git_sync import inspect_git_repo, sync_git_repo


class PipelineError(RuntimeError):
    """Raised when deployment orchestration cannot proceed."""


class DeploymentOrchestrator:
    """Coordinates credential checks, Git sync, Cloud Run deploy, and Cloudflare edge alignment."""

    def __init__(
        self,
        paths: PlatformPaths | None = None,
        *,
        registry: RegistryStore | None = None,
        vault: KeyringVault | None = None,
        hook: DeploymentHook | None = None,
    ) -> None:
        self.paths = paths or PlatformPaths.discover()
        self.registry = registry or RegistryStore(self.paths.registry_file)
        self.vault = vault or KeyringVault()
        self.hook = hook or NullDeploymentHook()

    def _require_deployable_asset(self, asset_id: str) -> AssetRecord:
        asset = self.registry.get_asset(asset_id)
        if not asset.deployment or not asset.deployment.enabled:
            raise PipelineError(
                f"Asset '{asset_id}' ({asset.asset_type}) does not have an enabled deployment config"
            )
        return asset

    def plan_site(self, asset_id: str, *, dry_run: bool = True) -> dict[str, Any]:
        """Build an explicit deployment plan without executing mutations."""
        asset = self._require_deployable_asset(asset_id)
        assert asset.deployment is not None

        git_state = inspect_git_repo(asset.repo_url, asset.default_branch, asset.local_path)
        cr_plan = build_cloud_run_plan(
            asset.deployment.cloud_run,
            local_repo_path=git_state.local_path,
        )
        cf_plan = build_cloudflare_plan(
            asset.deployment.cloudflare,
            origin_host=cr_plan.origin_host,
            local_repo_path=git_state.local_path,
            templates_dir=self.paths.templates_dir,
        )
        return {
            "asset_id": asset.id,
            "dry_run": dry_run,
            "required_credentials": list(asset.required_credentials),
            "git": git_state.to_dict(),
            "cloud_run": cr_plan.to_dict(),
            "cloudflare": cf_plan.to_dict(),
        }

    def _record_deployment(self, summary: dict[str, Any]) -> None:
        self.paths.state_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            **summary,
        }
        with self.paths.deploy_log_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def read_recent_deployments(self, limit: int = 10) -> list[dict[str, Any]]:
        """Read recent non-secret deployment records from local state."""
        if not self.paths.deploy_log_file.is_file():
            return []
        lines = [
            line.strip()
            for line in self.paths.deploy_log_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        records: list[dict[str, Any]] = []
        for raw in lines[-limit:]:
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return list(reversed(records))

    def deploy_site(
        self,
        asset_id: str,
        *,
        dry_run: bool = False,
        pull_git: bool = False,
        skip_cloudrun: bool = False,
        skip_cloudflare: bool = False,
        origin_host_override: str | None = None,
        project_override: str | None = None,
        prompt_missing_keys: bool = False,
    ) -> dict[str, Any]:
        """Run the full Git -> Google Cloud Run -> Cloudflare pipeline."""
        asset = self._require_deployable_asset(asset_id)
        assert asset.deployment is not None

        self.hook.on_event(
            ControlPlaneEvent(
                event_type="pipeline.started",
                asset_id=asset.id,
                status="dry-run" if dry_run else "running",
                summary=f"Starting pipeline for {asset.id}",
            )
        )

        # CF_API_TOKEN is required when Cloudflare deploy is active; other keys
        # (such as GOOGLE_API_KEY or GITHUB_TOKEN) are injected ephemerally when
        # present so gcloud/gh CLI OAuth flows still work when absent.
        needed_keys: list[str] = []
        optional_keys: list[str] = []
        for key in asset.required_credentials:
            if key == "CF_API_TOKEN":
                if not skip_cloudflare:
                    needed_keys.append(key)
            elif key == "GOOGLE_API_KEY":
                if not skip_cloudrun:
                    optional_keys.append(key)
            else:
                optional_keys.append(key)

        if dry_run:
            # In dry-run, never prompt or fail hard if credentials are absent; report plan cleanly.
            git_state = sync_git_repo(
                asset.repo_url,
                asset.default_branch,
                asset.local_path,
                pull=pull_git,
                dry_run=True,
            )
            cr_res = (
                None
                if skip_cloudrun
                else run_cloud_run_deploy(
                    asset.deployment.cloud_run,
                    local_repo_path=git_state.local_path,
                    project_override=project_override,
                    dry_run=True,
                )
            )
            origin_host = (
                origin_host_override
                or (cr_res.origin_host if cr_res else None)
                or asset.deployment.cloud_run.origin_host
            )
            cf_plan = build_cloudflare_plan(
                asset.deployment.cloudflare,
                origin_host=origin_host,
                local_repo_path=git_state.local_path,
                templates_dir=self.paths.templates_dir,
            )
            result = {
                "asset_id": asset.id,
                "dry_run": True,
                "git": git_state.to_dict(),
                "cloud_run": (
                    {"skipped": True}
                    if skip_cloudrun
                    else {
                        "service": cr_res.service,
                        "region": cr_res.region,
                        "origin_host": origin_host,
                        "commands": [list(c) for c in cr_res.commands],
                    }
                ),
                "cloudflare": {"skipped": True} if skip_cloudflare else cf_plan.to_dict(),
            }
            self.hook.on_event(
                ControlPlaneEvent(
                    event_type="pipeline.completed",
                    asset_id=asset.id,
                    status="dry-run",
                    summary=f"Dry-run completed for {asset.id}",
                )
            )
            return result

        with ephemeral_env(
            needed_keys,
            store=self.vault,
            prompt_if_missing=prompt_missing_keys,
        ) as injected:
            for opt_key in optional_keys:
                val = self.vault.get(opt_key)
                if val:
                    injected[opt_key] = val
            proc_env = {**os.environ, **injected}

            git_state = sync_git_repo(
                asset.repo_url,
                asset.default_branch,
                asset.local_path,
                pull=pull_git,
                dry_run=False,
                env=proc_env,
            )

            cr_summary: dict[str, Any] = {"skipped": True}
            origin_host = origin_host_override or asset.deployment.cloud_run.origin_host
            if not skip_cloudrun:
                cr_res = run_cloud_run_deploy(
                    asset.deployment.cloud_run,
                    local_repo_path=git_state.local_path,
                    project_override=project_override,
                    dry_run=False,
                    env=proc_env,
                )
                origin_host = origin_host_override or cr_res.origin_host
                cr_summary = {
                    "service": cr_res.service,
                    "region": cr_res.region,
                    "service_url": cr_res.service_url,
                    "origin_host": origin_host,
                }
                if origin_host and origin_host != asset.deployment.cloud_run.origin_host:
                    self.registry.update_origin_host(asset.id, origin_host)

            cf_summary: dict[str, Any] = {"skipped": True}
            if not skip_cloudflare:
                token = injected.get("CF_API_TOKEN") or self.vault.get("CF_API_TOKEN")
                if not token:
                    raise CloudflareError("CF_API_TOKEN is required for Cloudflare deployment")
                if not origin_host:
                    raise CloudflareError(
                        f"Cannot align Cloudflare for '{asset.id}': Cloud Run origin_host is unknown."
                    )
                cf_plan = build_cloudflare_plan(
                    asset.deployment.cloudflare,
                    origin_host=origin_host,
                    local_repo_path=git_state.local_path,
                    templates_dir=self.paths.templates_dir,
                )
                cf_client = CloudflareClient(token)
                cf_summary = cf_client.deploy_site(
                    asset.deployment.cloudflare,
                    origin_host=origin_host,
                    worker_script_path=Path(cf_plan.worker_script_path),
                )

        result = {
            "asset_id": asset.id,
            "dry_run": False,
            "git": {
                "branch": git_state.current_branch or git_state.branch,
                "commit_sha": git_state.commit_sha,
                "synced": git_state.synced,
            },
            "cloud_run": cr_summary,
            "cloudflare": cf_summary,
        }
        self._record_deployment(result)
        self.hook.on_event(
            ControlPlaneEvent(
                event_type="pipeline.completed",
                asset_id=asset.id,
                status="ok",
                summary=f"Deployment completed for {asset.id}",
                metadata={"commit_sha": git_state.commit_sha, "origin_host": origin_host},
            )
        )
        return result
