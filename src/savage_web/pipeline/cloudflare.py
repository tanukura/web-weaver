"""Cloudflare API v4 client for Worker routing, proxied DNS, and edge SSL alignment."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..registry.models import CloudflareConfig

CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"
PLACEHOLDER_AAAA = "100::"


class CloudflareError(RuntimeError):
    """Raised when a Cloudflare API call or configuration check fails."""


@dataclass(frozen=True)
class CloudflarePlan:
    """Preview of Cloudflare edge operations for a site."""

    domain: str
    hosts: tuple[str, ...]
    worker_name: str
    origin_host: str | None
    worker_script_path: str
    always_use_https: bool
    ssl_mode: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "hosts": list(self.hosts),
            "worker_name": self.worker_name,
            "origin_host": self.origin_host,
            "worker_script_path": self.worker_script_path,
            "always_use_https": self.always_use_https,
            "ssl_mode": self.ssl_mode,
        }


def resolve_worker_script_path(
    config: CloudflareConfig,
    *,
    local_repo_path: str | None,
    templates_dir: Path,
) -> Path:
    """Resolve the site's Worker JS path, falling back to the standard template."""
    if config.worker_script and local_repo_path:
        candidate = (Path(local_repo_path) / config.worker_script).resolve()
        if candidate.is_file():
            return candidate
    fallback = (templates_dir / "cloudflare-worker.js").resolve()
    if not fallback.is_file():
        raise CloudflareError(f"Default Cloudflare worker template missing: {fallback}")
    return fallback


def build_cloudflare_plan(
    config: CloudflareConfig,
    *,
    origin_host: str | None,
    local_repo_path: str | None,
    templates_dir: Path,
) -> CloudflarePlan:
    """Build a non-mutating summary of the Cloudflare Worker + DNS plan."""
    script_path = resolve_worker_script_path(
        config, local_repo_path=local_repo_path, templates_dir=templates_dir
    )
    return CloudflarePlan(
        domain=config.domain,
        hosts=config.hosts,
        worker_name=config.worker_name,
        origin_host=origin_host,
        worker_script_path=str(script_path),
        always_use_https=config.always_use_https,
        ssl_mode=config.ssl_mode,
    )


class CloudflareClient:
    """Thin Cloudflare API v4 client consuming an ephemeral bearer token in memory."""

    def __init__(self, api_token: str, *, api_base: str = CLOUDFLARE_API) -> None:
        clean = api_token.strip()
        if not clean:
            raise CloudflareError("Cloudflare API token cannot be empty")
        self._token = clean
        self.api_base = api_base.rstrip("/")

    def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        data: bytes | None = None,
        content_type: str = "application/json",
    ) -> Any:
        """Execute one authenticated Cloudflare REST request and return ``result``."""
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.api_base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self._token}")
        if data is not None:
            req.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as err:
            raw = err.read() or b"{}"
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                raise CloudflareError(f"{method} {path} returned HTTP {err.code}") from err
        except urllib.error.URLError as err:
            raise CloudflareError(f"{method} {path} network error: {err.reason}") from err

        if not payload.get("success"):
            msgs = "; ".join(
                f"{e.get('code')}: {e.get('message')}" for e in payload.get("errors", [])
            )
            raise CloudflareError(f"{method} {path} failed: {msgs or payload}")
        return payload["result"]

    def verify_token(self) -> dict[str, Any]:
        """Verify either a User API Token or an Account API Token."""
        try:
            res = self.call("GET", "/user/tokens/verify")
            return {**res, "token_scope": "user"}
        except CloudflareError as user_err:
            # Account-owned API tokens fail /user/tokens/verify (code 1000) and
            # verify via /accounts/<id>/tokens/verify or /zones access instead.
            try:
                accounts = self.call("GET", "/accounts?per_page=5")
            except CloudflareError:
                accounts = []
            for acct in accounts:
                acct_id = acct.get("id")
                if not acct_id:
                    continue
                try:
                    res = self.call("GET", f"/accounts/{acct_id}/tokens/verify")
                    return {**res, "token_scope": "account", "account_id": acct_id}
                except CloudflareError:
                    continue
            try:
                zones = self.call("GET", "/zones?per_page=1")
                if zones:
                    return {
                        "id": "zone-scoped",
                        "status": "active",
                        "token_scope": "account-or-zone",
                    }
            except CloudflareError:
                pass
            raise user_err

    def get_zone(self, domain: str) -> dict[str, Any]:
        """Look up the Cloudflare zone for ``domain``."""
        zones = self.call("GET", f"/zones?name={domain}")
        if not zones:
            raise CloudflareError(
                f"Domain '{domain}' is not visible to this Cloudflare token."
            )
        return zones[0]

    def list_records(self, zone_id: str, name: str | None = None) -> list[dict[str, Any]]:
        query = f"?name={name}&per_page=100" if name else "?per_page=100"
        return self.call("GET", f"/zones/{zone_id}/dns_records{query}")

    def list_routes(self, zone_id: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/zones/{zone_id}/workers/routes")

    def get_status(self, domain: str) -> dict[str, Any]:
        """Return read-only zone, DNS record, and Worker route summary."""
        z = self.get_zone(domain)
        return {
            "zone": {
                "id": z["id"],
                "name": z["name"],
                "status": z["status"],
                "plan": z.get("plan", {}).get("name"),
                "account": z.get("account", {}).get("name"),
                "name_servers": z.get("name_servers", []),
            },
            "dns_records": self.list_records(z["id"]),
            "worker_routes": self.list_routes(z["id"]),
        }

    def upload_worker(
        self,
        *,
        account_id: str,
        worker_name: str,
        worker_source: bytes,
        origin_host: str,
        canonical_host: str,
        compatibility_date: str = "2024-09-23",
    ) -> dict[str, Any]:
        """Upload ESM Worker module with ``ORIGIN`` and ``CANONICAL_HOST`` bindings."""
        boundary = uuid.uuid4().hex
        metadata = {
            "main_module": "worker.js",
            "compatibility_date": compatibility_date,
            "bindings": [
                {"type": "plain_text", "name": "ORIGIN", "text": origin_host},
                {"type": "plain_text", "name": "CANONICAL_HOST", "text": canonical_host},
            ],
        }
        parts = [
            ("metadata", "metadata.json", "application/json", json.dumps(metadata).encode("utf-8")),
            ("worker.js", "worker.js", "application/javascript+module", worker_source),
        ]
        body = bytearray()
        for name, filename, ctype, content in parts:
            header = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n"
            ).encode("utf-8")
            body.extend(header)
            body.extend(content)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode("utf-8"))

        return self.call(
            "PUT",
            f"/accounts/{account_id}/workers/scripts/{worker_name}",
            data=bytes(body),
            content_type=f"multipart/form-data; boundary={boundary}",
        )

    def ensure_routes(self, zone_id: str, hosts: tuple[str, ...], worker_name: str) -> list[str]:
        """Idempotently bind ``<host>/*`` Worker routes to ``worker_name``."""
        existing = {r["pattern"]: r for r in self.list_routes(zone_id)}
        actions: list[str] = []
        for host in hosts:
            pattern = f"{host}/*"
            route = existing.get(pattern)
            if route and route.get("script") == worker_name:
                actions.append(f"route {pattern}: ok")
            elif route:
                self.call(
                    "PUT",
                    f"/zones/{zone_id}/workers/routes/{route['id']}",
                    body={"pattern": pattern, "script": worker_name},
                )
                actions.append(f"route {pattern}: repointed -> {worker_name}")
            else:
                self.call(
                    "POST",
                    f"/zones/{zone_id}/workers/routes",
                    body={"pattern": pattern, "script": worker_name},
                )
                actions.append(f"route {pattern}: created -> {worker_name}")
        return actions

    def ensure_proxied_dns(
        self,
        zone_id: str,
        hosts: tuple[str, ...],
        worker_name: str,
        origin_host: str,
    ) -> list[str]:
        """Ensure each host has a proxied web record while preserving MX/TXT/mail records."""
        actions: list[str] = []
        for host in hosts:
            web_records = [
                r
                for r in self.list_records(zone_id, name=host)
                if r.get("type") in ("A", "AAAA", "CNAME")
            ]
            if web_records and all(r.get("proxied") for r in web_records):
                actions.append(f"dns {host}: ok (proxied)")
                continue
            for rec in web_records:
                self.call("DELETE", f"/zones/{zone_id}/dns_records/{rec['id']}")
                actions.append(
                    f"dns {host}: removed unproxied {rec['type']} {rec['content']}"
                )
            self.call(
                "POST",
                f"/zones/{zone_id}/dns_records",
                body={
                    "type": "AAAA",
                    "name": host,
                    "content": PLACEHOLDER_AAAA,
                    "proxied": True,
                    "ttl": 1,
                    "comment": f"Served by Worker {worker_name} -> Cloud Run ({origin_host})",
                },
            )
            actions.append(f"dns {host}: created proxied AAAA {PLACEHOLDER_AAAA}")
        return actions

    def try_update_setting(self, zone_id: str, setting: str, value: str) -> str:
        """Best-effort zone setting update (Always-HTTPS / SSL mode)."""
        try:
            self.call("PATCH", f"/zones/{zone_id}/settings/{setting}", body={"value": value})
            return f"setting {setting}={value}: applied"
        except CloudflareError as err:
            return f"setting {setting}={value}: skipped ({err})"

    def deploy_site(
        self,
        config: CloudflareConfig,
        *,
        origin_host: str,
        worker_script_path: Path,
    ) -> dict[str, Any]:
        """Idempotently deploy Worker -> routes -> proxied DNS -> SSL/HTTPS settings."""
        if not origin_host.strip():
            raise CloudflareError("origin_host is required to deploy Cloudflare Worker")
        z = self.get_zone(config.domain)
        account_id = z["account"]["id"]
        worker_bytes = worker_script_path.read_bytes()

        # Upload Worker first so missing Worker permissions fail before DNS mutations.
        self.upload_worker(
            account_id=account_id,
            worker_name=config.worker_name,
            worker_source=worker_bytes,
            origin_host=origin_host,
            canonical_host=config.domain,
            compatibility_date=config.compatibility_date,
        )
        actions: list[str] = [f"worker {config.worker_name}: uploaded (origin {origin_host})"]
        actions.extend(self.ensure_routes(z["id"], config.hosts, config.worker_name))
        actions.extend(
            self.ensure_proxied_dns(z["id"], config.hosts, config.worker_name, origin_host)
        )
        if config.always_use_https:
            actions.append(self.try_update_setting(z["id"], "always_use_https", "on"))
        if config.ssl_mode:
            actions.append(self.try_update_setting(z["id"], "ssl", config.ssl_mode))

        return {
            "domain": config.domain,
            "zone_id": z["id"],
            "zone_status": z["status"],
            "origin_host": origin_host,
            "worker_name": config.worker_name,
            "actions": actions,
        }

    def ensure_mx_proxy_dns(
        self,
        domain_name: str,
        *,
        mx_subdomain: str = "mx",
        edge_public_ip: str,
        priority: int = 10,
        ttl: int = 300,
    ) -> dict[str, Any]:
        """Idempotently upsert unproxied (DNS Only) A and MX records for inbound SMTP proxy."""
        clean_domain = domain_name.strip().rstrip(".")
        clean_sub = mx_subdomain.strip().rstrip(".")
        clean_ip = edge_public_ip.strip()
        if not clean_domain or not clean_sub or not clean_ip:
            raise CloudflareError("domain_name, mx_subdomain, and edge_public_ip are required")

        mx_fqdn = clean_sub if clean_sub.endswith(f".{clean_domain}") else f"{clean_sub}.{clean_domain}"
        zone = self.get_zone(clean_domain)
        zone_id = zone["id"]

        existing_a = [
            r
            for r in self.list_records(zone_id, name=mx_fqdn)
            if r.get("type") in ("A", "AAAA", "CNAME")
        ]
        existing_mx = [
            r for r in self.list_records(zone_id, name=clean_domain) if r.get("type") == "MX"
        ]
        rollback_snapshot = {
            "a_records": [
                {
                    "id": r.get("id"),
                    "type": r.get("type"),
                    "name": r.get("name"),
                    "content": r.get("content"),
                    "proxied": r.get("proxied"),
                    "ttl": r.get("ttl"),
                }
                for r in existing_a
            ],
            "mx_records": [
                {
                    "id": r.get("id"),
                    "type": r.get("type"),
                    "name": r.get("name"),
                    "content": r.get("content"),
                    "priority": r.get("priority"),
                    "ttl": r.get("ttl"),
                }
                for r in existing_mx
            ],
        }

        actions: list[str] = []

        # 1. Ensure A record for mx_fqdn -> edge_public_ip with proxied=False (Grey Cloud).
        matching_a = next((r for r in existing_a if r.get("type") == "A"), None)
        for rec in existing_a:
            if rec is not matching_a:
                self.call("DELETE", f"/zones/{zone_id}/dns_records/{rec['id']}")
                actions.append(f"dns {mx_fqdn}: removed conflicting {rec['type']} {rec['content']}")

        a_payload = {
            "type": "A",
            "name": mx_fqdn,
            "content": clean_ip,
            "ttl": ttl,
            "proxied": False,
            "comment": "Inbound MX TCP:25 edge proxy (DNS Only - never proxy SMTP)",
        }
        if matching_a:
            if (
                matching_a.get("content") == clean_ip
                and matching_a.get("proxied") is False
                and matching_a.get("ttl") == ttl
            ):
                actions.append(f"dns A {mx_fqdn}: ok ({clean_ip}, proxied=false)")
            else:
                self.call(
                    "PUT",
                    f"/zones/{zone_id}/dns_records/{matching_a['id']}",
                    body=a_payload,
                )
                actions.append(f"dns A {mx_fqdn}: updated -> {clean_ip} (proxied=false)")
        else:
            self.call("POST", f"/zones/{zone_id}/dns_records", body=a_payload)
            actions.append(f"dns A {mx_fqdn}: created -> {clean_ip} (proxied=false)")

        # 2. Ensure MX record for root domain -> mx_fqdn (priority 10).
        matching_mx = next(
            (r for r in existing_mx if str(r.get("content", "")).rstrip(".") == mx_fqdn),
            None,
        )
        mx_payload = {
            "type": "MX",
            "name": clean_domain,
            "content": mx_fqdn,
            "priority": priority,
            "ttl": ttl,
            "comment": f"Inbound SMTP edge proxy via {mx_fqdn}",
        }
        if matching_mx:
            if matching_mx.get("priority") == priority and matching_mx.get("ttl") == ttl:
                actions.append(f"dns MX {clean_domain}: ok ({priority} {mx_fqdn})")
            else:
                self.call(
                    "PUT",
                    f"/zones/{zone_id}/dns_records/{matching_mx['id']}",
                    body=mx_payload,
                )
                actions.append(f"dns MX {clean_domain}: updated -> {priority} {mx_fqdn}")
        else:
            for rec in existing_mx:
                self.call("DELETE", f"/zones/{zone_id}/dns_records/{rec['id']}")
                actions.append(f"dns MX {clean_domain}: removed prior MX {rec.get('content')}")
            self.call("POST", f"/zones/{zone_id}/dns_records", body=mx_payload)
            actions.append(f"dns MX {clean_domain}: created -> {priority} {mx_fqdn}")

        return {
            "domain": clean_domain,
            "mx_fqdn": mx_fqdn,
            "edge_public_ip": clean_ip,
            "priority": priority,
            "ttl": ttl,
            "proxied": False,
            "zone_id": zone_id,
            "zone_status": zone.get("status"),
            "actions": actions,
            "rollback_snapshot": rollback_snapshot,
        }
