"""Tests for Oracle Cloud Infrastructure (OCI) endpoint config, validation & tunnel plans."""

from __future__ import annotations

from pathlib import Path

from savage_web.config import PlatformPaths
from savage_web.credentials.store import KeyringVault
from savage_web.pipeline.oci import build_oci_tunnel_plan, resolve_oci_config
from savage_web.registry.models import OciEndpointConfig
from savage_web.registry.store import RegistryStore


def test_seed_registry_includes_oci_endpoint() -> None:
    paths = PlatformPaths.discover()
    reg = RegistryStore(paths.registry_file).load()
    assert all(a.asset_type != "platform-endpoint" for a in reg.assets)
    assert reg.oci_endpoint is not None
    assert reg.oci_endpoint.tunnel_mode == "wireguard"
    assert reg.oci_endpoint.region == "us-ashburn-1"


def test_resolve_oci_config_validates_ocids_fingerprint_and_keyfile(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "oci-test-master")
    for k in (
        "OCI_PLATFORM_ENABLED",
        "OCI_TENANCY_OCID",
        "OCI_USER_OCID",
        "OCI_COMPARTMENT_OCID",
        "OCI_REGION",
        "OCI_FINGERPRINT",
        "OCI_KEY_FILE",
        "OCI_CONFIG_FILE",
    ):
        monkeypatch.delenv(k, raising=False)

    vault = KeyringVault(
        service="savage-web-oci-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )

    pem_file = tmp_path / "oci_api_key.pem"
    pem_file.write_text("-----BEGIN PRIVATE KEY-----\ntest\n-----END PRIVATE KEY-----\n", encoding="utf-8")

    vault.set("OCI_PLATFORM_ENABLED", "true")
    vault.set("OCI_CONFIG_FILE", str(tmp_path / "nonexistent_oci_config"))
    vault.set("OCI_TENANCY_OCID", "ocid1.tenancy.oc1..aaaaaaaademo123")
    vault.set("OCI_USER_OCID", "ocid1.user.oc1..aaaaaaaademo456")
    vault.set("OCI_COMPARTMENT_OCID", "ocid1.compartment.oc1..aaaaaaaademo789")
    vault.set("OCI_REGION", "us-ashburn-1")
    vault.set("OCI_FINGERPRINT", "aa:bb:cc:dd:ee:ff:00:11:22:33:44:55:66:77:88:99")
    vault.set("OCI_KEY_FILE", str(pem_file))

    endpoint = OciEndpointConfig(enabled=True, region="us-ashburn-1", tunnel_mode="wireguard")
    resolved = resolve_oci_config(vault, endpoint=endpoint)
    assert resolved.enabled is True
    assert resolved.ready is True
    assert resolved.missing_fields == ()
    assert resolved.validation_errors == ()

    plan = build_oci_tunnel_plan(resolved, endpoint, instance_name="savage-relay")
    assert plan["ready"] is True
    assert plan["region"] == "us-ashburn-1"
    assert "wg-quick up wg0" in plan["tunnel_command"]
    assert plan["commands"][0][:3] == ["oci", "compute", "instance"]


def test_resolve_oci_config_reads_ini_fallback_and_catches_bad_fingerprint(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("SAVAGE_VAULT_MASTER_KEY", "oci-ini-test")
    vault = KeyringVault(
        service="savage-web-oci-ini-test",
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )
    pem_file = tmp_path / "oci.pem"
    pem_file.write_text("pem", encoding="utf-8")
    ini_file = tmp_path / "oci_config"
    ini_file.write_text(
        "[DEFAULT]\n"
        "tenancy=ocid1.tenancy.oc1..aaaaaaaademo123\n"
        "user=ocid1.user.oc1..aaaaaaaademo456\n"
        "region=us-chicago-1\n"
        "fingerprint=bad-fingerprint\n"
        f"key_file={pem_file}\n",
        encoding="utf-8",
    )
    vault.set("OCI_CONFIG_FILE", str(ini_file))

    resolved = resolve_oci_config(vault)
    assert resolved.enabled is True
    assert resolved.region == "us-chicago-1"
    assert resolved.ready is False
    assert any("OCI_FINGERPRINT" in err for err in resolved.validation_errors)
