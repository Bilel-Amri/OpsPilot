
"""Transform MCP Kubernetes responses into OpsPilot evidence contracts."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from .hashing import calculate_payload_hash
from .source_types import SOURCE_TOOL_MAP
from .time_utils import parse_timestamp


TOOL_ORDER = (
    "list_pods",
    "get_pod_status",
    "get_pod_logs",
    "get_recent_events",
)

# Reverse the source -> tools mapping into tool -> source.
# This makes tool/source validation unambiguous.
TOOL_TO_SOURCE_TYPE = {
    tool_name: source_type
    for source_type, tool_names in SOURCE_TOOL_MAP.items()
    for tool_name in tool_names
}


class EvidenceAdapterError(ValueError):
    """Raised when an MCP response cannot safely become evidence."""


def _utc_now() -> str:
    """Return current UTC time in RFC3339 format."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_timestamp(value: Any, description: str) -> str:
    """Validate and normalize a required timezone-aware timestamp."""

    if not isinstance(value, str):
        raise EvidenceAdapterError(
            f"{description} must be a timestamp string."
        )

    parsed = parse_timestamp(value)

    if parsed is None:
        raise EvidenceAdapterError(
            f"{description} must be a valid timezone-aware ISO-8601 timestamp."
        )

    return parsed.astimezone(timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


def _optional_timestamp(value: Any) -> str | None:
    """Normalize an optional timestamp without inventing one."""

    if not isinstance(value, str):
        return None

    parsed = parse_timestamp(value)

    if parsed is None:
        return None

    return parsed.astimezone(timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


def _json_copy(value: Any, description: str) -> Any:
    """Make a JSON-safe deep copy."""

    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
        )
        return json.loads(encoded)

    except (TypeError, ValueError) as exc:
        raise EvidenceAdapterError(
            f"{description} is not JSON-compatible: {exc}"
        ) from exc


def _required_text(value: Any, description: str) -> str:
    """Validate a required non-empty string."""

    if not isinstance(value, str) or not value.strip():
        raise EvidenceAdapterError(
            f"{description} must be a non-empty string."
        )

    return value.strip()


def _optional_text(value: Any) -> str | None:
    """Return a non-empty string or None."""

    if not isinstance(value, str) or not value.strip():
        return None

    return value.strip()


def _resource_version(value: Any) -> str | None:
    """Preserve Kubernetes resourceVersion as an opaque string."""

    if value is None:
        return None

    if isinstance(value, (str, int)):
        return str(value)

    raise EvidenceAdapterError(
        "resource_version must be a string, integer or null."
    )


def _first_event_timestamp(event: Mapping[str, Any]) -> Any:
    """Choose the best available occurrence timestamp from an Event."""

    candidates = (
        "event_timestamp",
        "series_last_observed_time",
        "last_timestamp",
        "event_time",
        "first_timestamp",
        "lastObservedTime",
        "lastTimestamp",
        "eventTime",
        "firstTimestamp",
    )

    for key in candidates:
        value = event.get(key)

        if value is not None:
            return value

    series = event.get("series")

    if isinstance(series, dict):
        return (
            series.get("last_observed_time")
            or series.get("lastObservedTime")
        )

    return None


def _tool_errors(
    errors: Mapping[str, Any] | None,
) -> dict[str, list[str]]:
    """Normalize errors recorded during MCP collection."""

    normalized: dict[str, list[str]] = {}

    if errors is None:
        return normalized

    for tool_name, value in errors.items():
        if tool_name not in TOOL_TO_SOURCE_TYPE:
            raise EvidenceAdapterError(
                f"Unknown MCP tool in tool_errors: {tool_name!r}."
            )

        if value is None:
            continue

        if isinstance(value, str):
            messages = [value]
        elif isinstance(value, Sequence):
            messages = [
                str(message)
                for message in value
                if message is not None
            ]
        else:
            messages = [str(value)]

        if messages:
            normalized[tool_name] = messages

    return normalized


def _find_target_pod(
    inventory: Mapping[str, Any],
    pod_name: str,
    expected_namespace: str | None,
) -> dict[str, Any]:
    """Find the exact target Pod in the list_pods response."""

    pods = inventory.get("pods")

    if not isinstance(pods, list):
        raise EvidenceAdapterError(
            "list_pods response must contain a pods array."
        )

    matches = [
        pod
        for pod in pods
        if isinstance(pod, dict)
        and pod.get("name") == pod_name
    ]

    if expected_namespace:
        matches = [
            pod
            for pod in matches
            if pod.get("namespace") == expected_namespace
        ]

    if len(matches) != 1:
        raise EvidenceAdapterError(
            f"Expected exactly one target Pod named {pod_name!r}; "
            f"found {len(matches)}."
        )

    pod = _json_copy(matches[0], "Target Pod")

    _required_text(pod.get("name"), "Target Pod name")
    _required_text(pod.get("namespace"), "Target Pod namespace")
    _required_text(pod.get("uid"), "Target Pod UID")

    return pod


def _validate_response_identity(
    response: Mapping[str, Any],
    target_pod: Mapping[str, Any],
    tool_name: str,
) -> None:
    """Ensure a tool response belongs to the selected Pod instance."""

    if response.get("pod_name") != target_pod["name"]:
        raise EvidenceAdapterError(
            f"{tool_name} returned a different Pod name. "
            "Refusing to mix evidence."
        )

    if response.get("namespace") != target_pod["namespace"]:
        raise EvidenceAdapterError(
            f"{tool_name} returned a different namespace. "
            "Refusing to mix evidence."
        )

    if response.get("pod_uid") != target_pod["uid"]:
        raise EvidenceAdapterError(
            f"{tool_name} returned a different Pod UID. "
            "Refusing to mix observations from different Pod instances."
        )


def _manifest_status(
    tool_name: str,
    *,
    has_response: bool,
    item_count: int,
    errors: Mapping[str, list[str]],
    partial_condition: bool = False,
) -> str:
    """Determine a source-manifest status."""

    if not has_response:
        return "failed"

    if errors.get(tool_name) or partial_condition:
        return "partial"

    # An empty Events list is still a successful API collection.
    if item_count == 0 and tool_name != "get_recent_events":
        return "partial"

    return "success"


def build_evidence_bundle(
    *,
    target_pod_name: str,
    incident_id: str,
    pod_inventory: Mapping[str, Any],
    pod_status_samples: Sequence[Mapping[str, Any]],
    pod_logs: Sequence[Mapping[str, Any]],
    recent_events: Mapping[str, Any] | None,
    tool_errors: Mapping[str, Any] | None = None,
    expected_namespace: str | None = "opspilot-lab",
    expected_status_samples: int | None = None,
    snapshot_id: str | None = None,
    cluster_version: str | None = None,
    collection_attempts: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build a separate EvidenceSnapshot and EvidenceItems list."""

    target_pod_name = _required_text(
        target_pod_name,
        "target_pod_name",
    )
    incident_id = _required_text(
        incident_id,
        "incident_id",
    )

    if expected_status_samples is not None:
        if (
            isinstance(expected_status_samples, bool)
            or not isinstance(expected_status_samples, int)
            or expected_status_samples < 1
        ):
            raise EvidenceAdapterError(
                "expected_status_samples must be an integer greater than zero."
            )

    if snapshot_id is None:
        snapshot_id = f"SNAP-{uuid4().hex}"

    snapshot_id = _required_text(snapshot_id, "snapshot_id")
    errors = _tool_errors(tool_errors)

    inventory = _json_copy(
        pod_inventory,
        "list_pods response",
    )

    if not isinstance(inventory, dict):
        raise EvidenceAdapterError(
            "list_pods response must be a JSON object."
        )

    inventory_collected_at = _normalize_timestamp(
        inventory.get("collected_at"),
        "list_pods collected_at",
    )

    target_pod = _find_target_pod(
        inventory,
        target_pod_name,
        expected_namespace,
    )

    pod_uid = target_pod["uid"]
    namespace = target_pod["namespace"]
    selected_pod_name = target_pod["name"]

    raw_inventory_containers = target_pod.get("containers", [])

    if not isinstance(raw_inventory_containers, list):
        raise EvidenceAdapterError(
            "Target Pod containers must be an array."
        )

    inventory_containers = [
        container
        for container in raw_inventory_containers
        if isinstance(container, dict)
    ]

    for container in inventory_containers:
        _required_text(
            container.get("name"),
            "Container name in list_pods response",
        )

    items: list[dict[str, Any]] = []

    evidence_ids_by_tool: dict[str, list[str]] = {
        tool_name: [] for tool_name in TOOL_ORDER
    }

    def add_item(
        *,
        tool_name: str,
        source_type: str,
        container_name: str | None,
        container_id: str | None,
        collected_at: str,
        observed_at: str | None,
        resource_version: str | None,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Create one EvidenceItem and calculate its payload hash."""

        # Validate against the reversed mapping.
        expected_source_type = TOOL_TO_SOURCE_TYPE.get(tool_name)

        if expected_source_type is None:
            raise EvidenceAdapterError(
                f"Unsupported MCP tool: {tool_name!r}."
            )

        if source_type != expected_source_type:
            raise EvidenceAdapterError(
                f"Tool {tool_name!r} must produce source type "
                f"{expected_source_type!r}, not {source_type!r}."
            )

        safe_payload = _json_copy(
            payload,
            f"{tool_name} payload",
        )

        if not isinstance(safe_payload, dict):
            raise EvidenceAdapterError(
                "Evidence payload must be a JSON object."
            )

        evidence_id = f"E-{uuid4().hex}"

        item = {
            "evidence_id": evidence_id,
            "snapshot_id": snapshot_id,
            "incident_id": incident_id,
            "source_type": source_type,
            "tool_name": tool_name,
            "namespace": namespace,
            "pod_name": selected_pod_name,
            "pod_uid": pod_uid,
            "container_name": container_name,
            "container_id": container_id,
            "collected_at": collected_at,
            "observed_at": observed_at,
            "resource_version": resource_version,
            "payload_hash": calculate_payload_hash(safe_payload),
            "payload": safe_payload,
        }

        items.append(item)
        evidence_ids_by_tool[tool_name].append(evidence_id)

        return item

    # ------------------------------------------------------------
    # 1. Pod inventory evidence
    # ------------------------------------------------------------

    containers_for_inventory = (
        inventory_containers if inventory_containers else [None]
    )

    for container in containers_for_inventory:
        selected_container = (
            _json_copy(container, "Inventory container")
            if container is not None
            else None
        )

        inventory_payload = {
            "pod": target_pod,
            "containers": (
                [selected_container]
                if selected_container is not None
                else []
            ),
        }

        add_item(
            tool_name="list_pods",
            source_type="pod_inventory",
            container_name=(
                selected_container.get("name")
                if selected_container
                else None
            ),
            container_id=None,
            collected_at=inventory_collected_at,
            observed_at=None,
            resource_version=_resource_version(
                target_pod.get("resource_version")
            ),
            payload=inventory_payload,
        )

    # ------------------------------------------------------------
    # 2. Pod status evidence
    # ------------------------------------------------------------

    status_partial = (
        expected_status_samples is not None
        and len(pod_status_samples) < expected_status_samples
    )

    for sample_index, raw_status in enumerate(
        pod_status_samples,
        start=1,
    ):
        status = _json_copy(
            raw_status,
            f"get_pod_status sample #{sample_index}",
        )

        if not isinstance(status, dict):
            raise EvidenceAdapterError(
                f"get_pod_status sample #{sample_index} must be an object."
            )

        _validate_response_identity(
            status,
            target_pod,
            "get_pod_status",
        )

        collected_at = _normalize_timestamp(
            status.get("collected_at"),
            f"get_pod_status sample #{sample_index} collected_at",
        )

        containers = status.get("containers", [])

        if not isinstance(containers, list):
            raise EvidenceAdapterError(
                "get_pod_status containers must be an array."
            )

        selected_containers = [
            container
            for container in containers
            if isinstance(container, dict)
        ]

        if not selected_containers:
            selected_containers = [None]

        for container in selected_containers:
            selected_container = (
                _json_copy(container, "Status container")
                if container is not None
                else None
            )

            if selected_container is not None:
                container_name = _required_text(
                    selected_container.get("name"),
                    "Status container name",
                )

                container_id = _optional_text(
                    selected_container.get("container_id")
                )
            else:
                container_name = None
                container_id = None

            payload = dict(status)
            payload["containers"] = (
                [selected_container]
                if selected_container is not None
                else []
            )

            add_item(
                tool_name="get_pod_status",
                source_type="pod_status",
                container_name=container_name,
                container_id=container_id,
                collected_at=collected_at,
                observed_at=None,
                resource_version=_resource_version(
                    status.get("resource_version")
                ),
                payload=payload,
            )

    # ------------------------------------------------------------
    # 3. Current and previous container logs
    # ------------------------------------------------------------

    logs_partial = False

    for log_index, raw_logs in enumerate(pod_logs, start=1):
        logs = _json_copy(
            raw_logs,
            f"get_pod_logs response #{log_index}",
        )

        if not isinstance(logs, dict):
            raise EvidenceAdapterError(
                f"get_pod_logs response #{log_index} must be an object."
            )

        _validate_response_identity(
            logs,
            target_pod,
            "get_pod_logs",
        )

        container_name = _required_text(
            logs.get("container_name"),
            "get_pod_logs container_name",
        )

        if inventory_containers:
            known_names = {
                container["name"]
                for container in inventory_containers
            }

            if container_name not in known_names:
                raise EvidenceAdapterError(
                    f"get_pod_logs returned unknown container "
                    f"{container_name!r}."
                )

        collected_at = _normalize_timestamp(
            logs.get("collected_at"),
            f"get_pod_logs response #{log_index} collected_at",
        )

        previous = logs.get("previous")

        if not isinstance(previous, bool):
            raise EvidenceAdapterError(
                "get_pod_logs previous must be a boolean."
            )

        if (
            logs.get("collection_status") == "unavailable"
            or logs.get("logs_available") is False
        ):
            logs_partial = True

        # The current MCP server returns the current container ID
        # even for previous=True. Do not attribute it to old logs.
        container_id = (
            None
            if previous
            else _optional_text(logs.get("container_id"))
        )

        add_item(
            tool_name="get_pod_logs",
            source_type="pod_logs",
            container_name=container_name,
            container_id=container_id,
            collected_at=collected_at,
            observed_at=None,
            resource_version=_resource_version(
                logs.get("pod_resource_version")
            ),
            payload=logs,
        )

    # ------------------------------------------------------------
    # 4. Pod-linked Event evidence
    # ------------------------------------------------------------

    event_partial = False
    event_response: dict[str, Any] | None = None
    unlinked_event_count = 0

    if recent_events is not None:
        event_response = _json_copy(
            recent_events,
            "get_recent_events response",
        )

        if not isinstance(event_response, dict):
            raise EvidenceAdapterError(
                "get_recent_events response must be an object."
            )

        event_collected_at = _normalize_timestamp(
            event_response.get("collected_at"),
            "get_recent_events collected_at",
        )

        raw_events = event_response.get("events")

        if not isinstance(raw_events, list):
            raise EvidenceAdapterError(
                "get_recent_events response must contain an events array."
            )

        event_partial = bool(
            event_response.get("result_truncated")
            or event_response.get("collection_truncated")
        )

        for event_index, raw_event in enumerate(raw_events, start=1):
            event = _json_copy(
                raw_event,
                f"Event #{event_index}",
            )

            if not isinstance(event, dict):
                raise EvidenceAdapterError(
                    f"Event #{event_index} must be an object."
                )

            involved = (
                event.get("involved_object")
                or event.get("involvedObject")
                or {}
            )

            if not isinstance(involved, dict):
                unlinked_event_count += 1
                continue

            if involved.get("uid") != pod_uid:
                unlinked_event_count += 1
                continue

            involved_kind = involved.get("kind")

            if involved_kind and involved_kind != "Pod":
                unlinked_event_count += 1
                continue

            involved_namespace = involved.get("namespace")

            if (
                involved_namespace
                and involved_namespace != namespace
            ):
                unlinked_event_count += 1
                continue

            involved_name = involved.get("name")

            if (
                involved_name
                and involved_name != selected_pod_name
            ):
                unlinked_event_count += 1
                continue

            observed_at = _optional_timestamp(
                _first_event_timestamp(event)
            )

            add_item(
                tool_name="get_recent_events",
                source_type="pod_events",
                container_name=None,
                container_id=None,
                collected_at=event_collected_at,
                observed_at=observed_at,
                resource_version=_resource_version(
                    event.get("resource_version")
                ),
                payload={"events": [event]},
            )

        if unlinked_event_count:
            event_partial = True

    # ------------------------------------------------------------
    # 5. Build the source manifest
    # ------------------------------------------------------------

    status_by_tool = {
        "list_pods": _manifest_status(
            "list_pods",
            has_response=True,
            item_count=len(evidence_ids_by_tool["list_pods"]),
            errors=errors,
        ),
        "get_pod_status": _manifest_status(
            "get_pod_status",
            has_response=bool(pod_status_samples),
            item_count=len(evidence_ids_by_tool["get_pod_status"]),
            errors=errors,
            partial_condition=status_partial,
        ),
        "get_pod_logs": _manifest_status(
            "get_pod_logs",
            has_response=bool(pod_logs),
            item_count=len(evidence_ids_by_tool["get_pod_logs"]),
            errors=errors,
            partial_condition=logs_partial,
        ),
        "get_recent_events": _manifest_status(
            "get_recent_events",
            has_response=event_response is not None,
            item_count=len(evidence_ids_by_tool["get_recent_events"]),
            errors=errors,
            partial_condition=event_partial,
        ),
    }

    source_manifest = [
        {
            "tool_name": tool_name,
            "status": status_by_tool[tool_name],
            "evidence_ids": evidence_ids_by_tool[tool_name],
        }
        for tool_name in TOOL_ORDER
    ]

    snapshot = {
        "snapshot_id": snapshot_id,
        "incident_id": incident_id,
        "captured_at": _utc_now(),
        "cluster_version": cluster_version,
        "source_manifest": source_manifest,
    }

    # Preserve the per-request collection audit trail inside the snapshot:
    # the source manifest only records a coarse status such as "partial", which
    # cannot tell a previous-log success from a current-log failure. EQG needs
    # the per-attempt outcome to reconcile a missing EvidenceItem.
    if collection_attempts is not None:
        attempts = _json_copy(
            list(collection_attempts),
            "collection_attempts",
        )

        if not isinstance(attempts, list):
            raise EvidenceAdapterError(
                "collection_attempts must be a list."
            )

        snapshot["collection_attempts"] = attempts

    return snapshot, items


def validate_evidence_bundle(
    snapshot: dict[str, Any],
    evidence_items: list[dict[str, Any]],
    schema_dir: str | Path | None = None,
) -> None:
    """Validate the snapshot and all EvidenceItems against Draft 2020-12."""

    if schema_dir is None:
        schema_dir = (
            Path(__file__).resolve().parents[1]
            / "contracts"
            / "v1"
        )

    schema_dir = Path(schema_dir)

    snapshot_schema_path = (
        schema_dir / "evidence-snapshot.schema.json"
    )

    item_schema_path = (
        schema_dir / "evidence-item.schema.json"
    )

    if not snapshot_schema_path.is_file():
        raise EvidenceAdapterError(
            f"Snapshot schema not found: {snapshot_schema_path}"
        )

    if not item_schema_path.is_file():
        raise EvidenceAdapterError(
            f"EvidenceItem schema not found: {item_schema_path}"
        )

    snapshot_schema = json.loads(
        snapshot_schema_path.read_text(encoding="utf-8")
    )

    item_schema = json.loads(
        item_schema_path.read_text(encoding="utf-8")
    )

    Draft202012Validator.check_schema(snapshot_schema)
    Draft202012Validator.check_schema(item_schema)

    snapshot_validator = Draft202012Validator(
        snapshot_schema,
        format_checker=FormatChecker(),
    )

    item_validator = Draft202012Validator(
        item_schema,
        format_checker=FormatChecker(),
    )

    errors: list[str] = []

    for error in snapshot_validator.iter_errors(snapshot):
        location = ".".join(
            str(part) for part in error.absolute_path
        ) or "<snapshot>"

        errors.append(
            f"EvidenceSnapshot {location}: {error.message}"
        )

    for index, item in enumerate(evidence_items, start=1):
        for error in item_validator.iter_errors(item):
            location = ".".join(
                str(part) for part in error.absolute_path
            ) or "<item>"

            errors.append(
                f"EvidenceItem #{index} {location}: {error.message}"
            )

    if errors:
        raise EvidenceAdapterError(
            "Evidence contract validation failed:\n- "
            + "\n- ".join(errors)
        )
