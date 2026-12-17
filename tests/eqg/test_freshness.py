
from eqg.freshness import FreshnessPolicy, evaluate_freshness
from tests.eqg.helpers import make_item, make_snapshot, crashloop_payload


def make_status_item(
    evidence_id,
    collected_at,
    container_name="api",
    pod_uid="pod-uid-1",
):
    payload = crashloop_payload()
    payload["pod"]["uid"] = pod_uid

    return make_item(
        evidence_id,
        "pod_status",
        "get_pod_status",
        payload,
        collected_at=collected_at,
        pod_uid=pod_uid,
        container_name=container_name,
    )


def evaluate(items, max_age=180, expected_pod_uid="pod-uid-1"):
    snapshot = make_snapshot(items)
    snapshot["captured_at"] = "2026-11-13T00:04:00Z"

    return evaluate_freshness(
        snapshot,
        items,
        FreshnessPolicy(
            max_age_seconds_by_source={
                "pod_status": max_age,
            },
            expected_pod_uid=expected_pod_uid,
        ),
    )


def test_historical_status_samples_are_preserved_without_becoming_stale():
    items = [
        make_status_item("E-001", "2026-11-13T00:00:00Z"),
        make_status_item("E-002", "2026-11-13T00:00:59Z"),
        make_status_item("E-003", "2026-11-13T00:02:30Z"),
    ]

    issues, checks, note = evaluate(items)

    assert not any(
        issue.code == "EVIDENCE_TOO_OLD"
        for issue in issues
    )
    assert checks[0]["passed"] is True


def test_stale_latest_status_observation_fails():
    items = [
        make_status_item("E-001", "2026-11-13T00:00:00Z"),
        make_status_item("E-002", "2026-11-13T00:00:59Z"),
    ]

    issues, checks, note = evaluate(items)

    stale_issues = [
        issue for issue in issues
        if issue.code == "EVIDENCE_TOO_OLD"
    ]

    assert len(stale_issues) == 1
    assert stale_issues[0].evidence_ids == ["E-002"]
    assert checks[0]["passed"] is False


def test_latest_status_is_checked_independently_per_container():
    items = [
        make_status_item(
            "E-001",
            "2026-11-13T00:02:30Z",
            container_name="api",
        ),
        make_status_item(
            "E-002",
            "2026-11-13T00:00:00Z",
            container_name="sidecar",
        ),
    ]

    issues, checks, note = evaluate(items)

    stale_issues = [
        issue for issue in issues
        if issue.code == "EVIDENCE_TOO_OLD"
    ]

    assert len(stale_issues) == 1
    assert stale_issues[0].evidence_ids == ["E-002"]


def test_wrong_pod_uid_is_rejected_even_for_historical_status():
    items = [
        make_status_item(
            "E-001",
            "2026-11-13T00:00:00Z",
            pod_uid="old-pod-uid",
        ),
        make_status_item(
            "E-002",
            "2026-11-13T00:02:30Z",
            pod_uid="pod-uid-1",
        ),
    ]

    issues, checks, note = evaluate(items)

    assert any(
        issue.code == "POD_UID_NOT_CURRENT"
        and issue.evidence_ids == ["E-001"]
        for issue in issues
    )


def test_equal_latest_timestamps_are_both_checked():
    items = [
        make_status_item("E-001", "2026-11-13T00:02:30Z"),
        make_status_item("E-002", "2026-11-13T00:02:30Z"),
    ]

    issues, checks, note = evaluate(items)

    assert not any(
        issue.code == "EVIDENCE_TOO_OLD"
        for issue in issues
    )


def test_previous_logs_are_checked_by_collection_time():
    status = make_status_item(
        "E-001",
        "2026-11-13T00:02:30Z",
    )

    logs = make_item(
        "E-002",
        "pod_logs",
        "get_pod_logs",
        {
            "previous": True,
            "available": True,
            "logs": "Application failed during startup.",
        },
        collected_at="2026-11-13T00:03:30Z",
    )

    snapshot = make_snapshot([status, logs])
    snapshot["captured_at"] = "2026-11-13T00:04:00Z"

    issues, checks, note = evaluate_freshness(
        snapshot,
        [status, logs],
        FreshnessPolicy(
            max_age_seconds_by_source={
                "pod_status": 180,
                "pod_logs": 900,
            },
            expected_pod_uid="pod-uid-1",
        ),
    )

    assert not any(
        issue.code == "EVIDENCE_TOO_OLD"
        for issue in issues
    )
