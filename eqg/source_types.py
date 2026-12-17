"""Canonical evidence source types and their MCP tool mapping."""

SOURCE_TOOL_MAP = {
    "pod_inventory": frozenset({"list_pods"}),
    "pod_status": frozenset({"get_pod_status"}),
    "pod_logs": frozenset({"get_pod_logs"}),
    "pod_events": frozenset({"get_recent_events"}),
}

KUBERNETES_SOURCE_TYPES = frozenset(SOURCE_TOOL_MAP)

ALLOWED_SOURCE_TYPES = KUBERNETES_SOURCE_TYPES