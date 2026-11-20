"""Oracle Cloud Infrastructure (OCI) platform endpoint configuration, validation & tunnel plans."""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..credentials.store import KeyringVault
from ..registry.models import OciEndpointConfig

TENANCY_OCID_RE = re.compile(r"^ocid1\.tenancy\.[a-z0-9-]+\.[a-z0-9-]*\.[a-z0-9]+$")
USER_OCID_RE = re.compile(r"^ocid1\.user\.[a-z0-9-]+\.[a-z0-9-]*\.[a-z0-9]+$")
COMPARTMENT_OCID_RE = re.compile(
    r"^ocid1\.(compartment|tenancy)\.[a-z0-9-]+\.[a-z0-9-]*\.[a-z0-9]+$"
)
FINGERPRINT_RE = re.compile(r"^([0-9a-fA-F]{2}:){15}[0-9a-fA-F]{2}$")


class OciError(RuntimeError):
    """Raised when OCI configuration, keypair generation, or validation fails."""


@dataclass(frozen=True)
class OciResolvedConfig:
    """Resolved non-secret OCI configuration & secret presence summary."""

    enabled: bool
    tenancy_ocid: str | None
    user_ocid: str | None
    compartment_ocid: str | None
    region: str | None
    fingerprint: str | None
    key_file: str | None
    private_key_in_vault: bool
    key_file_exists: bool
    config_file: str | None
    config_profile: str
    oci_cli_available: bool
    missing_fields: tuple[str, ...]
    validation_errors: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return not self.missing_fields and not self.validation_errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "tenancy_ocid": self.tenancy_ocid,
            "user_ocid": self.user_ocid,
            "compartment_ocid": self.compartment_ocid,
            "region": self.region,
            "fingerprint": self.fingerprint,
            "key_file": self.key_file,
            "private_key_in_vault": self.private_key_in_vault,
            "key_file_exists": self.key_file_exists,
            "config_file": self.config_file,
            "config_profile": self.config_profile,
            "oci_cli_available": self.oci_cli_available,
            "missing_fields": list(self.missing_fields),
            "validation_errors": list(self.validation_errors),
            "ready": self.ready,
        }


def _read_oci_ini_profile(config_path: Path, profile: str) -> dict[str, str]:
    if not config_path.is_file():
        return {}
    parser = configparser.ConfigParser()
    try:
        parser.read(config_path, encoding="utf-8")
    except Exception:
        return {}
    if profile not in parser:
        return {}
    return {k.lower(): v.strip() for k, v in parser[profile].items() if v and v.strip()}


def resolve_oci_config(
    vault: KeyringVault,
    *,
    endpoint: OciEndpointConfig | None = None,
) -> OciResolvedConfig:
    """Resolve OCI configuration from vault/env and optional ``~/.oci/config``."""
    cfg_file_raw = (
        vault.get("OCI_CONFIG_FILE")
        or os.environ.get("OCI_CONFIG_FILE")
        or "~/.oci/config"
    )
    cfg_file_path = Path(cfg_file_raw).expanduser()
    profile = (
        vault.get("OCI_CONFIG_PROFILE")
        or os.environ.get("OCI_CONFIG_PROFILE")
        or (endpoint.config_profile if endpoint else "DEFAULT")
    )
    ini = _read_oci_ini_profile(cfg_file_path, profile)

    enabled_raw = vault.get("OCI_PLATFORM_ENABLED") or os.environ.get("OCI_PLATFORM_ENABLED")
    if enabled_raw is not None:
        enabled = enabled_raw.strip().lower() in ("1", "true", "yes", "on")
    elif endpoint is not None:
        enabled = endpoint.enabled
    else:
        enabled = bool(ini)

    tenancy = vault.get("OCI_TENANCY_OCID") or ini.get("tenancy")
    user = vault.get("OCI_USER_OCID") or ini.get("user")
    compartment = vault.get("OCI_COMPARTMENT_OCID") or tenancy
    region = (
        vault.get("OCI_REGION")
        or ini.get("region")
        or (endpoint.region if endpoint else None)
    )
    fingerprint = vault.get("OCI_FINGERPRINT") or ini.get("fingerprint")
    key_file_raw = vault.get("OCI_KEY_FILE") or ini.get("key_file")
    key_file_expanded = str(Path(key_file_raw).expanduser()) if key_file_raw else None
    key_file_exists = bool(key_file_expanded and Path(key_file_expanded).is_file())
    pem_in_vault = bool(vault.get("OCI_PRIVATE_KEY_PEM"))

    missing: list[str] = []
    if not tenancy:
        missing.append("OCI_TENANCY_OCID")
    if not user:
        missing.append("OCI_USER_OCID")
    if not compartment:
        missing.append("OCI_COMPARTMENT_OCID")
    if not region:
        missing.append("OCI_REGION")
    if not fingerprint:
        missing.append("OCI_FINGERPRINT")
    if not key_file_exists and not pem_in_vault:
        missing.append("OCI_KEY_FILE")

    errors: list[str] = []
    if tenancy and not TENANCY_OCID_RE.match(tenancy.strip()):
        errors.append("OCI_TENANCY_OCID does not match ocid1.tenancy.<realm>.<region>..<id>")
    if user and not USER_OCID_RE.match(user.strip()):
        errors.append("OCI_USER_OCID does not match ocid1.user.<realm>.<region>..<id>")
    if compartment and not COMPARTMENT_OCID_RE.match(compartment.strip()):
        errors.append("OCI_COMPARTMENT_OCID does not match ocid1.compartment/tenancy...")
    if fingerprint and not FINGERPRINT_RE.match(fingerprint.strip()):
        errors.append("OCI_FINGERPRINT must be 16 colon-separated hex bytes (aa:bb:...)")
    if key_file_raw and not key_file_exists and not pem_in_vault:
        errors.append(f"OCI_KEY_FILE path does not exist: {key_file_expanded}")

    return OciResolvedConfig(
        enabled=enabled,
        tenancy_ocid=tenancy,
        user_ocid=user,
        compartment_ocid=compartment,
        region=region,
        fingerprint=fingerprint,
        key_file=key_file_expanded,
        private_key_in_vault=pem_in_vault,
        key_file_exists=key_file_exists,
        config_file=str(cfg_file_path) if cfg_file_path.is_file() else None,
        config_profile=profile,
        oci_cli_available=bool(shutil.which("oci")),
        missing_fields=tuple(missing),
        validation_errors=tuple(errors),
    )


def generate_oci_api_keypair(out_dir: Path | None = None, *, overwrite: bool = False) -> dict[str, str]:
    """Generate a 2048-bit RSA PEM keypair for OCI API signing outside any Git repo."""
    target_dir = (out_dir or (Path.home() / ".oci")).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    priv_path = target_dir / "oci_api_key.pem"
    pub_path = target_dir / "oci_api_key_public.pem"

    if (priv_path.exists() or pub_path.exists()) and not overwrite:
        raise OciError(
            f"Keypair already exists at {priv_path}; pass overwrite=True or use existing files."
        )

    openssl = shutil.which("openssl")
    if not openssl:
        raise OciError("openssl was not found on PATH; install OpenSSL or generate via OCI Console.")

    subprocess.run(
        [openssl, "genrsa", "-out", str(priv_path), "2048"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if os.name == "posix":
        os.chmod(priv_path, 0o600)

    subprocess.run(
        [openssl, "rsa", "-pubout", "-in", str(priv_path), "-out", str(pub_path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )

    # Compute MD5 colon-separated fingerprint matching OCI Console API Keys format.
    der_proc = subprocess.run(
        [openssl, "rsa", "-pubout", "-outform", "DER", "-in", str(priv_path)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    import hashlib

    digest = hashlib.md5(der_proc.stdout).hexdigest()  # noqa: S324 - OCI requires MD5 key fingerprint
    fingerprint = ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))
    return {
        "private_key_path": str(priv_path),
        "public_key_path": str(pub_path),
        "fingerprint": fingerprint,
    }


def build_oci_tunnel_plan(
    cfg: OciResolvedConfig,
    endpoint: OciEndpointConfig,
    *,
    instance_name: str = "savage-web-relay",
) -> dict[str, Any]:
    """Build an explicit Always Free OCI compute + outbound tunnel relay plan."""
    region = cfg.region or endpoint.region or "us-ashburn-1"
    shape = endpoint.shape or "VM.Standard.A1.Flex"
    compartment = cfg.compartment_ocid or "<OCI_COMPARTMENT_OCID>"
    ports = list(endpoint.ingress_ports)

    launch_cmd = [
        "oci",
        "compute",
        "instance",
        "launch",
        "--compartment-id",
        compartment,
        "--availability-domain",
        "<AVAILABILITY_DOMAIN>",
        "--shape",
        shape,
        "--display-name",
        instance_name,
        "--assign-public-ip",
        "true",
        "--region",
        region,
    ]
    if "A1.Flex" in shape:
        launch_cmd.extend(["--shape-config", '{"ocpus": 1, "memoryInGBs": 6}'])

    tunnel_template = (
        f"wg-quick up wg0  # outbound WireGuard to {endpoint.public_ipv4 or '<OCI_PUBLIC_IPV4>'}:51820"
        if endpoint.tunnel_mode == "wireguard"
        else f"ssh -N -R 8080:127.0.0.1:8780 ubuntu@{endpoint.public_ipv4 or '<OCI_PUBLIC_IPV4>'}"
    )

    return {
        "provider": "oci",
        "enabled": cfg.enabled,
        "ready": cfg.ready,
        "region": region,
        "shape": shape,
        "tunnel_mode": endpoint.tunnel_mode,
        "public_ipv4": endpoint.public_ipv4,
        "ingress_ports": ports,
        "missing_fields": list(cfg.missing_fields),
        "validation_errors": list(cfg.validation_errors),
        "commands": [launch_cmd],
        "tunnel_command": tunnel_template,
    }
