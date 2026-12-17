
"""Read named observations from normalized OpsPilot evidence payloads."""

from __future__ import annotations

import re
from typing import Any


MISSING = object()

# Log fields share one contract: existence of an EvidenceItem or a successful
# log request does NOT imply that application log content exists.
LOG_FIELDS = frozenset({
    "logs_current",
    "logs_previous",
    "logs_current_or_previous",
})

LOG_FAILURE_STATUSES = frozenset({
    "failed",
    "failure",
    "error",
    "timeout",
    "timed_out",
    "collection_failed",
})

CONDITION_ATTRIBUTES = (
    "last_transition_time",
    "last_probe_time",
    "status",
    "reason",
    "message",
)


def _dict(value: Any) -> dict[str, Any]:
    """Return a dictionary or an empty dictionary."""
    return value if isinstance(value, dict) else {}


def _first(*values: Any) -> Any:
    """Return the first available, non-null value."""
    for value in values:
        if value is not MISSING and value is not None:
            return value

    return MISSING


def _log_text(payload: dict[str, Any]) -> Any:
    """Return the raw log text from supported payload shapes."""

    return _first(
        payload.get("logs"),
        payload.get("text"),
        payload.get("content"),
    )


def log_collection_state(payload: dict[str, Any]) -> str:
    """Classify a pod_logs payload without conflating request and content.

    Returns one of:

    - ``content``: the request succeeded and meaningful text exists.
    - ``empty``: the request succeeded but there is no application content
      (empty or whitespace-only text, zero lines).
    - ``unavailable``: a documented, expected absence such as
      ``no_previous_terminated_instance``.
    - ``failed``: collection failed or timed out; absence is NOT proven.
    - ``unknown``: the payload carries no usable collection state.
    """

    if not isinstance(payload, dict):
        return "unknown"

    status = payload.get("collection_status")

    if isinstance(status, str):
        normalized = status.strip().lower()

        if normalized == "unavailable":
            return "unavailable"

        if normalized in LOG_FAILURE_STATUSES:
            return "failed"

        if normalized == "success":
            logs = _log_text(payload)

            if logs is MISSING or logs is None:
                return "empty"

            if isinstance(logs, str):
                return "content" if logs.strip() else "empty"

            return "content"

        return "unknown"

    # Legacy fixtures expose only ``available`` / ``logs_available``.
    # In the existing contract this flag means "the log endpoint answered",
    # not "the response contains log content".
    available = _first(
        payload.get("logs_available"),
        payload.get("available"),
    )

    if available is False:
        return "unavailable"

    logs = _log_text(payload)

    if logs is MISSING or logs is None:
        return "unknown"

    if isinstance(logs, str):
        return "content" if logs.strip() else "empty"

    return "content"


def has_log_content(payload: dict[str, Any]) -> bool:
    """Return True only when meaningful application log text exists."""

    return log_collection_state(payload) == "content"


def collect_log_observations(
    field: str,
    source_type: str,
    evidence_items: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    """Return ``(log_state, item)`` for log EvidenceItems of one field.

    Unavailable and failed collections are returned too, because the caller
    must be able to distinguish "no logs expected" from "collection failed".
    """

    observations: list[tuple[str, dict[str, Any]]] = []

    for item in evidence_items:
        if item.get("source_type") != source_type:
            continue

        payload = item.get("payload")

        if not isinstance(payload, dict):
            continue

        previous = payload.get("previous")

        if field == "logs_current" and previous is not False:
            continue

        if field == "logs_previous" and previous is not True:
            continue

        if (
            field == "logs_current_or_previous"
            and not isinstance(previous, bool)
        ):
            continue

        observations.append((log_collection_state(payload), item))

    return observations


def _containers(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Find container data in supported evidence payload structures."""

    candidates = [
        payload.get("containers"),
        _dict(payload.get("pod")).get("containers"),
        _dict(_dict(payload.get("spec")).get("template")).get("containers"),
        _dict(
            _dict(_dict(payload.get("spec")).get("template")).get("spec")
        ).get("containers"),
        _dict(payload.get("spec")).get("containers"),
    ]

    for candidate in candidates:
        if isinstance(candidate, list):
            return [
                item
                for item in candidate
                if isinstance(item, dict)
            ]

    return []


def _select_container(
    payload: dict[str, Any],
    item: dict[str, Any],
) -> dict[str, Any]:
    """Select the container identified by the EvidenceItem."""

    containers = _containers(payload)
    wanted = item.get("container_name")

    if wanted:
        for container in containers:
            if container.get("name") == wanted:
                return container

    return containers[0] if len(containers) == 1 else {}


def _pod(payload: dict[str, Any]) -> dict[str, Any]:
    """Get the Pod section or use the payload itself."""

    pod = payload.get("pod")

    return pod if isinstance(pod, dict) else payload


def _terminated(container: dict[str, Any]) -> dict[str, Any]:
    """Read both nested and flattened terminated container states."""

    last_state = _dict(
        container.get("last_state") or container.get("lastState")
    )

    # MCP representation:
    # {"type": "terminated", "reason": "...", "exit_code": 1}
    if last_state.get("type") == "terminated":
        return last_state

    # Kubernetes-style normalized representation:
    # {"terminated": {"reason": "...", "exit_code": 1}}
    terminated = last_state.get("terminated")

    if isinstance(terminated, dict):
        return terminated

    # Some payloads put the runtime status under "status".
    status = _dict(container.get("status"))

    last_state = _dict(
        status.get("last_state") or status.get("lastState")
    )

    if last_state.get("type") == "terminated":
        return last_state

    terminated = last_state.get("terminated")

    return terminated if isinstance(terminated, dict) else {}


def _waiting(container: dict[str, Any]) -> dict[str, Any]:
    """Read both nested and flattened waiting container states."""

    state = _dict(container.get("state"))

    # MCP representation:
    # {"type": "waiting", "reason": "CrashLoopBackOff"}
    if state.get("type") == "waiting":
        return state

    waiting = state.get("waiting")

    if isinstance(waiting, dict):
        return waiting

    # Support runtime status nested under "status".
    status = _dict(container.get("status"))
    state = _dict(status.get("state"))

    if state.get("type") == "waiting":
        return state

    waiting = state.get("waiting")

    return waiting if isinstance(waiting, dict) else {}


def _resources(container: dict[str, Any]) -> dict[str, Any]:
    """Read container resource requests and limits."""

    spec = _dict(container.get("spec"))
    resources = container.get("resources") or spec.get("resources")

    return resources if isinstance(resources, dict) else {}


def _events(
    payload: dict[str, Any],
    item: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return only Events proven to belong to the expected Pod UID."""

    raw = payload.get("events")
    candidates = raw if isinstance(raw, list) else [payload]

    expected_uid = _first(
        item.get("pod_uid"),
        _dict(payload.get("pod")).get("uid"),
        payload.get("pod_uid"),
        payload.get("uid"),
    )

    result: list[dict[str, Any]] = []

    for event in candidates:
        if not isinstance(event, dict):
            continue

        involved = (
            event.get("involvedObject")
            or event.get("involved_object")
            or {}
        )

        involved_uid = (
            involved.get("uid")
            if isinstance(involved, dict)
            else None
        )

        if involved_uid is None:
            involved_uid = event.get("involved_object_uid")

        # The event itself must contain the matching Pod UID.
        if not expected_uid or not involved_uid:
            continue

        if involved_uid != expected_uid:
            continue

        result.append(event)

    return result


def _image_pull_policy(
    container: dict[str, Any],
    payload: dict[str, Any],
) -> Any:
    """Read imagePullPolicy in MCP and Kubernetes naming formats."""

    spec = _dict(container.get("spec"))

    return _first(
        container.get("image_pull_policy"),
        container.get("imagePullPolicy"),
        spec.get("image_pull_policy"),
        spec.get("imagePullPolicy"),
        payload.get("image_pull_policy"),
        payload.get("imagePullPolicy"),
    )


def _conditions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Find Pod condition objects in supported payload structures."""

    candidates = (
        payload.get("conditions"),
        _dict(payload.get("pod")).get("conditions"),
        _dict(payload.get("status")).get("conditions"),
    )

    for candidate in candidates:
        if isinstance(candidate, list):
            return [
                condition
                for condition in candidate
                if isinstance(condition, dict)
            ]

    return []


def _condition_key(value: Any) -> str:
    """Normalize a condition type for scenario field matching."""

    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _extract_condition_field(
    field: str,
    payload: dict[str, Any],
) -> Any:
    """Return a Pod condition, or one of its attributes.

    Supported fields:
      pod_conditions
      pod_condition_<type>
      pod_condition_<type>_<status|reason|message|last_probe_time|last_transition_time>

    The type token is normalized, so `scheduled`, `podscheduled` and
    `PodScheduled` all select the PodScheduled condition.
    """

    if field == "pod_conditions":
        conditions = _conditions(payload)
        return conditions if conditions else MISSING

    if not field.startswith("pod_condition_"):
        return MISSING

    rest = field[len("pod_condition_"):]

    if not rest:
        return MISSING

    attribute: str | None = None
    type_token = rest

    for candidate in CONDITION_ATTRIBUTES:
        suffix = f"_{candidate}"
        if rest.endswith(suffix):
            attribute = candidate
            type_token = rest[:-len(suffix)]
            break

    wanted = _condition_key(type_token)

    if not wanted:
        return MISSING

    for condition in _conditions(payload):
        actual = _condition_key(condition.get("type"))

        if actual == wanted or actual == f"pod{wanted}":
            if attribute is None:
                return condition

            camel = re.sub(
                r"_([a-z])",
                lambda match: match.group(1).upper(),
                attribute,
            )

            return _first(
                condition.get(attribute),
                condition.get(camel),
            )

    return MISSING


def extract_field(
    field: str,
    item: dict[str, Any],
) -> Any:
    """Return a field value or MISSING. No missing value is fabricated."""

    payload = _dict(item.get("payload"))
    pod = _pod(payload)

    container = _select_container(payload, item)

    waiting = _waiting(container)
    terminated = _terminated(container)
    resources = _resources(container)

    if field == "pod_uid":
        return _first(
            item.get("pod_uid"),
            pod.get("uid"),
            payload.get("pod_uid"),
            payload.get("uid"),
        )

    if field == "pod_phase":
        return _first(
            pod.get("phase"),
            payload.get("phase"),
        )

    if field in {"pod_reason", "pod_message"}:
        attribute = field.split("_", 1)[1]
        return _first(
            payload.get(attribute),
            pod.get(attribute),
        )

    if field in {"node_name", "pod_ip", "host_ip", "start_time"}:
        spec = _dict(payload.get("spec"))

        return _first(
            payload.get(field),
            pod.get(field),
            spec.get(field),
            spec.get("node_name") if field == "node_name" else None,
        )

    if field == "pod_conditions" or field.startswith("pod_condition_"):
        return _extract_condition_field(field, payload)

    if field == "container_state_waiting_reason":
        return _first(
            waiting.get("reason"),
            _dict(
                payload.get("container_state_waiting")
            ).get("reason"),
            payload.get("waiting_reason"),
        )

    if field == "restart_count":
        status = _dict(container.get("status"))

        return _first(
            container.get("restart_count"),
            container.get("restartCount"),
            status.get("restart_count"),
            status.get("restartCount"),
            payload.get("restart_count"),
        )

    if field == "last_state_terminated":
        return terminated if terminated else MISSING

    if field == "container_last_state_terminated_reason":
        return _first(terminated.get("reason"))

    if field == "exit_code":
        return _first(
            terminated.get("exit_code"),
            terminated.get("exitCode"),
        )

    if field == "container_image":
        spec = _dict(container.get("spec"))

        return _first(
            container.get("image"),
            spec.get("image"),
            payload.get("image"),
        )

    if field in {
        "resource_requests",
        "resource_limits",
        "resource_requests_limits",
    }:
        requests = resources.get("requests")
        limits = resources.get("limits")

        if field == "resource_requests":
            return (
                requests
                if isinstance(requests, dict) and requests
                else MISSING
            )

        if field == "resource_limits":
            return (
                limits
                if isinstance(limits, dict) and limits
                else MISSING
            )

        combined = {}

        if isinstance(requests, dict) and requests:
            combined["requests"] = requests

        if isinstance(limits, dict) and limits:
            combined["limits"] = limits

        return combined if combined else MISSING

    if field in LOG_FIELDS:
        previous = payload.get("previous")
        state = log_collection_state(payload)
        logs = _log_text(payload)

        # A failed request must never be reported as absent content.
        if state in {"unavailable", "failed", "unknown"}:
            return MISSING

        if state == "empty" and (logs is MISSING or logs is None):
            logs = ""

        if logs is MISSING:
            return MISSING

        if field == "logs_current" and previous is not False:
            return MISSING

        if field == "logs_previous" and previous is not True:
            return MISSING

        if (
            field == "logs_current_or_previous"
            and not isinstance(previous, bool)
        ):
            return MISSING

        return logs

    if field in {"linked_events", "event_timestamps"}:
        events = _events(payload, item)

        if field == "linked_events":
            return events if events else MISSING

        timestamps: list[dict[str, Any]] = []

        timestamp_keys = (
            # Actual MCP output.
            "event_timestamp",
            "event_time",
            "first_timestamp",
            "last_timestamp",
            "series_last_observed_time",

            # Legacy and Kubernetes API naming formats.
            "eventTime",
            "firstTimestamp",
            "lastTimestamp",
            "lastObservedTime",
        )

        for event in events:
            values = {
                key: event[key]
                for key in timestamp_keys
                if event.get(key) is not None
            }

            series = _dict(event.get("series"))

            if series.get("lastObservedTime") is not None:
                values["series.lastObservedTime"] = (
                    series["lastObservedTime"]
                )

            if series.get("last_observed_time") is not None:
                values["series.last_observed_time"] = (
                    series["last_observed_time"]
                )

            if values:
                timestamps.append(values)

        return timestamps if timestamps else MISSING

    if field == "no_errimageneverpull":
        pull_policy = _image_pull_policy(
            container,
            payload,
        )

        # Unknown configuration must not be treated as verified.
        if pull_policy is MISSING:
            return MISSING

        normalized_policy = str(pull_policy).strip().lower()

        # These policies attempt an image pull.
        return normalized_policy in {"always", "ifnotpresent"}

    if field == "manifest_image_pull_policy":
        return _image_pull_policy(
            container,
            payload,
        )

    # Last-resort direct lookup supports additional scenario fields.
    return payload.get(field, MISSING)


def collect_field_values(
    field: str,
    source_type: str,
    evidence_items: list[dict[str, Any]],
) -> list[tuple[Any, dict[str, Any]]]:
    """Collect values from EvidenceItems with the requested source type."""

    values: list[tuple[Any, dict[str, Any]]] = []

    for item in evidence_items:
        if item.get("source_type") != source_type:
            continue

        value = extract_field(field, item)

        if value is not MISSING and value is not None:
            values.append((value, item))

    return values
