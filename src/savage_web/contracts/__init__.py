"""Extension contracts and integration hooks for future dogfooding and automation."""

from .governance import (
    AIGovernanceDecision,
    GovernanceViolationError,
    authorize_ai_credential_use,
)
from .hooks import (
    ControlPlaneEvent,
    DeploymentHook,
    NullDeploymentHook,
    PlatformFacade,
    WorkspaceBridge,
)

__all__ = [
    "AIGovernanceDecision",
    "ControlPlaneEvent",
    "DeploymentHook",
    "GovernanceViolationError",
    "NullDeploymentHook",
    "PlatformFacade",
    "WorkspaceBridge",
    "authorize_ai_credential_use",
]
