"""Operator CLI entrypoints for savage-web."""

from __future__ import annotations

import argparse
import getpass
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .config import PlatformPaths
from .credentials.metadata import CredentialPolicyStore
from .credentials.store import KeyringVault
from .credentials.workflow import MissingCredentialError, check_keys, ensure_secret
from .pipeline.cloudflare import CloudflareClient, CloudflareError, build_cloudflare_plan
from .pipeline.orchestrator import DeploymentOrchestrator, PipelineError
from .providers import PROVIDER_CREDENTIALS, describe_credential_key
from .registry.models import (
    VALID_ASSET_TYPES,
    VALID_NODE_GROUPS,
    VALID_NODE_PROVIDERS,
    VALID_NODE_STATUSES,
    VALID_STATUSES,
    AssetRecord,
    CloudflareConfig,
    CloudRunConfig,
    DeploymentConfig,
    NodeRecord,
    NodeVpnConfig,
)
from .registry.store import RegistryError, RegistryStore
from .ui.server import run_server
from .workflows import (
    InboundMxProxyRequest,
    WorkflowError,
    apply_inbound_mx_dns,
    build_inbound_mx_plan,
    list_workflows,
    save_inbound_mx_nodes,
    verify_inbound_mx_proxy,
)


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2))


def _collect_keys_for_site(registry: RegistryStore, site_id: str | None, extra: list[str]) -> list[str]:
    keys: list[str] = []
    if site_id:
        asset = registry.get_asset(site_id)
        keys.extend(asset.required_credentials)
    else:
        keys.extend(spec.key for spec in PROVIDER_CREDENTIALS)
        for asset in registry.list_assets():
            keys.extend(asset.required_credentials)
    keys.extend(extra)
    deduped: list[str] = []
    for k in keys:
        clean = k.strip()
        if clean and clean not in deduped:
            deduped.append(clean)
    return deduped


def _cmd_init(args: argparse.Namespace, paths: PlatformPaths, vault: KeyringVault) -> int:
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    registry = RegistryStore.initialize_default(paths.registry_file)
    reg_doc = registry.load()
    all_keys = _collect_keys_for_site(registry, None, [])
    key_report = check_keys(all_keys, store=vault)
    tools = {
        "git": bool(shutil.which("git")),
        "gcloud": bool(shutil.which("gcloud")),
        "gh": bool(shutil.which("gh")),
    }
    payload = {
        "repo_root": str(paths.repo_root),
        "registry_file": str(paths.registry_file),
        "state_dir": str(paths.state_dir),
        "organization": reg_doc.organization.to_dict(),
        "assets_count": len(reg_doc.assets),
        "tools": tools,
        "storage": vault.describe(),
        "credentials": [
            {
                **describe_credential_key(s.key),
                "present": s.present,
                "source": s.source,
            }
            for s in key_report.statuses
        ],
    }
    if args.json:
        _print_json(payload)
        return 0

    print(f"savage-web initialized ({reg_doc.organization.name} / {reg_doc.organization.domain})")
    print(f"  repo root:    {paths.repo_root}")
    print(f"  registry:     {paths.registry_file} ({len(reg_doc.assets)} assets)")
    print(f"  state dir:    {paths.state_dir}")
    print(f"  vault:        {payload['storage']['native_backend']}")
    print(
        "  tools:        "
        + ", ".join(f"{name}={'ok' if ok else 'missing'}" for name, ok in tools.items())
    )
    print("  credentials:")
    for st in key_report.statuses:
        meta = describe_credential_key(st.key)
        if st.present:
            state_str = f"present ({st.source})"
        else:
            url_note = f" -> {meta['manage_url']}" if meta.get("manage_url") else ""
            state_str = f"MISSING (run: savage-web keys set {st.key}{url_note})"
        print(f"    - {st.key}: {state_str}")
    return 0


def _cmd_status(args: argparse.Namespace, paths: PlatformPaths, vault: KeyringVault) -> int:
    registry = RegistryStore(paths.registry_file)
    policy_store = CredentialPolicyStore(paths.credential_policies_file)
    orchestrator = DeploymentOrchestrator(paths, registry=registry, vault=vault)
    reg_doc = registry.load()
    all_keys = _collect_keys_for_site(registry, None, [])
    key_report = check_keys(all_keys, store=vault)
    policies = policy_store.load_all()
    recent = orchestrator.read_recent_deployments(limit=5)
    tools = {
        "git": bool(shutil.which("git")),
        "gcloud": bool(shutil.which("gcloud")),
        "gh": bool(shutil.which("gh")),
    }
    cred_rows = [
        {
            **describe_credential_key(s.key),
            "present": s.present,
            "source": s.source,
            **(policies[s.key].evaluate() if s.key in policies else {"expires_at": None, "rotation_interval_days": None, "auto_rotate": False, "days_remaining": None, "expiration_status": "unset"}),
        }
        for s in key_report.statuses
    ]
    payload = {
        "organization": reg_doc.organization.to_dict(),
        "tools": tools,
        "assets": [
            {
                "id": a.id,
                "asset_type": a.asset_type,
                "status": a.status,
                "deployable": bool(a.deployment and a.deployment.enabled),
            }
            for a in reg_doc.assets
        ],
        "credentials": cred_rows,
        "recent_deployments": recent,
    }
    if args.json:
        _print_json(payload)
        return 0

    print(f"Organization: {reg_doc.organization.name} ({reg_doc.organization.domain})")
    print("Tools: " + ", ".join(f"{k}={'ok' if v else 'missing'}" for k, v in tools.items()))
    print("Assets:")
    for a in reg_doc.assets:
        tag = "deployable" if (a.deployment and a.deployment.enabled) else "tracked"
        print(f"  - {a.id:16} [{a.asset_type}] ({a.status}, {tag}) -> {a.repo_url}")
    print("Credentials:")
    for c in cred_rows:
        exp_note = f"expires {c['expires_at']} ({c['days_remaining']}d)" if c.get("expires_at") else "no-expiry"
        rot_note = "auto-rotate=on" if c.get("auto_rotate") else "auto-rotate=off"
        print(f"  - {c['key']:18} {'PRESENT' if c['present'] else 'MISSING':8} ({exp_note}, {rot_note})")
    print(f"Recent deployments: {len(recent)}")
    return 0


def _cmd_keys(args: argparse.Namespace, paths: PlatformPaths, vault: KeyringVault) -> int:
    if args.keys_cmd == "backends":
        info = vault.describe()
        if args.json:
            _print_json(info)
        else:
            for k, v in info.items():
                print(f"{k}: {v}")
        return 0

    if args.keys_cmd == "check":
        registry = RegistryStore(paths.registry_file)
        policy_store = CredentialPolicyStore(paths.credential_policies_file)
        policies = policy_store.load_all()
        keys = (
            list(args.keys)
            if args.keys
            else _collect_keys_for_site(registry, args.site, [])
        )
        report = check_keys(keys, store=vault)
        payload = {
            "all_present": report.all_present,
            "missing_keys": report.missing_keys,
            "statuses": [
                {
                    **describe_credential_key(s.key),
                    "present": s.present,
                    "source": s.source,
                    **(
                        policies[s.key].evaluate()
                        if s.key in policies
                        else {
                            "expires_at": None,
                            "rotation_interval_days": None,
                            "auto_rotate": False,
                            "days_remaining": None,
                            "expiration_status": "unset",
                        }
                    ),
                }
                for s in report.statuses
            ],
        }
        if args.json:
            _print_json(payload)
        else:
            for s in payload["statuses"]:
                label = f"OK ({s['source']})" if s["present"] else "MISSING"
                exp = f" | expires {s['expires_at']} ({s['days_remaining']}d)" if s.get("expires_at") else ""
                print(f"{s['key']}: {label}{exp}")
        return 0 if report.all_present else 2

    if args.keys_cmd == "set":
        if args.stdin:
            secret_val = sys.stdin.read().strip()
        else:
            secret_val = getpass.getpass(f"Enter secret value for {args.key} (input hidden): ").strip()
        if not secret_val:
            print("error: secret value cannot be empty", file=sys.stderr)
            return 1
        res = vault.set(args.key, secret_val)
        if not res.ok:
            print(f"error: {res.error}", file=sys.stderr)
            return 1
        policy_store = CredentialPolicyStore(paths.credential_policies_file)
        policy = policy_store.upsert(
            res.key,
            rotation_interval_days=args.expires_days,
            expires_at=args.expires_at,
            auto_rotate=args.auto_rotate,
            mark_rotated=True,
        )
        print(f"Stored '{res.key}' in: {', '.join(res.backends)}")
        if policy.expires_at or policy.auto_rotate:
            print(f"Policy: expires={policy.expires_at or 'none'}, auto_rotate={policy.auto_rotate}")
        return 0

    if args.keys_cmd == "policy":
        policy_store = CredentialPolicyStore(paths.credential_policies_file)
        policy = policy_store.upsert(
            args.key,
            rotation_interval_days=args.expires_days,
            expires_at=args.expires_at,
            clear_expiry=args.clear_expiry,
            auto_rotate=args.auto_rotate,
        )
        evaluated = policy.evaluate()
        if args.json:
            _print_json(evaluated)
        else:
            print(
                f"{evaluated['key']}: expires={evaluated['expires_at'] or 'none'} "
                f"interval={evaluated['rotation_interval_days'] or 'none'} "
                f"auto_rotate={evaluated['auto_rotate']}"
            )
        return 0

    if args.keys_cmd == "delete":
        removed = vault.delete(args.key)
        CredentialPolicyStore(paths.credential_policies_file).delete(args.key)
        print(f"{'Deleted' if removed else 'Not found'}: {args.key}")
        return 0

    return 1


def _cmd_assets(args: argparse.Namespace, paths: PlatformPaths) -> int:
    registry = RegistryStore(paths.registry_file)
    if args.assets_cmd == "list":
        assets = registry.list_assets(
            asset_type=args.type,
            deployable_only=args.deployable,
        )
        if args.json:
            _print_json([a.to_dict() for a in assets])
            return 0
        for a in assets:
            domain = a.deployment.cloudflare.domain if a.deployment else "-"
            print(f"{a.id:18} {a.asset_type:17} {a.status:10} {domain:20} {a.repo_url}")
        return 0

    if args.assets_cmd == "show":
        asset = registry.get_asset(args.id)
        if args.json:
            _print_json(asset.to_dict())
            return 0
        print(f"ID:          {asset.id}")
        print(f"Name:        {asset.name}")
        print(f"Type:        {asset.asset_type} ({asset.role})")
        print(f"Owner:       {asset.owner}")
        print(f"Status:      {asset.status}")
        print(f"Repo URL:    {asset.repo_url} (branch: {asset.default_branch})")
        print(f"Local Path:  {asset.local_path or '-'}")
        print(f"Credentials: {', '.join(asset.required_credentials) or '-'}")
        if asset.deployment:
            cr = asset.deployment.cloud_run
            cf = asset.deployment.cloudflare
            print(f"Cloud Run:   {cr.service} ({cr.region}, port {cr.port}, origin={cr.origin_host or 'auto'})")
            print(f"Cloudflare:  {cf.domain} -> worker {cf.worker_name} ({', '.join(cf.hosts)})")
        return 0

    if args.assets_cmd == "register":
        deployment = None
        req_creds = list(args.credentials or [])
        if args.domain:
            service = args.service or args.id
            worker = args.worker or args.id
            hosts = tuple(args.hosts) if args.hosts else (args.domain, f"www.{args.domain}")
            deployment = DeploymentConfig(
                cloud_run=CloudRunConfig(
                    project=args.project,
                    service=service,
                    region=args.region,
                    port=args.port,
                    allow_unauthenticated=True,
                    origin_host=args.origin_host,
                ),
                cloudflare=CloudflareConfig(
                    domain=args.domain,
                    hosts=hosts,
                    worker_name=worker,
                ),
            )
            if "CF_API_TOKEN" not in req_creds:
                req_creds.append("CF_API_TOKEN")

        record = AssetRecord(
            id=args.id,
            name=args.name,
            asset_type=args.type,
            role=args.role,
            repo_url=args.repo,
            default_branch=args.branch,
            local_path=args.local_path,
            owner=args.owner,
            status=args.status,
            description=args.description or "",
            required_credentials=tuple(req_creds),
            deployment=deployment,
            tags=tuple(args.tags or []),
        )
        registry.register_asset(record, overwrite=args.overwrite)
        if args.json:
            _print_json(record.to_dict())
        else:
            print(f"Registered asset '{record.id}' in {paths.registry_file}")
        return 0

    return 1


def _cmd_pipeline(args: argparse.Namespace, paths: PlatformPaths, vault: KeyringVault) -> int:
    registry = RegistryStore(paths.registry_file)
    orchestrator = DeploymentOrchestrator(paths, registry=registry, vault=vault)

    if args.pipeline_cmd == "plan":
        plan = orchestrator.plan_site(args.site_id, dry_run=True)
        if args.json:
            _print_json(plan)
            return 0
        print(f"Deployment Plan: {plan['asset_id']}")
        print(f"  Git:        {plan['git']['repo_url']} ({plan['git']['branch']}) -> {plan['git']['local_path'] or 'not cloned locally'}")
        print(f"  Cloud Run:  {plan['cloud_run']['service']} ({plan['cloud_run']['region']})")
        for cmd in plan["cloud_run"]["commands"]:
            print(f"    $ {' '.join(cmd)}")
        cf = plan["cloudflare"]
        print(f"  Cloudflare: {cf['domain']} -> worker {cf['worker_name']} (origin={cf['origin_host']})")
        return 0

    if args.pipeline_cmd == "deploy":
        result = orchestrator.deploy_site(
            args.site_id,
            dry_run=args.dry_run,
            pull_git=args.pull,
            skip_cloudrun=args.skip_cloudrun,
            skip_cloudflare=args.skip_cloudflare,
            origin_host_override=args.origin_host,
            project_override=args.project,
            prompt_missing_keys=args.prompt_missing_keys,
        )
        if args.json:
            _print_json(result)
            return 0
        mode = "DRY-RUN" if result["dry_run"] else "DEPLOYED"
        print(f"[{mode}] {result['asset_id']}")
        print(f"  Git:        {result['git']}")
        print(f"  Cloud Run:  {result['cloud_run']}")
        print(f"  Cloudflare: {result['cloudflare']}")
        return 0

    if args.pipeline_cmd == "cloudflare":
        if args.cf_action == "verify":
            token = ensure_secret(
                "CF_API_TOKEN",
                store=vault,
                prompt_if_missing=not args.no_prompt,
            )
            res = CloudflareClient(token).verify_token()
            if args.json:
                _print_json(res)
            else:
                print(f"Cloudflare token {res.get('id')}: {res.get('status')}")
            return 0

        if not args.site_id:
            print("error: site_id is required for cloudflare status/deploy", file=sys.stderr)
            return 1

        asset = registry.get_asset(args.site_id)
        if not asset.deployment:
            raise PipelineError(f"Asset '{args.site_id}' has no Cloudflare deployment config")
        cf_cfg = asset.deployment.cloudflare

        if args.cf_action == "status":
            token = ensure_secret(
                "CF_API_TOKEN",
                store=vault,
                prompt_if_missing=not args.no_prompt,
            )
            status = CloudflareClient(token).get_status(cf_cfg.domain)
            if args.json:
                _print_json(status)
            else:
                z = status["zone"]
                print(f"Zone {z['name']} ({z['id']}) status={z['status']} plan={z['plan']}")
                for r in status["dns_records"]:
                    print(f"  DNS   {r['type']:6} {r['name']:28} {r['content'][:40]:40} proxied={r.get('proxied')}")
                for route in status["worker_routes"]:
                    print(f"  Route {route['pattern']:28} -> {route.get('script')}")
            return 0

        if args.cf_action == "deploy":
            origin = args.origin_host or asset.deployment.cloud_run.origin_host
            cf_plan = build_cloudflare_plan(
                cf_cfg,
                origin_host=origin,
                local_repo_path=asset.local_path,
                templates_dir=paths.templates_dir,
            )
            if args.dry_run:
                if args.json:
                    _print_json({"dry_run": True, **cf_plan.to_dict()})
                else:
                    print(f"[DRY-RUN] Cloudflare deploy {cf_plan.domain} -> {cf_plan.origin_host}")
                return 0
            if not origin:
                raise CloudflareError("origin_host is required (pass --origin-host or deploy Cloud Run first)")
            token = ensure_secret(
                "CF_API_TOKEN",
                store=vault,
                prompt_if_missing=not args.no_prompt,
            )
            res = CloudflareClient(token).deploy_site(
                cf_cfg,
                origin_host=origin,
                worker_script_path=Path(cf_plan.worker_script_path),
            )
            if args.json:
                _print_json(res)
            else:
                print(f"Cloudflare synced for {res['domain']} (origin={res['origin_host']}):")
                for act in res["actions"]:
                    print(f"  - {act}")
            return 0

    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="savage-web",
        description="Tanukura web deployment pipeline, credential vault, and asset registry.",
    )
    parser.add_argument("--root", type=Path, default=None, help="Override savage-web repository root")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize savage-web state and audit tools/credentials")
    p_init.add_argument("--json", action="store_true")

    p_status = sub.add_parser("status", help="Show registered assets, tools, and credential readiness")
    p_status.add_argument("--json", action="store_true")

    p_keys = sub.add_parser("keys", help="Manage credentials in the OS Credential Manager")
    keys_sub = p_keys.add_subparsers(dest="keys_cmd", required=True)
    p_kb = keys_sub.add_parser("backends", help="Describe active OS keyring & vault backends")
    p_kb.add_argument("--json", action="store_true")

    p_kc = keys_sub.add_parser("check", help="Check whether required keys exist (never prints values)")
    p_kc.add_argument("--site", help="Check credentials required by a specific registered asset")
    p_kc.add_argument("--keys", nargs="*", default=[], help="Explicit key names to check")
    p_kc.add_argument("--json", action="store_true")

    p_ks = keys_sub.add_parser("set", help="Store a key in OS Credential Manager + encrypted vault")
    p_ks.add_argument("key", help="Credential name (e.g. CF_API_TOKEN)")
    p_ks.add_argument("--stdin", action="store_true", help="Read secret value from stdin")
    p_ks.add_argument("--expires-days", type=int, default=None, help="Rotation interval in days")
    p_ks.add_argument("--expires-at", default=None, help="Explicit expiration date (YYYY-MM-DD)")
    p_ks.add_argument("--auto-rotate", dest="auto_rotate", action="store_true", default=None)
    p_ks.add_argument("--no-auto-rotate", dest="auto_rotate", action="store_false")

    p_kp = keys_sub.add_parser("policy", help="Set expiration interval/date and auto-rotate policy")
    p_kp.add_argument("key", help="Credential name")
    p_kp.add_argument("--expires-days", type=int, default=None, help="Rotation interval in days")
    p_kp.add_argument("--expires-at", default=None, help="Explicit expiration date (YYYY-MM-DD)")
    p_kp.add_argument("--clear-expiry", action="store_true", help="Clear expiration date and interval")
    p_kp.add_argument("--auto-rotate", dest="auto_rotate", action="store_true", default=None)
    p_kp.add_argument("--no-auto-rotate", dest="auto_rotate", action="store_false")
    p_kp.add_argument("--json", action="store_true")

    p_kd = keys_sub.add_parser("delete", help="Delete a stored key")
    p_kd.add_argument("key", help="Credential name")

    p_assets = sub.add_parser("assets", help="Inspect and register company repositories and sites")
    assets_sub = p_assets.add_subparsers(dest="assets_cmd", required=True)
    p_al = assets_sub.add_parser("list", help="List registered assets")
    p_al.add_argument("--type", choices=sorted(VALID_ASSET_TYPES))
    p_al.add_argument("--deployable", action="store_true")
    p_al.add_argument("--json", action="store_true")

    p_as = assets_sub.add_parser("show", help="Show details for an asset")
    p_as.add_argument("id")
    p_as.add_argument("--json", action="store_true")

    p_ar = assets_sub.add_parser("register", help="Register a company repository or web site")
    p_ar.add_argument("--id", required=True)
    p_ar.add_argument("--name", required=True)
    p_ar.add_argument("--type", required=True, choices=sorted(VALID_ASSET_TYPES))
    p_ar.add_argument("--role", required=True)
    p_ar.add_argument("--repo", required=True)
    p_ar.add_argument("--branch", default="main")
    p_ar.add_argument("--local-path")
    p_ar.add_argument("--owner", default="Tanukura")
    p_ar.add_argument("--status", default="registered", choices=sorted(VALID_STATUSES))
    p_ar.add_argument("--description")
    p_ar.add_argument("--credentials", nargs="*", default=[])
    p_ar.add_argument("--tags", nargs="*", default=[])
    p_ar.add_argument("--domain")
    p_ar.add_argument("--hosts", nargs="*")
    p_ar.add_argument("--service")
    p_ar.add_argument("--region", default="us-central1")
    p_ar.add_argument("--port", type=int, default=8080)
    p_ar.add_argument("--project")
    p_ar.add_argument("--origin-host")
    p_ar.add_argument("--worker")
    p_ar.add_argument("--overwrite", action="store_true")
    p_ar.add_argument("--json", action="store_true")

    p_pipe = sub.add_parser("pipeline", help="Plan and run Git -> Cloud Run -> Cloudflare workflows")
    pipe_sub = p_pipe.add_subparsers(dest="pipeline_cmd", required=True)

    p_pp = pipe_sub.add_parser("plan", help="Preview Git -> Cloud Run -> Cloudflare plan")
    p_pp.add_argument("site_id")
    p_pp.add_argument("--json", action="store_true")

    p_pd = pipe_sub.add_parser("deploy", help="Run Git -> Cloud Run -> Cloudflare deployment")
    p_pd.add_argument("site_id")
    p_pd.add_argument("--dry-run", action="store_true")
    p_pd.add_argument("--pull", action="store_true", help="Fetch and fast-forward pull Git before deploy")
    p_pd.add_argument("--skip-cloudrun", action="store_true")
    p_pd.add_argument("--skip-cloudflare", action="store_true")
    p_pd.add_argument("--origin-host", help="Override Cloud Run *.run.app origin host")
    p_pd.add_argument("--project", help="Override GCP project ID")
    p_pd.add_argument("--prompt-missing-keys", action="store_true")
    p_pd.add_argument("--json", action="store_true")

    p_pcf = pipe_sub.add_parser("cloudflare", help="Run Cloudflare verification, status, or edge deploy")
    p_pcf.add_argument("cf_action", choices=["verify", "status", "deploy"])
    p_pcf.add_argument("site_id", nargs="?")
    p_pcf.add_argument("--origin-host")
    p_pcf.add_argument("--dry-run", action="store_true")
    p_pcf.add_argument("--no-prompt", action="store_true")
    p_pcf.add_argument("--json", action="store_true")

    p_ui = sub.add_parser("ui", help="Start the local savage-web management web UI")
    p_ui.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=8780, help="Bind port (default: 8780)")
    p_ui.add_argument("--open", action="store_true", help="Open browser automatically")

    p_nodes = sub.add_parser("nodes", help="Manage node-based infrastructure configurations")
    nodes_sub = p_nodes.add_subparsers(dest="nodes_cmd", required=True)
    p_nl = nodes_sub.add_parser("list", help="List registered nodes")
    p_nl.add_argument("--group", choices=sorted(VALID_NODE_GROUPS))
    p_nl.add_argument("--owner")
    p_nl.add_argument("--json", action="store_true")

    p_nr = nodes_sub.add_parser("register", help="Register an infrastructure node")
    p_nr.add_argument("--id", required=True)
    p_nr.add_argument("--name", required=True)
    p_nr.add_argument("--group", default="edge", choices=sorted(VALID_NODE_GROUPS))
    p_nr.add_argument("--role", default="mx-proxy")
    p_nr.add_argument("--owner", default="Tanukura")
    p_nr.add_argument("--provider", default="gcp_free_tier", choices=sorted(VALID_NODE_PROVIDERS))
    p_nr.add_argument("--region", default="us-central1")
    p_nr.add_argument("--public-ip")
    p_nr.add_argument("--vpn-provider", default="tailscale")
    p_nr.add_argument("--overlay-ip")
    p_nr.add_argument("--upstream-node")
    p_nr.add_argument("--domain")
    p_nr.add_argument("--status", default="planned", choices=sorted(VALID_NODE_STATUSES))
    p_nr.add_argument("--overwrite", action="store_true")
    p_nr.add_argument("--json", action="store_true")

    p_wf = sub.add_parser("workflows", help="Run node-based provisioning & DNS workflows")
    wf_sub = p_wf.add_subparsers(dest="wf_cmd", required=True)
    p_wfl = wf_sub.add_parser("list", help="List registered workflows")
    p_wfl.add_argument("--json", action="store_true")

    for cmd_name, cmd_help in (
        ("mx-plan", "Build inbound MX edge proxy plan and node configs"),
        ("mx-apply-dns", "Upsert unproxied Cloudflare A + MX records for inbound MX proxy"),
        ("mx-verify", "Verify public MX/A DNS, Cloudflare Grey Cloud, and SMTP port 25 banner"),
    ):
        p_mx = wf_sub.add_parser(cmd_name, help=cmd_help)
        p_mx.add_argument("--domain", required=True, help="Root domain receiving email")
        p_mx.add_argument("--origin-vpn-ip", required=True, help="Origin overlay IPv4 (e.g. 100.64.0.10)")
        p_mx.add_argument("--mx-subdomain", default="mx")
        p_mx.add_argument("--edge-provider", default="gcp_free_tier", choices=["gcp_free_tier", "generic_vps"])
        p_mx.add_argument("--edge-region", default="us-central1")
        p_mx.add_argument("--vpn-provider", default="tailscale", choices=["tailscale", "wireguard"])
        p_mx.add_argument("--mta-type", default="postfix", choices=["postfix", "stalwart", "generic_no_proxy_protocol"])
        p_mx.add_argument("--no-proxy-protocol", action="store_true")
        p_mx.add_argument("--edge-ip", help="Allocated static public IPv4 of Edge VM")
        p_mx.add_argument("--owner", default="Tanukura")
        p_mx.add_argument("--project", help="GCP project ID")
        if cmd_name == "mx-plan":
            p_mx.add_argument("--save-nodes", action="store_true", help="Persist Edge & Origin nodes to registry")
        if cmd_name == "mx-apply-dns":
            p_mx.add_argument("--dry-run", action="store_true")
        p_mx.add_argument("--json", action="store_true")

    return parser


def _cmd_nodes(args: argparse.Namespace, paths: PlatformPaths) -> int:
    registry = RegistryStore(paths.registry_file)
    if args.nodes_cmd == "list":
        nodes = registry.list_nodes(group=args.group, owner=args.owner)
        if args.json:
            _print_json([n.to_dict() for n in nodes])
            return 0
        if not nodes:
            print("No nodes registered.")
            return 0
        for n in nodes:
            ip = n.public_ipv4 or n.vpn.overlay_ip or "-"
            print(f"{n.id:22} [{n.group:8}/{n.role:12}] {n.status:10} {ip:16} {n.owner}")
        return 0

    if args.nodes_cmd == "register":
        node = NodeRecord(
            id=args.id,
            name=args.name,
            group=args.group,
            role=args.role,
            owner=args.owner,
            provider=args.provider,
            region=args.region,
            public_ipv4=args.public_ip,
            vpn=NodeVpnConfig(provider=args.vpn_provider, overlay_ip=args.overlay_ip),
            upstream_node_id=args.upstream_node,
            domain=args.domain,
            status=args.status,
        )
        registry.register_node(node, overwrite=args.overwrite)
        if args.json:
            _print_json(node.to_dict())
        else:
            print(f"Registered node '{node.id}' ({node.group}/{node.role})")
        return 0
    return 1


def _cmd_workflows(args: argparse.Namespace, paths: PlatformPaths, vault: KeyringVault) -> int:
    if args.wf_cmd == "list":
        wfs = list_workflows()
        if args.json:
            _print_json(wfs)
            return 0
        for wf in wfs:
            print(f"{wf['id']:30} [{wf['category']}] {wf['name']}")
        return 0

    payload = {
        "domain_name": args.domain,
        "origin_vpn_ip": args.origin_vpn_ip,
        "mx_subdomain": args.mx_subdomain,
        "edge_provider": args.edge_provider,
        "edge_region": args.edge_region,
        "vpn_provider": args.vpn_provider,
        "origin_mta_type": args.mta_type,
        "enable_proxy_protocol": not args.no_proxy_protocol,
        "edge_public_ip": args.edge_ip,
        "owner": args.owner,
        "gcp_project": args.project,
    }
    req = InboundMxProxyRequest.from_payload(payload)
    registry = RegistryStore(paths.registry_file)

    if args.wf_cmd == "mx-plan":
        plan = build_inbound_mx_plan(req, vault=vault)
        if args.save_nodes:
            save_inbound_mx_nodes(registry, req)
        if args.json:
            _print_json(plan)
        else:
            print(plan["topology"]["diagram"])
            print(f"Edge node:   {plan['nodes']['edge']['id']}")
            print(f"Origin node: {plan['nodes']['origin']['id']}")
        return 0

    if args.wf_cmd == "mx-apply-dns":
        res = apply_inbound_mx_dns(req, vault=vault, dry_run=args.dry_run)
        if args.json:
            _print_json(res)
        else:
            print(f"MX DNS ({res['mx_fqdn']} -> {res['edge_public_ip']}): ok")
        return 0

    if args.wf_cmd == "mx-verify":
        res = verify_inbound_mx_proxy(req, vault=vault)
        if args.json:
            _print_json(res)
        else:
            print(f"MX Verify ({res['mx_fqdn']}): overall_ok={res['overall_ok']}")
        return 0 if res["overall_ok"] else 1

    return 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    paths = PlatformPaths.discover(repo_root=args.root)
    vault = KeyringVault()

    try:
        if args.command == "init":
            return _cmd_init(args, paths, vault)
        if args.command == "status":
            return _cmd_status(args, paths, vault)
        if args.command == "keys":
            return _cmd_keys(args, paths, vault)
        if args.command == "assets":
            return _cmd_assets(args, paths)
        if args.command == "pipeline":
            return _cmd_pipeline(args, paths, vault)
        if args.command == "ui":
            run_server(host=args.host, port=args.port, open_browser=args.open, paths=paths)
            return 0
        if args.command == "nodes":
            return _cmd_nodes(args, paths)
        if args.command == "workflows":
            return _cmd_workflows(args, paths, vault)
    except (
        RegistryError,
        PipelineError,
        CloudflareError,
        WorkflowError,
        MissingCredentialError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 1
