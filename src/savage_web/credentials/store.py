"""Unified SecretStore protocol and KeyringVault implementation."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from .aead import delete_aead_store, read_aead_store, write_aead_store
from .backends import (
    default_os_secrets_dir,
    default_shared_vault_dir,
    describe_platform_storage,
    linux_secret_delete,
    linux_secret_get,
    linux_secret_set,
    mac_keychain_delete,
    mac_keychain_get,
    mac_keychain_set,
    win_cred_delete,
    win_cred_get,
    win_cred_set,
)

DEFAULT_SERVICE = "savage-web"
SHARED_VAULT_SERVICE = "savage-vault:global"


@dataclass(frozen=True)
class StoreResult:
    """Result of storing a secret; never includes the secret value itself."""

    ok: bool
    key: str
    backends: tuple[str, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class SecretLookup:
    """Metadata + value returned from a secret lookup."""

    key: str
    value: str | None
    source: str | None = None

    @property
    def found(self) -> bool:
        return bool(self.value)


@runtime_checkable
class SecretStore(Protocol):
    """Protocol for pluggable credential stores."""

    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str) -> StoreResult: ...
    def delete(self, key: str) -> bool: ...
    def exists(self, key: str) -> bool: ...
    def describe(self) -> dict[str, str]: ...


@dataclass
class KeyringVault:
    """OS-native Credential Manager backed by a local AEAD encrypted fallback."""

    service: str = DEFAULT_SERVICE
    fallback_services: tuple[str, ...] = (SHARED_VAULT_SERVICE,)
    os_secrets_dir: Path | None = None
    shared_vault_dir: Path | None = None
    use_os_native: bool = True
    use_shared_vault: bool = True
    allow_env: bool = True
    _resolved_os_dir: Path = field(init=False, repr=False)
    _resolved_shared_dir: Path = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._resolved_os_dir = self.os_secrets_dir or default_os_secrets_dir(self.service)
        self._resolved_shared_dir = self.shared_vault_dir or default_shared_vault_dir()

    def lookup(self, key: str) -> SecretLookup:
        """Look up ``key`` across env -> OS native keyring -> AEAD vault(s)."""
        clean = key.strip()
        if not clean:
            return SecretLookup(key="", value=None, source=None)

        if self.allow_env:
            env_val = (os.environ.get(clean) or "").strip()
            if env_val:
                return SecretLookup(key=clean, value=env_val, source="process-env")

        services_to_check = (self.service, *self.fallback_services)
        if self.use_os_native:
            getters = (
                ("windows-credential-manager", win_cred_get),
                ("macos-keychain", mac_keychain_get),
                ("linux-secretservice", linux_secret_get),
            )
            for svc in services_to_check:
                for source_name, getter in getters:
                    val = getter(svc, clean)
                    if val:
                        return SecretLookup(key=clean, value=val, source=f"{source_name}:{svc}")

        val = read_aead_store(self._resolved_os_dir, self.service, clean)
        if val:
            return SecretLookup(key=clean, value=val, source=f"os-encrypted-vault:{self.service}")

        if self.use_shared_vault:
            for svc in (SHARED_VAULT_SERVICE, self.service):
                val = read_aead_store(self._resolved_shared_dir, svc, clean)
                if val:
                    return SecretLookup(key=clean, value=val, source=f"shared-aead-vault:{svc}")

        return SecretLookup(key=clean, value=None, source=None)

    def get(self, key: str) -> str | None:
        """Return secret value or ``None`` if absent."""
        return self.lookup(key).value

    def exists(self, key: str) -> bool:
        """Check whether ``key`` exists in any configured backend."""
        return self.lookup(key).found

    def set(self, key: str, value: str) -> StoreResult:
        """Store ``key`` into OS native credential manager and encrypted vault."""
        clean_key = key.strip()
        clean_val = value.strip()
        if not clean_key or not clean_val:
            return StoreResult(ok=False, key=clean_key, error="Key name and value are required")

        backends: list[str] = []
        if self.use_os_native:
            if win_cred_set(self.service, clean_key, clean_val):
                backends.append("windows-credential-manager")
            if mac_keychain_set(self.service, clean_key, clean_val):
                backends.append("macos-keychain")
            if linux_secret_set(self.service, clean_key, clean_val):
                backends.append("linux-secretservice")

        if write_aead_store(self._resolved_os_dir, self.service, clean_key, clean_val):
            backends.append("os-encrypted-vault")

        if self.use_shared_vault and write_aead_store(
            self._resolved_shared_dir, SHARED_VAULT_SERVICE, clean_key, clean_val
        ):
            backends.append("shared-aead-vault")

        if not backends:
            return StoreResult(ok=False, key=clean_key, error="No secret storage backend succeeded")
        return StoreResult(ok=True, key=clean_key, backends=tuple(backends))

    def delete(self, key: str) -> bool:
        """Delete ``key`` from the configured service and encrypted vaults."""
        clean = key.strip()
        if not clean:
            return False

        removed = False
        if self.use_os_native:
            removed = win_cred_delete(self.service, clean) or removed
            removed = mac_keychain_delete(self.service, clean) or removed
            removed = linux_secret_delete(self.service, clean) or removed

        removed = delete_aead_store(self._resolved_os_dir, self.service, clean) or removed
        if self.use_shared_vault:
            removed = delete_aead_store(self._resolved_shared_dir, SHARED_VAULT_SERVICE, clean) or removed
        return removed

    def describe(self) -> dict[str, str]:
        """Return non-sensitive metadata describing active credential storage backends."""
        return describe_platform_storage(
            service=self.service,
            os_secrets_dir=self._resolved_os_dir,
            shared_vault_dir=self._resolved_shared_dir,
        )
