"""SC-03 Pending Pod / FailedScheduling: deterministic EQG tests."""

from __future__ import annotations

import copy

from tests.scenarios.helpers import (
    evaluate,
    events_item,
    load_scenario_by_dir,
    rehash,
    status_item,
)

SCENARIO = load_scenario_by_dir("sc-03-pending-pod")


def scheduled_condition(
    *,
    status: str = "False",
    reason: str = "Unschedulable",
) -> dict[str, object]:
    return {
        "type": "PodScheduled",
        "status": status,
        "reason": reason,
        "message": "0/1 nodes are available: 1 Insufficient cpu.",
        "last_transition_time": "2026-11-12T23:59:10Z",
    }


def pending_status(**overrides):
    return status_item(
        "E-SC03-STATUS-001",
        phase="Pending",
        conditions=[scheduled_condition()],
        requests={"cpu": "64", "memory": "128Mi"},
        **overrides,
    )


def failed_scheduling_event(**overrides):
    return events_item(
        "E-SC03-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "FailedScheduling",
                "message": (
                    "0/1 nodes are available: 1 Insufficient cpu. "
                    "preemption: 0/1 nodes are available: 1 No preemption victims."
                ),
            }
        ],
        **overrides,
    )


def test_valid_pending_pod_evidence_is_sufficient():
    result = evaluate(SCENARIO, [pending_status(), failed_scheduling_event()])

    assert result.decision == "SUFFICIENT", result.to_dict()
    assert result.dimensions["completeness"].status == "pass"
    assert result.dimensions["provenance"].status == "pass"
    assert result.dimensions["freshness"].status == "pass"
    assert result.dimensions["consistency"].status == "pass"


def test_missing_failed_scheduling_event_prevents_confirmation():
    result = evaluate(SCENARIO, [pending_status()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "CRITICAL_OBSERVATION_MISSING"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_unavailable_event_source_prevents_confirmation():
    # An unavailable MCP source is represented by absent evidence: the EQG must
    # never turn an unavailable source into a confirmed diagnosis.
    result = evaluate(SCENARIO, [pending_status()])

    assert result.decision == "PARTIAL"
    assert result.permission == "tentative_hypotheses_only"


def test_wrong_scheduling_reason_is_not_confirmed():
    status = pending_status()
    status["payload"]["conditions"] = [
        scheduled_condition(reason="SchedulingGated")
    ]
    rehash(status)

    result = evaluate(SCENARIO, [status, failed_scheduling_event()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "pod_condition_scheduled_reason"
        for issue in result.issues
    )


def test_scheduled_pod_contradicts_the_diagnosis():
    status = pending_status()
    status["payload"]["node_name"] = "opspilot-control-plane"
    rehash(status)

    result = evaluate(SCENARIO, [status, failed_scheduling_event()])

    assert result.decision == "CONFLICTED"
    assert any(
        issue.code == "UNEXPECTED_EVIDENCE_PRESENT"
        and issue.field == "node_name"
        for issue in result.issues
    )


def test_near_simultaneous_contradictory_phases_are_conflicted():
    pending = pending_status()
    running = copy.deepcopy(pending)
    running["evidence_id"] = "E-SC03-STATUS-002"
    running["payload"]["phase"] = "Running"
    rehash(running)

    result = evaluate(SCENARIO, [pending, running, failed_scheduling_event()])

    assert result.decision == "CONFLICTED"
    assert any(
        issue.code == "CONTRADICTORY_OBSERVATIONS"
        for issue in result.issues
    )


def test_stale_pending_evidence_requires_recollection():
    status = pending_status(collected_at="2026-11-12T20:00:00Z")

    result = evaluate(SCENARIO, [status, failed_scheduling_event()])

    assert result.decision == "STALE"
    assert result.permission == "request_new_evidence_collection"


def test_corrupted_provenance_is_rejected():
    status = pending_status()
    status["payload_hash"] = "0" * 64

    result = evaluate(SCENARIO, [status, failed_scheduling_event()])

    assert result.decision == "INVALID_PROVENANCE"


def test_evidence_from_a_different_pod_uid_is_not_accepted():
    result = evaluate(
        SCENARIO,
        [
            pending_status(),
            failed_scheduling_event(pod_uid="other-pod-uid"),
        ],
        expected_pod_uid="pod-uid-1",
    )

    assert result.decision == "STALE"
    assert any(
        issue.code == "POD_UID_NOT_CURRENT" for issue in result.issues
    )
