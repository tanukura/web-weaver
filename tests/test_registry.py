"""Tests for Tanukura asset & repository registry."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from savage_web.config import PlatformPaths
from savage_web.registry.models import (
    AssetRecord,
    CloudflareConfig,
    CloudRunConfig,
    DeploymentConfig,
)
from savage_web.registry.store import RegistryError, RegistryStore


def test_seed_registry_loads_required_assets() -> None:
    paths = PlatformPaths.discover()
    store = RegistryStore(paths.registry_file)
    reg = store.load()
    assert reg.organization.name == "Tanukura"
    assert reg.organization.domain == "tanukura.com"

    ids = {a.id: a for a in reg.assets}
    assert "savage-web" in ids
    assert "raccoon" in ids
    assert "fabl-forge-web" in ids
    owner_ids = {o.id: o for o in reg.owners}
    assert "tanukura" in owner_ids
    assert "fabl-forge" in owner_ids
    assert ids["fabl-forge-web"].owner == "FABL FORGE"
    assert ids["savage-web"].owner == "Tanukura"

    assert ids["raccoon"].repo_url == "https://github.com/savagenights/raccoon.git"
    assert ids["raccoon"].deployment is None
    assert ids["fabl-forge-web"].deployment is not None
    assert ids["fabl-forge-web"].deployment.cloudflare.domain == "fablforge.com"


def test_register_and_update_origin_host(tmp_path: Path) -> None:
    reg_file = tmp_path / "assets.json"
    shutil.copyfile(PlatformPaths.discover().registry_file, reg_file)
    store = RegistryStore(reg_file)

    new_site = AssetRecord(
        id="tanukura-web",
        name="Tanukura Site",
        asset_type="web-site",
        role="company-site",
        repo_url="https://github.com/savagenights/tanukura-web.git",
        required_credentials=("CF_API_TOKEN",),
        deployment=DeploymentConfig(
            cloud_run=CloudRunConfig(service="tanukura-web", region="us-central1"),
            cloudflare=CloudflareConfig(
                domain="tanukura.com",
                hosts=("tanukura.com", "www.tanukura.com"),
                worker_name="tanukura-web",
            ),
        ),
    )
    store.register_asset(new_site)
    assert store.get_asset("tanukura-web").name == "Tanukura Site"

    with pytest.raises(RegistryError):
        store.register_asset(new_site, overwrite=False)

    updated = store.update_origin_host("tanukura-web", "tanukura-web-123.us-central1.run.app")
    assert updated.deployment is not None
    assert updated.deployment.cloud_run.origin_host == "tanukura-web-123.us-central1.run.app"
