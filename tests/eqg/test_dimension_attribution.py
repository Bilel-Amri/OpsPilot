"""EQG dimension attribution must match every issue it reports.

The SC-03 live report showed a completeness failure whose issue was labeled
``consistency`` while the consistency dimension still said ``pass``. These
tests lock the invariant: an issue's declared dimension must be failing (or
warning) in the same report.
"""

from __future__ import annotations

from eqg import evaluate_snapshot
from tests.eqg.helpers import crashloop_payload, make_item, make_snapshot


def assert_issue_dimensions_are_consistent(report) -> None:
    for issue in report.issues:
        assert report.dimensions[issue.dimension].status != "pass", (
            f"{issue.code} is attributed to {issue.dimension}, "
            "but that dimension passed."
        )


def test_unexpected_absence_evidence_is_a_completeness_conflict():
    scenario = {
        "scenario_id": "SC-DIM-TEST",
        "title": "Node assignment contradiction",
        "family": "pendingpod",
        "required_observations": [
            {
                "field": "node_name",
                "source_type": "pod_status",
                "criticality": "critical",
                "expected_absence": True,
            }
        ],
    }

    item = make_item(
        "E-STATUS-001",
        "pod_status",
        "get_pod_status",
        {
            "pod": {
                "name": "demo-api",
                "uid": "pod-uid-1",
                "namespace": "opspilot-lab",
                "phase": "Pending",
                "node_name": "opspilot-control-plane",
            }
        },
    )

    report = evaluate_snapshot(make_snapshot([item]), scenario)

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "UNEXPECTED_EVIDENCE_PRESENT"
    )

    assert issue.dimension == "completeness"
    assert report.dimensions["completeness"].status == "fail"
    assert report.decision == "CONFLICTED"
    assert_issue_dimensions_are_consistent(report)


def test_multiple_pod_uids_are_a_consistency_stale_issue():
    first = make_item(
        "E-STATUS-001",
        "pod_status",
        "get_pod_status",
        crashloop_payload(),
    )

    second_payload = crashloop_payload()
    second_payload["pod"]["uid"] = "pod-uid-2"

    second = make_item(
        "E-STATUS-002",
        "pod_status",
        "get_pod_status",
        second_payload,
        pod_uid="pod-uid-2",
        collected_at="2026-11-13T00:00:01Z",
    )

    scenario = {
        "scenario_id": "SC-DIM-TEST",
        "title": "Mixed Pod instances",
        "family": "crashloopbackoff",
        "required_observations": [
            {
                "field": "pod_uid",
                "source_type": "pod_status",
                "criticality": "critical",
            }
        ],
    }

    report = evaluate_snapshot(make_snapshot([first, second]), scenario)

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "MULTIPLE_POD_UIDS_FOR_NAME"
    )

    assert issue.dimension == "consistency"
    assert report.dimensions["consistency"].status == "fail"
    assert report.decision == "STALE"
    assert_issue_dimensions_are_consistent(report)
