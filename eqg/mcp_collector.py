"""Live read-only evidence collection through the OpsPilot MCP server.

The collector supports two modes:

1. Legacy fixed-count mode when ``scenario`` is omitted. This preserves the
   original public API for existing callers and tests.
2. Scenario-aware mode when a validated scenario dictionary is supplied. In
   this mode, status observations (and Events when they are critical) are
   collected until every critical scenario observation passes, the configured
   sample limit is reached, or the overall collection deadline expires.

The collector never changes Kubernetes resources and never fabricates data.
"""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from mcp import Client

from .completeness import evaluate_completeness
from .evidence_adapter import build_evidence_bundle
from .scenario import validate_scenario


REQUIRED_TOOLS = {
    "list_pods",
    "get_pod_status",
    "get_pod_logs",
    "get_recent_events",
}

POLLABLE_CRITICAL_SOURCE_TYPES = {"pod_status", "pod_events"}

# Pod discovery is retried because a newly created Pod may not appear in the
# first inventory response immediately. Retries are small and bounded; they
# never extend the overall collection deadline.
POD_DISCOVERY_MAX_ATTEMPTS = 3
POD_DISCOVERY_RETRY_INTERVAL_SECONDS = 0.75


class MCPCollectionError(RuntimeError):
    """Raised when live MCP collection cannot safely continue."""


@dataclass
class MCPCollection:
    """Raw MCP responses plus an audit trail for the collection run."""

    target_pod: dict[str, Any]
    pod_inventory: dict[str, Any]
    pod_status_samples: list[dict[str, Any]]
    pod_logs: list[dict[str, Any]]
    recent_events: dict[str, Any] | None
    tool_errors: dict[str, list[str]]
    expected_status_samples: int | None
    collection_started_at: str
    collection_finished_at: str
    collection_duration_seconds: float
    status_collection_duration_seconds: float
    finalization_duration_seconds: float
    finalization_reserve_seconds: float
    collection_stop_reason: str
    critical_observations_satisfied: bool | None
    attempt_history: list[dict[str, Any]]
    missing_critical_observations: list[str] = field(default_factory=list)


def _utc_now_iso() -> str:
    """Return a timezone-aware UTC timestamp."""

    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _content_error(result: Any) -> str:
    """Extract a readable message from an MCP tool error."""

    messages: list[str] = []

    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)

        if isinstance(text, str) and text.strip():
            messages.append(text.strip())

    return "; ".join(messages) or "MCP tool returned is_error=True."


def _structured_content(
    result: Any,
    tool_name: str,
) -> dict[str, Any]:
    """Read the structured JSON object returned by an MCP tool."""

    if getattr(result, "is_error", False):
        raise MCPCollectionError(
            f"{tool_name} failed: {_content_error(result)}"
        )

    structured = getattr(result, "structured_content", None)

    if isinstance(structured, dict):
        return structured

    # Fallback for servers that return a JSON object as text content.
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)

        if not isinstance(text, str):
            continue

        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            continue

        if isinstance(decoded, dict):
            return decoded

    raise MCPCollectionError(
        f"{tool_name} did not return a structured JSON object."
    )


async def _call_tool(
    client: Any,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Call one MCP tool, optionally enforcing a per-call timeout."""

    try:
        call = client.call_tool(tool_name, arguments)

        if timeout_seconds is None:
            result = await call
        else:
            result = await asyncio.wait_for(
                call,
                timeout=timeout_seconds,
            )

    except asyncio.TimeoutError as exc:
        raise MCPCollectionError(
            f"{tool_name} timed out after {timeout_seconds:.2f} seconds."
        ) from exc

    except Exception as exc:
        raise MCPCollectionError(
            f"Could not call MCP tool {tool_name}: {exc}"
        ) from exc

    return _structured_content(result, tool_name)


def _record_error(
    errors: dict[str, list[str]],
    tool_name: str,
    exc: Exception | str,
) -> None:
    """Record a failed collection operation without hiding the failure."""

    errors.setdefault(tool_name, []).append(str(exc))


def _required_text(value: Any, description: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MCPCollectionError(
            f"{description} must be a non-empty string."
        )

    return value.strip()


def _validate_pod_response(
    response: Mapping[str, Any],
    target_pod: Mapping[str, Any],
    tool_name: str,
    *,
    container_name: str | None = None,
) -> None:
    """Reject responses that belong to another Pod or container."""

    if response.get("pod_name") != target_pod.get("name"):
        raise MCPCollectionError(
            f"{tool_name} returned a different Pod name. "
            "Refusing to mix evidence."
        )

    if response.get("namespace") != target_pod.get("namespace"):
        raise MCPCollectionError(
            f"{tool_name} returned a different namespace. "
            "Refusing to mix evidence."
        )

    if response.get("pod_uid") != target_pod.get("uid"):
        raise MCPCollectionError(
            f"{tool_name} returned a different Pod UID. "
            "The Pod may have been replaced during collection."
        )

    if container_name is not None:
        if response.get("container_name") != container_name:
            raise MCPCollectionError(
                f"{tool_name} returned a different container name."
            )


def _critical_source_types(
    scenario: Mapping[str, Any],
) -> set[str]:
    return {
        str(rule["source_type"])
        for rule in scenario["required_observations"]
        if rule.get("criticality") == "critical"
    }


def _critical_observation_status(
    *,
    scenario: dict[str, Any],
    pod_name: str,
    namespace: str,
    pod_inventory: dict[str, Any],
    pod_status_samples: list[dict[str, Any]],
    recent_events: dict[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Return whether critical observations passed and which fields failed.

    This deliberately reuses the EQG's field extraction and completeness
    rules. The collector therefore does not invent a second interpretation of
    scenario requirements.
    """

    _, evidence_items = build_evidence_bundle(
        target_pod_name=pod_name,
        incident_id="INC-COLLECTION-PROGRESS",
        pod_inventory=pod_inventory,
        pod_status_samples=pod_status_samples,
        pod_logs=[],
        recent_events=recent_events,
        tool_errors={},
        expected_namespace=namespace,
        expected_status_samples=None,
    )

    _, checks = evaluate_completeness(scenario, evidence_items)
    checks_by_field = {
        check.get("field"): check
        for check in checks
        if isinstance(check, dict)
    }

    critical_rules = [
        rule
        for rule in scenario["required_observations"]
        if rule.get("criticality") == "critical"
    ]

    missing = [
        rule["field"]
        for rule in critical_rules
        if not bool(
            checks_by_field.get(rule["field"], {}).get("passed", False)
        )
    ]

    return not missing, missing


def _critical_observations_passed(
    *,
    scenario: dict[str, Any],
    pod_name: str,
    namespace: str,
    pod_inventory: dict[str, Any],
    pod_status_samples: list[dict[str, Any]],
    recent_events: dict[str, Any] | None,
) -> bool:
    """Backward-compatible boolean view of the critical observation status."""

    satisfied, _ = _critical_observation_status(
        scenario=scenario,
        pod_name=pod_name,
        namespace=namespace,
        pod_inventory=pod_inventory,
        pod_status_samples=pod_status_samples,
        recent_events=recent_events,
    )
    return satisfied


async def collect_from_mcp(
    *,
    pod_name: str,
    mcp_url: str = "http://127.0.0.1:8001/mcp",
    expected_namespace: str = "opspilot-lab",
    status_samples: int = 2,
    sample_interval_seconds: float = 10,
    since_seconds: int = 86400,
    event_limit: int = 100,
    scenario: dict[str, Any] | None = None,
    max_status_samples: int = 120,
    max_collection_duration_seconds: float = 180,
    per_call_timeout_seconds: float = 15,
    finalization_reserve_seconds: float = 60,
    client_factory: Callable[[str], Any] | None = None,
    sleep: Callable[[float], Any] | None = None,
) -> MCPCollection:
    """Collect MCP evidence in fixed-count or scenario-aware mode.

    When ``scenario`` is supplied, only critical observations from
    ``pod_status`` and ``pod_events`` are used as polling stop conditions.
    This supports the current SC-01, SC-02 and SC-04 contracts. Logs are
    collected after polling, because they are expected (not critical) in the
    current three scenarios.

    In scenario-aware mode, status polling stops before the overall deadline
    so that Events and logs still receive a reserved finalization budget. A
    timed-out or failed attempt is recorded in both ``tool_errors`` and
    ``attempt_history``. Pod identity mismatches remain fatal.

    No Kubernetes resource is created, changed or deleted.
    """

    pod_name = _required_text(pod_name, "pod_name")
    mcp_url = _required_text(mcp_url, "mcp_url")
    expected_namespace = _required_text(
        expected_namespace,
        "expected_namespace",
    )

    if (
        isinstance(status_samples, bool)
        or not isinstance(status_samples, int)
        or status_samples < 1
    ):
        raise ValueError(
            "status_samples must be an integer greater than zero."
        )

    if (
        isinstance(max_status_samples, bool)
        or not isinstance(max_status_samples, int)
        or max_status_samples < 1
    ):
        raise ValueError(
            "max_status_samples must be an integer greater than zero."
        )

    if (
        isinstance(sample_interval_seconds, bool)
        or not isinstance(sample_interval_seconds, (int, float))
        or not math.isfinite(float(sample_interval_seconds))
        or sample_interval_seconds < 0
    ):
        raise ValueError(
            "sample_interval_seconds must be a finite number greater than or equal to zero."
        )

    for name, value in (
        ("max_collection_duration_seconds", max_collection_duration_seconds),
        ("per_call_timeout_seconds", per_call_timeout_seconds),
        ("finalization_reserve_seconds", finalization_reserve_seconds),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or value <= 0
        ):
            raise ValueError(f"{name} must be a finite number greater than zero.")

    if (
        isinstance(since_seconds, bool)
        or not isinstance(since_seconds, int)
        or not 1 <= since_seconds <= 604800
    ):
        raise ValueError(
            "since_seconds must be between 1 and 604800."
        )

    if (
        isinstance(event_limit, bool)
        or not isinstance(event_limit, int)
        or not 1 <= event_limit <= 500
    ):
        raise ValueError(
            "event_limit must be between 1 and 500."
        )

    scenario_data: dict[str, Any] | None = None
    adaptive_mode = scenario is not None
    needs_event_poll = False

    if scenario is not None:
        if not isinstance(scenario, dict):
            raise ValueError("scenario must be a loaded scenario dictionary.")

        scenario_data = validate_scenario(scenario)
        critical_sources = _critical_source_types(scenario_data)
        unsupported_sources = critical_sources - POLLABLE_CRITICAL_SOURCE_TYPES

        if unsupported_sources:
            raise MCPCollectionError(
                "Scenario-aware polling currently supports critical "
                "observations from pod_status and pod_events. Unsupported "
                "critical source types: "
                + ", ".join(sorted(unsupported_sources))
            )

        needs_event_poll = "pod_events" in critical_sources

    if client_factory is None:
        client_factory = Client

    if sleep is None:
        sleep = asyncio.sleep

    loop = asyncio.get_running_loop()
    started_monotonic = loop.time()
    deadline = started_monotonic + float(max_collection_duration_seconds)
    # Keep at least part of short test budgets usable for finalization while
    # honoring the requested reserve for normal live collections.
    effective_finalization_reserve = min(
        float(finalization_reserve_seconds),
        float(max_collection_duration_seconds) * 0.5,
    )
    status_phase_deadline = deadline - effective_finalization_reserve
    collection_started_at = _utc_now_iso()

    errors: dict[str, list[str]] = {}
    attempt_history: list[dict[str, Any]] = []
    attempt_counts: dict[str, int] = {}

    pod_status_samples: list[dict[str, Any]] = []
    pod_logs: list[dict[str, Any]] = []
    recent_events: dict[str, Any] | None = None
    target_pod: dict[str, Any] | None = None
    pod_inventory: dict[str, Any] | None = None

    critical_satisfied: bool | None = False if adaptive_mode else None
    stop_reason = "not_started"

    def remaining_seconds(until: float | None = None) -> float:
        end_at = deadline if until is None else min(deadline, until)
        return max(0.0, end_at - loop.time())

    async def recorded_call(
        client: Any,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: str,
        phase_deadline: float | None = None,
        timeout_budget_seconds: float | None = None,
    ) -> dict[str, Any] | None:
        """Call one tool and preserve success, failure or deadline skip."""

        attempt_number = attempt_counts.get(tool_name, 0) + 1
        attempt_counts[tool_name] = attempt_number
        attempted_at = _utc_now_iso()
        started = loop.time()
        remaining = remaining_seconds(phase_deadline)
        if timeout_budget_seconds is not None:
            remaining = min(remaining, max(0.0, timeout_budget_seconds))

        if remaining <= 0:
            message = (
                f"Collection deadline reached before {tool_name} "
                f"({context})."
            )
            attempt_history.append({
                "tool_name": tool_name,
                "attempt": attempt_number,
                "context": context,
                "attempted_at": attempted_at,
                "completed_at": _utc_now_iso(),
                "duration_seconds": 0.0,
                "outcome": "skipped_deadline",
                "error": message,
            })
            _record_error(errors, tool_name, message)
            return None

        timeout = min(float(per_call_timeout_seconds), remaining)

        try:
            response = await _call_tool(
                client,
                tool_name,
                arguments,
                timeout_seconds=timeout,
            )

        except Exception as exc:
            duration = max(0.0, loop.time() - started)
            attempt_history.append({
                "tool_name": tool_name,
                "attempt": attempt_number,
                "context": context,
                "attempted_at": attempted_at,
                "completed_at": _utc_now_iso(),
                "duration_seconds": round(duration, 4),
                "outcome": "error",
                "error": str(exc),
            })
            _record_error(errors, tool_name, exc)
            return None

        duration = max(0.0, loop.time() - started)
        attempt_history.append({
            "tool_name": tool_name,
            "attempt": attempt_number,
            "context": context,
            "attempted_at": attempted_at,
            "completed_at": _utc_now_iso(),
            "duration_seconds": round(duration, 4),
            "outcome": "success",
            "error": None,
        })
        return response

    def mark_invalid_response(
        tool_name: str,
        message: str,
    ) -> None:
        """Change the last successful call record into an invalid response."""

        _record_error(errors, tool_name, message)

        if attempt_history and attempt_history[-1].get("tool_name") == tool_name:
            attempt_history[-1]["outcome"] = "invalid_response"
            attempt_history[-1]["error"] = message

    async def collect_events(
        client: Any,
        *,
        context: str,
        phase_deadline: float | None = None,
        timeout_budget_seconds: float | None = None,
    ) -> None:
        nonlocal recent_events

        candidate = await recorded_call(
            client,
            "get_recent_events",
            {
                "pod_name": pod_name,
                "since_seconds": since_seconds,
                "limit": event_limit,
            },
            context=context,
            phase_deadline=phase_deadline,
            timeout_budget_seconds=timeout_budget_seconds,
        )

        if candidate is None:
            return

        if not isinstance(candidate.get("events"), list):
            mark_invalid_response(
                "get_recent_events",
                "get_recent_events response does not contain an events array.",
            )
            return

        recent_events = candidate

    async with client_factory(mcp_url) as client:
        # 1. Discover the expected MCP tools.
        remaining = remaining_seconds()

        if remaining <= 0:
            raise MCPCollectionError(
                "Collection deadline expired before MCP tool discovery."
            )

        try:
            tools_result = await asyncio.wait_for(
                client.list_tools(),
                timeout=min(float(per_call_timeout_seconds), remaining),
            )
        except asyncio.TimeoutError as exc:
            raise MCPCollectionError(
                "MCP tool discovery timed out."
            ) from exc
        except Exception as exc:
            raise MCPCollectionError(
                f"Could not discover MCP tools: {exc}"
            ) from exc

        available_tools = {
            tool.name
            for tool in getattr(tools_result, "tools", [])
        }
        missing_tools = REQUIRED_TOOLS - available_tools

        if missing_tools:
            raise MCPCollectionError(
                "The MCP server is missing required tools: "
                + ", ".join(sorted(missing_tools))
            )

        # 2. Discover the exact target Pod instance. A newly created Pod can
        # be briefly absent from an inventory response. Retry a small, fixed
        # number of times within the same overall collection deadline instead
        # of failing on one empty inventory result.
        target_pod = None
        available_names: list[str] = []
        discovery_failure_reasons: list[str] = []

        for discovery_index in range(1, POD_DISCOVERY_MAX_ATTEMPTS + 1):
            pod_inventory = await recorded_call(
                client,
                "list_pods",
                {},
                context=(
                    f"target Pod discovery "
                    f"{discovery_index}/{POD_DISCOVERY_MAX_ATTEMPTS}"
                ),
            )

            if pod_inventory is None:
                discovery_failure_reasons.append(
                    f"attempt {discovery_index}: list_pods call failed"
                )
            else:
                pods = pod_inventory.get("pods")

                if not isinstance(pods, list):
                    mark_invalid_response(
                        "list_pods",
                        "list_pods response does not contain a pods array.",
                    )
                    raise MCPCollectionError(
                        "list_pods response does not contain a pods array."
                    )

                matches = [
                    pod
                    for pod in pods
                    if isinstance(pod, dict)
                    and pod.get("name") == pod_name
                    and pod.get("namespace") == expected_namespace
                ]

                available_names = [
                    pod.get("name")
                    for pod in pods
                    if isinstance(pod, dict)
                    and pod.get("namespace") == expected_namespace
                ]

                if len(matches) == 1:
                    target_pod = matches[0]
                    break

                reason = (
                    f"Expected one Pod named {pod_name!r} in namespace "
                    f"{expected_namespace!r}; found {len(matches)}. "
                    f"Available Pods: {available_names}"
                )
                discovery_failure_reasons.append(
                    f"attempt {discovery_index}: {reason}"
                )

                # The MCP call itself succeeded; only the requested Pod was
                # not visible yet. Preserve this as a discovery outcome, not
                # as a lasting tool failure if a later retry succeeds.
                if (
                    attempt_history
                    and attempt_history[-1].get("tool_name") == "list_pods"
                ):
                    attempt_history[-1]["outcome"] = "target_not_found"
                    attempt_history[-1]["error"] = reason

            if discovery_index < POD_DISCOVERY_MAX_ATTEMPTS:
                remaining = remaining_seconds()
                if remaining <= 0:
                    break

                delay = min(
                    POD_DISCOVERY_RETRY_INTERVAL_SECONDS,
                    remaining,
                )
                try:
                    await asyncio.wait_for(
                        sleep(delay),
                        timeout=remaining,
                    )
                except asyncio.TimeoutError:
                    break

        if target_pod is None:
            detail = " | ".join(discovery_failure_reasons)
            raise MCPCollectionError(
                "Could not discover the exact target Pod after "
                f"{POD_DISCOVERY_MAX_ATTEMPTS} bounded attempts. "
                f"Last available Pods in namespace {expected_namespace!r}: "
                f"{available_names}. Details: {detail}"
            )

        # A recovered discovery attempt is successful overall. The complete
        # per-attempt audit remains in attempt_history, but transient inventory
        # lookup errors must not mark the final EvidenceSnapshot source as
        # partially unavailable.
        errors.pop("list_pods", None)

        _required_text(target_pod.get("uid"), "Target Pod UID")

        # 3. Collect status observations. In scenario-aware mode this phase
        # has its own deadline, leaving the configured reserve for Events and
        # logs even when a critical status condition never appears.
        status_phase_started = loop.time()
        if adaptive_mode:
            stop_reason = "max_status_samples_reached"

            for sample_index in range(1, max_status_samples + 1):
                if remaining_seconds(status_phase_deadline) <= 0:
                    stop_reason = (
                        "status_phase_deadline_reached"
                        if remaining_seconds() > 0
                        else "collection_deadline_reached"
                    )
                    break

                status = await recorded_call(
                    client,
                    "get_pod_status",
                    {"pod_name": pod_name},
                    context=f"status sample {sample_index}",
                    phase_deadline=status_phase_deadline,
                )

                if status is not None:
                    # A Pod UID mismatch is fatal: do not combine instances.
                    _validate_pod_response(
                        status,
                        target_pod,
                        "get_pod_status",
                    )
                    pod_status_samples.append(status)

                # SC-02 has a critical Event requirement. Refresh Events on
                # each poll so a newly emitted ErrImagePull can satisfy it.
                if (
                    needs_event_poll
                    and remaining_seconds(status_phase_deadline) > 0
                ):
                    await collect_events(
                        client,
                        context=f"event poll after status sample {sample_index}",
                        phase_deadline=status_phase_deadline,
                    )

                if pod_status_samples:
                    critical_satisfied = _critical_observations_passed(
                        scenario=scenario_data,  # type: ignore[arg-type]
                        pod_name=pod_name,
                        namespace=expected_namespace,
                        pod_inventory=pod_inventory,
                        pod_status_samples=pod_status_samples,
                        recent_events=recent_events,
                    )

                    if critical_satisfied:
                        stop_reason = "critical_observations_satisfied"
                        break

                if sample_index < max_status_samples:
                    remaining = remaining_seconds(status_phase_deadline)

                    if remaining <= 0:
                        stop_reason = (
                            "status_phase_deadline_reached"
                            if remaining_seconds() > 0
                            else "collection_deadline_reached"
                        )
                        break

                    delay = min(
                        float(sample_interval_seconds),
                        remaining,
                    )

                    if delay > 0:
                        try:
                            await asyncio.wait_for(
                                sleep(delay),
                                timeout=remaining,
                            )
                        except asyncio.TimeoutError:
                            stop_reason = (
                                "status_phase_deadline_reached"
                                if remaining_seconds() > 0
                                else "collection_deadline_reached"
                            )
                            break

            else:
                stop_reason = "max_status_samples_reached"

            status_collection_duration = max(
                0.0,
                loop.time() - status_phase_started,
            )

            # A final Event fetch is part of finalization. For SC-02, a fresh
            # Event response may also satisfy a critical Event requirement.
            # If critical requirements were already satisfied by the last
            # in-loop Event poll, that response is still valid and we avoid
            # making an unnecessary duplicate request.
            final_event_needed = (
                not needs_event_poll or not critical_satisfied
            )

            expected_status_samples: int | None = None

        else:
            # Backward-compatible fixed-count mode for existing callers.
            stop_reason = "fixed_status_samples_completed"

            for sample_index in range(status_samples):
                if remaining_seconds() <= 0:
                    stop_reason = "collection_deadline_reached"
                    break

                status = await recorded_call(
                    client,
                    "get_pod_status",
                    {"pod_name": pod_name},
                    context=f"fixed status sample {sample_index + 1}",
                )

                if status is not None:
                    _validate_pod_response(
                        status,
                        target_pod,
                        "get_pod_status",
                    )
                    pod_status_samples.append(status)

                if sample_index < status_samples - 1:
                    remaining = remaining_seconds()
                    if remaining <= 0:
                        stop_reason = "collection_deadline_reached"
                        break

                    delay = min(
                        float(sample_interval_seconds),
                        remaining,
                    )
                    if delay > 0:
                        try:
                            await asyncio.wait_for(
                                sleep(delay),
                                timeout=remaining,
                            )
                        except asyncio.TimeoutError:
                            stop_reason = "collection_deadline_reached"
                            break

            expected_status_samples = status_samples
            status_collection_duration = max(
                0.0,
                loop.time() - status_phase_started,
            )
            final_event_needed = True

        # 4. Finalize evidence. Reserve a fair share of the remaining budget
        # for every supporting-source call so one slow tool cannot consume
        # the time needed by all later calls.
        finalization_started = loop.time()

        # 5. Find container names from inventory and all status samples.
        container_names: list[str] = []
        inventory_containers = target_pod.get("containers", [])

        if isinstance(inventory_containers, list):
            for container in inventory_containers:
                if not isinstance(container, dict):
                    continue
                name = container.get("name")
                if (
                    isinstance(name, str)
                    and name.strip()
                    and name not in container_names
                ):
                    container_names.append(name)

        for status in reversed(pod_status_samples):
            containers = status.get("containers", [])
            if not isinstance(containers, list):
                continue
            for container in containers:
                if not isinstance(container, dict):
                    continue
                name = container.get("name")
                if (
                    isinstance(name, str)
                    and name.strip()
                    and name not in container_names
                ):
                    container_names.append(name)

        # Count the final Event request (when needed) and both log requests
        # for every discovered container. The per-call share is recalculated
        # after each response, so fast calls return unused time to the pool.
        finalization_call_count = (
            (1 if final_event_needed else 0)
            + 2 * len(container_names)
        )

        if final_event_needed and remaining_seconds() > 0:
            budget = (
                remaining_seconds() / finalization_call_count
                if finalization_call_count > 0
                else None
            )
            await collect_events(
                client,
                context="final Event collection",
                timeout_budget_seconds=budget,
            )
            if finalization_call_count > 0:
                finalization_call_count -= 1

            if adaptive_mode and pod_status_samples:
                critical_satisfied = _critical_observations_passed(
                    scenario=scenario_data,  # type: ignore[arg-type]
                    pod_name=pod_name,
                    namespace=expected_namespace,
                    pod_inventory=pod_inventory,
                    pod_status_samples=pod_status_samples,
                    recent_events=recent_events,
                )
                if critical_satisfied and stop_reason in {
                    "status_phase_deadline_reached",
                    "max_status_samples_reached",
                }:
                    stop_reason = "critical_observations_satisfied_during_finalization"

        # 6. Collect current and previous logs for each discovered container.
        for container_name in container_names:
            for previous in (False, True):
                arguments = {
                    "pod_name": pod_name,
                    "container_name": container_name,
                    "previous": previous,
                    "tail_lines": 100,
                    "timestamps": True,
                }

                budget = (
                    remaining_seconds() / finalization_call_count
                    if finalization_call_count > 0
                    else None
                )
                logs = await recorded_call(
                    client,
                    "get_pod_logs",
                    arguments,
                    context=(
                        f"container={container_name}; "
                        f"previous={str(previous).lower()}"
                    ),
                    timeout_budget_seconds=budget,
                )
                if finalization_call_count > 0:
                    finalization_call_count -= 1

                if logs is None:
                    continue

                _validate_pod_response(
                    logs,
                    target_pod,
                    "get_pod_logs",
                    container_name=container_name,
                )
                pod_logs.append(logs)

    collection_finished_at = _utc_now_iso()
    duration = max(0.0, loop.time() - started_monotonic)

    missing_critical_observations: list[str] = []

    if adaptive_mode and pod_inventory is not None and target_pod is not None:
        _, missing_critical_observations = _critical_observation_status(
            scenario=scenario_data,  # type: ignore[arg-type]
            pod_name=pod_name,
            namespace=expected_namespace,
            pod_inventory=pod_inventory,
            pod_status_samples=pod_status_samples,
            recent_events=recent_events,
        )

    return MCPCollection(
        target_pod=target_pod,
        pod_inventory=pod_inventory,
        pod_status_samples=pod_status_samples,
        pod_logs=pod_logs,
        recent_events=recent_events,
        tool_errors=errors,
        expected_status_samples=expected_status_samples,
        collection_started_at=collection_started_at,
        collection_finished_at=collection_finished_at,
        collection_duration_seconds=round(duration, 4),
        status_collection_duration_seconds=round(
            status_collection_duration,
            4,
        ),
        finalization_duration_seconds=round(
            max(0.0, loop.time() - finalization_started),
            4,
        ),
        finalization_reserve_seconds=round(
            effective_finalization_reserve if adaptive_mode else 0.0,
            4,
        ),
        collection_stop_reason=stop_reason,
        critical_observations_satisfied=critical_satisfied,
        attempt_history=attempt_history,
        missing_critical_observations=missing_critical_observations,
    )
