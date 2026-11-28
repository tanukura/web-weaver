"""HTTP API & UI server tests for savage-web."""

from __future__ import annotations

import json
import shutil
import threading
import urllib.request
from pathlib import Path

from savage_web.config import PlatformPaths
from savage_web.credentials.store import KeyringVault
from savage_web.ui.server import SavageWebApp, create_server


def _setup_test_app(tmp_path: Path) -> tuple[SavageWebApp, KeyringVault]:
    seed = PlatformPaths.discover()
    repo_root = tmp_path / "repo"
    (repo_root / "registry").mkdir(parents=True)
    (repo_root / "schemas").mkdir(parents=True)
    (repo_root / "templates").mkdir(parents=True)
    shutil.copyfile(seed.registry_file, repo_root / "registry" / "assets.json")
    shutil.copyfile(seed.repo_root / "pyproject.toml", repo_root / "pyproject.toml")
    shutil.copyfile(
        seed.templates_dir / "cloudflare-worker.js",
        repo_root / "templates" / "cloudflare-worker.js",
    )
    paths = PlatformPaths.discover(repo_root=repo_root, state_dir=tmp_path / "state")
    vault = KeyringVault(
        service="savage-web-ui-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )
    return SavageWebApp(paths=paths, vault=vault), vault


def _http_json(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_ui_serves_pages_and_never_leaks_secrets(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "ui-test-master")
    app, vault = _setup_test_app(tmp_path)
    vault.set("CF_API_TOKEN", "super-secret-do-not-expose")

    server = create_server(host="127.0.0.1", port=0, app=app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/healthz", timeout=5) as resp:
            assert resp.status == 200
            assert resp.read().decode("utf-8") == "ok"

        with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "savage-web" in html
            assert "super-secret-do-not-expose" not in html

        code, status = _http_json(f"{base}/api/status")
        assert code == 200
        assert status["organization"]["domain"] == "tanukura.com"
        assert "super-secret-do-not-expose" not in json.dumps(status)
        creds_by_key = {c["key"]: c for c in status["credentials"]}
        assert creds_by_key["CF_API_TOKEN"]["present"] is True
        assert creds_by_key["CF_API_TOKEN"]["expiration_status"] == "unset"
        assert "dash.cloudflare.com" in creds_by_key["CF_API_TOKEN"]["manage_url"]
        assert "console.cloud.google.com/apis/credentials" in creds_by_key["GOOGLE_API_KEY"]["manage_url"]
        assert "github.com/settings/tokens" in creds_by_key["GITHUB_TOKEN"]["manage_url"]
        assert any("console.cloud.google.com/apis/credentials" in link["url"] for link in status["provider_links"])
        assert {o["id"] for o in status["owners"]} >= {"tanukura", "fabl-forge"}

        code, settings_res = _http_json(
            f"{base}/api/settings",
            method="POST",
            body={"theme": "light", "refresh_interval_sec": 30},
        )
        assert code == 200
        assert settings_res["theme"] == "light"
        assert settings_res["refresh_interval_sec"] == 30

        code, owner_res = _http_json(
            f"{base}/api/owners",
            method="POST",
            body={"name": "Client Alpha", "domain": "alpha.example.com"},
        )
        assert code == 201
        assert owner_res["id"] == "client-alpha"

        code, scoped_res = _http_json(
            f"{base}/api/keys",
            method="POST",
            body={
                "key": "CF_API_TOKEN",
                "value": "scoped-secret-value",
                "scope_type": "asset",
                "owner_id": "fabl-forge",
                "asset_id": "fabl-forge-web",
                "ai_access": "read_only",
                "rotation_interval_days": 90,
            },
        )
        assert code == 200
        assert scoped_res["key"] == "fabl-forge__fabl-forge-web__CF_API_TOKEN"
        assert scoped_res["policy"]["ai_access"] == "read_only"

        code, pol_res = _http_json(
            f"{base}/api/keys/policy",
            method="POST",
            body={
                "key": "CF_API_TOKEN",
                "rotation_interval_days": 60,
                "auto_rotate": True,
            },
        )
        assert code == 200
        assert pol_res["policy"]["rotation_interval_days"] == 60
        assert pol_res["policy"]["auto_rotate"] is True
        assert pol_res["policy"]["days_remaining"] == 60

        code, dry = _http_json(
            f"{base}/api/assets/fabl-forge-web/deploy",
            method="POST",
            body={"dry_run": True},
        )
        assert code == 200
        assert dry["dry_run"] is True
        assert dry["asset_id"] == "fabl-forge-web"

        code, wfs = _http_json(f"{base}/api/workflows")
        assert code == 200
        assert any(w["id"] == "provision-inbound-mx-proxy" for w in wfs["workflows"])

        code, mx_plan = _http_json(
            f"{base}/api/workflows/inbound-mx-proxy/plan",
            method="POST",
            body={
                "domain_name": "fablforge.com",
                "origin_vpn_ip": "100.64.0.10",
                "edge_public_ip": "34.10.20.30",
            },
        )
        assert code == 200
        assert mx_plan["mx_fqdn"] == "mx.fablforge.com"
        assert "proxy_protocol on;" in mx_plan["artifacts"]["edge_nginx_stream_conf"]

        code, saved_nodes = _http_json(
            f"{base}/api/workflows/inbound-mx-proxy/save-nodes",
            method="POST",
            body={
                "domain_name": "fablforge.com",
                "origin_vpn_ip": "100.64.0.10",
                "edge_public_ip": "34.10.20.30",
                "owner": "FABL FORGE",
            },
        )
        assert code == 200
        assert saved_nodes["edge_node"]["group"] == "edge"
        assert saved_nodes["origin_node"]["group"] == "origin"

        code, nodes_res = _http_json(f"{base}/api/nodes")
        assert code == 200
        assert len(nodes_res["nodes"]) == 2
        assert len(nodes_res["grouped"]["topology_links"]) == 1

        code, canvas_res = _http_json(f"{base}/api/canvas")
        assert code == 200
        assert any(g["id"] == "vault" for g in canvas_res["palette_groups"])
        assert any(c["id"] == "ai_api" for c in canvas_res["smart_connect_menu"])
        assert canvas_res["graph"]["nodes"] == []

        canvas_graph = {
            "id": "fabl-mx-build",
            "name": "FABL FORGE MX Build",
            "owner_id": "fabl-forge",
            "nodes": [
                {"id": "node-savage-keys-1", "template_id": "savage-keys", "title": "savage-keys", "group": "vault", "x": -300, "y": -50, "config": {"owner": "fabl-forge"}},
                {"id": "node-claude-1", "template_id": "claude", "title": "Anthropic (Claude)", "group": "ai", "x": -40, "y": -50, "config": {"model": "claude-sonnet-4-5"}},
                {"id": "node-edge-mx-1", "template_id": "edge_mx_proxy", "title": "Edge MX Proxy", "group": "edge", "x": 220, "y": -50, "config": {"domain": "fablforge.com", "edge_public_ip": "34.10.20.30"}},
                {"id": "node-origin-mta-1", "template_id": "origin_mta", "title": "Origin MTA", "group": "origin", "x": 480, "y": -50, "config": {"origin_vpn_ip": "100.64.0.10", "origin_mta_type": "postfix"}},
            ],
            "edges": [
                {"id": "e1", "from_node": "node-savage-keys-1", "from_port": "key_out", "to_node": "node-claude-1", "to_port": "key_in"},
                {"id": "e2", "from_node": "node-edge-mx-1", "from_port": "tunnel_out", "to_node": "node-origin-mta-1", "to_port": "tunnel_in"},
            ],
        }
        code, saved_canvas = _http_json(f"{base}/api/canvas", method="POST", body={"graph": canvas_graph})
        assert code == 200
        assert len(saved_canvas["graph"]["nodes"]) == 4
        assert any(g["id"] == "fabl-mx-build" and g["owner_id"] == "fabl-forge" for g in saved_canvas["graphs"])

        code, filtered_canvas = _http_json(f"{base}/api/canvas?owner_id=fabl-forge")
        assert code == 200
        fabl_graph_ids = {g["id"] for g in filtered_canvas["graphs"]}
        assert {"fabl-mx-build", "fabl-forge-web-cd"} <= fabl_graph_ids

        from savage_web.workflows import canvas as canvas_mod

        monkeypatch.setattr(canvas_mod.shutil, "which", lambda _name: None)
        code, act_res = _http_json(
            f"{base}/api/canvas/action",
            method="POST",
            body={
                "action": "deploy_cloud_run",
                "node": {
                    "id": "node-cloud-run-test",
                    "template_id": "cloud_run",
                    "title": "Cloud Run · web",
                    "group": "edge",
                    "config": {"project": "fabl-forge", "service": "web", "region": "us-central1", "port": 8080},
                },
            },
        )
        assert code == 200
        assert act_res["requires_host_gcloud"] is True
        assert "commands" in act_res

        code, disc_keys = _http_json(
            f"{base}/api/canvas/discover",
            method="POST",
            body={"node_id": "node-savage-keys-1"},
        )
        assert code == 200
        assert any(k["key"] == "CF_API_TOKEN" and k["present"] for k in disc_keys["keys"])

        code, disc_ai = _http_json(
            f"{base}/api/canvas/discover",
            method="POST",
            body={"node_id": "node-claude-1"},
        )
        assert code == 200
        assert disc_ai["needs_key"] == "ANTHROPIC_API_KEY"

        code, built = _http_json(
            f"{base}/api/canvas/build",
            method="POST",
            body={"sync_registry": True},
        )
        assert code == 200
        assert built["kind"] == "inbound-mx-proxy"
        assert built["plan"]["mx_fqdn"] == "mx.fablforge.com"

        code, created = _http_json(
            f"{base}/api/assets",
            method="POST",
            body={
                "id": "tanukura-site",
                "name": "Tanukura Site",
                "asset_type": "web-site",
                "role": "company-site",
                "repo_url": "https://github.com/savagenights/tanukura-web.git",
                "domain": "tanukura.com",
            },
        )
        assert code == 201
        assert created["id"] == "tanukura-site"
    finally:
        server.shutdown()
        server.server_close()
