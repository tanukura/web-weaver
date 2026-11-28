"""Tests for node-based groupings, conventions, and Inbound MX Proxy workflows."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from savage_web.cli import main
from savage_web.config import PlatformPaths
from savage_web.credentials.store import KeyringVault
from savage_web.pipeline.cloudflare import CloudflareClient
from savage_web.registry.store import RegistryStore
from savage_web.workflows import (
    InboundMxProxyRequest,
    WorkflowError,
    build_inbound_mx_plan,
    save_inbound_mx_nodes,
)


def test_inbound_mx_proxy_free_tier_guardrail_and_mta_variants() -> None:
    req = InboundMxProxyRequest.from_payload(
        {
            "domain_name": "example.com",
            "mx_subdomain": "mx",
            "edge_provider": "gcp_free_tier",
            "edge_region": "europe-west1",
            "vpn_provider": "tailscale",
            "origin_vpn_ip": "100.64.0.22",
            "origin_mta_type": "stalwart",
        }
    )
    plan = build_inbound_mx_plan(req)
    assert plan["preflight"]["free_tier_compliant"] is False
    assert plan["preflight"]["blockers"]
    assert 'proxy.trusted-networks = ["100.64.0.0/10"]' in plan["artifacts"]["origin_mta_config"]["snippet"]

    # Generic MTA automatically disables proxy_protocol on the Edge Nginx stream
    no_pp = InboundMxProxyRequest.from_payload(
        {
            "domain_name": "example.com",
            "origin_vpn_ip": "100.64.0.22",
            "origin_mta_type": "generic_no_proxy_protocol",
            "enable_proxy_protocol": True,
        }
    )
    no_pp_plan = build_inbound_mx_plan(no_pp)
    assert no_pp_plan["topology"]["effective_proxy_protocol"] is False
    assert "proxy_protocol on;" not in no_pp_plan["artifacts"]["edge_nginx_stream_conf"]

    with pytest.raises(WorkflowError):
        InboundMxProxyRequest.from_payload({"domain_name": "not a domain", "origin_vpn_ip": "100.64.0.1"})


def test_cloudflare_ensure_mx_proxy_dns_creates_grey_cloud_a_and_mx() -> None:
    calls: list[tuple[str, str, Any]] = []

    class FakeMxCloudflare(CloudflareClient):
        def __init__(self) -> None:
            super().__init__("dummy-token")
            self.records: list[dict[str, Any]] = [
                {"id": "old-a", "type": "A", "name": "mx.example.com", "content": "9.9.9.9", "proxied": True, "ttl": 1},
                {"id": "old-mx", "type": "MX", "name": "example.com", "content": "legacy.mail.net", "priority": 20, "ttl": 600},
            ]

        def call(self, method: str, path: str, body=None, data=None, content_type="application/json") -> Any:
            calls.append((method, path, body))
            if method == "GET" and path.startswith("/zones?name="):
                return [{"id": "z-1", "name": "example.com", "status": "active"}]
            if method == "GET" and "/dns_records?name=" in path:
                target = path.split("name=")[1].split("&")[0]
                return [r for r in self.records if r["name"] == target]
            if method == "PUT" and "/dns_records/" in path:
                rid = path.rsplit("/", 1)[-1]
                for i, r in enumerate(self.records):
                    if r["id"] == rid:
                        self.records[i] = {"id": rid, **body}
                        return self.records[i]
            if method == "DELETE" and "/dns_records/" in path:
                rid = path.rsplit("/", 1)[-1]
                self.records = [r for r in self.records if r["id"] != rid]
                return {"id": rid}
            if method == "POST" and path.endswith("/dns_records"):
                rec = {"id": f"new-{len(self.records) + 1}", **body}
                self.records.append(rec)
                return rec
            raise AssertionError(f"Unexpected call: {method} {path}")

    client = FakeMxCloudflare()
    res = client.ensure_mx_proxy_dns(
        "example.com",
        mx_subdomain="mx",
        edge_public_ip="34.10.20.30",
        priority=10,
        ttl=300,
    )
    assert res["proxied"] is False
    assert len(res["rollback_snapshot"]["a_records"]) == 1
    assert len(res["rollback_snapshot"]["mx_records"]) == 1

    a_rec = next(r for r in client.records if r["type"] == "A")
    mx_rec = next(r for r in client.records if r["type"] == "MX")
    assert a_rec["content"] == "34.10.20.30"
    assert a_rec["proxied"] is False
    assert mx_rec["content"] == "mx.example.com"
    assert mx_rec["priority"] == 10


def test_save_nodes_and_cli_workflows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed = PlatformPaths.discover()
    repo_root = tmp_path / "repo"
    (repo_root / "registry").mkdir(parents=True)
    (repo_root / "schemas").mkdir(parents=True)
    (repo_root / "templates").mkdir(parents=True)
    shutil.copyfile(seed.registry_file, repo_root / "registry" / "assets.json")
    shutil.copyfile(seed.repo_root / "pyproject.toml", repo_root / "pyproject.toml")
    monkeypatch.setenv("SAVAGE_WEB_STATE_DIR", str(tmp_path / "state"))

    rc = main(
        [
            "--root",
            str(repo_root),
            "workflows",
            "mx-plan",
            "--domain",
            "fablforge.com",
            "--origin-vpn-ip",
            "100.64.0.15",
            "--edge-ip",
            "34.1.2.3",
            "--owner",
            "FABL FORGE",
            "--save-nodes",
            "--json",
        ]
    )
    assert rc == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["mx_fqdn"] == "mx.fablforge.com"

    rc = main(["--root", str(repo_root), "nodes", "list", "--group", "edge", "--json"])
    assert rc == 0
    nodes = json.loads(capsys.readouterr().out)
    assert len(nodes) == 1
    assert nodes[0]["id"] == "edge-mx-fablforge-com"
    assert nodes[0]["upstream_node_id"] == "origin-mta-fablforge-com"

    store = RegistryStore(repo_root / "registry" / "assets.json")
    grouped = store.group_nodes()
    assert len(grouped["topology_links"]) == 1
    assert grouped["topology_links"][0]["target_overlay_ip"] == "100.64.0.15"
    assert KeyringVault(use_os_native=False, allow_env=False) is not None
    assert save_inbound_mx_nodes(
        store,
        InboundMxProxyRequest.from_payload(
            {"domain_name": "fablforge.com", "origin_vpn_ip": "100.64.0.15"}
        ),
    )["saved"]


def test_fabl_forge_web_cd_canvas_discovery_build_and_actions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from savage_web.workflows import canvas as canvas_mod

    repo_root = Path(__file__).resolve().parent.parent
    paths = PlatformPaths.discover(repo_root=repo_root, state_dir=tmp_path)
    store = RegistryStore(paths.registry_file)
    vault = KeyringVault(
        service="savage-web-wf-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_shared_vault=False,
        use_os_native=False,
        allow_env=False,
    )
    graph = canvas_mod.fabl_forge_web_cd_graph()

    # Simulate Docker container (no gcloud CLI) with live HTTPS + GitHub REST reachable
    monkeypatch.setattr(canvas_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        canvas_mod,
        "_http_get_json",
        lambda url, headers=None, timeout=6.0: (
            (True, {"full_name": "fablforge/fabl-forge-web", "default_branch": "main", "private": False}, "ok")
            if url.endswith("/repos/fablforge/fabl-forge-web")
            else (
                True,
                {"sha": "85901b8b13ee6af47bbe1fa90f8127859370479b", "commit": {"message": "commit", "author": {"name": "sean"}}},
                "ok",
            )
        ),
    )
    monkeypatch.setattr(
        canvas_mod,
        "_http_probe_status",
        lambda url, timeout=5.0: {"url": url, "reachable": True, "status": 200, "error": None},
    )

    gh_node = next(n for n in graph["nodes"] if n["template_id"] == "github")
    gh_disc = canvas_mod.discover_canvas_node(gh_node, graph=graph, vault=vault, registry=store)
    assert gh_disc["connected"] is True
    assert gh_disc["latest_commit"]["short_sha"] == "85901b8"

    cb_node = next(n for n in graph["nodes"] if n["template_id"] == "cloud_build")
    cb_disc = canvas_mod.discover_canvas_node(cb_node, graph=graph, vault=vault, registry=store)
    assert cb_disc["connected"] is True
    assert "bb75824e-4821-4b18-b234-b0b65f00784f" in " ".join(cb_disc["commands"][0])

    ar_node = next(n for n in graph["nodes"] if n["template_id"] == "artifact_registry")
    ar_disc = canvas_mod.discover_canvas_node(ar_node, graph=graph, vault=vault, registry=store)
    assert ar_disc["registry_uri"].startswith("us-central1-docker.pkg.dev/fabl-forge/cloud-run-source-deploy")

    cr_node = next(n for n in graph["nodes"] if n["template_id"] == "cloud_run")
    cr_disc = canvas_mod.discover_canvas_node(cr_node, graph=graph, vault=vault, registry=store)
    assert cr_disc["connected"] is True
    assert cr_disc["probe"]["status"] == 200

    cw_node = next(n for n in graph["nodes"] if n["template_id"] == "cloudflare_worker")
    cw_disc = canvas_mod.discover_canvas_node(cw_node, graph=graph, vault=vault, registry=store)
    assert cw_disc["connected"] is True
    assert cw_disc["worker_name"] == "fablforge-web"

    built = canvas_mod.build_from_canvas(graph, vault=vault, registry=store, templates_dir=paths.templates_dir)
    assert built["kind"] == "cloudrun-cloudflare-cd"
    assert built["pipeline"]["cloud_run"]["service"] == "web"
    assert built["pipeline"]["cloudflare"]["worker_name"] == "fablforge-web"

    cb_act = canvas_mod.execute_canvas_node_action(
        cb_node, "run_cloud_build", graph=graph, vault=vault, registry=store, templates_dir=paths.templates_dir
    )
    assert cb_act["ok"] is False
    assert cb_act["requires_host_gcloud"] is True
    assert "bb75824e-4821-4b18-b234-b0b65f00784f" in cb_act["command"]

    cw_act = canvas_mod.execute_canvas_node_action(
        cw_node, "deploy_worker", graph=graph, vault=vault, registry=store, templates_dir=paths.templates_dir
    )
    assert cw_act["ok"] is False
    assert cw_act["needs_key"] == "CF_API_TOKEN"
