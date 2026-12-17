"""Pod-log absence semantics: content is not the same as an EvidenceItem.

The SC-03 live reproduction proved the distinction: a successful log request
returned ``logs=""`` with ``log_line_count=0``. The EvidenceItem exists and the
request succeeded, but no application log content exists.
"""

from __future__ import annotations

from eqg import FreshnessPolicy, evaluate_snapshot
from eqg.extractors import (
    extract_field,
    has_log_content,
    log_collection_state,
)
from tests.eqg.helpers import make_item, make_snapshot


FRESHNESS_POLICY = FreshnessPolicy(
    max_age_seconds_by_source={"pod_logs": 600}
)


def evaluate(items, scenario):
    return evaluate_snapshot(
        make_snapshot(items),
        scenario,
        freshness_policy=FRESHNESS_POLICY,
    )


def log_scenario(
    *,
    field: str = "logs_current",
    expected_absence: bool = True,
    criticality: str = "expected",
) -> dict:
    rule = {
        "field": field,
        "source_type": "pod_logs",
        "criticality": criticality,
    }

    if expected_absence:
        rule["expected_absence"] = True
        rule["absence_policy"] = "allowed"

    return {
        "scenario_id": "SC-LOG-TEST",
        "title": "Log absence semantics",
        "family": "pendingpod",
        "required_observations": [rule],
    }


def log_item(
    payload: dict,
    *,
    evidence_id: str = "E-LOG-001",
    collected_at: str = "2026-11-13T00:00:00Z",
) -> dict:
    return make_item(
        evidence_id,
        "pod_logs",
        "get_pod_logs",
        payload,
        collected_at=collected_at,
    )


def empty_current_logs() -> dict:
    return {
        "collection_status": "success",
        "pod_name": "demo-api",
        "namespace": "opspilot-lab",
        "pod_uid": "pod-uid-1",
        "container_name": "api",
        "previous": False,
        "logs_available": True,
        "log_line_count": 0,
        "log_bytes": 0,
        "logs": "",
    }


def test_successful_empty_current_logs_satisfy_expected_absence():
    item = log_item(empty_current_logs())

    report = evaluate([item], log_scenario())

    assert report.decision == "SUFFICIENT"

    check = next(
        check
        for check in report.dimensions["completeness"].checks
        if check["field"] == "logs_current"
    )

    assert check["passed"] is True
    assert check["log_state"] == "absent"
    assert check["evidence_ids"] == ["E-LOG-001"]

    # The EvidenceItem, its payload and its hash are preserved.
    assert item["payload"]["logs"] == ""
    assert item["payload"]["log_line_count"] == 0
    assert item["payload_hash"]


def test_successful_non_empty_current_logs_contradict_expected_absence():
    payload = empty_current_logs()
    payload["logs"] = "application started"
    payload["log_line_count"] = 1

    report = evaluate([log_item(payload)], log_scenario())

    assert report.decision == "CONFLICTED"

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "UNEXPECTED_EVIDENCE_PRESENT"
    )

    assert issue.field == "logs_current"
    assert issue.dimension == "completeness"
    assert report.dimensions["completeness"].status == "fail"
    assert report.dimensions["consistency"].status == "pass"

    # No issue may point at a passing dimension.
    for issue in report.issues:
        assert report.dimensions[issue.dimension].status != "pass"


def test_previous_logs_unavailable_without_terminated_instance_satisfy_absence():
    payload = {
        "collection_status": "unavailable",
        "availability_reason": "no_previous_terminated_instance",
        "pod_name": "demo-api",
        "namespace": "opspilot-lab",
        "pod_uid": "pod-uid-1",
        "container_name": "api",
        "previous": True,
        "logs": None,
        "log_line_count": 0,
        "logs_available": False,
    }

    item = log_item(payload, evidence_id="E-LOG-PREV")

    report = evaluate([item], log_scenario(field="logs_previous"))

    assert report.decision == "SUFFICIENT"

    check = next(
        check
        for check in report.dimensions["completeness"].checks
        if check["field"] == "logs_previous"
    )

    assert check["passed"] is True
    assert check["log_state"] == "absent"

    # The documented unavailability reason is preserved, never rewritten.
    assert item["payload"]["availability_reason"] == (
        "no_previous_terminated_instance"
    )


def test_failed_log_item_does_not_prove_absence():
    payload = {
        "collection_status": "failed",
        "availability_reason": "timeout",
        "pod_name": "demo-api",
        "namespace": "opspilot-lab",
        "pod_uid": "pod-uid-1",
        "container_name": "api",
        "previous": False,
        "logs": None,
        "logs_available": False,
    }

    report = evaluate(
        [log_item(payload, evidence_id="E-LOG-FAILED")],
        log_scenario(),
    )

    assert report.decision == "PARTIAL"

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "OBSERVATION_UNVERIFIED"
    )

    assert issue.field == "logs_current"
    assert report.dimensions["completeness"].status != "pass"


def test_failed_log_source_without_evidence_does_not_prove_absence():
    snapshot = {
        "snapshot_id": "SNAP-001",
        "incident_id": "INC-001",
        "captured_at": "2026-11-13T00:00:00Z",
        "cluster_version": "1.36",
        "source_manifest": [
            {
                "tool_name": "get_pod_logs",
                "status": "failed",
                "evidence_ids": [],
            }
        ],
        "evidence_items": [],
    }

    report = evaluate_snapshot(
        snapshot,
        log_scenario(),
        freshness_policy=FRESHNESS_POLICY,
    )

    assert report.decision == "PARTIAL"
    assert any(
        issue.code == "OBSERVATION_UNVERIFIED"
        and issue.field == "logs_current"
        for issue in report.issues
    )


def test_failed_current_request_beside_a_previous_log_is_unverified():
    previous = log_item(
        {
            "collection_status": "success",
            "pod_name": "demo-api",
            "namespace": "opspilot-lab",
            "pod_uid": "pod-uid-1",
            "container_name": "api",
            "previous": True,
            "logs_available": True,
            "log_line_count": 1,
            "log_bytes": 10,
            "logs": "previous failure\n",
        },
        evidence_id="E-LOG-PREV",
    )

    snapshot = make_snapshot([previous])

    for entry in snapshot["source_manifest"]:
        if entry["tool_name"] == "get_pod_logs":
            entry["status"] = "partial"

    report = evaluate_snapshot(
        snapshot,
        log_scenario(),
        freshness_policy=FRESHNESS_POLICY,
    )

    assert report.decision == "PARTIAL"
    assert any(
        issue.code == "OBSERVATION_UNVERIFIED"
        and issue.field == "logs_current"
        for issue in report.issues
    )


def test_whitespace_only_logs_have_no_meaningful_content():
    payload = empty_current_logs()
    payload["logs"] = "\n  \t\n"
    payload["log_line_count"] = 3

    report = evaluate([log_item(payload)], log_scenario())

    assert report.decision == "SUFFICIENT"
    assert log_collection_state(payload) == "empty"
    assert has_log_content(payload) is False


def test_empty_logs_remain_present_for_a_non_absence_contract():
    """SC-01/SC-04 behaviour must not change.

    An empty log response is still an observation for fields that require
    presence. Only expected-absence rules inspect actual content.
    """

    item = log_item(empty_current_logs())

    report = evaluate([item], log_scenario(expected_absence=False))

    assert report.decision == "SUFFICIENT"
    assert extract_field("logs_current", item) == ""


def test_empty_log_evidence_still_participates_in_provenance_validation():
    item = log_item(empty_current_logs())

    # Corrupt the payload without recomputing the hash.
    item["payload"]["logs"] = "tampered content"

    report = evaluate([item], log_scenario())

    assert report.decision == "INVALID_PROVENANCE"
    assert any(
        issue.code == "PAYLOAD_HASH_MISMATCH"
        for issue in report.issues
    )
