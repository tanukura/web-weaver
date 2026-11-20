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
        assert "gcloud" in status["tools_detail"]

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

        code, tool_info = _http_json(f"{base}/api/tools/gcloud")
        assert code == 200
        assert tool_info["fix_key"] == "GOOGLE_API_KEY"

        code, dry = _http_json(
            f"{base}/api/assets/fabl-forge-web/deploy",
            method="POST",
            body={"dry_run": True},
        )
        assert code == 200
        assert dry["dry_run"] is True
        assert dry["asset_id"] == "fabl-forge-web"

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
