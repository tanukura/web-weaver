"""Workflow catalog, node-grouping conventions, and run-history persistence."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class WorkflowError(RuntimeError):
    """Raised when workflow validation or execution fails."""


NODE_GROUP_CONVENTIONS: dict[str, dict[str, Any]] = {
    "edge": {
        "label": "Edge Ingress Nodes",
        "description": "Public IPv4 VMs & reverse/stream proxies (e.g. GCP Always Free e2-micro in us-west1/us-central1/us-east1).",
        "default_provider": "gcp_free_tier",
        "default_roles": ["mx-proxy", "web-proxy"],
        "conventions": [
            "Zero mail storage on edge; Layer-4 TCP stream passthrough only.",
            "GCP Always Free: e2-micro + pd-standard <= 30GB + STANDARD network tier.",
            "Cloudflare DNS A record for TCP:25 MUST keep proxy disabled (Grey Cloud).",
        ],
    },
    "origin": {
        "label": "Origin Service Nodes",
        "description": "Origin mail servers (Postfix/Stalwart) or app hosts behind NAT/CGNAT receiving overlay traffic.",
        "default_provider": "on_prem",
        "default_roles": ["origin-mta", "web-origin", "app-host"],
        "conventions": [
            "TLS (STARTTLS) terminates on origin MTA so certificates remain origin-managed.",
            "Bind MTA to 0.0.0.0:25 or overlay IP; trust overlay CIDR (100.64.0.0/10) for PROXY protocol.",
        ],
    },
    "mesh": {
        "label": "Mesh Overlay Nodes",
        "description": "Encrypted Tailscale or WireGuard overlay gateways linking Edge ingress to Origin hosts.",
        "default_provider": "on_prem",
        "default_roles": ["mesh-relay", "subnet-router"],
        "conventions": [
            "Tailscale overlay range 100.64.0.0/10; restrict origin firewall to overlay interface.",
        ],
    },
    "platform": {
        "label": "Cloud Platform Targets",
        "description": "Serverless or managed hosting endpoints (Google Cloud Run, Cloudflare Workers).",
        "default_provider": "cloudflare",
        "default_roles": ["cloud-run-service", "cloudflare-worker"],
        "conventions": [
            "Front Cloud Run *.run.app origins with Cloudflare Worker Host rewriting & Strict SSL.",
        ],
    },
}


@dataclass(frozen=True)
class WorkflowParam:
    """Typed workflow input parameter matching agent-skill conventions."""

    name: str
    param_type: str
    label: str
    description: str
    required: bool = False
    default: Any = None
    enum: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "type": self.param_type,
            "label": self.label,
            "description": self.description,
            "required": self.required,
            "default": self.default,
        }
        if self.enum:
            payload["enum"] = list(self.enum)
        return payload


@dataclass(frozen=True)
class WorkflowDefinition:
    """Metadata and node-topology contract for a managed savage-web workflow."""

    id: str
    name: str
    version: str
    category: str
    description: str
    providers: tuple[str, ...]
    node_roles: tuple[str, ...]
    phases: tuple[str, ...]
    parameters: tuple[WorkflowParam, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "category": self.category,
            "description": self.description,
            "providers": list(self.providers),
            "node_roles": list(self.node_roles),
            "phases": list(self.phases),
            "parameters": [p.to_dict() for p in self.parameters],
        }


WORKFLOW_CATALOG: tuple[WorkflowDefinition, ...] = (
    WorkflowDefinition(
        id="provision-inbound-mx-proxy",
        name="Inbound MX Edge Proxy (TCP:25 -> Mesh -> Origin MTA)",
        version="1.0.0",
        category="mail-routing",
        description=(
            "Provision a zero-storage Nginx stream TCP:25 proxy on a cloud edge node, "
            "tunnel over Tailscale/WireGuard to an origin MTA behind NAT/CGNAT, preserve sender IP via HAProxy PROXY protocol, "
            "and align unproxied Cloudflare A + MX DNS records."
        ),
        providers=("Google Cloud", "Cloudflare"),
        node_roles=("edge:mx-proxy", "origin:origin-mta"),
        phases=(
            "Pre-Flight & Free-Tier Guardrails",
            "Phase 1: Edge Compute VM & TCP:25 Firewall",
            "Phase 2: Overlay Mesh Tunnel (Tailscale / WireGuard)",
            "Phase 3: Edge Nginx Layer-4 Stream Proxy",
            "Phase 4: Origin MTA Upstream PROXY Protocol",
            "Phase 5: Cloudflare DNS (Grey-Cloud A + MX)",
            "Phase 6: End-to-End Verification & Rollback Snapshot",
        ),
        parameters=(
            WorkflowParam(
                name="domain_name",
                param_type="string",
                label="Root Domain",
                description="Target root domain receiving email (e.g., fablforge.com).",
                required=True,
            ),
            WorkflowParam(
                name="mx_subdomain",
                param_type="string",
                label="MX Subdomain",
                description="Subdomain label for the MX A-record (e.g., mx -> mx.fablforge.com).",
                default="mx",
            ),
            WorkflowParam(
                name="edge_provider",
                param_type="string",
                label="Edge Provider",
                description="Cloud provider profile for the edge ingress VM.",
                default="gcp_free_tier",
                enum=("gcp_free_tier", "generic_vps"),
            ),
            WorkflowParam(
                name="edge_region",
                param_type="string",
                label="Edge Region",
                description="Cloud region (us-west1, us-central1, or us-east1 for GCP Always Free).",
                default="us-central1",
            ),
            WorkflowParam(
                name="vpn_provider",
                param_type="string",
                label="Mesh VPN",
                description="Overlay mesh network used to traverse origin NAT/CGNAT.",
                default="tailscale",
                enum=("tailscale", "wireguard"),
            ),
            WorkflowParam(
                name="origin_vpn_ip",
                param_type="string",
                label="Origin Overlay IP",
                description="Private overlay IPv4 address of the origin mail host (e.g., 100.64.0.10).",
                required=True,
            ),
            WorkflowParam(
                name="origin_mta_type",
                param_type="string",
                label="Origin MTA",
                description="Origin mail server software; determines HAProxy PROXY protocol handling.",
                default="postfix",
                enum=("postfix", "stalwart", "generic_no_proxy_protocol"),
            ),
            WorkflowParam(
                name="enable_proxy_protocol",
                param_type="boolean",
                label="Enable PROXY Protocol v1",
                description="Preserve external sender IP via HAProxy PROXY protocol v1.",
                default=True,
            ),
            WorkflowParam(
                name="edge_public_ip",
                param_type="string",
                label="Edge Public IPv4 (optional)",
                description="Allocated static external IPv4 of the Edge VM (required for live DNS upsert).",
                default="",
            ),
        ),
    ),
    WorkflowDefinition(
        id="deploy-cloudrun-cloudflare",
        name="Web Edge Pipeline (Git -> Cloud Run -> Cloudflare Worker)",
        version="1.0.0",
        category="web-edge",
        description=(
            "Sync a registered web repository, build & deploy to Google Cloud Run, "
            "and align Cloudflare Worker routes, proxied AAAA DNS, and Strict SSL."
        ),
        providers=("GitHub", "Google Cloud", "Cloudflare"),
        node_roles=("platform:cloud-run-service", "platform:cloudflare-worker"),
        phases=(
            "Git Sync & Branch Inspection",
            "Google Cloud Run Deploy & Origin Resolution",
            "Cloudflare Worker Upload & Route Binding",
            "Proxied DNS & Strict HTTPS Alignment",
        ),
        parameters=(
            WorkflowParam(
                name="asset_id",
                param_type="string",
                label="Registered Web Asset",
                description="Asset ID with Cloud Run + Cloudflare deployment configuration.",
                required=True,
            ),
        ),
    ),
)


def list_workflows() -> list[dict[str, Any]]:
    """Return all workflow specifications as serializable dicts."""
    return [wf.to_dict() for wf in WORKFLOW_CATALOG]


def get_workflow(workflow_id: str) -> WorkflowDefinition:
    """Look up a workflow definition by ID."""
    for wf in WORKFLOW_CATALOG:
        if wf.id == workflow_id:
            return wf
    raise WorkflowError(f"Unknown workflow: {workflow_id!r}")


def record_workflow_run(log_file: Path, summary: dict[str, Any]) -> dict[str, Any]:
    """Append a non-secret workflow execution entry to ``workflow_runs.jsonl``."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        **summary,
    }
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return entry


def read_workflow_runs(log_file: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Read recent workflow run records from local state."""
    if not log_file.is_file():
        return []
    lines = [line.strip() for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    out: list[dict[str, Any]] = []
    for raw in lines[-limit:]:
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))
