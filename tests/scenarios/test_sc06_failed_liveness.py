"""SC-06 Failed liveness probe: deterministic EQG tests."""

from __future__ import annotations

import copy

from tests.scenarios.helpers import (
    evaluate,
    events_item,
    load_scenario_by_dir,
    logs_item,
    rehash,
    status_item,
)

SCENARIO = load_scenario_by_dir("sc-06-failed-liveness")


def crashloop_status(**overrides):
    return status_item(
        "E-SC06-STATUS-001",
        phase="Running",
        waiting_reason="CrashLoopBackOff",
        restart_count=3,
        **overrides,
    )


def liveness_event(**overrides):
    return events_item(
        "E-SC06-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "Unhealthy",
                "message": (
                    "Liveness probe failed: HTTP probe failed with "
                    "statuscode: 404"
                ),
            }
        ],
        **overrides,
    )


def supporting_logs() -> list[dict[str, object]]:
    return [
        logs_item("E-SC06-LOGS-001", previous=False),
        logs_item("E-SC06-LOGS-002", previous=True),
    ]


def test_valid_liveness_failure_evidence_is_sufficient():
    items = [crashloop_status(), liveness_event(), *supporting_logs()]

    result = evaluate(SCENARIO, items)

    assert result.decision == "SUFFICIENT", result.to_dict()
    assert result.dimensions["completeness"].status == "pass"


def test_missing_liveness_event_prevents_confirmation():
    result = evaluate(SCENARIO, [crashloop_status(), *supporting_logs()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "CRITICAL_OBSERVATION_MISSING"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_oom_event_does_not_prove_a_liveness_failure():
    oom = events_item(
        "E-SC06-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "BackOff",
                "message": "Back-off restarting failed container",
            }
        ],
    )

    result = evaluate(SCENARIO, [crashloop_status(), oom, *supporting_logs()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_readiness_failure_is_not_accepted_as_liveness():
    readiness = events_item(
        "E-SC06-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "Unhealthy",
                "message": "Readiness probe failed: HTTP probe failed",
            }
        ],
    )

    result = evaluate(
        SCENARIO,
        [crashloop_status(), readiness, *supporting_logs()],
    )

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_near_simultaneous_contradictory_waiting_reasons_are_conflicted():
    crashloop = crashloop_status()
    image_pull = copy.deepcopy(crashloop)
    image_pull["evidence_id"] = "E-SC06-STATUS-002"
    image_pull["payload"]["containers"][0]["state"] = {
        "type": "waiting",
        "reason": "ImagePullBackOff",
    }
    rehash(image_pull)

    result = evaluate(
        SCENARIO,
        [crashloop, image_pull, liveness_event(), *supporting_logs()],
    )

    assert result.decision == "CONFLICTED"
    assert any(
        issue.code == "CONTRADICTORY_OBSERVATIONS"
        for issue in result.issues
    )


def test_stale_liveness_evidence_requires_recollection():
    status = crashloop_status(collected_at="2026-11-12T20:00:00Z")

    result = evaluate(
        SCENARIO,
        [status, liveness_event(), *supporting_logs()],
    )

    assert result.decision == "STALE"


def test_corrupted_provenance_is_rejected():
    status = crashloop_status()
    status["payload_hash"] = "0" * 64

    result = evaluate(
        SCENARIO,
        [status, liveness_event(), *supporting_logs()],
    )

    assert result.decision == "INVALID_PROVENANCE"


def test_evidence_from_a_different_pod_uid_is_not_accepted():
    result = evaluate(
        SCENARIO,
        [
            crashloop_status(),
            liveness_event(pod_uid="other-pod-uid"),
            *supporting_logs(),
        ],
        expected_pod_uid="pod-uid-1",
    )

    assert result.decision == "STALE"
    assert any(
        issue.code == "POD_UID_NOT_CURRENT" for issue in result.issues
    )
