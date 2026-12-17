"""Per-request reconciliation of pod-log collection attempts.

The live SC-05 incident (``INC-SC05-LIVE-001``) proved that a coarse
``get_pod_logs: partial`` manifest status is not enough: the current-log request
failed while the previous-log request succeeded. EQG must evaluate the two
requests independently and must never turn a failed request into verified
absence.
"""

from __future__ import annotations

from eqg import FreshnessPolicy, evaluate_snapshot
from eqg.hashing import calculate_payload_hash
from tests.eqg.helpers import make_item, make_snapshot


FRESHNESS_POLICY = FreshnessPolicy(
    max_age_seconds_by_source={
        "pod_status": 600,
        "pod_logs": 600,
    }
)


def scenario() -> dict:
    return {
        "scenario_id": "SC-SC05-TEST",
        "title": "Missing ConfigMap log semantics",
        "family": "missingconfig",
        "required_observations": [
            {
                "field": "logs_current",
                "source_type": "pod_logs",
                "criticality": "expected",
                "expected_absence": True,
                "absence_policy": "allowed",
            },
            {
                "field": "logs_previous",
                "source_type": "pod_logs",
                "criticality": "expected",
                "expected_absence": True,
                "absence_policy": "allowed",
            },
        ],
    }


def waiting_pod_status() -> dict:
    return make_item(
        "E-STATUS-001",
        "pod_status",
        "get_pod_status",
        {
            "pod_name": "demo-api",
            "namespace": "opspilot-lab",
            "pod_uid": "pod-uid-1",
            "phase": "Pending",
            "containers": [
                {
                    "name": "api",
                    "container_id": None,
                    "restart_count": 0,
                    "state": {
                        "type": "waiting",
                        "reason": "CreateContainerConfigError",
                        "message": (
                            'configmap "demo-config" not found'
                        ),
                    },
                    "last_state": None,
                }
            ],
        },
    )


def previous_absent_item(evidence_id: str = "E-LOG-PREV") -> dict:
    return make_item(
        evidence_id,
        "pod_logs",
        "get_pod_logs",
        {
            "collection_status": "unavailable",
            "availability_reason": "no_previous_terminated_instance",
            "container_name": "api",
            "previous": True,
            "logs": None,
            "logs_available": False,
            "log_line_count": 0,
        },
    )


def current_not_started_item() -> dict:
    return make_item(
        "E-LOG-CURRENT",
        "pod_logs",
        "get_pod_logs",
        {
            "collection_status": "unavailable",
            "availability_reason": "container_not_started",
            "container_name": "api",
            "previous": False,
            "logs": None,
            "logs_available": False,
            "log_line_count": 0,
        },
    )


def empty_current_item() -> dict:
    return make_item(
        "E-LOG-CURRENT",
        "pod_logs",
        "get_pod_logs",
        {
            "collection_status": "success",
            "container_name": "api",
            "previous": False,
            "logs": "",
            "logs_available": True,
            "log_line_count": 0,
        },
    )


def attempt(
    *,
    previous: bool,
    outcome: str = "success",
    error: str | None = None,
) -> dict:
    return {
        "tool_name": "get_pod_logs",
        "attempt": 1,
        "context": (
            f"container=api; previous={str(previous).lower()}"
        ),
        "attempted_at": "2026-11-13T00:00:00Z",
        "completed_at": "2026-11-13T00:00:01Z",
        "duration_seconds": 0.1,
        "outcome": outcome,
        "error": error,
    }


def evaluate(items, attempts=None):
    snapshot = make_snapshot(items)

    for entry in snapshot["source_manifest"]:
        if entry["tool_name"] == "get_pod_logs":
            entry["status"] = "partial"

    if attempts is not None:
        snapshot["collection_attempts"] = attempts

    return evaluate_snapshot(
        snapshot,
        scenario(),
        freshness_policy=FRESHNESS_POLICY,
    )


def check_for(report, field: str) -> dict:
    return next(
        check
        for check in report.dimensions["completeness"].checks
        if check.get("field") == field
    )


def test_failed_current_request_is_not_hidden_by_successful_previous():
    report = evaluate(
        [previous_absent_item()],
        attempts=[
            attempt(
                previous=False,
                outcome="error",
                error="Error executing tool get_pod_logs",
            ),
            attempt(previous=True),
        ],
    )

    assert report.decision == "PARTIAL"

    current = check_for(report, "logs_current")
    previous = check_for(report, "logs_previous")

    assert current["passed"] is False
    assert current["log_state"] == "unverified"
    assert previous["passed"] is True

    assert any(
        issue.code == "OBSERVATION_UNVERIFIED"
        and issue.field == "logs_current"
        for issue in report.issues
    )


def test_documented_container_not_started_passes_with_pod_corroboration():
    report = evaluate(
        [
            waiting_pod_status(),
            current_not_started_item(),
            previous_absent_item(),
        ],
        attempts=[
            attempt(previous=False),
            attempt(previous=True),
        ],
    )

    assert report.decision == "SUFFICIENT"

    current = check_for(report, "logs_current")
    previous = check_for(report, "logs_previous")

    assert current["passed"] is True
    assert current["log_state"] == "absent"
    assert previous["passed"] is True

    assert not [
        issue
        for issue in report.issues
        if issue.code == "OBSERVATION_UNVERIFIED"
    ]


def test_container_not_started_without_pod_corroboration_is_unverified():
    report = evaluate(
        [current_not_started_item()],
        attempts=[attempt(previous=False)],
    )

    assert report.decision == "PARTIAL"
    assert check_for(report, "logs_current")["passed"] is False


def test_generic_mcp_transport_failure_is_unverified():
    report = evaluate(
        [previous_absent_item()],
        attempts=[
            attempt(
                previous=False,
                outcome="error",
                error=(
                    "Error executing tool get_pod_logs: "
                    "connection reset by peer"
                ),
            ),
            attempt(previous=True),
        ],
    )

    assert report.decision == "PARTIAL"

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "OBSERVATION_UNVERIFIED"
        and issue.field == "logs_current"
    )

    assert issue.dimension == "completeness"
    assert report.dimensions["completeness"].status != "pass"


def test_previous_unavailable_reason_still_satisfies_absence():
    report = evaluate(
        [previous_absent_item()],
        attempts=[
            attempt(previous=False, outcome="error", error="timeout"),
            attempt(previous=True),
        ],
    )

    previous = check_for(report, "logs_previous")

    assert previous["passed"] is True
    assert previous["log_state"] == "absent"
    assert previous["evidence_ids"] == ["E-LOG-PREV"]

    # The current failure is still surfaced independently.
    assert check_for(report, "logs_current")["passed"] is False


def test_successful_current_does_not_mask_failed_previous():
    report = evaluate(
        [empty_current_item()],
        attempts=[
            attempt(previous=False),
            attempt(previous=True, outcome="error", error="deadline reached"),
        ],
    )

    assert report.decision == "PARTIAL"

    current = check_for(report, "logs_current")
    previous = check_for(report, "logs_previous")

    assert current["passed"] is True
    assert previous["passed"] is False
    assert previous["log_state"] == "unverified"


def test_partial_manifest_without_attempts_marks_missing_current_unverified():
    """Historical snapshots have no attempt history; fail closed anyway."""

    report = evaluate([previous_absent_item()])

    assert report.decision == "PARTIAL"
    assert check_for(report, "logs_current")["passed"] is False
    assert check_for(report, "logs_previous")["passed"] is True


def test_unavailable_with_unknown_reason_is_unverified():
    item = previous_absent_item()
    item["payload"]["availability_reason"] = "unspecified_backend_problem"
    item["payload_hash"] = calculate_payload_hash(item["payload"])

    report = evaluate([item], attempts=[attempt(previous=True)])

    assert report.decision == "PARTIAL"
    assert check_for(report, "logs_previous")["passed"] is False
