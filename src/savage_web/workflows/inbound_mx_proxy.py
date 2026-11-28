"""Node-based Inbound MX Edge Proxy workflow (TCP:25 -> Overlay Mesh -> Origin MTA)."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from ..credentials.store import KeyringVault
from ..pipeline.cloudflare import CloudflareClient, CloudflareError
from ..registry.models import (
    GCP_FREE_TIER_REGIONS,
    VALID_MTA_TYPES,
    NodeRecord,
    NodeVpnConfig,
    slugify_owner,
)
from ..registry.store import RegistryStore
from .catalog import WorkflowError

FQDN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
)
LABEL_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")


@dataclass(frozen=True)
class InboundMxProxyRequest:
    """Validated parameters for provisioning an inbound SMTP TCP:25 passthrough proxy."""

    domain_name: str
    origin_vpn_ip: str
    mx_subdomain: str = "mx"
    edge_provider: str = "gcp_free_tier"
    edge_region: str = "us-central1"
    vpn_provider: str = "tailscale"
    origin_mta_type: str = "postfix"
    enable_proxy_protocol: bool = True
    edge_public_ip: str | None = None
    gcp_project: str | None = None
    owner: str = "Tanukura"
    edge_node_id: str | None = None
    origin_node_id: str | None = None
    linked_asset_id: str | None = None
    allow_paid_region: bool = False
    priority: int = 10
    ttl: int = 300

    @classmethod
    def from_payload(cls, raw: dict[str, Any]) -> InboundMxProxyRequest:
        domain = str(raw.get("domain_name") or "").strip().rstrip(".").lower()
        if not domain or not FQDN_RE.match(domain):
            raise WorkflowError(f"Invalid domain_name {domain!r}; expected a valid FQDN (e.g. fablforge.com)")

        mx_sub = str(raw.get("mx_subdomain") or "mx").strip().rstrip(".").lower()
        if not mx_sub or not all(LABEL_RE.match(part) for part in mx_sub.split(".")):
            raise WorkflowError(f"Invalid mx_subdomain {mx_sub!r}")

        edge_provider = str(raw.get("edge_provider") or "gcp_free_tier").strip()
        if edge_provider not in ("gcp_free_tier", "generic_vps"):
            raise WorkflowError(f"Invalid edge_provider {edge_provider!r}")

        edge_region = str(raw.get("edge_region") or "us-central1").strip()
        if not edge_region:
            edge_region = "us-central1"

        vpn_provider = str(raw.get("vpn_provider") or "tailscale").strip()
        if vpn_provider not in ("tailscale", "wireguard"):
            raise WorkflowError(f"Invalid vpn_provider {vpn_provider!r}")

        origin_vpn_ip = str(raw.get("origin_vpn_ip") or "").strip()
        try:
            ip_obj = ipaddress.IPv4Address(origin_vpn_ip)
        except ipaddress.AddressValueError as exc:
            raise WorkflowError(
                f"Invalid origin_vpn_ip {origin_vpn_ip!r}; expected an IPv4 overlay address (e.g. 100.64.0.10)"
            ) from exc
        if ip_obj.is_loopback:
            raise WorkflowError("origin_vpn_ip cannot be loopback (127.0.0.1); use the overlay mesh IP")

        origin_mta_type = str(raw.get("origin_mta_type") or "postfix").strip()
        if origin_mta_type not in VALID_MTA_TYPES:
            raise WorkflowError(
                f"Invalid origin_mta_type {origin_mta_type!r}; expected one of {sorted(VALID_MTA_TYPES)}"
            )

        raw_proxy_proto = raw.get("enable_proxy_protocol", True)
        if isinstance(raw_proxy_proto, str):
            enable_proxy = raw_proxy_proto.strip().lower() not in ("0", "false", "no", "off")
        else:
            enable_proxy = bool(raw_proxy_proto)

        edge_public_ip = str(raw.get("edge_public_ip") or "").strip() or None
        if edge_public_ip is not None:
            try:
                ipaddress.IPv4Address(edge_public_ip)
            except ipaddress.AddressValueError as exc:
                raise WorkflowError(f"Invalid edge_public_ip {edge_public_ip!r}") from exc

        priority = int(raw.get("priority") or 10)
        ttl = int(raw.get("ttl") or 300)
        if not (1 <= priority <= 65535):
            raise WorkflowError("MX priority must be between 1 and 65535")
        if ttl < 60:
            raise WorkflowError("DNS TTL must be >= 60 seconds")

        return cls(
            domain_name=domain,
            origin_vpn_ip=str(ip_obj),
            mx_subdomain=mx_sub,
            edge_provider=edge_provider,
            edge_region=edge_region,
            vpn_provider=vpn_provider,
            origin_mta_type=origin_mta_type,
            enable_proxy_protocol=enable_proxy,
            edge_public_ip=edge_public_ip,
            gcp_project=str(raw.get("gcp_project") or "").strip() or None,
            owner=str(raw.get("owner") or "Tanukura").strip() or "Tanukura",
            edge_node_id=str(raw.get("edge_node_id") or "").strip() or None,
            origin_node_id=str(raw.get("origin_node_id") or "").strip() or None,
            linked_asset_id=str(raw.get("linked_asset_id") or "").strip() or None,
            allow_paid_region=bool(raw.get("allow_paid_region", False)),
            priority=priority,
            ttl=ttl,
        )

    @property
    def mx_fqdn(self) -> str:
        if self.mx_subdomain.endswith(f".{self.domain_name}"):
            return self.mx_subdomain
        return f"{self.mx_subdomain}.{self.domain_name}"

    @property
    def effective_proxy_protocol(self) -> bool:
        if self.origin_mta_type == "generic_no_proxy_protocol":
            return False
        return self.enable_proxy_protocol

    @property
    def resolved_edge_node_id(self) -> str:
        return self.edge_node_id or slugify_owner(f"edge-mx-{self.domain_name}")

    @property
    def resolved_origin_node_id(self) -> str:
        return self.origin_node_id or slugify_owner(f"origin-mta-{self.domain_name}")


def _render_nginx_stream_conf(req: InboundMxProxyRequest) -> str:
    proxy_line = "    proxy_protocol on;" if req.effective_proxy_protocol else "    # proxy_protocol disabled for generic_no_proxy_protocol"
    return "\n".join(
        [
            "log_format smtp_stream '$remote_addr [$time_local] $protocol $status '",
            "                       '$bytes_sent $bytes_received $session_time '",
            "                       '\"$upstream_addr\"';",
            "",
            "server {",
            "    listen 25;",
            "    listen [::]:25;",
            "",
            f"    proxy_pass {req.origin_vpn_ip}:25;",
            "    proxy_connect_timeout 10s;",
            "    proxy_timeout 5m;",
            "",
            proxy_line,
            "",
            "    access_log /var/log/nginx/mx-stream-access.log smtp_stream;",
            "    error_log  /var/log/nginx/mx-stream-error.log warn;",
            "}",
            "",
        ]
    )


def _render_edge_bootstrap_script(req: InboundMxProxyRequest) -> str:
    stream_conf = _render_nginx_stream_conf(req).rstrip()
    if req.vpn_provider == "tailscale":
        vpn_install = (
            "if ! command -v tailscale >/dev/null 2>&1; then\n"
            "  curl -fsSL https://tailscale.com/install.sh | sh\n"
            "fi\n"
            "tailscale status >/dev/null 2>&1 || tailscale up ${TAILSCALE_AUTHKEY:+--authkey=\"$TAILSCALE_AUTHKEY\"} --hostname=\""
            + req.resolved_edge_node_id
            + "\""
        )
    else:
        vpn_install = (
            "apt-get update && apt-get install -y wireguard\n"
            "# Ensure /etc/wireguard/wg0.conf is installed, then:\n"
            "systemctl enable --now wg-quick@wg0"
        )

    return f"""#!/usr/bin/env bash
set -euo pipefail

# Inbound MX Edge Proxy Bootstrap ({req.mx_fqdn} -> {req.origin_vpn_ip}:25)
export DEBIAN_FRONTEND=noninteractive

{vpn_install}

echo "[Phase 2] Checking mesh reachability to origin ({req.origin_vpn_ip})..."
ping -c 3 -W 2 {req.origin_vpn_ip}

echo "[Phase 3] Installing Nginx + stream module (Layer-4 passthrough only; no MTA)..."
apt-get update && apt-get install -y nginx libnginx-mod-stream

mkdir -p /etc/nginx/streams-available /etc/nginx/streams-enabled
cat <<'EOF' > /etc/nginx/streams-available/mx-proxy.conf
{stream_conf}
EOF
ln -sf /etc/nginx/streams-available/mx-proxy.conf /etc/nginx/streams-enabled/mx-proxy.conf

if ! grep -q "streams-enabled/\\*.conf" /etc/nginx/nginx.conf; then
  cat <<'EOF' >> /etc/nginx/nginx.conf

stream {{
    include /etc/nginx/streams-enabled/*.conf;
}}
EOF
fi

nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "[Verify] Listening socket on TCP:25:"
ss -tlnp | grep ':25'
"""


def _render_origin_mta_config(req: InboundMxProxyRequest) -> dict[str, Any]:
    if req.origin_mta_type == "postfix":
        snippet = (
            "# /etc/postfix/main.cf\n"
            "# Use postscreen_upstream_proxy_protocol = haproxy if postscreen handles :25\n"
            "smtpd_upstream_proxy_protocol = haproxy\n"
            if req.effective_proxy_protocol
            else "# PROXY protocol disabled; ensure Postfix binds 0.0.0.0:25 or overlay IP\n"
        )
        return {
            "mta_type": "postfix",
            "proxy_protocol": req.effective_proxy_protocol,
            "config_file": "/etc/postfix/main.cf",
            "snippet": snippet,
            "reload_command": "systemctl reload postfix",
            "verify_log_command": "journalctl -u postfix -n 20",
        }
    if req.origin_mta_type == "stalwart":
        snippet = (
            "[server.listener.smtp]\n"
            'bind = ["0.0.0.0:25"]\n'
            'protocol = "smtp"\n'
            'proxy.trusted-networks = ["100.64.0.0/10"]\n'
            if req.effective_proxy_protocol
            else '[server.listener.smtp]\nbind = ["0.0.0.0:25"]\nprotocol = "smtp"\n'
        )
        return {
            "mta_type": "stalwart",
            "proxy_protocol": req.effective_proxy_protocol,
            "config_file": "config.toml",
            "snippet": snippet,
            "reload_command": "systemctl reload stalwart-mail",
            "verify_log_command": "journalctl -u stalwart-mail -n 20",
        }
    return {
        "mta_type": "generic_no_proxy_protocol",
        "proxy_protocol": False,
        "config_file": None,
        "snippet": (
            "# PROXY protocol is disabled on the edge stream proxy.\n"
            "# Warning: origin SPF/DNSBL checks will see the edge/tunnel IP instead of the sender IP."
        ),
        "reload_command": None,
        "verify_log_command": None,
    }


def _build_edge_compute_commands(req: InboundMxProxyRequest) -> list[list[str]]:
    if req.edge_provider != "gcp_free_tier":
        return []
    vm_name = req.resolved_edge_node_id
    addr_name = f"{vm_name}-ip"
    zone = f"{req.edge_region}-a"
    project_args = ["--project", req.gcp_project] if req.gcp_project else []
    return [
        [
            "gcloud",
            "compute",
            "addresses",
            "create",
            addr_name,
            f"--region={req.edge_region}",
            "--network-tier=STANDARD",
            *project_args,
        ],
        [
            "gcloud",
            "compute",
            "instances",
            "create",
            vm_name,
            f"--zone={zone}",
            "--machine-type=e2-micro",
            "--boot-disk-type=pd-standard",
            "--boot-disk-size=10GB",
            "--image-family=debian-12",
            "--image-project=debian-cloud",
            "--network-tier=STANDARD",
            f"--address={addr_name}",
            "--tags=mx-edge,smtp-ingress",
            *project_args,
        ],
        [
            "gcloud",
            "compute",
            "firewall-rules",
            "create",
            f"allow-smtp-ingress-{vm_name}",
            "--direction=INGRESS",
            "--action=ALLOW",
            "--rules=tcp:25",
            "--source-ranges=0.0.0.0/0",
            "--target-tags=smtp-ingress",
            *project_args,
        ],
    ]


def build_node_pair(req: InboundMxProxyRequest) -> dict[str, NodeRecord]:
    """Construct the linked Edge & Origin NodeRecord convention objects."""
    edge_id = req.resolved_edge_node_id
    origin_id = req.resolved_origin_node_id
    linked = (req.linked_asset_id,) if req.linked_asset_id else ()

    edge_node = NodeRecord(
        id=edge_id,
        name=f"Edge MX Proxy · {req.mx_fqdn}",
        group="edge",
        role="mx-proxy",
        owner=req.owner,
        provider=req.edge_provider,
        region=req.edge_region,
        machine_type="e2-micro" if req.edge_provider == "gcp_free_tier" else "vps",
        os_image="debian-12",
        public_ipv4=req.edge_public_ip,
        vpn=NodeVpnConfig(provider=req.vpn_provider, overlay_ip=None, subnet="100.64.0.0/10"),
        upstream_node_id=origin_id,
        linked_asset_ids=linked,
        domain=req.domain_name,
        mx_subdomain=req.mx_subdomain,
        mta_type=req.origin_mta_type,
        proxy_protocol=req.effective_proxy_protocol,
        listen_ports=(25,),
        status="active" if req.edge_public_ip else "planned",
        description=f"Zero-storage Layer-4 TCP:25 Nginx stream proxy forwarding to {req.origin_vpn_ip}:25.",
        tags=("mx-proxy", "smtp-25", req.edge_provider, req.vpn_provider),
    )

    origin_node = NodeRecord(
        id=origin_id,
        name=f"Origin MTA · {req.domain_name}",
        group="origin",
        role="origin-mta",
        owner=req.owner,
        provider="on_prem",
        region=None,
        machine_type=None,
        os_image="linux",
        public_ipv4=None,
        vpn=NodeVpnConfig(
            provider=req.vpn_provider,
            overlay_ip=req.origin_vpn_ip,
            subnet="100.64.0.0/10",
        ),
        upstream_node_id=None,
        linked_asset_ids=linked,
        domain=req.domain_name,
        mx_subdomain=req.mx_subdomain,
        mta_type=req.origin_mta_type,
        proxy_protocol=req.effective_proxy_protocol,
        listen_ports=(25,),
        status="active",
        description=f"Origin {req.origin_mta_type} MTA terminating STARTTLS over {req.vpn_provider} ({req.origin_vpn_ip}:25).",
        tags=("origin-mta", req.origin_mta_type, req.vpn_provider),
    )
    return {"edge_node": edge_node, "origin_node": origin_node}


def build_inbound_mx_plan(
    req: InboundMxProxyRequest,
    *,
    vault: KeyringVault | None = None,
) -> dict[str, Any]:
    """Run pre-flight validation and build the full node-based MX provisioning plan."""
    warnings: list[str] = []
    blockers: list[str] = []

    free_tier_ok = True
    if req.edge_provider == "gcp_free_tier" and req.edge_region not in GCP_FREE_TIER_REGIONS:
        free_tier_ok = False
        msg = (
            f"Region '{req.edge_region}' is outside GCP Always Free regions "
            f"{list(GCP_FREE_TIER_REGIONS)} and may incur compute charges."
        )
        if req.allow_paid_region:
            warnings.append(msg)
        else:
            blockers.append(msg)

    origin_ip_obj = ipaddress.IPv4Address(req.origin_vpn_ip)
    if req.vpn_provider == "tailscale" and origin_ip_obj not in TAILSCALE_CGNAT:
        warnings.append(
            f"origin_vpn_ip {req.origin_vpn_ip} is outside Tailscale CGNAT range 100.64.0.0/10."
        )

    if req.origin_mta_type == "generic_no_proxy_protocol":
        warnings.append(
            "generic_no_proxy_protocol selected: proxy_protocol is disabled on Edge Nginx. "
            "Origin SPF/RBL checks will observe the edge/tunnel IP instead of the remote sender."
        )

    cf_token_present = bool(vault.get("CF_API_TOKEN")) if vault else False
    if not cf_token_present:
        warnings.append("CF_API_TOKEN is not stored in vault; DNS sync will output manual records.")

    if not req.edge_public_ip:
        warnings.append(
            "edge_public_ip is not yet set; provision the Edge VM static IPv4 first before applying Cloudflare DNS."
        )

    node_pair = build_node_pair(req)
    compute_cmds = _build_edge_compute_commands(req)
    ip_placeholder = req.edge_public_ip or "<EDGE_PUBLIC_IP>"

    return {
        "workflow_id": "provision-inbound-mx-proxy",
        "domain_name": req.domain_name,
        "mx_fqdn": req.mx_fqdn,
        "preflight": {
            "ready_to_apply_dns": bool(req.edge_public_ip and cf_token_present and not blockers),
            "free_tier_compliant": free_tier_ok,
            "cf_token_present": cf_token_present,
            "blockers": blockers,
            "warnings": warnings,
        },
        "topology": {
            "diagram": (
                f"[External Sender MTA :25/STARTTLS] -> "
                f"[Edge VM ({req.resolved_edge_node_id} / {ip_placeholder})] -> "
                f"[{req.vpn_provider} ({req.origin_vpn_ip}:25)] -> "
                f"[Origin MTA ({req.origin_mta_type})]"
            ),
            "effective_proxy_protocol": req.effective_proxy_protocol,
            "tls_termination": "origin-mta (STARTTLS passthrough)",
            "edge_mail_spool": "none (Layer-4 stream only)",
        },
        "nodes": {
            "edge": node_pair["edge_node"].to_dict(),
            "origin": node_pair["origin_node"].to_dict(),
        },
        "artifacts": {
            "edge_compute_commands": [" ".join(c) for c in compute_cmds],
            "edge_nginx_stream_conf": _render_nginx_stream_conf(req),
            "edge_bootstrap_script": _render_edge_bootstrap_script(req),
            "origin_mta_config": _render_origin_mta_config(req),
            "dns_records": [
                {
                    "type": "A",
                    "name": req.mx_fqdn,
                    "content": ip_placeholder,
                    "ttl": req.ttl,
                    "proxied": False,
                    "note": "MUST be Grey Cloud (DNS Only) — Cloudflare HTTP proxy drops TCP port 25.",
                },
                {
                    "type": "MX",
                    "name": req.domain_name,
                    "content": req.mx_fqdn,
                    "priority": req.priority,
                    "ttl": req.ttl,
                },
            ],
            "verification_commands": [
                "ss -tlnp | grep ':25'",
                f"dig +short MX {req.domain_name}",
                f"dig +short A {req.mx_fqdn}",
                f"nc -w 5 -vz {req.mx_fqdn} 25",
            ],
            "rollback_plan": [
                "Restore pre-flight MX and A DNS records captured before DNS mutation.",
                "Stop Nginx on Edge VM (`systemctl stop nginx`) to avoid bouncing inbound mail while debugging.",
                "Inspect `/var/log/nginx/mx-stream-error.log` and origin MTA logs (`journalctl -u postfix -n 20`).",
            ],
        },
    }


def save_inbound_mx_nodes(
    registry: RegistryStore,
    req: InboundMxProxyRequest,
) -> dict[str, Any]:
    """Persist the linked Edge and Origin nodes into ``registry/assets.json``."""
    pair = build_node_pair(req)
    registry.register_node(pair["origin_node"], overwrite=True)
    registry.register_node(pair["edge_node"], overwrite=True)
    return {
        "saved": True,
        "edge_node": pair["edge_node"].to_dict(),
        "origin_node": pair["origin_node"].to_dict(),
    }


def apply_inbound_mx_dns(
    req: InboundMxProxyRequest,
    *,
    vault: KeyringVault,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Upsert unproxied A and MX records in Cloudflare with a pre-flight rollback snapshot."""
    if not req.edge_public_ip:
        raise WorkflowError("edge_public_ip is required to upsert Cloudflare A and MX DNS records")

    if dry_run:
        return {
            "dry_run": True,
            "domain_name": req.domain_name,
            "mx_fqdn": req.mx_fqdn,
            "edge_public_ip": req.edge_public_ip,
            "priority": req.priority,
            "ttl": req.ttl,
            "proxied": False,
        }

    token = vault.get("CF_API_TOKEN")
    if not token:
        raise WorkflowError("CF_API_TOKEN is missing from vault; store it before applying DNS")

    try:
        client = CloudflareClient(token)
        result = client.ensure_mx_proxy_dns(
            req.domain_name,
            mx_subdomain=req.mx_subdomain,
            edge_public_ip=req.edge_public_ip,
            priority=req.priority,
            ttl=req.ttl,
        )
    except CloudflareError as exc:
        raise WorkflowError(str(exc)) from exc

    return {"dry_run": False, **result}


def _doh_lookup(name: str, rtype: str) -> dict[str, Any]:
    url = f"https://cloudflare-dns.com/dns-query?name={name}&type={rtype}"
    req = urllib.request.Request(url, headers={"Accept": "application/dns-json", "User-Agent": "savage-web/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.load(resp)
        answers = [
            {"name": a.get("name"), "data": a.get("data"), "ttl": a.get("TTL")}
            for a in data.get("Answer", [])
        ]
        return {"ok": bool(answers), "answers": answers}
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "answers": [], "error": str(exc)}


def _probe_smtp_banner(host: str, port: int = 25, timeout: float = 5.0) -> dict[str, Any]:
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            raw = sock.recv(512).decode("utf-8", errors="replace").strip()
            banner_ok = raw.startswith("220")
            return {
                "reachable": True,
                "banner_ok": banner_ok,
                "banner": raw,
            }
    except OSError as exc:
        return {
            "reachable": False,
            "banner_ok": False,
            "error": str(exc),
        }


def verify_inbound_mx_proxy(
    req: InboundMxProxyRequest,
    *,
    vault: KeyringVault | None = None,
) -> dict[str, Any]:
    """Verify Cloudflare proxy-disabled A/MX records, public DNS resolution, and TCP:25 banner."""
    mx_dns = _doh_lookup(req.mx_fqdn, "A")
    root_mx = _doh_lookup(req.domain_name, "MX")

    cf_check: dict[str, Any] = {"checked": False}
    token = vault.get("CF_API_TOKEN") if vault else None
    if token:
        try:
            client = CloudflareClient(token)
            zone = client.get_zone(req.domain_name)
            a_recs = [
                r
                for r in client.list_records(zone["id"], name=req.mx_fqdn)
                if r.get("type") == "A"
            ]
            mx_recs = [
                r
                for r in client.list_records(zone["id"], name=req.domain_name)
                if r.get("type") == "MX"
            ]
            cf_check = {
                "checked": True,
                "a_record_present": bool(a_recs),
                "a_record_unproxied": all(r.get("proxied") is False for r in a_recs) if a_recs else False,
                "a_record_ips": [r.get("content") for r in a_recs],
                "mx_targets": [
                    {"content": r.get("content"), "priority": r.get("priority")} for r in mx_recs
                ],
            }
        except CloudflareError as exc:
            cf_check = {"checked": True, "error": str(exc)}

    target_host = req.edge_public_ip or req.mx_fqdn
    smtp_probe = _probe_smtp_banner(target_host, port=25, timeout=5.0)

    a_matches_ip = True
    if req.edge_public_ip and mx_dns.get("answers"):
        a_matches_ip = any(a.get("data") == req.edge_public_ip for a in mx_dns["answers"])

    mx_points_to_fqdn = any(
        req.mx_fqdn in str(a.get("data", "")) for a in root_mx.get("answers", [])
    )

    overall_ok = bool(
        mx_dns["ok"]
        and a_matches_ip
        and mx_points_to_fqdn
        and smtp_probe["reachable"]
        and smtp_probe["banner_ok"]
        and (not cf_check.get("checked") or cf_check.get("a_record_unproxied", False))
    )

    return {
        "workflow_id": "provision-inbound-mx-proxy",
        "domain_name": req.domain_name,
        "mx_fqdn": req.mx_fqdn,
        "overall_ok": overall_ok,
        "checks": {
            "dns_a": {**mx_dns, "matches_edge_ip": a_matches_ip},
            "dns_mx": {**root_mx, "points_to_mx_fqdn": mx_points_to_fqdn},
            "cloudflare_dns_only": cf_check,
            "smtp_port_25": {"target": target_host, **smtp_probe},
        },
    }
