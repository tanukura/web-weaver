"""CLI smoke tests for savage-web."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from savage_web.cli import main
from savage_web.config import PlatformPaths


def test_cli_init_assets_and_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed = PlatformPaths.discover()
    repo_root = tmp_path / "repo"
    (repo_root / "registry").mkdir(parents=True)
    (repo_root / "schemas").mkdir(parents=True)
    (repo_root / "templates").mkdir(parents=True)
    shutil.copyfile(seed.registry_file, repo_root / "registry" / "assets.json")
    shutil.copyfile(seed.repo_root / "pyproject.toml", repo_root / "pyproject.toml")
    shutil.copyfile(seed.templates_dir / "cloudflare-worker.js", repo_root / "templates" / "cloudflare-worker.js")

    monkeypatch.setenv("SAVAGE_WEB_STATE_DIR", str(tmp_path / "state"))

    rc = main(["--root", str(repo_root), "assets", "list", "--json"])
    assert rc == 0
    assets_out = json.loads(capsys.readouterr().out)
    assert any(a["id"] == "fabl-forge-web" for a in assets_out)
    assert any(a["id"] == "raccoon" for a in assets_out)

    rc = main(["--root", str(repo_root), "pipeline", "plan", "fabl-forge-web", "--json"])
    assert rc == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["asset_id"] == "fabl-forge-web"
    assert plan_out["cloudflare"]["domain"] == "fablforge.com"

    rc = main(["--root", str(repo_root), "status", "--json"])
    assert rc == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["organization"]["domain"] == "tanukura.com"
