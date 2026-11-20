"""Tests for Git -> Cloud Run -> Cloudflare pipeline orchestration."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from savage_web.config import PlatformPaths
from savage_web.credentials.store import KeyringVault
from savage_web.pipeline.cloud_run import build_cloud_run_plan, extract_origin_host
from savage_web.pipeline.cloudflare import CloudflareClient
from savage_web.pipeline.orchestrator import DeploymentOrchestrator, PipelineError
from savage_web.registry.models import CloudflareConfig, CloudRunConfig
from savage_web.registry.store import RegistryStore


def test_extract_origin_host_and_plan() -> None:
    assert extract_origin_host("https://web-123.us-central1.run.app") == "web-123.us-central1.run.app"
    assert extract_origin_host("web-123.us-central1.run.app/") == "web-123.us-central1.run.app"
    assert extract_origin_host(None) is None

    plan = build_cloud_run_plan(
        CloudRunConfig(service="demo-web", region="us-east1", port=8080, project="my-proj"),
        local_repo_path=None,
    )
    assert plan.commands[0][:4] == ("gcloud", "run", "deploy", "demo-web")
    assert "--project" in plan.commands[0]
    assert "describe" in plan.commands[1]


def test_orchestrator_dry_run_and_non_deployable_guard(tmp_path: Path) -> None:
    seed_paths = PlatformPaths.discover()
    reg_file = tmp_path / "assets.json"
    shutil.copyfile(seed_paths.registry_file, reg_file)
    paths = PlatformPaths(
        repo_root=seed_paths.repo_root,
        registry_file=reg_file,
        schemas_dir=seed_paths.schemas_dir,
        templates_dir=seed_paths.templates_dir,
        state_dir=tmp_path / "state",
        deploy_log_file=tmp_path / "state" / "deployments.jsonl",
    )
    vault = KeyringVault(
        service="savage-web-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )
    orch = DeploymentOrchestrator(paths, registry=RegistryStore(reg_file), vault=vault)

    with pytest.raises(PipelineError):
        orch.deploy_site("raccoon", dry_run=True)

    dry = orch.deploy_site("fabl-forge-web", dry_run=True)
    assert dry["dry_run"] is True
    assert dry["asset_id"] == "fabl-forge-web"
    assert dry["cloud_run"]["service"] == "fabl-forge-web"
    assert dry["cloudflare"]["domain"] == "fablforge.com"


def test_cloudflare_deploy_site_preserves_mx_and_updates_web_dns(tmp_path: Path) -> None:
    calls: list[tuple[str, str, Any]] = []

    class FakeCloudflareClient(CloudflareClient):
        def __init__(self) -> None:
            super().__init__("dummy-token")
            self._routes: list[dict[str, Any]] = []
            self._dns: dict[str, list[dict[str, Any]]] = {
                "example.com": [
                    {"id": "mx1", "type": "MX", "name": "example.com", "content": "mail.example.com", "proxied": False},
                    {"id": "a1", "type": "A", "name": "example.com", "content": "1.2.3.4", "proxied": False},
                ],
                "www.example.com": [],
            }

        def call(self, method: str, path: str, body=None, data=None, content_type="application/json") -> Any:
            calls.append((method, path, body))
            if method == "GET" and path.startswith("/zones?name="):
                return [{"id": "zone-1", "name": "example.com", "status": "active", "account": {"id": "acct-1"}}]
            if method == "PUT" and "/workers/scripts/" in path:
                return {"id": "example-worker"}
            if method == "GET" and path.endswith("/workers/routes"):
                return list(self._routes)
            if method == "POST" and path.endswith("/workers/routes"):
                self._routes.append({"id": "r1", **body})
                return body
            if method == "GET" and "/dns_records?name=" in path:
                host = path.split("name=")[1].split("&")[0]
                return list(self._dns.get(host, []))
            if method == "DELETE" and "/dns_records/" in path:
                rec_id = path.rsplit("/", 1)[-1]
                for host, items in self._dns.items():
                    self._dns[host] = [r for r in items if r["id"] != rec_id]
                return {"id": rec_id}
            if method == "POST" and path.endswith("/dns_records"):
                self._dns[body["name"]].append({"id": "new1", **body})
                return body
            if method == "PATCH" and "/settings/" in path:
                return {"value": body["value"]}
            raise AssertionError(f"Unexpected call: {method} {path}")

    worker_file = tmp_path / "worker.js"
    worker_file.write_text("export default { async fetch() { return new Response('ok'); } };", encoding="utf-8")

    client = FakeCloudflareClient()
    cfg = CloudflareConfig(
        domain="example.com",
        hosts=("example.com", "www.example.com"),
        worker_name="example-worker",
    )
    res = client.deploy_site(
        cfg,
        origin_host="example-123.us-central1.run.app",
        worker_script_path=worker_file,
    )
    assert res["origin_host"] == "example-123.us-central1.run.app"
    # MX record untouched, unproxied A deleted, proxied AAAA created for both hosts
    assert any(r["type"] == "MX" for r in client._dns["example.com"])
    assert not any(r["type"] == "A" for r in client._dns["example.com"])
    assert any(r["type"] == "AAAA" and r["proxied"] for r in client._dns["example.com"])
    assert any(r["type"] == "AAAA" and r["proxied"] for r in client._dns["www.example.com"])
    # Ensure worker upload occurred before DNS deletion
    methods_paths = [(m, p) for m, p, _ in calls]
    worker_idx = next(i for i, (_, p) in enumerate(methods_paths) if "/workers/scripts/" in p)
    dns_del_idx = next(i for i, (m, p) in enumerate(methods_paths) if m == "DELETE" and "/dns_records/" in p)
    assert worker_idx < dns_del_idx
    assert json.dumps(res)


def test_verify_token_supports_account_api_tokens() -> None:
    from savage_web.pipeline.cloudflare import CloudflareError

    class AccountTokenClient(CloudflareClient):
        def call(self, method: str, path: str, body=None, data=None, content_type="application/json") -> Any:
            if path == "/user/tokens/verify":
                raise CloudflareError("GET /user/tokens/verify failed: 1000: Invalid API Token")
            if path.startswith("/accounts?"):
                return [{"id": "acct-99", "name": "Tanukura"}]
            if path == "/accounts/acct-99/tokens/verify":
                return {"id": "tok-acct-1", "status": "active"}
            raise AssertionError(f"Unexpected path: {path}")

    res = AccountTokenClient("dummy-token").verify_token()
    assert res["status"] == "active"
    assert res["token_scope"] == "account"
    assert res["account_id"] == "acct-99"
