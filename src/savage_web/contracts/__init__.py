"""Extension contracts and integration hooks for future dogfooding and automation."""

from .hooks import (
    ControlPlaneEvent,
    DeploymentHook,
    NullDeploymentHook,
    PlatformFacade,
    WorkspaceBridge,
)

__all__ = [
    "ControlPlaneEvent",
    "DeploymentHook",
    "NullDeploymentHook",
    "PlatformFacade",
    "WorkspaceBridge",
]
