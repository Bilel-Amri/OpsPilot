
"""Scenario-driven completeness checks."""

from __future__ import annotations

import re
from typing import Any

from .extractors import (
    LOG_FIELDS,
    collect_field_values,
    collect_log_observations,
)
from .models import Issue
from .time_utils import parse_timestamp


LOG_SOURCE_TOOL = {
    "pod_logs": "get_pod_logs",
}


def _source_status(
    source_manifest: Any,
    source_type: str,
) -> str | None:
    """Return the recorded collection status for one evidence source."""

    if not isinstance(source_manifest, list):
        return None

    tool_name = LOG_SOURCE_TOOL.get(source_type)

    if tool_name is None:
        return None

    for entry in source_manifest:
        if not isinstance(entry, dict):
            continue

        if entry.get("tool_name") != tool_name:
            continue

        status = entry.get("status")

        return status if isinstance(status, str) else None

    return None


LOG_FIELD_PREVIOUS = {
    "logs_current": frozenset({False}),
    "logs_previous": frozenset({True}),
    "logs_current_or_previous": frozenset({False, True}),
}

LOG_ATTEMPT_SUCCESS = frozenset({"success"})
ATTEMPT_PREVIOUS_RE = re.compile(
    r"previous\s*=\s*(true|false)",
    re.IGNORECASE,
)

# Availability reasons that describe a Kubernetes-confirmed absence rather than
# an arbitrary collection failure. Anything else must fail closed.
LOG_ABSENCE_REASON_PREVIOUS = frozenset({
    "no_previous_terminated_instance",
})
LOG_ABSENCE_REASON_CONTAINER = frozenset({
    "container_not_started",
    "container_waiting",
})


def _log_attempts(
    attempt_history: Any,
    field: str,
) -> list[dict[str, Any]] | None:
    """Return ``get_pod_logs`` attempts relevant to one log field.

    ``None`` means no attempt history is available (for example a historical
    snapshot). An empty list means history exists but records no matching
    request for this field.
    """

    if not isinstance(attempt_history, list):
        return None

    wanted = LOG_FIELD_PREVIOUS.get(field)

    if wanted is None:
        return []

    attempts: list[dict[str, Any]] = []

    for entry in attempt_history:
        if not isinstance(entry, dict):
            continue

        if entry.get("tool_name") != LOG_SOURCE_TOOL["pod_logs"]:
            continue

        context = entry.get("context")

        if isinstance(context, str):
            match = ATTEMPT_PREVIOUS_RE.search(context)

            if match is not None:
                previous = match.group(1).lower() == "true"

                if previous not in wanted:
                    continue

        # An attempt whose context cannot be attributed to current or previous
        # logs is relevant to both fields: fail closed instead of ignoring it.
        attempts.append(entry)

    return attempts


def _attempt_failed(entry: dict[str, Any]) -> bool:
    """Return True unless the attempt outcome is an unqualified success."""

    outcome = entry.get("outcome")

    return (
        not isinstance(outcome, str)
        or outcome.strip().lower() not in LOG_ATTEMPT_SUCCESS
    )


def _log_absence_reason(item: dict[str, Any]) -> str | None:
    payload = item.get("payload")

    if not isinstance(payload, dict):
        return None

    reason = payload.get("availability_reason")

    return reason.strip().lower() if isinstance(reason, str) else None


def _pod_status_corroborates_unavailable_container(
    item: dict[str, Any],
    evidence_items: list[dict[str, Any]],
) -> bool:
    """Return True when Pod status confirms a waiting, not-started container."""

    pod_uid = item.get("pod_uid")
    container_name = item.get("container_name")

    for candidate in evidence_items:
        if candidate.get("source_type") != "pod_status":
            continue

        if pod_uid is not None and candidate.get("pod_uid") != pod_uid:
            continue

        payload = candidate.get("payload")

        if not isinstance(payload, dict):
            continue

        containers = payload.get("containers")

        if not isinstance(containers, list):
            containers = payload.get("container_statuses")

        if not isinstance(containers, list):
            continue

        for container in containers:
            if not isinstance(container, dict):
                continue

            if (
                container_name is not None
                and container.get("name") not in (None, container_name)
            ):
                continue

            state = container.get("state")

            if not isinstance(state, dict):
                continue

            if (
                state.get("type") == "waiting"
                or isinstance(state.get("waiting"), dict)
            ):
                return True

    return False


def _is_documented_log_absence(
    item: dict[str, Any],
    evidence_items: list[dict[str, Any]],
) -> bool:
    """Return True only for reasons that legitimately prove log absence."""

    reason = _log_absence_reason(item)
    payload = item.get("payload")

    if not isinstance(payload, dict):
        return False

    previous = payload.get("previous")

    if reason in LOG_ABSENCE_REASON_PREVIOUS:
        return previous is True

    if reason in LOG_ABSENCE_REASON_CONTAINER:
        # A current-log absence is only credible when the Pod status confirms
        # that the container is waiting and has not started.
        return (
            previous is False
            and _pod_status_corroborates_unavailable_container(
                item,
                evidence_items,
            )
        )

    return False


THRESHOLD_RE = re.compile(r"(>=|>|<=|<|==)\s*(\d+)")
WINDOW_RE = re.compile(
    r"(\d+)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)",
    re.IGNORECASE,
)


def _matches_expected(actual: Any, expected: Any) -> bool:
    if isinstance(actual, list):
        return any(
            _matches_expected(value, expected)
            for value in actual
        )

    if isinstance(actual, dict):
        # Event rule: reason and type must match exactly.
        for key in ("reason", "type"):
            if key in actual and _matches_expected(
                actual[key],
                expected,
            ):
                return True

        # Kubernetes messages are free text, for example
        # "Error: ErrImagePull". The expected value may be inside that text.
        message = actual.get("message")

        if isinstance(message, str) and isinstance(expected, str):
            expected_text = expected.strip().lower()
            return bool(expected_text) and expected_text in message.lower()

        return False

    if isinstance(actual, str) and isinstance(expected, str):
        return actual.strip().lower() == expected.strip().lower()

    return actual == expected


def _condition_passes(value: Any, condition: Any) -> bool | None:
    if isinstance(condition, dict):
        operator = condition.get("operator")
        threshold = condition.get("value")

    elif isinstance(condition, str):
        match = THRESHOLD_RE.search(condition)

        if not match:
            return None

        operator, threshold = match.group(1), int(match.group(2))

    else:
        return None

    try:
        if isinstance(value, bool):
            return False

        number = float(value)
        threshold_number = float(threshold)

    except (TypeError, ValueError):
        return False

    return {
        ">=": number >= threshold_number,
        ">": number > threshold_number,
        "<=": number <= threshold_number,
        "<": number < threshold_number,
        "==": number == threshold_number,
    }.get(operator)


def _window_seconds(condition: Any) -> int | None:
    if not isinstance(condition, str):
        return None

    match = WINDOW_RE.search(condition)

    if not match:
        return None

    amount = int(match.group(1))
    unit = match.group(2).lower()

    if unit.startswith(("sec", "s")):
        return amount

    if unit.startswith(("min", "m")):
        return amount * 60

    return amount * 3600


def _evidence_identity(
    item: dict[str, Any],
) -> tuple[str, str] | None:
    """Return the Pod UID and container name for one evidence item."""

    pod_uid = item.get("pod_uid")
    container_name = item.get("container_name")

    if not isinstance(pod_uid, str) or not pod_uid.strip():
        return None

    if (
        not isinstance(container_name, str)
        or not container_name.strip()
    ):
        return None

    return pod_uid.strip(), container_name.strip()


def _payload_matches_evidence_identity(
    payload: Any,
    identity: tuple[str, str],
) -> bool:
    """Check that the payload belongs to the item's Pod and container."""

    if not isinstance(payload, dict):
        return False

    expected_uid, expected_container = identity

    # MCP payloads normally expose pod_uid at the root.
    # Older normalized fixtures may expose pod.uid.
    payload_uids: list[str] = []

    root_uid = payload.get("pod_uid")

    if isinstance(root_uid, str) and root_uid:
        payload_uids.append(root_uid)

    pod_data = payload.get("pod")

    if isinstance(pod_data, dict):
        nested_uid = pod_data.get("uid")

        if isinstance(nested_uid, str) and nested_uid:
            payload_uids.append(nested_uid)

    # Never accept a payload that contradicts its EvidenceItem identity.
    if any(uid != expected_uid for uid in payload_uids):
        return False

    containers = payload.get("containers")

    if not isinstance(containers, list):
        return False

    return any(
        isinstance(container, dict)
        and container.get("name") == expected_container
        for container in containers
    )


def _pod_creation_timestamp(
    payload: dict[str, Any],
):
    """Read the Pod creation timestamp from supported payload shapes."""

    candidates: list[Any] = [
        payload.get("creation_timestamp"),
    ]

    pod_data = payload.get("pod")

    if isinstance(pod_data, dict):
        candidates.append(pod_data.get("creation_timestamp"))

    metadata = payload.get("metadata")

    if isinstance(metadata, dict):
        candidates.extend([
            metadata.get("creationTimestamp"),
            metadata.get("creation_timestamp"),
        ])

    for candidate in candidates:
        parsed = parse_timestamp(candidate)

        if parsed is not None:
            return parsed

    return None


def _threshold_was_crossed(
    first: float,
    second: float,
    operator: str,
    threshold: float,
) -> bool:
    """Check whether two ordered values cross the requested condition."""

    if operator == ">=":
        return first < threshold <= second

    if operator == ">":
        return first <= threshold < second

    if operator == "<=":
        return first > threshold >= second

    if operator == "<":
        return first >= threshold > second

    if operator == "==":
        return first != threshold and second == threshold

    return False


def _pod_age_proves_condition(
    rule: dict[str, Any],
    values: list[tuple[Any, dict[str, Any]]],
    window: int,
) -> bool:
    """Prove a restart threshold using Pod age and one valid observation.

    A container's restart counter starts at zero for a new Pod.
    Therefore, if the same Pod is less than the requested window old
    when its restart counter already satisfies the threshold, the
    observed restarts occurred within that window.

    The proof requires a valid Pod UID, container name, payload identity,
    Pod creation timestamp and evidence collection timestamp.
    """

    condition = rule.get("expected_condition")

    for value, item in values:
        if _condition_passes(value, condition) is not True:
            continue

        identity = _evidence_identity(item)

        if identity is None:
            continue

        payload = item.get("payload")

        if not _payload_matches_evidence_identity(
            payload,
            identity,
        ):
            continue

        if not isinstance(payload, dict):
            continue

        created = _pod_creation_timestamp(payload)
        collected = parse_timestamp(item.get("collected_at"))

        if created is None or collected is None:
            continue

        age_seconds = (collected - created).total_seconds()

        # Reject future creation timestamps and observations outside
        # the requested time window.
        if 0 <= age_seconds <= window:
            return True

    return False


def _temporal_condition_proven(
    rule: dict[str, Any],
    values: list[tuple[Any, dict[str, Any]]],
) -> str | bool | None:
    """Prove a time-window condition using either of two methods.

    Method 1: two timestamped observations show a threshold crossing
    for the same Pod UID and container.

    Method 2: a threshold-satisfying observation proves that the Pod
    is younger than the requested time window.

    Returns:
        "observed_transition" when Method 1 succeeds.
        "pod_age" when Method 2 succeeds.
        True when the rule has no time window.
        None when temporal proof is unavailable.
    """

    window = _window_seconds(rule.get("expected_condition"))

    if window is None:
        return True

    condition_text = str(rule.get("expected_condition", ""))
    threshold_match = THRESHOLD_RE.search(condition_text)

    if threshold_match is None:
        return None

    operator = threshold_match.group(1)
    threshold = float(threshold_match.group(2))

    observations: list[
        tuple[float, float, tuple[str, str]]
    ] = []

    # ------------------------------------------------------------
    # Method 1: observed threshold crossing.
    # ------------------------------------------------------------

    for value, item in values:
        if isinstance(value, bool):
            continue

        try:
            number = float(value)

        except (TypeError, ValueError):
            continue

        collected = parse_timestamp(item.get("collected_at"))
        identity = _evidence_identity(item)
        payload = item.get("payload")

        if collected is None or identity is None:
            continue

        if not _payload_matches_evidence_identity(
            payload,
            identity,
        ):
            continue

        observations.append((
            number,
            collected.timestamp(),
            identity,
        ))

    observations.sort(key=lambda observation: observation[1])

    for index, (
        first_value,
        first_time,
        first_identity,
    ) in enumerate(observations):

        for (
            second_value,
            second_time,
            second_identity,
        ) in observations[index + 1:]:

            # Do not combine observations from different Pods
            # or different containers.
            if first_identity != second_identity:
                continue

            elapsed = second_time - first_time

            if not 0 <= elapsed <= window:
                continue

            if _threshold_was_crossed(
                first_value,
                second_value,
                operator,
                threshold,
            ):
                return "observed_transition"

    # ------------------------------------------------------------
    # Method 2: Pod-age proof.
    # ------------------------------------------------------------

    if _pod_age_proves_condition(rule, values, window):
        return "pod_age"

    return None


def _evaluate_log_absence(
    scenario_id: str,
    rule: dict[str, Any],
    evidence_items: list[dict[str, Any]],
    source_manifest: Any,
    attempt_history: Any = None,
) -> tuple[dict[str, Any], Issue | None]:
    """Evaluate ``expected_absence`` for a pod_logs field.

    Presence of an EvidenceItem, or a successful log request, is not proof of
    log content. Only non-whitespace text contradicts expected absence.
    A failed/timed-out request proves nothing and must stay unverified.

    Current and previous logs are evaluated independently. A successful
    previous-log request therefore cannot hide a failed current-log request.
    """

    field = str(rule["field"])
    source_type = str(rule["source_type"])
    criticality = rule.get("criticality")

    observations = collect_log_observations(
        field,
        source_type,
        evidence_items,
    )

    content_ids = [
        str(item.get("evidence_id"))
        for state, item in observations
        if state == "content" and item.get("evidence_id")
    ]

    if any(state == "content" for state, _ in observations):
        check = {
            "field": field,
            "source_type": source_type,
            "passed": False,
            "expected_absence": True,
            "log_state": "content",
            "evidence_ids": content_ids,
        }

        issue = Issue(
            "UNEXPECTED_EVIDENCE_PRESENT",
            "completeness",
            "conflict",
            (
                f"Scenario '{scenario_id}' expects "
                f"'{field}' to be absent, but application log content "
                "was collected."
            ),
            content_ids,
            field,
        )

        return check, issue

    # A successful empty response and a documented Kubernetes-confirmed
    # absence both prove that no application content exists. An unavailable
    # response with an unknown reason is NOT such proof.
    conclusive: list[tuple[str, dict[str, Any]]] = []
    unverified: list[tuple[str, dict[str, Any]]] = []

    for state, item in observations:
        if state == "empty":
            conclusive.append((state, item))
        elif state == "unavailable" and _is_documented_log_absence(
            item,
            evidence_items,
        ):
            conclusive.append((state, item))
        else:
            unverified.append((state, item))

    # Per-request audit trail: a failed attempt for THIS field must never be
    # interpreted as absence, even if the sibling request succeeded.
    attempts = _log_attempts(attempt_history, field)
    attempts_recorded = attempts is not None
    failed_attempts = [
        entry for entry in attempts or [] if _attempt_failed(entry)
    ]
    successful_attempts = [
        entry for entry in attempts or [] if not _attempt_failed(entry)
    ]

    source_status = _source_status(source_manifest, source_type)

    # Historical snapshots carry no attempt history. A "partial" log source
    # with no EvidenceItem for this observation means the request did not
    # produce evidence: fail closed rather than assume absence.
    missing_request = source_status == "partial" and not observations

    # A successful request without a corresponding EvidenceItem is also
    # unreconciled: the observation cannot be considered verified.
    record_missing = (
        attempts_recorded
        and bool(successful_attempts)
        and not observations
    )

    if (
        unverified
        or failed_attempts
        or record_missing
        or source_status == "failed"
        or missing_request
    ):
        severity = "block" if criticality == "critical" else "warning"

        evidence_ids = [
            str(item.get("evidence_id"))
            for _, item in unverified
            if item.get("evidence_id")
        ]

        issue = Issue(
            "OBSERVATION_UNVERIFIED",
            "completeness",
            severity,
            (
                f"Log observation '{field}' could not be verified: "
                "the collection request failed or its absence is not "
                "documented, so absence is not proven."
            ),
            evidence_ids,
            field,
        )

        return (
            {
                "field": field,
                "source_type": source_type,
                "passed": False,
                "expected_absence": True,
                "log_state": "unverified",
                "evidence_ids": evidence_ids,
            },
            issue,
        )

    if conclusive:
        return (
            {
                "field": field,
                "source_type": source_type,
                "passed": True,
                "expected_absence": True,
                "log_state": "absent",
                "evidence_ids": [
                    str(item.get("evidence_id"))
                    for _, item in conclusive
                    if item.get("evidence_id")
                ],
            },
            None,
        )

    # No evidence was produced and no request failed: absence is consistent
    # with the scenario contract.
    return (
        {
            "field": field,
            "source_type": source_type,
            "passed": True,
            "expected_absence": True,
            "log_state": "absent",
            "evidence_ids": [],
        },
        None,
    )


def evaluate_completeness(
    scenario: dict[str, Any],
    evidence_items: list[dict[str, Any]],
    source_manifest: Any = None,
    attempt_history: Any = None,
) -> tuple[list[Issue], list[dict[str, Any]]]:
    """Evaluate scenario-required observations against available evidence."""

    issues: list[Issue] = []
    checks: list[dict[str, Any]] = []

    for rule in scenario["required_observations"]:
        field = rule["field"]
        source_type = rule["source_type"]
        criticality = rule["criticality"]

        matches = collect_field_values(
            field,
            source_type,
            evidence_items,
        )

        values = [
            value
            for value, _ in matches
        ]

        evidence_ids = [
            str(item.get("evidence_id"))
            for _, item in matches
            if item.get("evidence_id")
        ]

        present = bool(matches)

        if rule.get("expected_absence") is True and field in LOG_FIELDS:
            check, issue = _evaluate_log_absence(
                str(scenario["scenario_id"]),
                rule,
                evidence_items,
                source_manifest,
                attempt_history,
            )

            checks.append(check)

            if issue is not None:
                issues.append(issue)

            continue

        if rule.get("expected_absence") is True:
            passed = not present

            checks.append({
                "field": field,
                "source_type": source_type,
                "passed": passed,
                "expected_absence": True,
                "evidence_ids": evidence_ids,
            })

            if present:
                issues.append(Issue(
                    "UNEXPECTED_EVIDENCE_PRESENT",
                    "completeness",
                    "conflict",
                    (
                        f"Scenario '{scenario['scenario_id']}' expects "
                        f"'{field}' to be absent, but evidence was collected."
                    ),
                    evidence_ids,
                    field,
                ))

            continue

        if not present:
            allowed = (
                rule.get("absence_policy") == "allowed"
                or rule.get("presence") == "optional"
            )

            checks.append({
                "field": field,
                "source_type": source_type,
                "passed": allowed,
                "present": False,
                "evidence_ids": [],
            })

            if not allowed:
                severity = (
                    "block"
                    if criticality == "critical"
                    else "warning"
                )

                issues.append(Issue(
                    (
                        "CRITICAL_OBSERVATION_MISSING"
                        if criticality == "critical"
                        else "EXPECTED_OBSERVATION_MISSING"
                    ),
                    "completeness",
                    severity,
                    (
                        f"Required observation '{field}' "
                        f"from '{source_type}' is missing."
                    ),
                    [],
                    field,
                ))

            continue

        expected_value = rule.get("expected_value")

        if (
            "expected_value" in rule
            and not any(
                _matches_expected(value, expected_value)
                for value in values
            )
        ):
            severity = (
                "block"
                if criticality == "critical"
                else "warning"
            )

            issues.append(Issue(
                "EXPECTED_VALUE_MISMATCH",
                "completeness",
                severity,
                (
                    f"Observation '{field}' does not match "
                    f"expected value {expected_value!r}."
                ),
                evidence_ids,
                field,
            ))

            checks.append({
                "field": field,
                "source_type": source_type,
                "passed": False,
                "evidence_ids": evidence_ids,
            })

            continue

        temporal_proof: str | bool | None = True

        if "expected_condition" in rule:
            condition_results = [
                _condition_passes(value, rule["expected_condition"])
                for value in values
            ]

            if not any(result is True for result in condition_results):
                severity = (
                    "block"
                    if criticality == "critical"
                    else "warning"
                )

                issues.append(Issue(
                    "EXPECTED_CONDITION_NOT_MET",
                    "completeness",
                    severity,
                    (
                        f"Observation '{field}' does not satisfy "
                        f"{rule['expected_condition']!r}."
                    ),
                    evidence_ids,
                    field,
                ))

                checks.append({
                    "field": field,
                    "source_type": source_type,
                    "passed": False,
                    "evidence_ids": evidence_ids,
                })

                continue

            temporal_proof = _temporal_condition_proven(
                rule,
                matches,
            )

            if temporal_proof is None:
                issues.append(Issue(
                    "TEMPORAL_CONDITION_UNVERIFIABLE",
                    "completeness",
                    "warning",
                    (
                        f"'{field}' meets the numeric threshold, but "
                        "available evidence does not prove that the "
                        "condition was reached within the requested "
                        "time window. Provide an observed threshold "
                        "crossing or a sufficiently recent Pod "
                        "creation timestamp."
                    ),
                    evidence_ids,
                    field,
                ))

                checks.append({
                    "field": field,
                    "source_type": source_type,
                    "passed": False,
                    "temporal_proof": "unavailable",
                    "evidence_ids": evidence_ids,
                })

                continue

        check = {
            "field": field,
            "source_type": source_type,
            "passed": True,
            "evidence_ids": evidence_ids,
        }

        if isinstance(temporal_proof, str):
            check["temporal_proof"] = temporal_proof

        checks.append(check)

    return issues, checks
