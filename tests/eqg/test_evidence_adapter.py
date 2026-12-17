
"""Tests for the MCP-to-EQG evidence transformation layer."""

from __future__ import annotations

import pytest

from eqg.evidence_adapter import (
    EvidenceAdapterError,
    build_evidence_bundle,
    validate_evidence_bundle,
)


POD_UID = "pod-uid-adapter-test-001"
NAMESPACE = "opspilot-lab"
POD_NAME = "adapter-demo"


def inventory_response():
    return {
        "namespace": NAMESPACE,
        "collected_at": "2026-11-16T10:00:00Z",
        "pod_count": 1,
        "pods": [
            {
                "name": POD_NAME,
                "namespace": NAMESPACE,
                "uid": POD_UID,
                "resource_version": "100",
                "creation_timestamp": "2026-11-16T09:00:00Z",
                "labels": {"app": "adapter-demo"},
                "node_name": "opspilot-control-plane",
                "pod_ip": "10.244.0.10",
                "phase": "Running",
                "start_time": "2026-11-16T09:00:01Z",
                "containers": [
                    {
                        "name": "demo-app",
                        "image": "opspilot-demo:0.1.0",
                    }
                ],
            }
        ],
    }


def status_response(
    restart_count: int,
    collected_at: str,
    *,
    pod_uid: str = POD_UID,
):
    return {
        "pod_name": POD_NAME,
        "namespace": NAMESPACE,
        "pod_uid": pod_uid,
        "resource_version": str(restart_count + 100),
        "collected_at": collected_at,
        "phase": "Running",
        "reason": None,
        "message": None,
        "containers": [
            {
                "name": "demo-app",
                "image": "opspilot-demo:0.1.0",
                "image_pull_policy": "IfNotPresent",
                "resources": {
                    "requests": {
                        "cpu": "50m",
                        "memory": "64Mi",
                    },
                    "limits": {
                        "cpu": "250m",
                        "memory": "128Mi",
                    },
                },
                "container_id": "containerd://current-instance",
                "restart_count": restart_count,
                "state": {
                    "type": "waiting",
                    "reason": "CrashLoopBackOff",
                    "message": "Back-off restarting failed container",
                },
                "last_state": {
                    "type": "terminated",
                    "reason": "Error",
                    "exit_code": 1,
                },
            }
        ],
    }


def log_response(
    *,
    previous: bool,
    available: bool,
    collected_at: str = "2026-11-16T10:02:30Z",
):
    return {
        "collection_status": (
            "success" if available else "unavailable"
        ),
        "availability_reason": (
            None if available else "no_previous_terminated_instance"
        ),
        "pod_name": POD_NAME,
        "namespace": NAMESPACE,
        "pod_uid": POD_UID,
        "pod_resource_version": "102",
        "container_name": "demo-app",
        # Deliberately return a container ID for previous logs.
        # The adapter must not attribute it to the previous instance.
        "container_id": "containerd://current-instance",
        "previous": previous,
        "timestamps": True,
        "tail_lines": 100,
        "limit_bytes": 262144,
        "collected_at": collected_at,
        "logs_available": available,
        "log_line_count": 1 if available else 0,
        "log_bytes": 20 if available else 0,
        "logs": "application started" if available else None,
    }


def events_response(events=None):
    return {
        "namespace": NAMESPACE,
        "pod_name_filter": POD_NAME,
        "event_type_filter": None,
        "since_seconds": 86400,
        "collected_at": "2026-11-16T10:02:40Z",
        "pages_scanned": 1,
        "events_scanned": len(events or []),
        "events_returned": len(events or []),
        "events_with_unknown_timestamp": 0,
        "result_truncated": False,
        "collection_truncated": False,
        "events": events or [],
    }


def matching_event():
    return {
        "event_uid": "event-uid-001",
        "event_name": "adapter-demo-warning",
        "namespace": NAMESPACE,
        "resource_version": "500",
        "type": "Warning",
        "reason": "BackOff",
        "message": "Back-off restarting failed container",
        "event_timestamp": "2026-11-16T10:02:00Z",
        "event_timestamp_source": "last_timestamp",
        "involved_object": {
            "kind": "Pod",
            "name": POD_NAME,
            "namespace": NAMESPACE,
            "uid": POD_UID,
        },
    }


def build_valid_bundle():
    return build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-001",
        pod_inventory=inventory_response(),
        pod_status_samples=[
            status_response(
                2,
                "2026-11-16T10:00:10Z",
            ),
            status_response(
                3,
                "2026-11-16T10:02:10Z",
            ),
        ],
        pod_logs=[
            log_response(
                previous=False,
                available=True,
            ),
            log_response(
                previous=True,
                available=False,
            ),
        ],
        recent_events=events_response([matching_event()]),
        expected_namespace=NAMESPACE,
        expected_status_samples=2,
    )


def test_adapter_builds_separate_snapshot_and_evidence_items():
    snapshot, items = build_valid_bundle()

    assert "evidence_items" not in snapshot
    assert snapshot["incident_id"] == "INC-ADAPTER-001"
    assert snapshot["snapshot_id"].startswith("SNAP-")

    assert isinstance(items, list)
    assert len(items) == 6

    source_types = {item["source_type"] for item in items}

    assert source_types == {
        "pod_inventory",
        "pod_status",
        "pod_logs",
        "pod_events",
    }


def test_all_items_preserve_snapshot_and_pod_identity():
    snapshot, items = build_valid_bundle()

    for item in items:
        assert item["snapshot_id"] == snapshot["snapshot_id"]
        assert item["incident_id"] == snapshot["incident_id"]
        assert item["namespace"] == NAMESPACE
        assert item["pod_name"] == POD_NAME
        assert item["pod_uid"] == POD_UID
        assert item["evidence_id"].startswith("E-")
        assert len(item["payload_hash"]) == 64


def test_repeated_status_samples_remain_separate():
    _, items = build_valid_bundle()

    status_items = [
        item
        for item in items
        if item["source_type"] == "pod_status"
    ]

    assert len(status_items) == 2

    assert status_items[0]["collected_at"] == (
        "2026-11-16T10:00:10Z"
    )

    assert status_items[1]["collected_at"] == (
        "2026-11-16T10:02:10Z"
    )

    assert (
        status_items[0]["payload"]["containers"][0]["restart_count"]
        == 2
    )

    assert (
        status_items[1]["payload"]["containers"][0]["restart_count"]
        == 3
    )


def test_previous_logs_do_not_receive_current_container_id():
    _, items = build_valid_bundle()

    previous_items = [
        item
        for item in items
        if item["source_type"] == "pod_logs"
        and item["payload"]["previous"] is True
    ]

    assert len(previous_items) == 1

    assert previous_items[0]["container_id"] is None
    assert previous_items[0]["payload"]["logs_available"] is False


def test_events_are_filtered_using_the_involved_object_uid():
    unrelated = matching_event()

    unrelated["event_uid"] = "event-uid-other"
    unrelated["involved_object"]["uid"] = "another-pod-uid"

    snapshot, items = build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-002",
        pod_inventory=inventory_response(),
        pod_status_samples=[
            status_response(1, "2026-11-16T10:00:10Z")
        ],
        pod_logs=[],
        recent_events=events_response(
            [matching_event(), unrelated]
        ),
    )

    event_items = [
        item
        for item in items
        if item["source_type"] == "pod_events"
    ]

    assert len(event_items) == 1

    event = event_items[0]["payload"]["events"][0]

    assert event["involved_object"]["uid"] == POD_UID

    event_manifest = next(
        entry
        for entry in snapshot["source_manifest"]
        if entry["tool_name"] == "get_recent_events"
    )

    assert event_manifest["status"] == "partial"
    assert len(event_manifest["evidence_ids"]) == 1


def test_empty_event_result_is_successful_collection():
    snapshot, items = build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-003",
        pod_inventory=inventory_response(),
        pod_status_samples=[
            status_response(1, "2026-11-16T10:00:10Z")
        ],
        pod_logs=[],
        recent_events=events_response([]),
    )

    event_manifest = next(
        entry
        for entry in snapshot["source_manifest"]
        if entry["tool_name"] == "get_recent_events"
    )

    assert event_manifest["status"] == "success"
    assert event_manifest["evidence_ids"] == []

    assert not any(
        item["source_type"] == "pod_events"
        for item in items
    )


def test_different_status_pod_uid_is_rejected():
    with pytest.raises(
        EvidenceAdapterError,
        match="different Pod UID",
    ):
        build_evidence_bundle(
            target_pod_name=POD_NAME,
            incident_id="INC-ADAPTER-004",
            pod_inventory=inventory_response(),
            pod_status_samples=[
                status_response(
                    1,
                    "2026-11-16T10:00:10Z",
                    pod_uid="another-pod-uid",
                )
            ],
            pod_logs=[],
            recent_events=events_response([]),
        )


def test_unavailable_logs_mark_log_source_partial():
    snapshot, _ = build_valid_bundle()

    log_manifest = next(
        entry
        for entry in snapshot["source_manifest"]
        if entry["tool_name"] == "get_pod_logs"
    )

    assert log_manifest["status"] == "partial"


def test_missing_status_sample_is_marked_partial():
    snapshot, _ = build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-005",
        pod_inventory=inventory_response(),
        pod_status_samples=[
            status_response(1, "2026-11-16T10:00:10Z")
        ],
        pod_logs=[],
        recent_events=events_response([]),
        expected_status_samples=2,
    )

    status_manifest = next(
        entry
        for entry in snapshot["source_manifest"]
        if entry["tool_name"] == "get_pod_status"
    )

    assert status_manifest["status"] == "partial"


def test_tool_failure_is_recorded_in_source_manifest():
    snapshot, _ = build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-006",
        pod_inventory=inventory_response(),
        pod_status_samples=[],
        pod_logs=[],
        recent_events=events_response([]),
        tool_errors={
            "get_pod_status": ["HTTP 500 from test server"],
        },
        expected_status_samples=2,
    )

    status_manifest = next(
        entry
        for entry in snapshot["source_manifest"]
        if entry["tool_name"] == "get_pod_status"
    )

    assert status_manifest["status"] == "failed"
    assert status_manifest["evidence_ids"] == []


def test_bundle_passes_both_json_schemas():
    snapshot, items = build_valid_bundle()

    validate_evidence_bundle(snapshot, items)


def test_collection_attempts_are_embedded_and_schema_valid():
    snapshot, items = build_evidence_bundle(
        target_pod_name=POD_NAME,
        incident_id="INC-ADAPTER-007",
        pod_inventory=inventory_response(),
        pod_status_samples=[
            status_response(2, "2026-11-16T10:00:10Z"),
            status_response(3, "2026-11-16T10:02:10Z"),
        ],
        pod_logs=[
            log_response(previous=False, available=True),
            log_response(previous=True, available=False),
        ],
        recent_events=events_response([matching_event()]),
        expected_namespace=NAMESPACE,
        expected_status_samples=2,
        collection_attempts=[
            {
                "tool_name": "get_pod_logs",
                "attempt": 1,
                "context": "container=api; previous=false",
                "attempted_at": "2026-11-16T10:02:20Z",
                "completed_at": "2026-11-16T10:02:21Z",
                "duration_seconds": 0.5,
                "outcome": "error",
                "error": "Error executing tool get_pod_logs",
            },
            {
                "tool_name": "get_pod_logs",
                "attempt": 2,
                "context": "container=api; previous=true",
                "attempted_at": "2026-11-16T10:02:21Z",
                "completed_at": "2026-11-16T10:02:22Z",
                "duration_seconds": 0.1,
                "outcome": "success",
                "error": None,
            },
        ],
    )

    assert snapshot["collection_attempts"][0]["outcome"] == "error"
    assert snapshot["collection_attempts"][1]["outcome"] == "success"

    # The per-request audit trail must survive schema validation.
    validate_evidence_bundle(snapshot, items)


def test_collection_attempts_are_optional_for_backward_compatibility():
    snapshot, _ = build_valid_bundle()

    assert "collection_attempts" not in snapshot
