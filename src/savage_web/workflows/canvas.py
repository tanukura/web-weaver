"""Interactive Node-Graph Canvas palette, smart-connector menu, persistence, and live discovery."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..config import find_repo_root
from ..credentials.store import KeyringVault
from ..pipeline.cloud_run import CloudRunError, build_cloud_run_plan, run_cloud_run_deploy
from ..pipeline.cloudflare import (
    CloudflareClient,
    CloudflareError,
    build_cloudflare_plan,
    resolve_worker_script_path,
)
from ..pipeline.git_sync import inspect_git_repo
from ..providers import AI_CREDENTIALS, PROVIDER_CREDENTIALS
from ..registry.models import (
    GCP_FREE_TIER_REGIONS,
    CloudflareConfig,
    CloudRunConfig,
    NodeRecord,
    NodeVpnConfig,
)
from ..registry.store import RegistryStore
from .inbound_mx_proxy import InboundMxProxyRequest, build_inbound_mx_plan

GITHUB_SLUG_RE = re.compile(r"(?:github\.com[:/]|^)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")

NODE_PALETTE_GROUPS: tuple[dict[str, Any], ...] = (
    {
        "id": "vault",
        "label": "Vault & Smart Extensions",
        "description": "Drag savage-keys onto the canvas and pull a wire to any provider or empty space.",
        "items": [
            {
                "template_id": "savage-keys",
                "title": "savage-keys",
                "subtitle": "AEAD Vault & Key Injector",
                "group": "vault",
                "badge": "KEYS",
                "inputs": [],
                "outputs": ["key_out"],
                "smart_connector": True,
                "default_config": {"scope_type": "global", "owner": "Tanukura"},
            },
        ],
    },
    {
        "id": "platform",
        "label": "Cloud & Git Providers",
        "description": "Cloudflare DNS/Workers, Google Cloud Run/VMs, and GitHub repositories.",
        "items": [
            {
                "template_id": "cloudflare",
                "title": "Cloudflare",
                "subtitle": "DNS Zones, Workers & Grey-Cloud MX",
                "group": "platform",
                "badge": "CF",
                "key_name": "CF_API_TOKEN",
                "inputs": ["key_in", "origin_in"],
                "outputs": ["dns_out"],
                "default_config": {"domain": "", "mx_subdomain": "mx", "ssl_mode": "strict"},
            },
            {
                "template_id": "google_cloud",
                "title": "Google Cloud",
                "subtitle": "Cloud Run & Always Free e2-micro",
                "group": "platform",
                "badge": "GCP",
                "key_name": "GOOGLE_API_KEY",
                "inputs": ["key_in", "repo_in"],
                "outputs": ["compute_out"],
                "default_config": {"region": "us-central1", "project": "", "machine_type": "e2-micro"},
            },
            {
                "template_id": "github",
                "title": "GitHub",
                "subtitle": "Git Repositories & Branches",
                "group": "platform",
                "badge": "GIT",
                "key_name": "GITHUB_TOKEN",
                "inputs": ["key_in"],
                "outputs": ["repo_out"],
                "default_config": {"repo": "fablforge/fabl-forge-web", "branch": "main", "local_path": ""},
            },
            {
                "template_id": "cloud_build",
                "title": "Cloud Build Trigger",
                "subtitle": "GitHub Push -> Docker Build -> Deploy",
                "group": "platform",
                "badge": "CD",
                "inputs": ["repo_in", "key_in"],
                "outputs": ["image_out"],
                "default_config": {
                    "project": "fabl-forge",
                    "region": "us-central1",
                    "trigger_id": "",
                    "trigger_name": "",
                    "branch": "main",
                    "service_name": "web",
                    "dockerfile": "Dockerfile",
                },
            },
            {
                "template_id": "artifact_registry",
                "title": "Artifact Registry",
                "subtitle": "GCP Docker Image Repository",
                "group": "platform",
                "badge": "AR",
                "inputs": ["image_in"],
                "outputs": ["image_out"],
                "default_config": {
                    "project": "fabl-forge",
                    "region": "us-central1",
                    "repository": "cloud-run-source-deploy",
                    "image_path": "fablforge-fabl-forge-web/web",
                },
            },
        ],
    },
    {
        "id": "ai",
        "label": "AI API Endpoints",
        "description": "Wire savage-keys to Claude, ChatGPT, xAI, or local inference endpoints.",
        "items": [
            {
                "template_id": "claude",
                "title": "Anthropic (Claude)",
                "subtitle": "Claude Messages API",
                "group": "ai",
                "badge": "AI",
                "key_name": "ANTHROPIC_API_KEY",
                "inputs": ["key_in"],
                "outputs": ["ai_out"],
                "default_config": {"model": "claude-sonnet-4-5", "endpoint": "https://api.anthropic.com/v1"},
            },
            {
                "template_id": "chatgpt",
                "title": "OpenAI (ChatGPT)",
                "subtitle": "OpenAI Responses / Chat API",
                "group": "ai",
                "badge": "AI",
                "key_name": "OPENAI_API_KEY",
                "inputs": ["key_in"],
                "outputs": ["ai_out"],
                "default_config": {"model": "gpt-4.1", "endpoint": "https://api.openai.com/v1"},
            },
            {
                "template_id": "xai",
                "title": "xAI (Grok)",
                "subtitle": "xAI Grok API",
                "group": "ai",
                "badge": "AI",
                "key_name": "XAI_API_KEY",
                "inputs": ["key_in"],
                "outputs": ["ai_out"],
                "default_config": {"model": "grok-3", "endpoint": "https://api.x.ai/v1"},
            },
            {
                "template_id": "local_llm",
                "title": "Local LLM",
                "subtitle": "Ollama / vLLM / LM Studio",
                "group": "ai",
                "badge": "LOC",
                "key_name": "LOCAL_LLM_API_KEY",
                "inputs": ["key_in"],
                "outputs": ["ai_out"],
                "default_config": {"model": "qwen2.5:14b", "endpoint": "http://127.0.0.1:11434/v1"},
            },
        ],
    },
    {
        "id": "edge",
        "label": "Edge Ingress Nodes",
        "description": "Public IPv4 VMs & Layer-4 TCP passthrough proxies.",
        "items": [
            {
                "template_id": "edge_mx_proxy",
                "title": "Edge MX Proxy",
                "subtitle": "Nginx Stream TCP:25 (No Spool)",
                "group": "edge",
                "badge": "MX",
                "inputs": ["cloud_in", "dns_in"],
                "outputs": ["tunnel_out"],
                "default_config": {
                    "domain": "fablforge.com",
                    "mx_subdomain": "mx",
                    "edge_provider": "gcp_free_tier",
                    "edge_region": "us-central1",
                    "edge_public_ip": "",
                    "proxy_protocol": True,
                },
            },
            {
                "template_id": "cloud_run",
                "title": "Cloud Run Service",
                "subtitle": "Managed HTTPS Container Origin",
                "group": "edge",
                "badge": "RUN",
                "inputs": ["cloud_in", "image_in", "repo_in"],
                "outputs": ["origin_out"],
                "default_config": {
                    "project": "fabl-forge",
                    "service": "web",
                    "region": "us-central1",
                    "port": 8080,
                    "origin_host": "web-240276940413.us-central1.run.app",
                },
            },
            {
                "template_id": "cloudflare_worker",
                "title": "Cloudflare Worker",
                "subtitle": "Host-Rewrite Proxy + Proxied DNS",
                "group": "edge",
                "badge": "WRK",
                "key_name": "CF_API_TOKEN",
                "inputs": ["origin_in", "dns_in", "key_in"],
                "outputs": ["edge_out"],
                "default_config": {
                    "domain": "fablforge.com",
                    "hosts": "fablforge.com, www.fablforge.com",
                    "worker_name": "fablforge-web",
                    "origin_host": "web-240276940413.us-central1.run.app",
                    "ssl_mode": "strict",
                },
            },
        ],
    },
    {
        "id": "origin",
        "label": "Mesh & Origin Targets",
        "description": "Encrypted overlay tunnels and origin mail / app servers behind NAT.",
        "items": [
            {
                "template_id": "overlay_mesh",
                "title": "Overlay Mesh",
                "subtitle": "Tailscale (100.64/10) / WireGuard",
                "group": "mesh",
                "badge": "VPN",
                "inputs": ["tunnel_in"],
                "outputs": ["origin_out"],
                "default_config": {"vpn_provider": "tailscale", "subnet": "100.64.0.0/10"},
            },
            {
                "template_id": "origin_mta",
                "title": "Origin MTA",
                "subtitle": "Postfix / Stalwart / Generic :25",
                "group": "origin",
                "badge": "MTA",
                "inputs": ["tunnel_in"],
                "outputs": [],
                "default_config": {
                    "origin_vpn_ip": "100.64.0.10",
                    "origin_mta_type": "postfix",
                    "enable_proxy_protocol": True,
                },
            },
        ],
    },
)

PALETTE_BY_TEMPLATE: dict[str, dict[str, Any]] = {
    item["template_id"]: item
    for grp in NODE_PALETTE_GROUPS
    for item in grp["items"]
}

SMART_CONNECT_MENU: list[dict[str, Any]] = [
    {
        "id": "cloud_provider",
        "label": "Cloud Provider",
        "description": "Connect vault credentials to DNS, Cloud Run, VMs, or Git",
        "options": [
            {"template_id": "github", "label": "Git (GitHub)", "key_name": "GITHUB_TOKEN"},
            {"template_id": "cloudflare", "label": "Cloudflare", "key_name": "CF_API_TOKEN"},
            {"template_id": "google_cloud", "label": "Google Cloud", "key_name": "GOOGLE_API_KEY"},
        ],
    },
    {
        "id": "ai_api",
        "label": "AI API",
        "description": "Bind AI API keys with governance policies",
        "options": [
            {"template_id": "claude", "label": "Claude (Anthropic)", "key_name": "ANTHROPIC_API_KEY"},
            {"template_id": "chatgpt", "label": "ChatGPT (OpenAI)", "key_name": "OPENAI_API_KEY"},
            {"template_id": "xai", "label": "xAI (Grok)", "key_name": "XAI_API_KEY"},
            {"template_id": "local_llm", "label": "Local (Ollama / vLLM)", "key_name": "LOCAL_LLM_API_KEY"},
        ],
    },
    {
        "id": "infra_routing",
        "label": "Edge, CD & Mail Routing",
        "description": "Build Cloud Run CD pipelines, Cloudflare Workers, or inbound MX proxy topologies",
        "options": [
            {"template_id": "cloud_build", "label": "Cloud Build Trigger (CD)"},
            {"template_id": "artifact_registry", "label": "Artifact Registry (Docker)"},
            {"template_id": "cloud_run", "label": "Google Cloud Run"},
            {"template_id": "cloudflare_worker", "label": "Cloudflare Worker"},
            {"template_id": "edge_mx_proxy", "label": "Edge MX Proxy (TCP:25)"},
            {"template_id": "overlay_mesh", "label": "Overlay Mesh (Tailscale / WG)"},
            {"template_id": "origin_mta", "label": "Origin MTA (Postfix / Stalwart)"},
        ],
    },
]


def default_canvas_graph(
    *,
    graph_id: str = "default-build",
    name: str = "Tanukura Core Stack",
    owner_id: str = "tanukura",
) -> dict[str, Any]:
    """Return an empty starter canvas centered on (0, 0)."""
    return {
        "schema_version": "1.0",
        "id": graph_id,
        "name": name,
        "owner_id": owner_id,
        "updated_at": datetime.now(UTC).isoformat(),
        "nodes": [],
        "edges": [],
    }


def fabl_forge_web_cd_graph() -> dict[str, Any]:
    """Reverse-engineered FABL FORGE Web CD pipeline: GitHub -> Cloud Build -> AR -> Cloud Run -> Cloudflare Worker."""
    return {
        "schema_version": "1.0",
        "id": "fabl-forge-web-cd",
        "name": "FABL FORGE Web CD",
        "owner_id": "fabl-forge",
        "updated_at": datetime.now(UTC).isoformat(),
        "nodes": [
            {
                "id": "node-savage-keys-1",
                "template_id": "savage-keys",
                "title": "savage-keys",
                "group": "vault",
                "x": -520,
                "y": 140,
                "config": {"scope_type": "owner", "owner": "fabl-forge"},
            },
            {
                "id": "node-github-1",
                "template_id": "github",
                "title": "GitHub · fabl-forge-web",
                "group": "platform",
                "x": -250,
                "y": 270,
                "config": {
                    "repo": "fablforge/fabl-forge-web",
                    "branch": "main",
                    "local_path": "F:/FABL_FORGE/fabl-forge-web",
                },
            },
            {
                "id": "node-google-cloud-1",
                "template_id": "google_cloud",
                "title": "Google Cloud · fabl-forge",
                "group": "platform",
                "x": -250,
                "y": 60,
                "config": {"region": "us-central1", "project": "fabl-forge", "machine_type": "cloud-run"},
            },
            {
                "id": "node-cloudflare-1",
                "template_id": "cloudflare",
                "title": "Cloudflare · fablforge.com",
                "group": "platform",
                "x": -250,
                "y": -150,
                "config": {"domain": "fablforge.com", "mx_subdomain": "mx", "ssl_mode": "strict"},
            },
            {
                "id": "node-cloud-build-1",
                "template_id": "cloud_build",
                "title": "Cloud Build Trigger",
                "group": "platform",
                "x": 30,
                "y": 270,
                "config": {
                    "project": "fabl-forge",
                    "region": "us-central1",
                    "trigger_id": "bb75824e-4821-4b18-b234-b0b65f00784f",
                    "trigger_name": "cloudrun-web-us-central1-fablforge-fabl-forge-web-mook",
                    "branch": "main",
                    "service_name": "web",
                    "dockerfile": "Dockerfile",
                },
            },
            {
                "id": "node-artifact-registry-1",
                "template_id": "artifact_registry",
                "title": "Artifact Registry",
                "group": "platform",
                "x": 310,
                "y": 270,
                "config": {
                    "project": "fabl-forge",
                    "region": "us-central1",
                    "repository": "cloud-run-source-deploy",
                    "image_path": "fablforge-fabl-forge-web/web",
                },
            },
            {
                "id": "node-cloud-run-1",
                "template_id": "cloud_run",
                "title": "Cloud Run · web",
                "group": "edge",
                "x": 310,
                "y": 40,
                "config": {
                    "project": "fabl-forge",
                    "service": "web",
                    "region": "us-central1",
                    "port": 8080,
                    "origin_host": "web-240276940413.us-central1.run.app",
                },
            },
            {
                "id": "node-cloudflare-worker-1",
                "template_id": "cloudflare_worker",
                "title": "Cloudflare Worker · fablforge-web",
                "group": "edge",
                "x": 590,
                "y": -40,
                "config": {
                    "domain": "fablforge.com",
                    "hosts": "fablforge.com, www.fablforge.com",
                    "worker_name": "fablforge-web",
                    "origin_host": "web-240276940413.us-central1.run.app",
                    "ssl_mode": "strict",
                },
            },
        ],
        "edges": [
            {"id": "k-gh", "from_node": "node-savage-keys-1", "from_port": "key_out", "to_node": "node-github-1", "to_port": "key_in", "relation": "provides"},
            {"id": "k-gcp", "from_node": "node-savage-keys-1", "from_port": "key_out", "to_node": "node-google-cloud-1", "to_port": "key_in", "relation": "provides"},
            {"id": "k-cf", "from_node": "node-savage-keys-1", "from_port": "key_out", "to_node": "node-cloudflare-1", "to_port": "key_in", "relation": "provides"},
            {"id": "gh-cb", "from_node": "node-github-1", "from_port": "repo_out", "to_node": "node-cloud-build-1", "to_port": "repo_in", "relation": "triggers"},
            {"id": "cb-ar", "from_node": "node-cloud-build-1", "from_port": "image_out", "to_node": "node-artifact-registry-1", "to_port": "image_in", "relation": "pushes"},
            {"id": "ar-cr", "from_node": "node-artifact-registry-1", "from_port": "image_out", "to_node": "node-cloud-run-1", "to_port": "image_in", "relation": "deploys"},
            {"id": "gcp-cr", "from_node": "node-google-cloud-1", "from_port": "compute_out", "to_node": "node-cloud-run-1", "to_port": "cloud_in", "relation": "hosts"},
            {"id": "cr-wrk", "from_node": "node-cloud-run-1", "from_port": "origin_out", "to_node": "node-cloudflare-worker-1", "to_port": "origin_in", "relation": "fronts"},
            {"id": "cf-wrk", "from_node": "node-cloudflare-1", "from_port": "dns_out", "to_node": "node-cloudflare-worker-1", "to_port": "dns_in", "relation": "routes"},
        ],
    }


class CanvasGraphStore:
    """Atomic JSON store for multi-client node-graph build configurations."""

    def __init__(self, graph_file: Path) -> None:
        self.graph_file = Path(graph_file)

    def _load_bundle(self) -> dict[str, Any]:
        if not self.graph_file.is_file():
            starter = default_canvas_graph()
            fabl = fabl_forge_web_cd_graph()
            return {"active_id": starter["id"], "graphs": {starter["id"]: starter, fabl["id"]: fabl}}
        try:
            raw = json.loads(self.graph_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            starter = default_canvas_graph()
            return {"active_id": starter["id"], "graphs": {starter["id"]: starter}}

        if not isinstance(raw, dict):
            starter = default_canvas_graph()
            return {"active_id": starter["id"], "graphs": {starter["id"]: starter}}

        # Migrate legacy single-graph file automatically
        if "graphs" not in raw and isinstance(raw.get("nodes"), list):
            gid = str(raw.get("id") or "default-build").strip()
            migrated = {
                "schema_version": "1.0",
                "id": gid,
                "name": str(raw.get("name") or "Tanukura Core Stack").strip(),
                "owner_id": str(raw.get("owner_id") or "tanukura").strip(),
                "updated_at": str(raw.get("updated_at") or datetime.now(UTC).isoformat()),
                "nodes": list(raw.get("nodes", [])),
                "edges": list(raw.get("edges", [])),
            }
            return {"active_id": gid, "graphs": {gid: migrated}}

        graphs = raw.get("graphs")
        if not isinstance(graphs, dict) or not graphs:
            starter = default_canvas_graph()
            return {"active_id": starter["id"], "graphs": {starter["id"]: starter}}

        active_id = str(raw.get("active_id") or next(iter(graphs.keys())))
        if active_id not in graphs:
            active_id = next(iter(graphs.keys()))
        return {"active_id": active_id, "graphs": graphs}

    def _write_bundle(self, bundle: dict[str, Any]) -> None:
        self.graph_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.graph_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.graph_file)

    def list_graphs(self, *, owner_id: str | None = None) -> list[dict[str, Any]]:
        bundle = self._load_bundle()
        items: list[dict[str, Any]] = []
        for gid, g in bundle["graphs"].items():
            if not isinstance(g, dict):
                continue
            g_owner = str(g.get("owner_id") or "tanukura").strip()
            if owner_id and g_owner != owner_id:
                continue
            items.append(
                {
                    "id": gid,
                    "name": str(g.get("name") or gid),
                    "owner_id": g_owner,
                    "node_count": len(g.get("nodes") or []),
                    "edge_count": len(g.get("edges") or []),
                    "updated_at": g.get("updated_at"),
                }
            )
        return items

    def load(self, graph_id: str | None = None) -> dict[str, Any]:
        bundle = self._load_bundle()
        target_id = graph_id or bundle["active_id"]
        g = bundle["graphs"].get(target_id)
        if not isinstance(g, dict):
            target_id = bundle["active_id"]
            g = bundle["graphs"].get(target_id) or default_canvas_graph()
        return {
            "schema_version": "1.0",
            "id": str(g.get("id") or target_id),
            "name": str(g.get("name") or target_id),
            "owner_id": str(g.get("owner_id") or "tanukura"),
            "updated_at": g.get("updated_at"),
            "nodes": list(g.get("nodes") or []),
            "edges": list(g.get("edges") or []),
        }

    def save(self, graph: dict[str, Any]) -> dict[str, Any]:
        nodes = graph.get("nodes")
        edges = graph.get("edges")
        if not isinstance(nodes, list) or not isinstance(edges, list):
            raise ValueError("Canvas graph requires 'nodes' and 'edges' lists")

        gid = str(graph.get("id") or "default-build").strip().lower().replace(" ", "-")
        if not gid:
            gid = "default-build"
        name = str(graph.get("name") or gid).strip() or gid
        owner_id = str(graph.get("owner_id") or "tanukura").strip() or "tanukura"

        clean_nodes: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for entry in nodes:
            if not isinstance(entry, dict):
                continue
            nid = str(entry.get("id") or "").strip()
            tpl = str(entry.get("template_id") or "").strip()
            if not nid or not tpl or nid in seen_ids:
                continue
            seen_ids.add(nid)
            meta = PALETTE_BY_TEMPLATE.get(tpl, {})
            clean_nodes.append(
                {
                    "id": nid,
                    "template_id": tpl,
                    "title": str(entry.get("title") or meta.get("title") or tpl).strip(),
                    "group": str(entry.get("group") or meta.get("group") or "platform").strip(),
                    "x": int(float(entry.get("x", 0))),
                    "y": int(float(entry.get("y", 0))),
                    "config": dict(entry.get("config") or meta.get("default_config") or {}),
                }
            )

        clean_edges: list[dict[str, Any]] = []
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            src = str(edge.get("from_node") or "").strip()
            dst = str(edge.get("to_node") or "").strip()
            if not src or not dst or src == dst or src not in seen_ids or dst not in seen_ids:
                continue
            eid = str(edge.get("id") or f"{src}->{dst}").strip()
            clean_edges.append(
                {
                    "id": eid,
                    "from_node": src,
                    "from_port": str(edge.get("from_port") or "out").strip(),
                    "to_node": dst,
                    "to_port": str(edge.get("to_port") or "in").strip(),
                    "relation": str(edge.get("relation") or "connects").strip(),
                }
            )

        payload = {
            "schema_version": "1.0",
            "id": gid,
            "name": name,
            "owner_id": owner_id,
            "updated_at": datetime.now(UTC).isoformat(),
            "nodes": clean_nodes,
            "edges": clean_edges,
        }
        bundle = self._load_bundle()
        bundle["active_id"] = gid
        bundle["graphs"][gid] = payload
        self._write_bundle(bundle)
        return payload

    def delete_graph(self, graph_id: str) -> bool:
        bundle = self._load_bundle()
        if graph_id not in bundle["graphs"]:
            return False
        del bundle["graphs"][graph_id]
        if not bundle["graphs"]:
            starter = default_canvas_graph()
            bundle["graphs"][starter["id"]] = starter
        if bundle["active_id"] == graph_id:
            bundle["active_id"] = next(iter(bundle["graphs"].keys()))
        self._write_bundle(bundle)
        return True


def _http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 6.0,
) -> tuple[bool, Any, str]:
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "savage-web/0.1")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, json.load(resp), "ok"
    except urllib.error.HTTPError as err:
        return False, None, f"HTTP {err.code}"
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as err:
        return False, None, str(err)


def _http_probe_status(url: str, *, timeout: float = 5.0) -> dict[str, Any]:
    """Probe a live HTTP/HTTPS URL without mutating state."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "savage-web/0.1")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = getattr(resp, "status", None) or resp.getcode()
            return {"url": url, "reachable": bool(code and code < 500), "status": code, "error": None}
    except urllib.error.HTTPError as err:
        return {"url": url, "reachable": False, "status": err.code, "error": f"HTTP {err.code}"}
    except (urllib.error.URLError, OSError) as err:
        return {"url": url, "reachable": False, "status": None, "error": str(err)}


def _run_gcloud_json(
    gcloud_bin: str,
    args: list[str],
    *,
    timeout: float = 12.0,
) -> tuple[bool, Any, str]:
    """Run a read-only ``gcloud ... --format=json`` command safely."""
    try:
        proc = subprocess.run(
            [gcloud_bin, *args, "--format=json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        return False, None, str(exc)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        return False, None, msg or f"exit {proc.returncode}"
    raw = (proc.stdout or "").strip()
    if not raw:
        return True, [], "ok"
    try:
        return True, json.loads(raw), "ok"
    except json.JSONDecodeError as exc:
        return False, None, f"invalid json: {exc}"


def _find_graph_node(graph: dict[str, Any], template_id: str) -> dict[str, Any] | None:
    return next(
        (n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("template_id") == template_id),
        None,
    )


def _split_hosts(raw_hosts: Any, domain: str) -> tuple[str, ...]:
    if isinstance(raw_hosts, (list, tuple)):
        items = [str(h).strip() for h in raw_hosts if str(h).strip()]
    else:
        items = [h.strip() for h in str(raw_hosts or "").split(",") if h.strip()]
    if items:
        return tuple(items)
    clean = domain.strip()
    return (clean, f"www.{clean}") if clean else ()


def _find_connected_keys_node(
    node_id: str,
    graph: dict[str, Any],
) -> dict[str, Any] | None:
    nodes_by_id = {n["id"]: n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("id")}
    for edge in graph.get("edges", []):
        if edge.get("to_node") == node_id:
            src = nodes_by_id.get(edge.get("from_node", ""))
            if src and src.get("template_id") == "savage-keys":
                return src
    return None


def _resolve_scoped_key(
    vault: KeyringVault,
    base_key: str,
    *,
    owner_id: str | None = None,
    asset_id: str | None = None,
) -> tuple[str | None, str | None, str]:
    candidates: list[str] = []
    if owner_id and asset_id:
        candidates.append(f"{owner_id}__{asset_id}__{base_key}")
    if owner_id:
        candidates.append(f"{owner_id}__{base_key}")
    candidates.append(base_key)

    for key_name in candidates:
        lookup = vault.lookup(key_name)
        if lookup.found:
            return lookup.value, lookup.source, key_name
    return None, None, base_key


def discover_canvas_node(
    node: dict[str, Any],
    *,
    graph: dict[str, Any],
    vault: KeyringVault,
    registry: RegistryStore,
) -> dict[str, Any]:
    """Run live provider/key/topology discovery for a canvas node card."""
    node_id = str(node.get("id") or "")
    tpl = str(node.get("template_id") or "")
    cfg = dict(node.get("config") or {})

    keys_node = _find_connected_keys_node(node_id, graph)
    owner_id = None
    if keys_node:
        raw_owner = str((keys_node.get("config") or {}).get("owner") or "").strip().lower().replace(" ", "-")
        if raw_owner and raw_owner != "all":
            owner_id = raw_owner

    if tpl == "savage-keys":
        all_specs = (*PROVIDER_CREDENTIALS, *AI_CREDENTIALS)
        statuses = []
        for spec in all_specs:
            lk = vault.lookup(spec.key)
            statuses.append(
                {
                    "key": spec.key,
                    "provider": spec.provider,
                    "present": lk.found,
                    "source": lk.source,
                }
            )
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": True,
            "summary": f"{sum(1 for s in statuses if s['present'])}/{len(statuses)} known keys present in vault",
            "keys": statuses,
            "smart_categories": [c["label"] for c in SMART_CONNECT_MENU],
        }

    if tpl == "cloudflare":
        token, source, used_key = _resolve_scoped_key(vault, "CF_API_TOKEN", owner_id=owner_id)
        if not token:
            return {
                "node_id": node_id,
                "template_id": tpl,
                "connected": False,
                "needs_key": "CF_API_TOKEN",
                "summary": "CF_API_TOKEN not found. Connect savage-keys or add CF_API_TOKEN.",
                "zones": [],
                "records": [],
            }
        try:
            client = CloudflareClient(token)
            verify = client.verify_token()
            zones_raw = client.call("GET", "/zones?per_page=20")
            zones = [
                {
                    "id": z["id"],
                    "name": z["name"],
                    "status": z.get("status"),
                    "plan": (z.get("plan") or {}).get("name"),
                }
                for z in (zones_raw or [])
            ]
            selected_domain = str(cfg.get("domain") or "").strip() or (zones[0]["name"] if zones else "")
            records: list[dict[str, Any]] = []
            records_note: str | None = None
            if selected_domain:
                match_zone = next((z for z in zones if z["name"] == selected_domain), None)
                if match_zone:
                    try:
                        raw_recs = client.list_records(match_zone["id"])
                        records = [
                            {
                                "type": r.get("type"),
                                "name": r.get("name"),
                                "content": r.get("content"),
                                "proxied": r.get("proxied"),
                                "priority": r.get("priority"),
                            }
                            for r in raw_recs[:25]
                        ]
                    except CloudflareError as rec_err:
                        records_note = f"Zones discovered, but DNS record lookup skipped: {rec_err}"
            return {
                "node_id": node_id,
                "template_id": tpl,
                "connected": True,
                "key_used": used_key,
                "key_source": source,
                "token_scope": verify.get("token_scope"),
                "summary": f"Connected ({verify.get('token_scope', 'token')}); discovered {len(zones)} zone(s).",
                "selected_domain": selected_domain,
                "zones": zones,
                "records": records,
                "records_note": records_note,
            }
        except CloudflareError as exc:
            return {
                "node_id": node_id,
                "template_id": tpl,
                "connected": False,
                "needs_key": "CF_API_TOKEN",
                "summary": f"Cloudflare discovery failed: {exc}",
                "zones": [],
                "records": [],
            }

    if tpl == "github":
        token, source, used_key = _resolve_scoped_key(vault, "GITHUB_TOKEN", owner_id=owner_id)
        raw_repo = str(cfg.get("repo") or "").strip()
        branch = str(cfg.get("branch") or "main").strip() or "main"
        local_path = str(cfg.get("local_path") or "").strip() or None
        slug_match = GITHUB_SLUG_RE.search(raw_repo)
        slug = slug_match.group(1) if slug_match else None

        gh_headers = {"Accept": "application/vnd.github+json"}
        if token:
            gh_headers["Authorization"] = f"Bearer {token}"

        repo_info: dict[str, Any] | None = None
        latest_commit: dict[str, Any] | None = None
        ok_repo = False
        repo_msg = ""
        if slug:
            ok_repo, repo_data, repo_msg = _http_get_json(
                f"https://api.github.com/repos/{slug}",
                headers=gh_headers,
            )
            if ok_repo and isinstance(repo_data, dict):
                repo_info = {
                    "full_name": repo_data.get("full_name"),
                    "default_branch": repo_data.get("default_branch"),
                    "private": repo_data.get("private"),
                    "html_url": repo_data.get("html_url"),
                    "pushed_at": repo_data.get("pushed_at"),
                }
            ok_commit, commit_data, _ = _http_get_json(
                f"https://api.github.com/repos/{slug}/commits/{branch}",
                headers=gh_headers,
            )
            if ok_commit and isinstance(commit_data, dict):
                commit_meta = commit_data.get("commit") or {}
                author_meta = commit_meta.get("author") or {}
                sha = str(commit_data.get("sha") or "")
                latest_commit = {
                    "sha": sha,
                    "short_sha": sha[:7] if sha else "",
                    "message": str(commit_meta.get("message") or "").splitlines()[0] if commit_meta.get("message") else "",
                    "author": author_meta.get("name"),
                    "date": author_meta.get("date"),
                    "url": commit_data.get("html_url"),
                }

        local_git: dict[str, Any] | None = None
        if local_path:
            try:
                gs = inspect_git_repo(raw_repo or f"https://github.com/{slug or ''}.git", branch, local_path)
                local_git = gs.to_dict()
            except Exception as exc:
                local_git = {"exists": False, "local_path": local_path, "error": str(exc)}

        if not token:
            connected = bool(ok_repo or (local_git and local_git.get("exists")))
            if latest_commit:
                summary = f"{slug}@{branch} · {latest_commit['short_sha']} ({latest_commit['message'][:48]})"
            elif ok_repo:
                summary = f"Public repo {slug}@{branch} discovered."
            elif local_git and local_git.get("exists"):
                summary = f"Local git checkout on {local_git.get('current_branch')} ({str(local_git.get('commit_sha') or '')[:7]})."
            else:
                summary = "GITHUB_TOKEN not stored. Wire savage-keys or configure GITHUB_TOKEN to list private repos."
            return {
                "node_id": node_id,
                "template_id": tpl,
                "connected": connected,
                "needs_key": "GITHUB_TOKEN" if not ok_repo else None,
                "repo_slug": slug,
                "repo_info": repo_info,
                "latest_commit": latest_commit,
                "local_git": local_git,
                "summary": summary,
                "repos": [a.repo_url for a in registry.list_assets()],
            }

        ok_user, user_data, msg = _http_get_json(
            "https://api.github.com/user",
            headers=gh_headers,
        )
        ok_repos, repos_data, _ = _http_get_json(
            "https://api.github.com/user/repos?per_page=15&sort=updated",
            headers=gh_headers,
        )
        repos = [
            {
                "full_name": r.get("full_name"),
                "clone_url": r.get("clone_url"),
                "default_branch": r.get("default_branch"),
                "private": r.get("private"),
            }
            for r in (repos_data if ok_repos and isinstance(repos_data, list) else [])
        ]
        summary = (
            f"GitHub authenticated as @{(user_data or {}).get('login')}; {len(repos)} repo(s) discovered."
            if ok_user
            else (
                f"{slug}@{branch} · {latest_commit['short_sha']} ({latest_commit['message'][:48]})"
                if latest_commit
                else f"GitHub lookup failed: {repo_msg or msg}"
            )
        )
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": bool(ok_user or ok_repo),
            "key_used": used_key,
            "key_source": source,
            "login": user_data.get("login") if ok_user and isinstance(user_data, dict) else None,
            "repo_slug": slug,
            "repo_info": repo_info,
            "latest_commit": latest_commit,
            "local_git": local_git,
            "summary": summary,
            "repos": repos,
        }

    if tpl == "google_cloud":
        api_key, source, used_key = _resolve_scoped_key(vault, "GOOGLE_API_KEY", owner_id=owner_id)
        gcloud_bin = shutil.which("gcloud")
        account = None
        project = cfg.get("project") or None
        if gcloud_bin:
            p_acc = subprocess.run(
                [gcloud_bin, "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if p_acc.returncode == 0 and p_acc.stdout.strip():
                account = p_acc.stdout.strip().splitlines()[0].strip()
            if not project:
                p_proj = subprocess.run(
                    [gcloud_bin, "config", "get-value", "project"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if p_proj.returncode == 0 and p_proj.stdout.strip() not in ("", "(unset)"):
                    project = p_proj.stdout.strip()
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": bool(account or api_key),
            "needs_key": None if (account or api_key) else "GOOGLE_API_KEY",
            "key_used": used_key if api_key else None,
            "key_source": source,
            "gcloud_cli": bool(gcloud_bin),
            "account": account,
            "project": project,
            "free_tier_regions": list(GCP_FREE_TIER_REGIONS),
            "recommended_vm": {"machine_type": "e2-micro", "disk": "pd-standard 10GB", "network_tier": "STANDARD"},
            "summary": (
                f"Google Cloud ready ({account or 'GOOGLE_API_KEY'}); Free-tier regions: {', '.join(GCP_FREE_TIER_REGIONS)}."
                if (account or api_key)
                else "No active gcloud session or GOOGLE_API_KEY stored."
            ),
        }

    ai_key_map = {
        "claude": ("ANTHROPIC_API_KEY", ["claude-opus-4-5", "claude-sonnet-4-5", "claude-haiku-4-5"]),
        "chatgpt": ("OPENAI_API_KEY", ["gpt-4.1", "gpt-4o", "o3-mini"]),
        "xai": ("XAI_API_KEY", ["grok-3", "grok-3-mini"]),
        "local_llm": ("LOCAL_LLM_API_KEY", ["qwen2.5:14b", "llama3.2", "deepseek-r1"]),
    }
    if tpl in ai_key_map:
        base_key, models = ai_key_map[tpl]
        val, source, used_key = _resolve_scoped_key(vault, base_key, owner_id=owner_id)
        local_models: list[str] = []
        endpoint = str(cfg.get("endpoint") or "").strip().rstrip("/")
        if tpl == "local_llm" and endpoint:
            ok_loc, loc_data, _ = _http_get_json(f"{endpoint}/models", timeout=2.5)
            if ok_loc and isinstance(loc_data, dict):
                local_models = [m.get("id") for m in loc_data.get("data", []) if m.get("id")]
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": bool(val) or bool(local_models),
            "needs_key": None if (val or tpl == "local_llm") else base_key,
            "key_used": used_key if val else None,
            "key_source": source,
            "models": local_models or models,
            "summary": (
                f"Key {used_key} bound from {source}"
                if val
                else (
                    f"Local endpoint reachable ({len(local_models)} models)"
                    if local_models
                    else f"Missing {base_key}. Click 'Bind Key' to store in savage-keys."
                )
            ),
        }

    if tpl == "cloud_build":
        project = str(cfg.get("project") or "fabl-forge").strip()
        region = str(cfg.get("region") or "us-central1").strip()
        trigger_id = str(cfg.get("trigger_id") or cfg.get("trigger_name") or "").strip()
        branch = str(cfg.get("branch") or "main").strip() or "main"
        trigger_cmd = [
            "gcloud",
            "builds",
            "triggers",
            "run",
            trigger_id or "<trigger-id>",
            f"--branch={branch}",
            f"--region={region}",
            f"--project={project}",
        ]
        console_url = f"https://console.cloud.google.com/cloud-build/triggers;region={region}?project={project}"
        gcloud_bin = shutil.which("gcloud")
        trigger_info: dict[str, Any] | None = None
        recent_builds: list[dict[str, Any]] = []
        gcloud_error: str | None = None

        if gcloud_bin:
            if trigger_id:
                ok_trig, trig_data, err_trig = _run_gcloud_json(
                    gcloud_bin,
                    ["builds", "triggers", "describe", trigger_id, "--region", region, "--project", project],
                )
                if ok_trig and isinstance(trig_data, dict):
                    dev_cfg = trig_data.get("developerConnectEventConfig") or {}
                    trigger_info = {
                        "id": trig_data.get("id"),
                        "name": trig_data.get("name"),
                        "repository": dev_cfg.get("gitRepositoryLink"),
                        "branch_pattern": ((dev_cfg.get("push") or {}).get("branch")),
                        "service_account": trig_data.get("serviceAccount"),
                    }
                else:
                    gcloud_error = err_trig

            ok_builds, builds_data, err_builds = _run_gcloud_json(
                gcloud_bin,
                ["builds", "list", "--region", region, "--project", project, "--limit=5"],
            )
            if ok_builds and isinstance(builds_data, list):
                for b in builds_data[:5]:
                    subs = b.get("substitutions") or {}
                    recent_builds.append(
                        {
                            "id": b.get("id"),
                            "status": b.get("status"),
                            "create_time": b.get("createTime"),
                            "finish_time": b.get("finishTime"),
                            "commit_sha": subs.get("COMMIT_SHA") or subs.get("SHORT_SHA"),
                            "branch": subs.get("BRANCH_NAME") or subs.get("REF_NAME"),
                            "log_url": b.get("logUrl"),
                        }
                    )
            elif not gcloud_error:
                gcloud_error = err_builds

        connected = bool(trigger_info or recent_builds) if gcloud_bin else True
        if recent_builds:
            latest = recent_builds[0]
            summary = f"Trigger {trigger_id[:8] if trigger_id else 'regional'} ready · latest build {latest.get('status')} ({str(latest.get('commit_sha') or '')[:7]})"
        elif gcloud_bin and gcloud_error:
            summary = f"gcloud Cloud Build check: {gcloud_error}"
        else:
            summary = (
                f"Regional trigger '{cfg.get('trigger_name') or trigger_id}' in {region} -> branch '{branch}' "
                "(gcloud CLI on Windows host executes trigger)."
            )
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": connected,
            "gcloud_cli": bool(gcloud_bin),
            "project": project,
            "region": region,
            "trigger": trigger_info,
            "recent_builds": recent_builds,
            "console_url": console_url,
            "commands": [trigger_cmd],
            "actions": [{"id": "run_cloud_build", "label": "Run Build Trigger", "style": "primary"}],
            "summary": summary,
        }

    if tpl == "artifact_registry":
        project = str(cfg.get("project") or "fabl-forge").strip()
        region = str(cfg.get("region") or "us-central1").strip()
        repository = str(cfg.get("repository") or "cloud-run-source-deploy").strip()
        image_path = str(cfg.get("image_path") or "").strip().strip("/")
        registry_uri = f"{region}-docker.pkg.dev/{project}/{repository}" + (f"/{image_path}" if image_path else "")
        console_url = f"https://console.cloud.google.com/artifacts/docker/{project}/{region}/{repository}?project={project}"
        gcloud_bin = shutil.which("gcloud")
        images: list[dict[str, Any]] = []
        ar_error: str | None = None
        if gcloud_bin:
            ok_imgs, img_data, err_imgs = _run_gcloud_json(
                gcloud_bin,
                [
                    "artifacts",
                    "docker",
                    "images",
                    "list",
                    registry_uri,
                    "--include-tags",
                    "--limit=8",
                    "--sort-by=~UPDATE_TIME",
                    "--project",
                    project,
                ],
            )
            if ok_imgs and isinstance(img_data, list):
                for item in img_data[:8]:
                    images.append(
                        {
                            "package": item.get("package"),
                            "digest": item.get("version"),
                            "tags": item.get("tags") or [],
                            "update_time": item.get("updateTime"),
                        }
                    )
            else:
                ar_error = err_imgs
        summary = (
            f"Found {len(images)} image revision(s) in {registry_uri}"
            if images
            else (
                f"Artifact Registry check: {ar_error}"
                if ar_error
                else f"Target repository {registry_uri} (tag latest + $COMMIT_SHA)"
            )
        )
        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": (not ar_error) if gcloud_bin else True,
            "gcloud_cli": bool(gcloud_bin),
            "registry_uri": registry_uri,
            "images": images,
            "console_url": console_url,
            "commands": [
                ["gcloud", "artifacts", "docker", "images", "list", registry_uri, "--include-tags", f"--project={project}"]
            ],
            "summary": summary,
        }

    if tpl == "cloud_run":
        project = str(cfg.get("project") or "fabl-forge").strip()
        service = str(cfg.get("service") or "web").strip()
        region = str(cfg.get("region") or "us-central1").strip()
        port = int(cfg.get("port") or 8080)
        origin_host = str(cfg.get("origin_host") or "").strip()

        gh_node = _find_graph_node(graph, "github")
        local_path = str((gh_node or {}).get("config", {}).get("local_path") or "").strip() or None
        cr_plan = build_cloud_run_plan(
            CloudRunConfig(project=project, region=region, service=service, port=port, source_dir="."),
            local_repo_path=local_path,
        )

        gcloud_bin = shutil.which("gcloud")
        service_info: dict[str, Any] | None = None
        if gcloud_bin:
            ok_svc, svc_data, _ = _run_gcloud_json(
                gcloud_bin,
                ["run", "services", "describe", service, "--region", region, "--project", project],
            )
            if ok_svc and isinstance(svc_data, dict):
                status = svc_data.get("status") or {}
                spec_tpl = ((svc_data.get("spec") or {}).get("template") or {}).get("spec") or {}
                containers = spec_tpl.get("containers") or [{}]
                svc_url = status.get("url")
                if svc_url and not origin_host:
                    origin_host = svc_url.replace("https://", "").split("/")[0]
                service_info = {
                    "url": svc_url,
                    "latest_ready_revision": status.get("latestReadyRevisionName"),
                    "latest_created_revision": status.get("latestCreatedRevisionName"),
                    "image": containers[0].get("image") if containers else None,
                    "traffic": status.get("traffic") or [],
                }

        probe = _http_probe_status(f"https://{origin_host}/") if origin_host else None
        connected = bool((probe and probe.get("reachable")) or service_info)
        console_url = f"https://console.cloud.google.com/run/detail/{region}/{service}/revisions?project={project}"
        if service_info and probe:
            summary = (
                f"Cloud Run '{service}' rev {service_info.get('latest_ready_revision')} · "
                f"HTTP {probe.get('status') or probe.get('error')}"
            )
        elif probe:
            summary = (
                f"Origin https://{origin_host}/ returned HTTP {probe.get('status')}"
                if probe.get("reachable")
                else f"Origin probe failed: {probe.get('error')}"
            )
        else:
            summary = f"Cloud Run service '{service}' configured in {region} (project {project})."

        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": connected,
            "gcloud_cli": bool(gcloud_bin),
            "project": project,
            "region": region,
            "service": service,
            "origin_host": origin_host,
            "probe": probe,
            "service_info": service_info,
            "console_url": console_url,
            "commands": [list(c) for c in cr_plan.commands],
            "actions": [{"id": "deploy_cloud_run", "label": "Deploy Cloud Run", "style": "primary"}],
            "summary": summary,
        }

    if tpl == "cloudflare_worker":
        domain = str(cfg.get("domain") or "fablforge.com").strip()
        worker_name = str(cfg.get("worker_name") or "").strip()
        origin_host = str(cfg.get("origin_host") or "").strip()
        probe = _http_probe_status(f"https://{domain}/") if domain else None
        token, source, used_key = _resolve_scoped_key(vault, "CF_API_TOKEN", owner_id=owner_id)
        cf_status: dict[str, Any] | None = None
        cf_error: str | None = None
        if token and domain:
            try:
                cf_status = CloudflareClient(token).get_status(domain)
            except CloudflareError as exc:
                cf_error = str(exc)

        connected = bool((probe and probe.get("reachable")) or cf_status)
        if cf_status and probe:
            summary = (
                f"Worker '{worker_name}' · SSL={cf_status.get('ssl_mode')} · "
                f"https://{domain}/ -> HTTP {probe.get('status') or probe.get('error')}"
            )
        elif probe:
            summary = (
                f"Edge https://{domain}/ returned HTTP {probe.get('status')} (origin={origin_host or '?'})"
                if probe.get("reachable")
                else f"Edge probe failed: {probe.get('error')}"
            )
        elif cf_error:
            summary = f"Cloudflare check failed: {cf_error}"
        else:
            summary = f"Worker '{worker_name}' configured for {domain}."

        return {
            "node_id": node_id,
            "template_id": tpl,
            "connected": connected,
            "needs_key": None if token else "CF_API_TOKEN",
            "key_used": used_key if token else None,
            "key_source": source,
            "domain": domain,
            "worker_name": worker_name,
            "origin_host": origin_host,
            "probe": probe,
            "cloudflare_status": cf_status,
            "actions": [{"id": "deploy_worker", "label": "Deploy Worker & DNS", "style": "primary"}],
            "summary": summary,
        }

    # Topology / infra nodes
    return {
        "node_id": node_id,
        "template_id": tpl,
        "connected": True,
        "summary": f"Node '{node.get('title', tpl)}' ready in group '{node.get('group', 'edge')}'.",
        "config": cfg,
    }


def _extract_mx_request_from_graph(graph: dict[str, Any]) -> InboundMxProxyRequest | None:
    nodes = [n for n in graph.get("nodes", []) if isinstance(n, dict)]
    edge_mx = next((n for n in nodes if n.get("template_id") == "edge_mx_proxy"), None)
    origin_mta = next((n for n in nodes if n.get("template_id") == "origin_mta"), None)
    if not edge_mx and not origin_mta:
        return None

    cf_node = next((n for n in nodes if n.get("template_id") == "cloudflare"), None)
    gcp_node = next((n for n in nodes if n.get("template_id") == "google_cloud"), None)
    mesh_node = next((n for n in nodes if n.get("template_id") == "overlay_mesh"), None)
    keys_node = next((n for n in nodes if n.get("template_id") == "savage-keys"), None)

    e_cfg = (edge_mx or {}).get("config") or {}
    o_cfg = (origin_mta or {}).get("config") or {}
    cf_cfg = (cf_node or {}).get("config") or {}
    gcp_cfg = (gcp_node or {}).get("config") or {}
    m_cfg = (mesh_node or {}).get("config") or {}
    k_cfg = (keys_node or {}).get("config") or {}

    domain = str(e_cfg.get("domain") or cf_cfg.get("domain") or "fablforge.com").strip()
    origin_vpn_ip = str(o_cfg.get("origin_vpn_ip") or "100.64.0.10").strip()

    return InboundMxProxyRequest.from_payload(
        {
            "domain_name": domain,
            "mx_subdomain": e_cfg.get("mx_subdomain") or cf_cfg.get("mx_subdomain") or "mx",
            "edge_provider": e_cfg.get("edge_provider") or "gcp_free_tier",
            "edge_region": e_cfg.get("edge_region") or gcp_cfg.get("region") or "us-central1",
            "vpn_provider": m_cfg.get("vpn_provider") or e_cfg.get("vpn_provider") or "tailscale",
            "origin_vpn_ip": origin_vpn_ip,
            "origin_mta_type": o_cfg.get("origin_mta_type") or "postfix",
            "enable_proxy_protocol": o_cfg.get("enable_proxy_protocol", e_cfg.get("proxy_protocol", True)),
            "edge_public_ip": e_cfg.get("edge_public_ip") or None,
            "gcp_project": gcp_cfg.get("project") or None,
            "owner": k_cfg.get("owner") or "Tanukura",
        }
    )


def execute_canvas_node_action(
    node: dict[str, Any],
    action: str,
    *,
    graph: dict[str, Any],
    vault: KeyringVault,
    registry: RegistryStore,
    templates_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute a live operational action triggered from a canvas node inspector."""
    node_id = str(node.get("id") or "")
    tpl = str(node.get("template_id") or "")
    cfg = dict(node.get("config") or {})
    action_id = str(action or "").strip()
    tpl_dir = (templates_dir or (find_repo_root() / "templates")).resolve()

    keys_node = _find_connected_keys_node(node_id, graph)
    owner_id = None
    if keys_node:
        raw_owner = str((keys_node.get("config") or {}).get("owner") or "").strip().lower().replace(" ", "-")
        if raw_owner and raw_owner != "all":
            owner_id = raw_owner

    gh_node = _find_graph_node(graph, "github")
    cr_node = _find_graph_node(graph, "cloud_run")
    local_path = str((gh_node or {}).get("config", {}).get("local_path") or "").strip() or None

    if action_id == "deploy_worker" and tpl in ("cloudflare_worker", "cloudflare"):
        token, source, used_key = _resolve_scoped_key(vault, "CF_API_TOKEN", owner_id=owner_id)
        if not token:
            return {
                "ok": False,
                "action": action_id,
                "node_id": node_id,
                "needs_key": "CF_API_TOKEN",
                "summary": "CF_API_TOKEN not stored. Bind CF_API_TOKEN in savage-keys first.",
            }
        domain = str(cfg.get("domain") or "fablforge.com").strip()
        origin_host = str(cfg.get("origin_host") or (cr_node or {}).get("config", {}).get("origin_host") or "").strip()
        if not origin_host:
            raise ValueError("origin_host is required on Cloudflare Worker or Cloud Run node before deploying worker")
        cf_cfg = CloudflareConfig(
            domain=domain,
            hosts=_split_hosts(cfg.get("hosts"), domain),
            worker_name=str(cfg.get("worker_name") or f"{domain.split('.')[0]}-web").strip(),
            worker_script=str(cfg.get("worker_script") or "cloudflare/worker.js").strip(),
            ssl_mode=str(cfg.get("ssl_mode") or "strict").strip(),
        )
        try:
            script_path = resolve_worker_script_path(cf_cfg, local_repo_path=local_path, templates_dir=tpl_dir)
            result = CloudflareClient(token).deploy_site(
                cf_cfg, origin_host=origin_host, worker_script_path=script_path
            )
        except CloudflareError as exc:
            return {
                "ok": False,
                "action": action_id,
                "node_id": node_id,
                "error": str(exc),
                "summary": f"Cloudflare Worker deploy failed: {exc}",
            }
        return {
            "ok": True,
            "action": action_id,
            "node_id": node_id,
            "key_used": used_key,
            "key_source": source,
            "script_path": str(script_path),
            "result": result,
            "summary": f"Deployed Worker '{cf_cfg.worker_name}' -> {origin_host} for {', '.join(cf_cfg.hosts)}.",
        }

    if action_id == "run_cloud_build" and tpl == "cloud_build":
        project = str(cfg.get("project") or "fabl-forge").strip()
        region = str(cfg.get("region") or "us-central1").strip()
        trigger = str(cfg.get("trigger_id") or cfg.get("trigger_name") or "").strip()
        branch = str(cfg.get("branch") or "main").strip() or "main"
        if not trigger:
            raise ValueError("trigger_id or trigger_name is required to run Cloud Build trigger")
        cmd = [
            "gcloud",
            "builds",
            "triggers",
            "run",
            trigger,
            f"--branch={branch}",
            f"--region={region}",
            f"--project={project}",
        ]
        gcloud_bin = shutil.which("gcloud")
        if not gcloud_bin:
            return {
                "ok": False,
                "action": action_id,
                "node_id": node_id,
                "requires_host_gcloud": True,
                "command": " ".join(cmd),
                "summary": "gcloud CLI is not installed in this container. Run the command below on your Windows host.",
            }
        proc = subprocess.run([gcloud_bin, *cmd[1:]], capture_output=True, text=True, timeout=60)
        return {
            "ok": proc.returncode == 0,
            "action": action_id,
            "node_id": node_id,
            "command": " ".join(cmd),
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "summary": (
                f"Triggered regional Cloud Build on {branch} ({trigger[:8]})."
                if proc.returncode == 0
                else f"Cloud Build trigger failed: {(proc.stderr or proc.stdout).strip()}"
            ),
        }

    if action_id == "deploy_cloud_run" and tpl == "cloud_run":
        project = str(cfg.get("project") or "fabl-forge").strip()
        service = str(cfg.get("service") or "web").strip()
        region = str(cfg.get("region") or "us-central1").strip()
        port = int(cfg.get("port") or 8080)
        matched_asset = next(
            (
                a
                for a in registry.list_assets()
                if a.deployment
                and a.deployment.cloud_run
                and a.deployment.cloud_run.service == service
                and (not a.deployment.cloud_run.project or a.deployment.cloud_run.project == project)
            ),
            None,
        )
        effective_local = local_path or (matched_asset.local_path if matched_asset else None)
        cr_cfg = CloudRunConfig(project=project, region=region, service=service, port=port, source_dir=".")
        plan = build_cloud_run_plan(cr_cfg, local_repo_path=effective_local)
        gcloud_bin = shutil.which("gcloud")
        has_source = bool(effective_local and Path(effective_local).expanduser().is_dir())
        if not gcloud_bin or not has_source:
            reason = (
                "gcloud CLI is not installed in this container."
                if not gcloud_bin
                else f"Local repo path '{effective_local or ''}' is not accessible in this runtime."
            )
            return {
                "ok": False,
                "action": action_id,
                "node_id": node_id,
                "requires_host_gcloud": not bool(gcloud_bin),
                "commands": [" ".join(c) for c in plan.commands],
                "summary": f"{reason} Run command on your Windows host or push to GitHub to trigger Cloud Build.",
            }
        try:
            cr_res = run_cloud_run_deploy(cr_cfg, local_repo_path=effective_local)
        except CloudRunError as exc:
            return {
                "ok": False,
                "action": action_id,
                "node_id": node_id,
                "commands": [" ".join(c) for c in plan.commands],
                "error": str(exc),
                "summary": f"Cloud Run deploy failed: {exc}",
            }
        return {
            "ok": True,
            "action": action_id,
            "node_id": node_id,
            "result": {
                "service": cr_res.service,
                "region": cr_res.region,
                "service_url": cr_res.service_url,
                "origin_host": cr_res.origin_host,
                "commands": [" ".join(c) for c in cr_res.commands],
            },
            "summary": f"Deployed Cloud Run '{cr_res.service}' -> {cr_res.service_url}",
        }

    raise ValueError(f"Unsupported canvas action '{action_id}' for template '{tpl}'")


def _compile_web_cd_from_graph(
    graph: dict[str, Any],
    *,
    templates_dir: Path,
) -> dict[str, Any] | None:
    nodes = [n for n in graph.get("nodes", []) if isinstance(n, dict)]
    cr_node = _find_graph_node(graph, "cloud_run")
    cb_node = _find_graph_node(graph, "cloud_build")
    ar_node = _find_graph_node(graph, "artifact_registry")
    cw_node = _find_graph_node(graph, "cloudflare_worker")
    if not (cr_node or cb_node or ar_node or cw_node):
        return None

    gh_node = _find_graph_node(graph, "github")
    gcp_node = _find_graph_node(graph, "google_cloud")
    cf_node = _find_graph_node(graph, "cloudflare")

    gh_cfg = (gh_node or {}).get("config") or {}
    gcp_cfg = (gcp_node or {}).get("config") or {}
    cb_cfg = (cb_node or {}).get("config") or {}
    ar_cfg = (ar_node or {}).get("config") or {}
    cr_cfg_d = (cr_node or {}).get("config") or {}
    cf_cfg_d = (cf_node or {}).get("config") or {}
    cw_cfg_d = (cw_node or {}).get("config") or {}

    project = str(cr_cfg_d.get("project") or cb_cfg.get("project") or gcp_cfg.get("project") or "fabl-forge").strip()
    region = str(cr_cfg_d.get("region") or cb_cfg.get("region") or gcp_cfg.get("region") or "us-central1").strip()
    service = str(cr_cfg_d.get("service") or cb_cfg.get("service_name") or "web").strip()
    port = int(cr_cfg_d.get("port") or 8080)
    origin_host = str(cr_cfg_d.get("origin_host") or cw_cfg_d.get("origin_host") or "").strip() or None
    local_path = str(gh_cfg.get("local_path") or "").strip() or None
    branch = str(gh_cfg.get("branch") or cb_cfg.get("branch") or "main").strip() or "main"
    repo = str(gh_cfg.get("repo") or "fablforge/fabl-forge-web").strip()
    trigger_id = str(cb_cfg.get("trigger_id") or cb_cfg.get("trigger_name") or "").strip()

    ar_repo = str(ar_cfg.get("repository") or "").strip() or None
    ar_image_path = str(ar_cfg.get("image_path") or "").strip()
    registry_uri = (
        f"{region}-docker.pkg.dev/{project}/{ar_repo}" + (f"/{ar_image_path}" if ar_image_path else f"/{service}")
        if ar_repo
        else None
    )

    cr_plan = build_cloud_run_plan(
        CloudRunConfig(project=project, region=region, service=service, port=port, source_dir="."),
        local_repo_path=local_path,
    )

    domain = str(cw_cfg_d.get("domain") or cf_cfg_d.get("domain") or "fablforge.com").strip()
    cf_cfg = CloudflareConfig(
        domain=domain,
        hosts=_split_hosts(cw_cfg_d.get("hosts"), domain),
        worker_name=str(cw_cfg_d.get("worker_name") or f"{domain.split('.')[0]}-web").strip(),
        worker_script=str(cw_cfg_d.get("worker_script") or "cloudflare/worker.js").strip(),
        ssl_mode=str(cw_cfg_d.get("ssl_mode") or cf_cfg_d.get("ssl_mode") or "strict").strip(),
    )
    cf_plan = build_cloudflare_plan(
        cf_cfg,
        origin_host=origin_host,
        local_repo_path=local_path,
        templates_dir=templates_dir,
    )

    commands = [
        f"git -C {local_path or '.'} push origin {branch}",
    ]
    if trigger_id:
        commands.append(
            f"gcloud builds triggers run {trigger_id} --branch={branch} --region={region} --project={project}"
        )
    commands.extend(" ".join(c) for c in cr_plan.commands)

    return {
        "repo": repo,
        "branch": branch,
        "local_path": local_path,
        "project": project,
        "region": region,
        "trigger_id": trigger_id or None,
        "registry_uri": registry_uri,
        "cloud_run": cr_plan.to_dict(),
        "cloudflare": cf_plan.to_dict(),
        "commands": commands,
        "node_count": len(nodes),
    }


def build_from_canvas(
    graph: dict[str, Any],
    *,
    vault: KeyringVault,
    registry: RegistryStore,
    sync_registry: bool = False,
    templates_dir: Path | None = None,
) -> dict[str, Any]:
    """Compile a wired canvas graph into concrete node records and workflow plans."""
    tpl_dir = (templates_dir or (find_repo_root() / "templates")).resolve()
    mx_req = _extract_mx_request_from_graph(graph)
    if mx_req is not None:
        plan = build_inbound_mx_plan(mx_req, vault=vault)
        if sync_registry:
            pair_edge = NodeRecord.from_dict(plan["nodes"]["edge"])
            pair_origin = NodeRecord.from_dict(plan["nodes"]["origin"])
            registry.register_node(pair_origin, overwrite=True)
            registry.register_node(pair_edge, overwrite=True)
        return {"kind": "inbound-mx-proxy", "synced_to_registry": sync_registry, "plan": plan}

    web_cd = _compile_web_cd_from_graph(graph, templates_dir=tpl_dir)
    if web_cd is not None:
        nodes = graph.get("nodes", [])
        edges = graph.get("edges", [])
        if sync_registry:
            for n in nodes:
                if n.get("template_id") in ("cloud_run", "cloudflare_worker"):
                    cfg = n.get("config") or {}
                    rec = NodeRecord(
                        id=n["id"].lower().replace("_", "-"),
                        name=n.get("title") or n["template_id"],
                        group="edge",
                        role=n["template_id"].replace("_", "-"),
                        provider="gcp" if n["template_id"] == "cloud_run" else "cloudflare",
                        region=str(cfg.get("region") or web_cd["region"]),
                        domain=str(cfg.get("domain") or cfg.get("origin_host") or "").strip() or None,
                    )
                    registry.register_node(rec, overwrite=True)
        return {
            "kind": "cloudrun-cloudflare-cd",
            "synced_to_registry": sync_registry,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "pipeline": web_cd,
            "summary": (
                f"CD pipeline compiled: {web_cd['repo']}@{web_cd['branch']} -> "
                f"Cloud Run '{web_cd['cloud_run']['service']}' ({web_cd['region']}) -> "
                f"Cloudflare Worker '{web_cd['cloudflare']['worker_name']}' ({web_cd['cloudflare']['domain']})."
            ),
        }

    # Generic summary if user built a Vault -> Provider / AI graph
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    if sync_registry:
        for n in nodes:
            tpl = n.get("template_id")
            if tpl in ("edge_mx_proxy", "origin_mta", "overlay_mesh", "cloud_run"):
                cfg = n.get("config") or {}
                rec = NodeRecord(
                    id=n["id"].lower().replace("_", "-"),
                    name=n.get("title") or tpl,
                    group=n.get("group") if n.get("group") in ("edge", "origin", "mesh", "platform") else "platform",
                    role=tpl.replace("_", "-"),
                    vpn=NodeVpnConfig(
                        provider=str(cfg.get("vpn_provider") or "tailscale"),
                        overlay_ip=str(cfg.get("origin_vpn_ip") or "").strip() or None,
                    ),
                    domain=str(cfg.get("domain") or "").strip() or None,
                )
                registry.register_node(rec, overwrite=True)

    return {
        "kind": "node-graph",
        "synced_to_registry": sync_registry,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "summary": "Canvas graph validated. Add an Edge MX Proxy + Origin MTA pair to generate SMTP TCP:25 deployment artifacts.",
    }
