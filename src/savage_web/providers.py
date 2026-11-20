"""Provider metadata and direct console/API-key management links."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CredentialSpec:
    """Metadata and direct management URLs for a platform credential."""

    key: str
    provider: str
    label: str
    manage_url: str
    console_url: str
    scopes_hint: str
    alt_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "provider": self.provider,
            "label": self.label,
            "manage_url": self.manage_url,
            "alt_url": self.alt_url,
            "console_url": self.console_url,
            "scopes_hint": self.scopes_hint,
        }


PROVIDER_CREDENTIALS: tuple[CredentialSpec, ...] = (
    CredentialSpec(
        key="CF_API_TOKEN",
        provider="Cloudflare",
        label="Cloudflare API Token",
        manage_url="https://dash.cloudflare.com/?to=/:account/api-tokens",
        alt_url="https://dash.cloudflare.com/profile/api-tokens",
        console_url="https://dash.cloudflare.com/",
        scopes_hint="Account: Workers Scripts Edit; Zone: DNS Edit, Workers Routes Edit, Zone Settings Edit",
    ),
    CredentialSpec(
        key="GOOGLE_API_KEY",
        provider="Google Cloud",
        label="Google Cloud API Key",
        manage_url="https://console.cloud.google.com/apis/credentials",
        alt_url="https://console.cloud.google.com/iam-admin/serviceaccounts",
        console_url="https://console.cloud.google.com/run",
        scopes_hint="Google Cloud Console API key (Cloud Run CLI deploys also use gcloud auth)",
    ),
    CredentialSpec(
        key="GITHUB_TOKEN",
        provider="GitHub",
        label="GitHub Personal Access Token",
        manage_url="https://github.com/settings/tokens",
        alt_url="https://github.com/settings/personal-access-tokens",
        console_url="https://github.com/",
        scopes_hint="repo scope (optional when using interactive gh CLI auth)",
    ),
)

OCI_CREDENTIALS: tuple[CredentialSpec, ...] = (
    CredentialSpec(
        key="OCI_TENANCY_OCID",
        provider="Oracle Cloud",
        label="OCI Tenancy OCID",
        manage_url="https://cloud.oracle.com/tenancy",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Profile menu -> Tenancy (ocid1.tenancy.oc1..)",
    ),
    CredentialSpec(
        key="OCI_USER_OCID",
        provider="Oracle Cloud",
        label="OCI User OCID",
        manage_url="https://cloud.oracle.com/identity/domains/my-profile/api-keys",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Profile menu -> User settings (ocid1.user.oc1..)",
    ),
    CredentialSpec(
        key="OCI_COMPARTMENT_OCID",
        provider="Oracle Cloud",
        label="OCI Compartment OCID",
        manage_url="https://cloud.oracle.com/identity/compartments",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Identity & Security -> Compartments (or root tenancy OCID)",
    ),
    CredentialSpec(
        key="OCI_REGION",
        provider="Oracle Cloud",
        label="OCI Home Region",
        manage_url="https://cloud.oracle.com/regions",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Always Free home region (e.g. us-ashburn-1, us-chicago-1, us-phoenix-1)",
    ),
    CredentialSpec(
        key="OCI_FINGERPRINT",
        provider="Oracle Cloud",
        label="OCI API Key Fingerprint",
        manage_url="https://cloud.oracle.com/identity/domains/my-profile/api-keys",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Colon-separated MD5 fingerprint shown after uploading PEM public key",
    ),
    CredentialSpec(
        key="OCI_KEY_FILE",
        provider="Oracle Cloud",
        label="OCI Private Key Path (.pem)",
        manage_url="https://cloud.oracle.com/identity/domains/my-profile/api-keys",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Local filesystem path to RSA >=2048-bit private key .pem (never commit to Git)",
    ),
    CredentialSpec(
        key="OCI_PRIVATE_KEY_PEM",
        provider="Oracle Cloud",
        label="OCI Private Key PEM (Vault)",
        manage_url="https://cloud.oracle.com/identity/domains/my-profile/api-keys",
        console_url="https://cloud.oracle.com/",
        scopes_hint="Optional: store RSA PEM private key directly in encrypted vault instead of disk path",
    ),
)

PROVIDER_BY_KEY: dict[str, CredentialSpec] = {
    spec.key: spec for spec in (*PROVIDER_CREDENTIALS, *OCI_CREDENTIALS)
}

PROVIDER_QUICK_LINKS: tuple[dict[str, str], ...] = (
    {
        "label": "Google Cloud API Keys",
        "provider": "Google Cloud",
        "url": "https://console.cloud.google.com/apis/credentials",
    },
    {
        "label": "Google Cloud Run",
        "provider": "Google Cloud",
        "url": "https://console.cloud.google.com/run",
    },
    {
        "label": "Cloudflare Account Tokens",
        "provider": "Cloudflare",
        "url": "https://dash.cloudflare.com/?to=/:account/api-tokens",
    },
    {
        "label": "Cloudflare User Tokens",
        "provider": "Cloudflare",
        "url": "https://dash.cloudflare.com/profile/api-tokens",
    },
    {
        "label": "GitHub Tokens",
        "provider": "GitHub",
        "url": "https://github.com/settings/tokens",
    },
    {
        "label": "OCI API Keys",
        "provider": "Oracle Cloud",
        "url": "https://cloud.oracle.com/identity/domains/my-profile/api-keys",
    },
    {
        "label": "OCI Compute",
        "provider": "Oracle Cloud",
        "url": "https://cloud.oracle.com/compute/instances",
    },
)


def describe_credential_key(key: str) -> dict[str, Any]:
    """Return provider metadata and direct management URL for ``key``."""
    spec = PROVIDER_BY_KEY.get(key)
    if spec is not None:
        return spec.to_dict()
    return {
        "key": key,
        "provider": "Custom",
        "label": key,
        "manage_url": None,
        "alt_url": None,
        "console_url": None,
        "scopes_hint": "Custom credential stored in OS Credential Manager / AEAD vault",
    }
