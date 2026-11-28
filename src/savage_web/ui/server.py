"""Pure-stdlib HTTP server & JSON API for the savage-web management UI."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from ..config import PlatformPaths
from ..connectivity import describe_tool_remediation, run_connectivity_checks
from ..credentials.metadata import CredentialPolicyStore, make_scoped_key_name
from ..credentials.store import KeyringVault
from ..credentials.workflow import MissingCredentialError, check_keys, ensure_secret
from ..pipeline.cloudflare import CloudflareClient, CloudflareError, build_cloudflare_plan
from ..pipeline.orchestrator import DeploymentOrchestrator, PipelineError
from ..providers import (
    PROVIDER_CREDENTIALS,
    PROVIDER_QUICK_LINKS,
    describe_credential_key,
)
from ..registry.models import (
    AssetRecord,
    CloudflareConfig,
    CloudRunConfig,
    DeploymentConfig,
    NodeRecord,
    NodeVpnConfig,
    OwnerRecord,
    RegistryValidationError,
    slugify_owner,
)
from ..registry.store import RegistryError, RegistryStore
from ..workflows import (
    NODE_GROUP_CONVENTIONS,
    NODE_PALETTE_GROUPS,
    SMART_CONNECT_MENU,
    CanvasGraphStore,
    InboundMxProxyRequest,
    WorkflowError,
    apply_inbound_mx_dns,
    build_from_canvas,
    build_inbound_mx_plan,
    discover_canvas_node,
    execute_canvas_node_action,
    list_workflows,
    read_workflow_runs,
    record_workflow_run,
    save_inbound_mx_nodes,
    verify_inbound_mx_proxy,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 1_048_576
DEFAULT_UI_SETTINGS: dict[str, Any] = {
    "theme": "dark",
    "refresh_interval_sec": 0,
    "probe_timeout_sec": 8,
    "default_region": "us-central1",
    "default_expiry_days": 90,
}


class SavageWebApp:
    """Backend service backing the savage-web HTTP API (never leaks raw secrets)."""

    def __init__(
        self,
        paths: PlatformPaths | None = None,
        *,
        registry: RegistryStore | None = None,
        vault: KeyringVault | None = None,
        policies: CredentialPolicyStore | None = None,
    ) -> None:
        self.paths = paths or PlatformPaths.discover()
        self.registry = registry or RegistryStore(self.paths.registry_file)
        self.vault = vault or KeyringVault()
        self.policies = policies or CredentialPolicyStore(self.paths.credential_policies_file)
        self.canvas_store = CanvasGraphStore(self.paths.canvas_graph_file)
        self.orchestrator = DeploymentOrchestrator(
            self.paths, registry=self.registry, vault=self.vault
        )

    def _settings_file(self) -> Path:
        return self.paths.state_dir / "ui_settings.json"

    def get_ui_settings(self) -> dict[str, Any]:
        settings = dict(DEFAULT_UI_SETTINGS)
        sf = self._settings_file()
        if sf.is_file():
            try:
                loaded = json.loads(sf.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    settings.update(loaded)
            except Exception:
                pass
        return settings

    def update_ui_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.get_ui_settings()
        if "theme" in payload and payload["theme"] in ("dark", "light"):
            current["theme"] = payload["theme"]
        if "refresh_interval_sec" in payload:
            val = int(payload["refresh_interval_sec"])
            if val < 0:
                raise ValueError("refresh_interval_sec must be >= 0")
            current["refresh_interval_sec"] = val
        if "probe_timeout_sec" in payload:
            t = int(payload["probe_timeout_sec"])
            if not (1 <= t <= 60):
                raise ValueError("probe_timeout_sec must be between 1 and 60")
            current["probe_timeout_sec"] = t
        if "default_region" in payload and str(payload["default_region"]).strip():
            current["default_region"] = str(payload["default_region"]).strip()
        if "default_expiry_days" in payload:
            d = payload["default_expiry_days"]
            current["default_expiry_days"] = int(d) if d not in (None, "", 0, "0") else None

        sf = self._settings_file()
        sf.parent.mkdir(parents=True, exist_ok=True)
        tmp = sf.with_suffix(".tmp")
        tmp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, sf)
        return current

    def _base_key_for_lookup(self, key: str) -> str:
        if "__" in key:
            return key.rsplit("__", 1)[-1]
        return key

    def _collect_credential_keys(self, policy_map: dict[str, Any]) -> list[str]:
        keys: list[str] = [spec.key for spec in PROVIDER_CREDENTIALS]
        for asset in self.registry.list_assets():
            for key in asset.required_credentials:
                if key not in keys:
                    keys.append(key)
        for pkey in sorted(policy_map.keys()):
            if pkey not in keys:
                keys.append(pkey)
        return keys

    def get_status(self) -> dict[str, Any]:
        reg = self.registry.load()
        policy_map = self.policies.load_all()
        key_report = check_keys(self._collect_credential_keys(policy_map), store=self.vault)
        node_groups = self.registry.group_nodes()
        return {
            "runtime": "docker" if os.path.exists("/.dockerenv") else "host",
            "organization": reg.organization.to_dict(),
            "owners": [o.to_dict() for o in reg.owners],
            "ui_settings": self.get_ui_settings(),
            "storage": self.vault.describe(),
            "provider_links": list(PROVIDER_QUICK_LINKS),
            "credentials": [
                {
                    **describe_credential_key(self._base_key_for_lookup(s.key)),
                    "key": s.key,
                    "base_key": self._base_key_for_lookup(s.key),
                    "present": s.present,
                    "source": s.source,
                    **policy_map.get(s.key, self.policies.get(s.key)).evaluate(),
                }
                for s in key_report.statuses
            ],
            "assets": [
                {**a.to_dict(), "owner_id": slugify_owner(a.owner)}
                for a in reg.assets
            ],
            "nodes": [
                {**n.to_dict(), "owner_id": slugify_owner(n.owner)}
                for n in reg.nodes
            ],
            "node_groups": node_groups,
            "node_conventions": NODE_GROUP_CONVENTIONS,
            "canvas": self.get_canvas(),
            "workflows": list_workflows(),
            "recent_deployments": self.orchestrator.read_recent_deployments(limit=15),
            "recent_workflow_runs": read_workflow_runs(self.paths.workflow_log_file, limit=15),
        }

    def register_owner(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        owner_id = str(payload.get("id") or "").strip() or slugify_owner(name)
        domain = str(payload.get("domain") or "").strip() or None
        overwrite = bool(payload.get("overwrite", False))
        record = OwnerRecord(id=owner_id, name=name, domain=domain)
        self.registry.register_owner(record, overwrite=overwrite)
        return record.to_dict()

    def list_assets(self) -> list[dict[str, Any]]:
        return [a.to_dict() for a in self.registry.list_assets()]

    def register_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        asset_id = str(payload.get("id") or "").strip()
        name = str(payload.get("name") or "").strip()
        asset_type = str(payload.get("asset_type") or "web-site").strip()
        role = str(payload.get("role") or "company-site").strip()
        repo_url = str(payload.get("repo_url") or "").strip()
        branch = str(payload.get("default_branch") or "main").strip()
        local_path = str(payload.get("local_path") or "").strip() or None
        owner = str(payload.get("owner") or "Tanukura").strip()
        status = str(payload.get("status") or "active").strip()
        description = str(payload.get("description") or "").strip()
        overwrite = bool(payload.get("overwrite", False))

        tags_raw = payload.get("tags")
        if isinstance(tags_raw, str):
            tags = tuple(t.strip() for t in tags_raw.split(",") if t.strip())
        elif isinstance(tags_raw, list):
            tags = tuple(str(t).strip() for t in tags_raw if str(t).strip())
        else:
            tags = ()

        req_creds_raw = payload.get("required_credentials")
        if isinstance(req_creds_raw, str):
            req_creds = [k.strip() for k in req_creds_raw.split(",") if k.strip()]
        else:
            req_creds = [str(k).strip() for k in (req_creds_raw or []) if str(k).strip()]
        domain = str(payload.get("domain") or "").strip()
        deployment: DeploymentConfig | None = None
        if domain:
            hosts_raw = payload.get("hosts")
            if isinstance(hosts_raw, str):
                hosts = tuple(h.strip() for h in hosts_raw.split(",") if h.strip())
            elif isinstance(hosts_raw, list):
                hosts = tuple(str(h).strip() for h in hosts_raw if str(h).strip())
            else:
                hosts = (domain, f"www.{domain}")
            if not hosts:
                hosts = (domain, f"www.{domain}")

            port_val = payload.get("port") or 8080
            try:
                port = int(port_val)
            except (TypeError, ValueError) as exc:
                raise RegistryValidationError(f"Invalid port: {port_val!r}") from exc

            deployment = DeploymentConfig(
                enabled=bool(payload.get("enabled", True)),
                cloud_run=CloudRunConfig(
                    project=str(payload.get("project") or "").strip() or None,
                    service=str(payload.get("service") or asset_id).strip(),
                    region=str(payload.get("region") or "us-central1").strip(),
                    port=port,
                    allow_unauthenticated=bool(payload.get("allow_unauthenticated", True)),
                    origin_host=str(payload.get("origin_host") or "").strip() or None,
                ),
                cloudflare=CloudflareConfig(
                    domain=domain,
                    hosts=hosts,
                    worker_name=str(payload.get("worker_name") or asset_id).strip(),
                    always_use_https=bool(payload.get("always_use_https", True)),
                    ssl_mode=str(payload.get("ssl_mode") or "strict").strip(),
                ),
            )
            if "CF_API_TOKEN" not in req_creds:
                req_creds.append("CF_API_TOKEN")

        record = AssetRecord(
            id=asset_id,
            name=name,
            asset_type=asset_type,
            role=role,
            repo_url=repo_url,
            default_branch=branch,
            local_path=local_path,
            owner=owner,
            status=status,
            description=description,
            required_credentials=tuple(req_creds),
            deployment=deployment,
            tags=tags,
        )
        self.registry.register_asset(record, overwrite=overwrite)
        return record.to_dict()

    def list_nodes(self) -> dict[str, Any]:
        return {
            "nodes": [
                {**n.to_dict(), "owner_id": slugify_owner(n.owner)}
                for n in self.registry.list_nodes()
            ],
            "grouped": self.registry.group_nodes(),
            "conventions": NODE_GROUP_CONVENTIONS,
        }

    def register_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        ports_raw = payload.get("listen_ports")
        if isinstance(ports_raw, str):
            ports = tuple(int(p.strip()) for p in ports_raw.split(",") if p.strip().isdigit())
        elif isinstance(ports_raw, list):
            ports = tuple(int(p) for p in ports_raw if str(p).isdigit() or isinstance(p, int))
        else:
            ports = (25,)

        linked_raw = payload.get("linked_asset_ids")
        if isinstance(linked_raw, str):
            linked = tuple(x.strip() for x in linked_raw.split(",") if x.strip())
        elif isinstance(linked_raw, list):
            linked = tuple(str(x).strip() for x in linked_raw if str(x).strip())
        else:
            linked = ()

        tags_raw = payload.get("tags")
        if isinstance(tags_raw, str):
            tags = tuple(t.strip() for t in tags_raw.split(",") if t.strip())
        elif isinstance(tags_raw, list):
            tags = tuple(str(t).strip() for t in tags_raw if str(t).strip())
        else:
            tags = ()

        vpn_raw = payload.get("vpn")
        if isinstance(vpn_raw, dict):
            vpn = NodeVpnConfig.from_dict(vpn_raw)
        else:
            vpn = NodeVpnConfig(
                provider=str(payload.get("vpn_provider") or "tailscale").strip(),
                overlay_ip=str(payload.get("overlay_ip") or "").strip() or None,
                subnet=str(payload.get("vpn_subnet") or "100.64.0.0/10").strip() or "100.64.0.0/10",
            )

        node = NodeRecord(
            id=str(payload.get("id") or "").strip(),
            name=str(payload.get("name") or "").strip(),
            group=str(payload.get("group") or "edge").strip(),
            role=str(payload.get("role") or "mx-proxy").strip(),
            owner=str(payload.get("owner") or "Tanukura").strip(),
            provider=str(payload.get("provider") or "gcp_free_tier").strip(),
            region=str(payload.get("region") or "").strip() or None,
            machine_type=str(payload.get("machine_type") or "").strip() or None,
            os_image=str(payload.get("os_image") or "").strip() or None,
            public_ipv4=str(payload.get("public_ipv4") or "").strip() or None,
            vpn=vpn,
            upstream_node_id=str(payload.get("upstream_node_id") or "").strip() or None,
            linked_asset_ids=linked,
            domain=str(payload.get("domain") or "").strip() or None,
            mx_subdomain=str(payload.get("mx_subdomain") or "").strip() or None,
            mta_type=str(payload.get("mta_type") or "").strip() or None,
            proxy_protocol=bool(payload.get("proxy_protocol", True)),
            listen_ports=ports,
            status=str(payload.get("status") or "planned").strip(),
            description=str(payload.get("description") or "").strip(),
            tags=tags,
        )
        self.registry.register_node(node, overwrite=bool(payload.get("overwrite", False)))
        return {**node.to_dict(), "owner_id": slugify_owner(node.owner)}

    def delete_node(self, node_id: str) -> dict[str, Any]:
        deleted = self.registry.delete_node(node_id)
        return {"ok": True, "id": node_id, "deleted": deleted}

    def list_workflows(self) -> dict[str, Any]:
        return {
            "workflows": list_workflows(),
            "recent_runs": read_workflow_runs(self.paths.workflow_log_file, limit=20),
        }

    def plan_inbound_mx(self, payload: dict[str, Any]) -> dict[str, Any]:
        req = InboundMxProxyRequest.from_payload(payload)
        plan = build_inbound_mx_plan(req, vault=self.vault)
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": "provision-inbound-mx-proxy",
                "action": "plan",
                "domain_name": req.domain_name,
                "mx_fqdn": req.mx_fqdn,
                "status": "ok" if not plan["preflight"]["blockers"] else "blocked",
            },
        )
        return plan

    def save_inbound_mx_nodes(self, payload: dict[str, Any]) -> dict[str, Any]:
        req = InboundMxProxyRequest.from_payload(payload)
        res = save_inbound_mx_nodes(self.registry, req)
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": "provision-inbound-mx-proxy",
                "action": "save-nodes",
                "domain_name": req.domain_name,
                "mx_fqdn": req.mx_fqdn,
                "status": "ok",
            },
        )
        return res

    def apply_inbound_mx_dns(self, payload: dict[str, Any]) -> dict[str, Any]:
        req = InboundMxProxyRequest.from_payload(payload)
        dry_run = bool(payload.get("dry_run", False))
        res = apply_inbound_mx_dns(req, vault=self.vault, dry_run=dry_run)
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": "provision-inbound-mx-proxy",
                "action": "apply-dns" + ("-dry-run" if dry_run else ""),
                "domain_name": req.domain_name,
                "mx_fqdn": req.mx_fqdn,
                "status": "ok",
            },
        )
        return res

    def verify_inbound_mx(self, payload: dict[str, Any]) -> dict[str, Any]:
        req = InboundMxProxyRequest.from_payload(payload)
        res = verify_inbound_mx_proxy(req, vault=self.vault)
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": "provision-inbound-mx-proxy",
                "action": "verify",
                "domain_name": req.domain_name,
                "mx_fqdn": req.mx_fqdn,
                "status": "ok" if res["overall_ok"] else "degraded",
            },
        )
        return res

    def get_canvas(
        self,
        *,
        graph_id: str | None = None,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "graph": self.canvas_store.load(graph_id=graph_id),
            "graphs": self.canvas_store.list_graphs(owner_id=owner_id),
            "palette_groups": list(NODE_PALETTE_GROUPS),
            "smart_connect_menu": list(SMART_CONNECT_MENU),
        }

    def save_canvas(self, payload: dict[str, Any]) -> dict[str, Any]:
        graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else payload
        saved = self.canvas_store.save(graph)
        return {
            "ok": True,
            "graph": saved,
            "graphs": self.canvas_store.list_graphs(),
        }

    def delete_canvas(self, graph_id: str) -> dict[str, Any]:
        deleted = self.canvas_store.delete_graph(graph_id)
        return {
            "ok": True,
            "deleted": deleted,
            "graph": self.canvas_store.load(),
            "graphs": self.canvas_store.list_graphs(),
        }

    def discover_canvas(self, payload: dict[str, Any]) -> dict[str, Any]:
        graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else self.canvas_store.load()
        node = payload.get("node")
        if not isinstance(node, dict):
            node_id = str(payload.get("node_id") or "").strip()
            node = next(
                (n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("id") == node_id),
                None,
            )
        if not isinstance(node, dict):
            raise ValueError("node or valid node_id is required for discovery")
        return discover_canvas_node(node, graph=graph, vault=self.vault, registry=self.registry)

    def build_canvas(self, payload: dict[str, Any]) -> dict[str, Any]:
        graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else self.canvas_store.load()
        sync_registry = bool(payload.get("sync_registry", False))
        res = build_from_canvas(
            graph,
            vault=self.vault,
            registry=self.registry,
            sync_registry=sync_registry,
            templates_dir=self.paths.templates_dir,
        )
        domain_name = (
            (res.get("plan") or {}).get("domain_name")
            or ((res.get("pipeline") or {}).get("cloudflare") or {}).get("domain")
            or "-"
        )
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": res.get("kind", "node-graph"),
                "action": "canvas-build" + ("-sync" if sync_registry else ""),
                "domain_name": domain_name,
                "mx_fqdn": (res.get("plan") or {}).get("mx_fqdn", "-"),
                "status": "ok",
            },
        )
        return res

    def action_canvas(self, payload: dict[str, Any]) -> dict[str, Any]:
        graph = payload.get("graph") if isinstance(payload.get("graph"), dict) else self.canvas_store.load()
        action = str(payload.get("action") or "").strip()
        if not action:
            raise ValueError("action is required")
        node = payload.get("node")
        if not isinstance(node, dict):
            node_id = str(payload.get("node_id") or "").strip()
            node = next(
                (n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("id") == node_id),
                None,
            )
        if not isinstance(node, dict):
            raise ValueError("node or valid node_id is required for action")
        res = execute_canvas_node_action(
            node,
            action,
            graph=graph,
            vault=self.vault,
            registry=self.registry,
            templates_dir=self.paths.templates_dir,
        )
        record_workflow_run(
            self.paths.workflow_log_file,
            {
                "workflow_id": "canvas-action",
                "action": action,
                "domain_name": (node.get("config") or {}).get("domain", "-"),
                "mx_fqdn": node.get("id", "-"),
                "status": "ok" if res.get("ok") else "info",
            },
        )
        return res

    def _parse_policy_kwargs(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_interval = payload.get("rotation_interval_days")
        interval: int | None = None
        if raw_interval not in (None, "", 0, "0"):
            interval = int(raw_interval)
        expires_at = str(payload.get("expires_at") or "").strip() or None
        clear_expiry = bool(payload.get("clear_expiry", False))
        auto_rotate = (
            bool(payload["auto_rotate"])
            if "auto_rotate" in payload and payload["auto_rotate"] is not None
            else None
        )
        raw_actions = payload.get("allowed_actions")
        if isinstance(raw_actions, str):
            allowed_actions = [a.strip() for a in raw_actions.split(",") if a.strip()]
        elif isinstance(raw_actions, list):
            allowed_actions = [str(a).strip() for a in raw_actions if str(a).strip()]
        else:
            allowed_actions = None

        return {
            "rotation_interval_days": interval,
            "expires_at": expires_at,
            "clear_expiry": clear_expiry,
            "auto_rotate": auto_rotate,
            "scope_type": str(payload.get("scope_type") or "").strip() or None,
            "owner_id": str(payload.get("owner_id") or "").strip() or None,
            "asset_id": str(payload.get("asset_id") or "").strip() or None,
            "clear_scope": bool(payload.get("clear_scope", False)),
            "ai_access": str(payload.get("ai_access") or "").strip() or None,
            "allowed_actions": allowed_actions,
            "require_human_approval": (
                bool(payload["require_human_approval"])
                if "require_human_approval" in payload
                and payload["require_human_approval"] is not None
                else None
            ),
            "cross_tenant_allowed": (
                bool(payload["cross_tenant_allowed"])
                if "cross_tenant_allowed" in payload
                and payload["cross_tenant_allowed"] is not None
                else None
            ),
        }

    def set_key(self, key: str, value: str, *, policy_payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = policy_payload or {}
        scope_type = str(payload.get("scope_type") or "").strip()
        owner_id = str(payload.get("owner_id") or "").strip() or None
        asset_id = str(payload.get("asset_id") or "").strip() or None
        target_key = key
        if scope_type in ("owner", "asset") and "__" not in key:
            target_key = make_scoped_key_name(
                key,
                owner_id=owner_id,
                asset_id=asset_id if scope_type == "asset" else None,
            )

        res = self.vault.set(target_key, value)
        if not res.ok:
            raise ValueError(res.error or "Failed to store credential")
        kwargs = self._parse_policy_kwargs(payload)
        policy = self.policies.upsert(res.key, mark_rotated=True, **kwargs)
        return {
            "ok": True,
            "key": res.key,
            "backends": list(res.backends),
            "policy": policy.evaluate(),
        }

    def update_key_policy(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        kwargs = self._parse_policy_kwargs(payload)
        policy = self.policies.upsert(key, **kwargs)
        return {"ok": True, "policy": policy.evaluate()}

    def delete_key(self, key: str) -> dict[str, Any]:
        removed = self.vault.delete(key)
        self.policies.delete(key)
        return {"ok": True, "key": key, "deleted": removed}

    def verify_cloudflare(self) -> dict[str, Any]:
        token = ensure_secret("CF_API_TOKEN", store=self.vault, prompt_if_missing=False)
        res = CloudflareClient(token).verify_token()
        expires_on = res.get("expires_on")
        if expires_on and not self.policies.get("CF_API_TOKEN").expires_at:
            try:
                self.policies.upsert("CF_API_TOKEN", expires_at=str(expires_on)[:10])
            except ValueError:
                pass
        return res

    def check_connectivity(self) -> dict[str, Any]:
        settings = self.get_ui_settings()
        return run_connectivity_checks(
            self.registry,
            self.vault,
            timeout=float(settings.get("probe_timeout_sec", 8)),
        )

    def cloudflare_status(self, asset_id: str) -> dict[str, Any]:
        asset = self.registry.get_asset(asset_id)
        if not asset.deployment:
            raise PipelineError(f"Asset '{asset_id}' has no Cloudflare deployment config")
        token = ensure_secret("CF_API_TOKEN", store=self.vault, prompt_if_missing=False)
        return CloudflareClient(token).get_status(asset.deployment.cloudflare.domain)

    def cloudflare_deploy(
        self, asset_id: str, *, dry_run: bool = False, origin_host: str | None = None
    ) -> dict[str, Any]:
        asset = self.registry.get_asset(asset_id)
        if not asset.deployment:
            raise PipelineError(f"Asset '{asset_id}' has no Cloudflare deployment config")
        origin = origin_host or asset.deployment.cloud_run.origin_host
        plan = build_cloudflare_plan(
            asset.deployment.cloudflare,
            origin_host=origin,
            local_repo_path=asset.local_path,
            templates_dir=self.paths.templates_dir,
        )
        if dry_run:
            return {"dry_run": True, **plan.to_dict()}
        if not origin:
            raise CloudflareError("Cloud Run origin_host is required before syncing Cloudflare")
        token = ensure_secret("CF_API_TOKEN", store=self.vault, prompt_if_missing=False)
        return CloudflareClient(token).deploy_site(
            asset.deployment.cloudflare,
            origin_host=origin,
            worker_script_path=Path(plan.worker_script_path),
        )

    def plan_site(self, asset_id: str) -> dict[str, Any]:
        return self.orchestrator.plan_site(asset_id, dry_run=True)

    def deploy_site(self, asset_id: str, options: dict[str, Any]) -> dict[str, Any]:
        return self.orchestrator.deploy_site(
            asset_id,
            dry_run=bool(options.get("dry_run", True)),
            pull_git=bool(options.get("pull_git", False)),
            skip_cloudrun=bool(options.get("skip_cloudrun", False)),
            skip_cloudflare=bool(options.get("skip_cloudflare", False)),
            origin_host_override=str(options.get("origin_host") or "").strip() or None,
            project_override=str(options.get("project") or "").strip() or None,
            prompt_missing_keys=False,
        )


class SavageWebHTTPHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving the single-page UI and JSON control-plane API."""

    def __init__(self, *args: Any, app: SavageWebApp, **kwargs: Any) -> None:
        self.app = app
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:",
        )

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        ctype, _ = mimetypes.guess_type(str(path))
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON request body must be an object")
        return data

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(
            exc,
            (RegistryError, RegistryValidationError, ValueError, PipelineError, WorkflowError),
        ):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        elif isinstance(exc, MissingCredentialError):
            self._send_json(
                HTTPStatus.PRECONDITION_REQUIRED,
                {"error": str(exc), "missing_keys": exc.missing_keys},
            )
        elif isinstance(exc, CloudflareError):
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
        else:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/healthz":
            body = b"ok"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/" or path == "/index.html":
            self._send_file(STATIC_DIR / "index.html")
            return

        if path.startswith("/static/"):
            rel = path.removeprefix("/static/")
            candidate = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in candidate.parents:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
                return
            self._send_file(candidate)
            return

        try:
            if path == "/api/status":
                self._send_json(HTTPStatus.OK, self.app.get_status())
                return
            if path == "/api/assets":
                self._send_json(HTTPStatus.OK, {"assets": self.app.list_assets()})
                return
            if path == "/api/nodes":
                self._send_json(HTTPStatus.OK, self.app.list_nodes())
                return
            if path == "/api/workflows":
                self._send_json(HTTPStatus.OK, self.app.list_workflows())
                return
            if path == "/api/canvas":
                qs = parse_qs(parsed.query)
                gid = (qs.get("graph_id") or [None])[0]
                oid = (qs.get("owner_id") or [None])[0]
                self._send_json(HTTPStatus.OK, self.app.get_canvas(graph_id=gid, owner_id=oid))
                return
            if path == "/api/settings":
                self._send_json(HTTPStatus.OK, self.app.get_ui_settings())
                return
            if path == "/api/connectivity":
                self._send_json(HTTPStatus.OK, self.app.check_connectivity())
                return
            if path.startswith("/api/tools/"):
                tool_name = unquote(path.removeprefix("/api/tools/"))
                self._send_json(HTTPStatus.OK, describe_tool_remediation(tool_name))
                return
            if path == "/api/cloudflare/verify":
                self._send_json(HTTPStatus.OK, self.app.verify_cloudflare())
                return
            if path.startswith("/api/assets/") and path.endswith("/plan"):
                asset_id = unquote(path.split("/")[3])
                self._send_json(HTTPStatus.OK, self.app.plan_site(asset_id))
                return
            if path.startswith("/api/assets/") and path.endswith("/cloudflare/status"):
                asset_id = unquote(path.split("/")[3])
                self._send_json(HTTPStatus.OK, self.app.cloudflare_status(asset_id))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            self._handle_error(exc)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
            if path == "/api/assets":
                created = self.app.register_asset(body)
                self._send_json(HTTPStatus.CREATED, created)
                return
            if path == "/api/nodes":
                created_node = self.app.register_node(body)
                self._send_json(HTTPStatus.CREATED, created_node)
                return
            if path == "/api/canvas":
                self._send_json(HTTPStatus.OK, self.app.save_canvas(body))
                return
            if path == "/api/canvas/discover":
                self._send_json(HTTPStatus.OK, self.app.discover_canvas(body))
                return
            if path == "/api/canvas/action":
                self._send_json(HTTPStatus.OK, self.app.action_canvas(body))
                return
            if path == "/api/canvas/build":
                self._send_json(HTTPStatus.OK, self.app.build_canvas(body))
                return
            if path == "/api/workflows/inbound-mx-proxy/plan":
                self._send_json(HTTPStatus.OK, self.app.plan_inbound_mx(body))
                return
            if path == "/api/workflows/inbound-mx-proxy/save-nodes":
                self._send_json(HTTPStatus.OK, self.app.save_inbound_mx_nodes(body))
                return
            if path == "/api/workflows/inbound-mx-proxy/apply-dns":
                self._send_json(HTTPStatus.OK, self.app.apply_inbound_mx_dns(body))
                return
            if path == "/api/workflows/inbound-mx-proxy/verify":
                self._send_json(HTTPStatus.OK, self.app.verify_inbound_mx(body))
                return
            if path == "/api/owners":
                created_owner = self.app.register_owner(body)
                self._send_json(HTTPStatus.CREATED, created_owner)
                return
            if path == "/api/settings":
                self._send_json(HTTPStatus.OK, self.app.update_ui_settings(body))
                return
            if path == "/api/keys":
                key = str(body.get("key") or "").strip()
                value = str(body.get("value") or "").strip()
                self._send_json(HTTPStatus.OK, self.app.set_key(key, value, policy_payload=body))
                return
            if path == "/api/keys/policy":
                key = str(body.get("key") or "").strip()
                self._send_json(HTTPStatus.OK, self.app.update_key_policy(key, body))
                return
            if path == "/api/connectivity":
                self._send_json(HTTPStatus.OK, self.app.check_connectivity())
                return
            if path == "/api/cloudflare/verify":
                self._send_json(HTTPStatus.OK, self.app.verify_cloudflare())
                return
            if path.startswith("/api/assets/") and path.endswith("/deploy"):
                asset_id = unquote(path.split("/")[3])
                self._send_json(HTTPStatus.OK, self.app.deploy_site(asset_id, body))
                return
            if path.startswith("/api/assets/") and path.endswith("/cloudflare/deploy"):
                asset_id = unquote(path.split("/")[3])
                res = self.app.cloudflare_deploy(
                    asset_id,
                    dry_run=bool(body.get("dry_run", True)),
                    origin_host=str(body.get("origin_host") or "").strip() or None,
                )
                self._send_json(HTTPStatus.OK, res)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            self._handle_error(exc)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/keys/"):
                key = unquote(path.removeprefix("/api/keys/"))
                self._send_json(HTTPStatus.OK, self.app.delete_key(key))
                return
            if path.startswith("/api/nodes/"):
                node_id = unquote(path.removeprefix("/api/nodes/"))
                self._send_json(HTTPStatus.OK, self.app.delete_node(node_id))
                return
            if path.startswith("/api/canvas/"):
                graph_id = unquote(path.removeprefix("/api/canvas/"))
                self._send_json(HTTPStatus.OK, self.app.delete_canvas(graph_id))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:
            self._handle_error(exc)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8780,
    *,
    paths: PlatformPaths | None = None,
    app: SavageWebApp | None = None,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer for the savage-web UI."""
    resolved_app = app or SavageWebApp(paths=paths)
    handler = partial(SavageWebHTTPHandler, app=resolved_app)
    return ThreadingHTTPServer((host, port), handler)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8780,
    *,
    open_browser: bool = False,
    paths: PlatformPaths | None = None,
) -> None:
    """Start the savage-web UI server until interrupted."""
    server = create_server(host=host, port=port, paths=paths)
    display_host = "127.0.0.1" if host == "0.0.0.0" else host
    url = f"http://{display_host}:{server.server_port}"
    print(f"savage-web UI listening on {url} (bound to {host}:{server.server_port})")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
