"""Node-based infrastructure and deployment workflows for savage-web."""

from .canvas import (
    NODE_PALETTE_GROUPS,
    PALETTE_BY_TEMPLATE,
    SMART_CONNECT_MENU,
    CanvasGraphStore,
    build_from_canvas,
    discover_canvas_node,
    execute_canvas_node_action,
)
from .catalog import (
    NODE_GROUP_CONVENTIONS,
    WorkflowDefinition,
    WorkflowError,
    WorkflowParam,
    get_workflow,
    list_workflows,
    read_workflow_runs,
    record_workflow_run,
)
from .inbound_mx_proxy import (
    InboundMxProxyRequest,
    apply_inbound_mx_dns,
    build_inbound_mx_plan,
    save_inbound_mx_nodes,
    verify_inbound_mx_proxy,
)

__all__ = [
    "CanvasGraphStore",
    "InboundMxProxyRequest",
    "NODE_GROUP_CONVENTIONS",
    "NODE_PALETTE_GROUPS",
    "PALETTE_BY_TEMPLATE",
    "SMART_CONNECT_MENU",
    "WorkflowDefinition",
    "WorkflowError",
    "WorkflowParam",
    "apply_inbound_mx_dns",
    "build_from_canvas",
    "build_inbound_mx_plan",
    "discover_canvas_node",
    "execute_canvas_node_action",
    "get_workflow",
    "list_workflows",
    "read_workflow_runs",
    "record_workflow_run",
    "save_inbound_mx_nodes",
    "verify_inbound_mx_proxy",
]
