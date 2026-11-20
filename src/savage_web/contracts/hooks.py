"""Clean interface boundaries for future Raccoon <-> savage-web dogfooding.

These protocols intentionally carry zero implementation weight in Phase 1 so
external tools (such as Raccoon's control plane or multi-site schedulers) can
consume or extend savage-web without refactoring core primitives.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ControlPlaneEvent:
    """Structured lifecycle event emitted by pipeline or registry operations."""

    event_type: str
    asset_id: str
    status: str
    summary: str
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@runtime_checkable
class DeploymentHook(Protocol):
    """Lifecycle hook invoked before/after pipeline steps (never given raw secrets)."""

    def on_event(self, event: ControlPlaneEvent) -> None: ...


class NullDeploymentHook:
    """Default no-op hook implementation."""

    def on_event(self, event: ControlPlaneEvent) -> None:
        return None


@runtime_checkable
class WorkspaceBridge(Protocol):
    """Contract for external workspace managers (e.g. Raccoon) resolving local paths."""

    def resolve_asset_checkout(self, asset_id: str, repo_url: str) -> str | None: ...


@runtime_checkable
class PlatformFacade(Protocol):
    """Minimal control-plane contract exposed for external automation or UIs."""

    def list_assets(self, asset_type: str | None = None) -> list[dict[str, Any]]: ...
    def check_credentials(self, keys: list[str]) -> dict[str, Any]: ...
    def plan_deployment(self, asset_id: str) -> dict[str, Any]: ...
