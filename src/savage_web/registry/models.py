"""Data models and validation rules for the Tanukura asset & repository registry."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SLUG_RE = re.compile(r"^[a-z0-9-]+$")
VALID_ASSET_TYPES = frozenset(
    {"web-site", "product-platform", "control-plane", "platform-endpoint", "library", "service"}
)
VALID_STATUSES = frozenset({"active", "registered", "planned", "archived"})
VALID_SSL_MODES = frozenset({"flexible", "full", "strict"})
VALID_OCI_TUNNEL_MODES = frozenset({"wireguard", "ssh-reverse"})


class RegistryValidationError(ValueError):
    """Raised when an asset registry payload fails schema validation."""


def _require_non_empty(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegistryValidationError(f"Field '{field_name}' must be a non-empty string")
    return value.strip()


def _require_slug(value: Any, field_name: str) -> str:
    text = _require_non_empty(value, field_name)
    if not SLUG_RE.match(text):
        raise RegistryValidationError(
            f"Field '{field_name}' must match ^[a-z0-9-]+$ (got {text!r})"
        )
    return text


def slugify_owner(name: str) -> str:
    """Derive a clean lowercase slug from an owner/client display name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "default"


@dataclass(frozen=True)
class Organization:
    """Top-level company/house metadata."""

    id: str
    name: str
    domain: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Organization:
        return cls(
            id=_require_slug(raw.get("id"), "organization.id"),
            name=_require_non_empty(raw.get("name"), "organization.name"),
            domain=_require_non_empty(raw.get("domain"), "organization.domain"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "domain": self.domain}


@dataclass(frozen=True)
class OwnerRecord:
    """Client / business tenant owning one or more assets."""

    id: str
    name: str
    domain: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> OwnerRecord:
        domain = raw.get("domain")
        return cls(
            id=_require_slug(raw.get("id"), "owner.id"),
            name=_require_non_empty(raw.get("name"), "owner.name"),
            domain=str(domain).strip() or None if domain is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "domain": self.domain}


@dataclass(frozen=True)
class CloudRunConfig:
    """Google Cloud Run deployment target for a web asset."""

    service: str
    region: str = "us-central1"
    port: int = 8080
    allow_unauthenticated: bool = True
    project: str | None = None
    source_dir: str = "."
    artifact_registry_repo: str | None = None
    origin_host: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CloudRunConfig:
        port = raw.get("port", 8080)
        if not isinstance(port, int) or not (1 <= port <= 65535):
            raise RegistryValidationError(f"Invalid cloud_run.port: {port!r}")
        return cls(
            project=raw.get("project") or None,
            service=_require_non_empty(raw.get("service"), "cloud_run.service"),
            region=_require_non_empty(raw.get("region", "us-central1"), "cloud_run.region"),
            port=port,
            allow_unauthenticated=bool(raw.get("allow_unauthenticated", True)),
            source_dir=_require_non_empty(raw.get("source_dir", "."), "cloud_run.source_dir"),
            artifact_registry_repo=raw.get("artifact_registry_repo") or None,
            origin_host=raw.get("origin_host") or None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "service": self.service,
            "region": self.region,
            "port": self.port,
            "allow_unauthenticated": self.allow_unauthenticated,
            "source_dir": self.source_dir,
            "artifact_registry_repo": self.artifact_registry_repo,
            "origin_host": self.origin_host,
        }


@dataclass(frozen=True)
class CloudflareConfig:
    """Cloudflare edge Worker + DNS configuration for a web asset."""

    domain: str
    hosts: tuple[str, ...]
    worker_name: str
    worker_script: str | None = None
    compatibility_date: str = "2024-09-23"
    always_use_https: bool = True
    ssl_mode: str = "strict"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CloudflareConfig:
        hosts_raw = raw.get("hosts")
        if not isinstance(hosts_raw, list) or not hosts_raw:
            raise RegistryValidationError("cloudflare.hosts must be a non-empty list")
        hosts = tuple(_require_non_empty(h, "cloudflare.hosts[]") for h in hosts_raw)
        ssl_mode = _require_non_empty(raw.get("ssl_mode", "strict"), "cloudflare.ssl_mode")
        if ssl_mode not in VALID_SSL_MODES:
            raise RegistryValidationError(f"Invalid cloudflare.ssl_mode: {ssl_mode!r}")
        return cls(
            domain=_require_non_empty(raw.get("domain"), "cloudflare.domain"),
            hosts=hosts,
            worker_name=_require_non_empty(raw.get("worker_name"), "cloudflare.worker_name"),
            worker_script=raw.get("worker_script") or None,
            compatibility_date=_require_non_empty(
                raw.get("compatibility_date", "2024-09-23"), "cloudflare.compatibility_date"
            ),
            always_use_https=bool(raw.get("always_use_https", True)),
            ssl_mode=ssl_mode,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "hosts": list(self.hosts),
            "worker_name": self.worker_name,
            "worker_script": self.worker_script,
            "compatibility_date": self.compatibility_date,
            "always_use_https": self.always_use_https,
            "ssl_mode": self.ssl_mode,
        }


@dataclass(frozen=True)
class DeploymentConfig:
    """Combined Git -> Cloud Run -> Cloudflare deployment spec."""

    cloud_run: CloudRunConfig
    cloudflare: CloudflareConfig
    provider: str = "cloudrun-cloudflare"
    enabled: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DeploymentConfig:
        provider = _require_non_empty(raw.get("provider", "cloudrun-cloudflare"), "deployment.provider")
        if provider != "cloudrun-cloudflare":
            raise RegistryValidationError(f"Unsupported deployment provider: {provider!r}")
        cr_raw = raw.get("cloud_run")
        cf_raw = raw.get("cloudflare")
        if not isinstance(cr_raw, dict) or not isinstance(cf_raw, dict):
            raise RegistryValidationError("deployment must include 'cloud_run' and 'cloudflare' objects")
        return cls(
            provider=provider,
            enabled=bool(raw.get("enabled", True)),
            cloud_run=CloudRunConfig.from_dict(cr_raw),
            cloudflare=CloudflareConfig.from_dict(cf_raw),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "enabled": self.enabled,
            "cloud_run": self.cloud_run.to_dict(),
            "cloudflare": self.cloudflare.to_dict(),
        }


@dataclass(frozen=True)
class OciEndpointConfig:
    """Oracle Cloud Infrastructure Always Free ingress & tunnel relay settings."""

    enabled: bool = False
    region: str | None = "us-ashburn-1"
    shape: str | None = "VM.Standard.A1.Flex"
    tunnel_mode: str = "wireguard"
    public_ipv4: str | None = None
    ingress_ports: tuple[int, ...] = (80, 443, 51820)
    config_profile: str = "DEFAULT"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> OciEndpointConfig:
        tunnel_mode = _require_non_empty(raw.get("tunnel_mode", "wireguard"), "oci.tunnel_mode")
        if tunnel_mode not in VALID_OCI_TUNNEL_MODES:
            raise RegistryValidationError(f"Invalid oci.tunnel_mode: {tunnel_mode!r}")
        ports_raw = raw.get("ingress_ports")
        ports = (
            tuple(int(p) for p in ports_raw if isinstance(p, int) or str(p).isdigit())
            if isinstance(ports_raw, list)
            else (80, 443, 51820)
        )
        return cls(
            enabled=bool(raw.get("enabled", False)),
            region=str(raw.get("region") or "").strip() or None,
            shape=str(raw.get("shape") or "").strip() or None,
            tunnel_mode=tunnel_mode,
            public_ipv4=str(raw.get("public_ipv4") or "").strip() or None,
            ingress_ports=ports,
            config_profile=_require_non_empty(raw.get("config_profile", "DEFAULT"), "oci.config_profile"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "region": self.region,
            "shape": self.shape,
            "tunnel_mode": self.tunnel_mode,
            "public_ipv4": self.public_ipv4,
            "ingress_ports": list(self.ingress_ports),
            "config_profile": self.config_profile,
        }


@dataclass(frozen=True)
class AssetRecord:
    """Registered company repository, product, platform endpoint, or web site."""

    id: str
    name: str
    asset_type: str
    role: str
    repo_url: str
    default_branch: str = "main"
    local_path: str | None = None
    owner: str = "Tanukura"
    status: str = "registered"
    description: str = ""
    required_credentials: tuple[str, ...] = ()
    deployment: DeploymentConfig | None = None
    oci: OciEndpointConfig | None = None
    integration: dict[str, Any] | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AssetRecord:
        asset_type = _require_non_empty(raw.get("asset_type"), "asset.asset_type")
        if asset_type not in VALID_ASSET_TYPES:
            raise RegistryValidationError(
                f"Invalid asset_type {asset_type!r}; expected one of {sorted(VALID_ASSET_TYPES)}"
            )
        status = _require_non_empty(raw.get("status", "registered"), "asset.status")
        if status not in VALID_STATUSES:
            raise RegistryValidationError(
                f"Invalid status {status!r}; expected one of {sorted(VALID_STATUSES)}"
            )
        dep_raw = raw.get("deployment")
        deployment = DeploymentConfig.from_dict(dep_raw) if isinstance(dep_raw, dict) else None
        oci_raw = raw.get("oci")
        oci = OciEndpointConfig.from_dict(oci_raw) if isinstance(oci_raw, dict) else None
        req_creds = tuple(str(k).strip() for k in raw.get("required_credentials", []) if str(k).strip())
        tags = tuple(str(t).strip() for t in raw.get("tags", []) if str(t).strip())
        integration = raw.get("integration")
        if integration is not None and not isinstance(integration, dict):
            raise RegistryValidationError("asset.integration must be an object or null")

        return cls(
            id=_require_slug(raw.get("id"), "asset.id"),
            name=_require_non_empty(raw.get("name"), "asset.name"),
            asset_type=asset_type,
            role=_require_non_empty(raw.get("role"), "asset.role"),
            repo_url=_require_non_empty(raw.get("repo_url"), "asset.repo_url"),
            default_branch=_require_non_empty(raw.get("default_branch", "main"), "asset.default_branch"),
            local_path=raw.get("local_path") or None,
            owner=_require_non_empty(raw.get("owner", "Tanukura"), "asset.owner"),
            status=status,
            description=str(raw.get("description") or "").strip(),
            required_credentials=req_creds,
            deployment=deployment,
            oci=oci,
            integration=dict(integration) if integration is not None else None,
            tags=tags,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "asset_type": self.asset_type,
            "role": self.role,
            "repo_url": self.repo_url,
            "default_branch": self.default_branch,
            "local_path": self.local_path,
            "owner": self.owner,
            "status": self.status,
            "description": self.description,
            "required_credentials": list(self.required_credentials),
            "deployment": self.deployment.to_dict() if self.deployment else None,
            "oci": self.oci.to_dict() if self.oci else None,
            "integration": self.integration,
            "tags": list(self.tags),
        }


@dataclass(frozen=True)
class AssetRegistry:
    """Root asset registry document."""

    schema_version: str
    organization: Organization
    assets: tuple[AssetRecord, ...]
    owners: tuple[OwnerRecord, ...] = ()
    oci_endpoint: OciEndpointConfig | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AssetRegistry:
        version = _require_non_empty(raw.get("schema_version"), "schema_version")
        if version != "1.0":
            raise RegistryValidationError(f"Unsupported schema_version: {version!r}")
        org_raw = raw.get("organization")
        if not isinstance(org_raw, dict):
            raise RegistryValidationError("Missing 'organization' object")
        org = Organization.from_dict(org_raw)
        assets_raw = raw.get("assets")
        if not isinstance(assets_raw, list):
            raise RegistryValidationError("'assets' must be a list")

        assets: list[AssetRecord] = []
        seen_ids: set[str] = set()
        for entry in assets_raw:
            if not isinstance(entry, dict):
                raise RegistryValidationError("Each asset entry must be an object")
            record = AssetRecord.from_dict(entry)
            if record.id in seen_ids:
                raise RegistryValidationError(f"Duplicate asset id: {record.id!r}")
            seen_ids.add(record.id)
            assets.append(record)

        owners_raw = raw.get("owners")
        owners: list[OwnerRecord] = []
        seen_owners: set[str] = set()
        if isinstance(owners_raw, list):
            for o_entry in owners_raw:
                if not isinstance(o_entry, dict):
                    raise RegistryValidationError("Each owner entry must be an object")
                owner = OwnerRecord.from_dict(o_entry)
                if owner.id not in seen_owners:
                    seen_owners.add(owner.id)
                    owners.append(owner)

        if org.id not in seen_owners:
            seen_owners.add(org.id)
            owners.insert(0, OwnerRecord(id=org.id, name=org.name, domain=org.domain))

        for asset in assets:
            oid = slugify_owner(asset.owner)
            if oid not in seen_owners:
                seen_owners.add(oid)
                owners.append(OwnerRecord(id=oid, name=asset.owner, domain=None))

        endpoints_raw = raw.get("platform_endpoints")
        oci_endpoint: OciEndpointConfig | None = None
        if isinstance(endpoints_raw, dict) and isinstance(endpoints_raw.get("oci"), dict):
            oci_endpoint = OciEndpointConfig.from_dict(endpoints_raw["oci"])

        return cls(
            schema_version=version,
            organization=org,
            assets=tuple(assets),
            owners=tuple(owners),
            oci_endpoint=oci_endpoint,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "organization": self.organization.to_dict(),
            "owners": [o.to_dict() for o in self.owners],
            "assets": [a.to_dict() for a in self.assets],
        }
        if self.oci_endpoint is not None:
            payload["platform_endpoints"] = {"oci": self.oci_endpoint.to_dict()}
        return payload
