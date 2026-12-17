
"""Regression tests for temporal completeness proofs."""

from __future__ import annotations

from typing import Any

from eqg.completeness import evaluate_completeness


def _scenario() -> dict[str, Any]:
    return {
        "scenario_id": "SC-TEMPORAL-TEST",
        "required_observations": [
            {
                "field": "restart_count",
                "source_type": "pod_status",
                "expected_condition": ">= 3 within ~3 minutes",
                "criticality": "critical",
            }
        ],
    }


def _status_item(
    evidence_id: str,
    restart_count: int,
    collected_at: str,
    *,
    pod_uid: str = "pod-uid-1",
    payload_uid: str | None = None,
    container_name: str = "api",
    creation_timestamp: str | None = None,
) -> dict[str, Any]:
    """Build a minimal realistic normalized Pod-status EvidenceItem."""

    actual_payload_uid = (
        payload_uid
        if payload_uid is not None
        else pod_uid
    )

    payload: dict[str, Any] = {
        "pod_uid": actual_payload_uid,
        "pod": {
            "uid": actual_payload_uid,
            "name": "demo-api",
            "namespace": "opspilot-lab",
        },
        "containers": [
            {
                "name": container_name,
                "restart_count": restart_count,
                "state": {
                    "type": "waiting",
                    "reason": "CrashLoopBackOff",
                },
            }
        ],
    }

    if creation_timestamp is not None:
        payload["creation_timestamp"] = creation_timestamp

    return {
        "evidence_id": evidence_id,
        "source_type": "pod_status",
        "tool_name": "get_pod_status",
        "pod_uid": pod_uid,
        "pod_name": "demo-api",
        "namespace": "opspilot-lab",
        "container_name": container_name,
        "collected_at": collected_at,
        "payload": payload,
    }


def _evaluate(
    items: list[dict[str, Any]],
) -> tuple[list[Any], list[dict[str, Any]]]:
    return evaluate_completeness(
        _scenario(),
        items,
    )


def _assert_temporal_unverified(
    items: list[dict[str, Any]],
) -> None:
    issues, checks = _evaluate(items)

    assert any(
        issue.code == "TEMPORAL_CONDITION_UNVERIFIABLE"
        for issue in issues
    )

    assert checks[0]["passed"] is False
    assert checks[0]["temporal_proof"] == "unavailable"


def test_recent_pod_age_proves_restart_threshold():
    """Three restarts in a Pod younger than 180 seconds are provable."""

    item = _status_item(
        "E-POD-AGE-001",
        restart_count=3,
        collected_at="2026-11-16T20:17:51Z",
        creation_timestamp="2026-11-16T20:16:14Z",
    )

    issues, checks = _evaluate([item])

    assert issues == []
    assert checks[0]["passed"] is True
    assert checks[0]["temporal_proof"] == "pod_age"


def test_pod_age_proof_accepts_exact_window_boundary():
    """An observation exactly 180 seconds after Pod creation is valid."""

    item = _status_item(
        "E-POD-AGE-002",
        restart_count=3,
        collected_at="2026-11-16T20:03:00Z",
        creation_timestamp="2026-11-16T20:00:00Z",
    )

    issues, checks = _evaluate([item])

    assert issues == []
    assert checks[0]["passed"] is True
    assert checks[0]["temporal_proof"] == "pod_age"


def test_old_pod_without_threshold_crossing_is_unverifiable():
    """A threshold value alone cannot prove an old Pod's restart window."""

    item = _status_item(
        "E-OLD-POD-001",
        restart_count=5,
        collected_at="2026-11-16T20:03:01Z",
        creation_timestamp="2026-11-16T20:00:00Z",
    )

    _assert_temporal_unverified([item])


def test_future_pod_creation_timestamp_is_rejected():
    """A future creation timestamp must never prove a temporal condition."""

    item = _status_item(
        "E-FUTURE-POD-001",
        restart_count=3,
        collected_at="2026-11-16T20:00:00Z",
        creation_timestamp="2026-11-16T20:00:01Z",
    )

    _assert_temporal_unverified([item])


def test_threshold_crossing_for_same_container_is_proven():
    """The original two-observation proof must continue to work."""

    first = _status_item(
        "E-CROSS-001",
        restart_count=2,
        collected_at="2026-11-16T20:00:00Z",
    )

    second = _status_item(
        "E-CROSS-002",
        restart_count=3,
        collected_at="2026-11-16T20:02:00Z",
    )

    issues, checks = _evaluate([first, second])

    assert issues == []
    assert checks[0]["passed"] is True
    assert checks[0]["temporal_proof"] == "observed_transition"


def test_threshold_crossing_is_not_combined_across_containers():
    """Different containers in the same Pod cannot prove one another."""

    first = _status_item(
        "E-CONTAINER-001",
        restart_count=2,
        collected_at="2026-11-16T20:00:00Z",
        container_name="api",
    )

    second = _status_item(
        "E-CONTAINER-002",
        restart_count=3,
        collected_at="2026-11-16T20:02:00Z",
        container_name="worker",
    )

    _assert_temporal_unverified([first, second])


def test_threshold_crossing_is_not_combined_across_pod_uids():
    """Evidence from different Pod instances cannot prove one transition."""

    first = _status_item(
        "E-UID-001",
        restart_count=2,
        collected_at="2026-11-16T20:00:00Z",
        pod_uid="pod-uid-1",
    )

    second = _status_item(
        "E-UID-002",
        restart_count=3,
        collected_at="2026-11-16T20:02:00Z",
        pod_uid="pod-uid-2",
    )

    _assert_temporal_unverified([first, second])


def test_pod_age_proof_rejects_payload_uid_mismatch():
    """The payload identity must agree with its EvidenceItem identity."""

    item = _status_item(
        "E-UID-MISMATCH-001",
        restart_count=3,
        collected_at="2026-11-16T20:01:00Z",
        pod_uid="pod-uid-1",
        payload_uid="different-pod-uid",
        creation_timestamp="2026-11-16T20:00:00Z",
    )

    _assert_temporal_unverified([item])
