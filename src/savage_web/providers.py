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

AI_CREDENTIALS: tuple[CredentialSpec, ...] = (
    CredentialSpec(
        key="ANTHROPIC_API_KEY",
        provider="Anthropic (Claude)",
        label="Anthropic Claude API Key",
        manage_url="https://console.anthropic.com/settings/keys",
        console_url="https://console.anthropic.com/",
        scopes_hint="Anthropic API key (sk-ant-...) for Claude models",
    ),
    CredentialSpec(
        key="OPENAI_API_KEY",
        provider="OpenAI (ChatGPT)",
        label="OpenAI API Key",
        manage_url="https://platform.openai.com/api-keys",
        console_url="https://platform.openai.com/",
        scopes_hint="OpenAI API key (sk-...) for ChatGPT / GPT models",
    ),
    CredentialSpec(
        key="XAI_API_KEY",
        provider="xAI (Grok)",
        label="xAI API Key",
        manage_url="https://console.x.ai/",
        console_url="https://console.x.ai/",
        scopes_hint="xAI API key (xai-...) for Grok models",
    ),
    CredentialSpec(
        key="LOCAL_LLM_API_KEY",
        provider="Local LLM",
        label="Local LLM / vLLM / Ollama Token",
        manage_url="http://127.0.0.1:11434",
        console_url="http://127.0.0.1:11434",
        scopes_hint="Optional bearer token for local OpenAI-compatible inference endpoints",
    ),
)

PROVIDER_BY_KEY: dict[str, CredentialSpec] = {
    spec.key: spec for spec in (*PROVIDER_CREDENTIALS, *AI_CREDENTIALS)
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
        "label": "Google Cloud Compute VMs",
        "provider": "Google Cloud",
        "url": "https://console.cloud.google.com/compute/instances",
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
