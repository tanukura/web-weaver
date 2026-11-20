"""Self-contained credential & key-saver package.

Designed with zero dependencies outside the Python standard library and zero
coupling to the rest of ``savage_web`` so it can be reused standalone or
extracted into an independent package.
"""

from .backends import describe_platform_storage
from .metadata import CredentialPolicy, CredentialPolicyStore
from .store import KeyringVault, SecretStore, StoreResult
from .workflow import (
    CredentialCheckResult,
    MissingCredentialError,
    check_keys,
    ensure_secret,
    ephemeral_env,
)

__all__ = [
    "CredentialCheckResult",
    "CredentialPolicy",
    "CredentialPolicyStore",
    "KeyringVault",
    "MissingCredentialError",
    "SecretStore",
    "StoreResult",
    "check_keys",
    "describe_platform_storage",
    "ensure_secret",
    "ephemeral_env",
]
