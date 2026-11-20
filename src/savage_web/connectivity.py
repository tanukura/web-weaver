"""Live connectivity diagnostics for Cloudflare, GitHub, Google Cloud, and deployed sites."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from typing import Any

from .credentials.store import KeyringVault
from .pipeline.cloudflare import CloudflareClient, CloudflareError
from .pipeline.oci import resolve_oci_config
from .providers import PROVIDER_BY_KEY
from .registry.store import RegistryStore


def _http_probe(url: str, *, headers: dict[str, str] | None = None, timeout: float = 8.0) -> tuple[bool, int | None, str]:
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "savage-web/0.1")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, resp.status, "ok"
    except urllib.error.HTTPError as err:
        return False, err.code, f"HTTP {err.code}"
    except urllib.error.URLError as err:
        return False, None, str(err.reason)
    except Exception as err:
        return False, None, str(err)


def check_cloudflare_connectivity(registry: RegistryStore, vault: KeyringVault) -> dict[str, Any]:
    token = vault.get("CF_API_TOKEN")
    spec = PROVIDER_BY_KEY["CF_API_TOKEN"]
    if not token:
        return {
            "provider": "cloudflare",
            "status": "missing_credentials",
            "connected": False,
            "detail": "CF_API_TOKEN is missing from vault.",
            "fix_key": "CF_API_TOKEN",
            "manage_url": spec.manage_url,
        }
    try:
        client = CloudflareClient(token)
        verify = client.verify_token()
        domains = [
            a.deployment.cloudflare.domain
            for a in registry.list_assets(deployable_only=True)
            if a.deployment
        ]
        zones: list[dict[str, Any]] = []
        for dom in domains:
            z = client.get_zone(dom)
            zones.append({"domain": dom, "zone_id": z["id"], "status": z["status"]})
        return {
            "provider": "cloudflare",
            "status": "connected",
            "connected": True,
            "token_id": verify.get("id"),
            "token_scope": verify.get("token_scope"),
            "expires_on": verify.get("expires_on"),
            "zones": zones,
            "detail": f"Active ({verify.get('token_scope', 'token')}); {len(zones)} zone(s) reachable.",
            "manage_url": spec.manage_url,
        }
    except CloudflareError as err:
        return {
            "provider": "cloudflare",
            "status": "auth_error",
            "connected": False,
            "detail": str(err),
            "fix_key": "CF_API_TOKEN",
            "manage_url": spec.manage_url,
        }


def check_github_connectivity(vault: KeyringVault) -> dict[str, Any]:
    token = vault.get("GITHUB_TOKEN")
    spec = PROVIDER_BY_KEY["GITHUB_TOKEN"]
    if token:
        ok, status_code, msg = _http_probe(
            "https://api.github.com/user",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
        )
        if ok:
            return {
                "provider": "github",
                "status": "connected",
                "connected": True,
                "mode": "api-token",
                "detail": "Authenticated via GITHUB_TOKEN (api.github.com reachable).",
                "manage_url": spec.manage_url,
            }
        return {
            "provider": "github",
            "status": "auth_error",
            "connected": False,
            "mode": "api-token",
            "detail": f"GitHub API check failed ({msg}, status={status_code}).",
            "fix_key": "GITHUB_TOKEN",
            "manage_url": spec.manage_url,
        }

    if shutil.which("gh"):
        proc = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            return {
                "provider": "github",
                "status": "connected",
                "connected": True,
                "mode": "gh-cli",
                "detail": "Authenticated via local gh CLI.",
                "manage_url": spec.manage_url,
            }

    return {
        "provider": "github",
        "status": "missing_credentials",
        "connected": False,
        "detail": "No GITHUB_TOKEN stored and gh CLI is unavailable.",
        "fix_key": "GITHUB_TOKEN",
        "manage_url": spec.manage_url,
    }


def check_google_cloud_connectivity(vault: KeyringVault) -> dict[str, Any]:
    api_key = vault.get("GOOGLE_API_KEY")
    spec = PROVIDER_BY_KEY["GOOGLE_API_KEY"]
    gcloud_bin = shutil.which("gcloud")
    active_account: str | None = None
    active_project: str | None = None

    if gcloud_bin:
        acct_proc = subprocess.run(
            [gcloud_bin, "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if acct_proc.returncode == 0 and acct_proc.stdout.strip():
            active_account = acct_proc.stdout.strip().splitlines()[0].strip()

        proj_proc = subprocess.run(
            [gcloud_bin, "config", "get-value", "project"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proj_proc.returncode == 0 and proj_proc.stdout.strip() and proj_proc.stdout.strip() != "(unset)":
            active_project = proj_proc.stdout.strip()

    if active_account:
        return {
            "provider": "google_cloud",
            "status": "connected",
            "connected": True,
            "mode": "gcloud-cli",
            "account": active_account,
            "project": active_project,
            "api_key_present": bool(api_key),
            "detail": f"gcloud authenticated as {active_account}" + (f" (project {active_project})" if active_project else ""),
            "manage_url": spec.manage_url,
        }

    if api_key:
        ok, code, msg = _http_probe("https://run.googleapis.com/$discovery/rest?version=v2")
        return {
            "provider": "google_cloud",
            "status": "api_key_only" if ok else "degraded",
            "connected": ok,
            "mode": "api-key",
            "api_key_present": True,
            "gcloud_cli": bool(gcloud_bin),
            "detail": (
                "GOOGLE_API_KEY present and Cloud Run API endpoint reachable (gcloud CLI not active in this runtime)."
                if ok
                else f"GOOGLE_API_KEY present, Cloud Run endpoint probe returned {msg} ({code})."
            ),
            "manage_url": spec.manage_url,
        }

    return {
        "provider": "google_cloud",
        "status": "missing_credentials",
        "connected": False,
        "api_key_present": False,
        "gcloud_cli": bool(gcloud_bin),
        "detail": "Neither active gcloud CLI auth nor GOOGLE_API_KEY is configured.",
        "fix_key": "GOOGLE_API_KEY",
        "manage_url": spec.manage_url,
    }


def check_sites_connectivity(registry: RegistryStore, *, timeout: float = 8.0) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for asset in registry.list_assets(deployable_only=True):
        if not asset.deployment:
            continue
        domain = asset.deployment.cloudflare.domain
        origin_host = asset.deployment.cloud_run.origin_host
        domain_ok, domain_code, domain_msg = _http_probe(f"https://{domain}/", timeout=timeout)
        origin_ok, origin_code, origin_msg = (
            _http_probe(f"https://{origin_host}/healthz", timeout=timeout)
            if origin_host
            else (False, None, "no origin_host")
        )
        results.append(
            {
                "asset_id": asset.id,
                "domain": domain,
                "domain_reachable": domain_ok,
                "domain_status": domain_code or domain_msg,
                "origin_host": origin_host,
                "origin_reachable": origin_ok,
                "origin_status": origin_code or origin_msg,
            }
        )
    return results


def check_oci_connectivity(registry: RegistryStore, vault: KeyringVault, *, timeout: float = 8.0) -> dict[str, Any]:
    oci_assets = [a for a in registry.list_assets() if a.oci is not None]
    endpoint = oci_assets[0].oci if oci_assets else None
    cfg = resolve_oci_config(vault, endpoint=endpoint)
    spec = PROVIDER_BY_KEY["OCI_TENANCY_OCID"]

    if not cfg.enabled and cfg.missing_fields:
        return {
            "provider": "oci",
            "status": "disabled",
            "connected": False,
            "detail": "OCI endpoint registered (disabled). Configure OCI_* keys & set OCI_PLATFORM_ENABLED=true.",
            "fix_key": cfg.missing_fields[0],
            "missing_fields": list(cfg.missing_fields),
            "manage_url": spec.manage_url,
        }

    if not cfg.ready:
        first_missing = cfg.missing_fields[0] if cfg.missing_fields else "OCI_TENANCY_OCID"
        detail = "; ".join(cfg.validation_errors) if cfg.validation_errors else (
            "Missing OCI fields: " + ", ".join(cfg.missing_fields)
        )
        return {
            "provider": "oci",
            "status": "missing_credentials",
            "connected": False,
            "detail": detail,
            "fix_key": first_missing,
            "missing_fields": list(cfg.missing_fields),
            "validation_errors": list(cfg.validation_errors),
            "manage_url": spec.manage_url,
        }

    region = cfg.region or "us-ashburn-1"
    ok, code, msg = _http_probe(f"https://iaas.{region}.oraclecloud.com/", timeout=timeout)
    reachable = ok or (code is not None)
    return {
        "provider": "oci",
        "status": "connected" if reachable else "degraded",
        "connected": reachable,
        "region": region,
        "oci_cli": cfg.oci_cli_available,
        "detail": (
            f"OCI credentials valid ({region}); regional endpoint reachable (HTTP {code or 200})."
            if reachable
            else f"OCI credentials valid ({region}), endpoint probe error: {msg}"
        ),
        "manage_url": spec.manage_url,
    }


def run_connectivity_checks(
    registry: RegistryStore,
    vault: KeyringVault,
    *,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Run live connectivity checks across Cloudflare, GitHub, Google Cloud, OCI, and deployed websites."""
    cf = check_cloudflare_connectivity(registry, vault)
    gh = check_github_connectivity(vault)
    gcp = check_google_cloud_connectivity(vault)
    oci = check_oci_connectivity(registry, vault, timeout=timeout)
    sites = check_sites_connectivity(registry, timeout=timeout)

    runtime = "docker" if os.path.exists("/.dockerenv") else "host"
    return {
        "runtime": runtime,
        "providers": {
            "cloudflare": cf,
            "github": gh,
            "google_cloud": gcp,
            "oci": oci,
        },
        "sites": sites,
        "all_providers_connected": bool(cf["connected"] and gh["connected"] and gcp["connected"]),
    }


def describe_tool_remediation(tool_name: str) -> dict[str, Any]:
    """Return structured guidance & connectivity context for a tool chip."""
    in_docker = os.path.exists("/.dockerenv")
    tools_help = {
        "gcloud": {
            "title": "Google Cloud SDK (gcloud)",
            "present": bool(shutil.which("gcloud")),
            "reason": (
                "Running inside the lightweight Alpine Docker container where gcloud SDK is not bundled."
                if in_docker and not shutil.which("gcloud")
                else "gcloud CLI was not found on PATH."
            ),
            "fixes": [
                "Run `savage-web ui --open` natively on Windows to use your local authenticated gcloud CLI directly.",
                "Or store GOOGLE_API_KEY in the Credential Vault for API-based connectivity from Docker.",
                "On Windows host: install Google Cloud SDK and run `gcloud auth login`.",
            ],
            "manage_url": "https://console.cloud.google.com/apis/credentials",
            "fix_key": "GOOGLE_API_KEY",
            "host_command": "savage-web ui --open",
        },
        "gh": {
            "title": "GitHub CLI (gh)",
            "present": bool(shutil.which("gh")),
            "reason": (
                "Running inside the Docker container; GitHub API connectivity works via GITHUB_TOKEN instead."
                if in_docker and not shutil.which("gh")
                else "gh CLI was not found on PATH."
            ),
            "fixes": [
                "Store GITHUB_TOKEN in the Credential Vault to enable GitHub API connectivity inside Docker.",
                "Or run `savage-web ui --open` natively on Windows to use your local `gh` session.",
            ],
            "manage_url": "https://github.com/settings/tokens",
            "fix_key": "GITHUB_TOKEN",
            "host_command": "gh auth login",
        },
        "docker": {
            "title": "Docker CLI",
            "present": bool(shutil.which("docker")),
            "reason": (
                "You are currently viewing the UI from inside the Docker container (the host runs Docker)."
                if in_docker and not shutil.which("docker")
                else "Docker CLI is not installed or not on PATH."
            ),
            "fixes": [
                "No action needed if running `savage-web-ui` inside Docker.",
                "On Windows host, start Docker Desktop to make `docker` available.",
            ],
            "manage_url": None,
            "fix_key": None,
            "host_command": "docker compose up -d --build",
        },
        "git": {
            "title": "Git CLI",
            "present": bool(shutil.which("git")),
            "reason": "Git CLI status in the active runtime.",
            "fixes": ["Install Git and ensure `git` is on PATH."],
            "manage_url": "https://github.com/settings/tokens",
            "fix_key": "GITHUB_TOKEN",
            "host_command": "git --version",
        },
    }
    return tools_help.get(
        tool_name,
        {
            "title": tool_name,
            "present": bool(shutil.which(tool_name)),
            "reason": "Tool status.",
            "fixes": [],
            "manage_url": None,
            "fix_key": None,
            "host_command": None,
        },
    )


def safe_json_dumps(data: Any) -> str:
    return json.dumps(data, indent=2)
