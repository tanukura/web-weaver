"""Persistence and query operations for ``registry/assets.json``."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

from .models import (
    AssetRecord,
    AssetRegistry,
    OciEndpointConfig,
    Organization,
    OwnerRecord,
    RegistryValidationError,
    slugify_owner,
)


class RegistryError(RuntimeError):
    """Raised on registry lookup or persistence errors."""


class RegistryStore:
    """File-backed store for Tanukura company repositories and web assets."""

    def __init__(self, registry_path: Path) -> None:
        self.registry_path = Path(registry_path)

    def load(self) -> AssetRegistry:
        """Load and validate the registry JSON file."""
        if not self.registry_path.is_file():
            raise RegistryError(f"Registry file not found: {self.registry_path}")
        try:
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise RegistryError(f"Invalid JSON in registry {self.registry_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise RegistryError(f"Registry root must be a JSON object: {self.registry_path}")
        try:
            return AssetRegistry.from_dict(raw)
        except RegistryValidationError as exc:
            raise RegistryError(f"Registry validation failed: {exc}") from exc

    def save(self, registry: AssetRegistry) -> None:
        """Atomically write the validated registry back to disk."""
        validated = AssetRegistry.from_dict(registry.to_dict())
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(validated.to_dict(), indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.registry_path)

    def list_assets(
        self,
        *,
        asset_type: str | None = None,
        status: str | None = None,
        deployable_only: bool = False,
    ) -> list[AssetRecord]:
        """List registered assets with optional filters."""
        reg = self.load()
        items = list(reg.assets)
        if asset_type:
            items = [a for a in items if a.asset_type == asset_type]
        if status:
            items = [a for a in items if a.status == status]
        if deployable_only:
            items = [a for a in items if a.deployment is not None and a.deployment.enabled]
        return items

    def get_asset(self, asset_id: str) -> AssetRecord:
        """Retrieve a single asset by ``id`` or raise ``RegistryError``."""
        reg = self.load()
        for asset in reg.assets:
            if asset.id == asset_id:
                return asset
        raise RegistryError(f"Asset '{asset_id}' is not registered in {self.registry_path}")

    def register_asset(self, asset: AssetRecord, *, overwrite: bool = False) -> AssetRegistry:
        """Add or update an asset record and persist the registry."""
        reg = self.load()
        existing_idx = next((i for i, a in enumerate(reg.assets) if a.id == asset.id), None)
        if existing_idx is not None and not overwrite:
            raise RegistryError(f"Asset '{asset.id}' already exists (pass overwrite=True to update)")

        assets = list(reg.assets)
        if existing_idx is not None:
            assets[existing_idx] = asset
        else:
            assets.append(asset)
        owners = list(reg.owners)
        owner_id = slugify_owner(asset.owner)
        if not any(o.id == owner_id for o in owners):
            owners.append(OwnerRecord(id=owner_id, name=asset.owner, domain=None))

        updated = AssetRegistry(
            schema_version=reg.schema_version,
            organization=reg.organization,
            assets=tuple(assets),
            owners=tuple(owners),
            oci_endpoint=reg.oci_endpoint,
        )
        self.save(updated)
        return updated

    def register_owner(self, owner: OwnerRecord, *, overwrite: bool = False) -> AssetRegistry:
        """Add or update a client/owner tenant in the registry."""
        reg = self.load()
        owners = list(reg.owners)
        existing_idx = next((i for i, o in enumerate(owners) if o.id == owner.id), None)
        if existing_idx is not None and not overwrite:
            raise RegistryError(f"Owner '{owner.id}' already exists")
        if existing_idx is not None:
            owners[existing_idx] = owner
        else:
            owners.append(owner)
        updated = AssetRegistry(
            schema_version=reg.schema_version,
            organization=reg.organization,
            assets=reg.assets,
            owners=tuple(owners),
            oci_endpoint=reg.oci_endpoint,
        )
        self.save(updated)
        return updated

    def update_oci_endpoint(self, endpoint: OciEndpointConfig) -> AssetRegistry:
        """Persist updated OCI platform endpoint settings."""
        reg = self.load()
        updated = AssetRegistry(
            schema_version=reg.schema_version,
            organization=reg.organization,
            assets=reg.assets,
            owners=reg.owners,
            oci_endpoint=endpoint,
        )
        self.save(updated)
        return updated

    def update_origin_host(self, asset_id: str, origin_host: str) -> AssetRecord:
        """Update the recorded Cloud Run ``origin_host`` for a deployable web asset."""
        asset = self.get_asset(asset_id)
        if not asset.deployment:
            raise RegistryError(f"Asset '{asset_id}' has no deployment configuration")
        new_cr = replace(asset.deployment.cloud_run, origin_host=origin_host)
        new_dep = replace(asset.deployment, cloud_run=new_cr)
        updated_asset = replace(asset, deployment=new_dep)
        self.register_asset(updated_asset, overwrite=True)
        return updated_asset

    @classmethod
    def initialize_default(cls, registry_path: Path, org: Organization | None = None) -> RegistryStore:
        """Create an empty valid registry file if one does not already exist."""
        store = cls(registry_path)
        if not registry_path.is_file():
            default_org = org or Organization(id="tanukura", name="Tanukura", domain="tanukura.com")
            store.save(AssetRegistry(schema_version="1.0", organization=default_org, assets=()))
        return store
