
"""Tests for compatibility with actual OpsPilot MCP response structures."""

from __future__ import annotations

import pytest

from eqg.extractors import MISSING, extract_field


def make_item(
    payload: dict,
    *,
    pod_uid: str = "pod-uid-1",
    container_name: str | None = "demo-app",
) -> dict:
    """Create a minimal EvidenceItem for extractor tests."""

    return {
        "source_type": "pod_status",
        "pod_uid": pod_uid,
        "container_name": container_name,
        "payload": payload,
    }


def test_mcp_flattened_waiting_state_is_read_correctly():
    item = make_item({
        "phase": "Running",
        "containers": [
            {
                "name": "demo-app",
                "state": {
                    "type": "waiting",
                    "reason": "CrashLoopBackOff",
                    "message": "Back-off restarting failed container",
                },
            }
        ],
    })

    result = extract_field("container_state_waiting_reason", item)

    assert result == "CrashLoopBackOff"


def test_mcp_flattened_terminated_state_is_read_correctly():
    item = make_item({
        "containers": [
            {
                "name": "demo-app",
                "last_state": {
                    "type": "terminated",
                    "reason": "OOMKilled",
                    "exit_code": 137,
                    "started_at": "2026-11-16T12:00:00Z",
                    "finished_at": "2026-11-16T12:01:00Z",
                },
            }
        ],
    })

    assert extract_field(
        "container_last_state_terminated_reason",
        item,
    ) == "OOMKilled"

    assert extract_field("exit_code", item) == 137

    terminated = extract_field("last_state_terminated", item)

    assert terminated["type"] == "terminated"
    assert terminated["reason"] == "OOMKilled"


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("Always", True),
        ("IfNotPresent", True),
        ("Never", False),
    ],
)
def test_mcp_snake_case_image_pull_policy(policy, expected):
    item = make_item({
        "containers": [
            {
                "name": "demo-app",
                "image": "example.invalid/demo:1.0",
                "image_pull_policy": policy,
            }
        ],
    })

    assert extract_field("no_errimageneverpull", item) is expected


def test_missing_image_pull_policy_is_not_assumed_valid():
    item = make_item({
        "containers": [
            {
                "name": "demo-app",
                "image": "example.invalid/demo:1.0",
            }
        ],
    })

    assert extract_field("no_errimageneverpull", item) is MISSING


def test_mcp_current_logs_are_read_correctly():
    item = {
        "source_type": "pod_logs",
        "pod_uid": "pod-uid-1",
        "container_name": "demo-app",
        "payload": {
            "collection_status": "success",
            "previous": False,
            "logs_available": True,
            "logs": "2026-11-16T12:00:00Z Application started",
        },
    }

    assert extract_field("logs_current", item) == (
        "2026-11-16T12:00:00Z Application started"
    )


def test_mcp_previous_logs_are_read_correctly():
    item = {
        "source_type": "pod_logs",
        "pod_uid": "pod-uid-1",
        "container_name": "demo-app",
        "payload": {
            "collection_status": "success",
            "previous": True,
            "logs_available": True,
            "logs": "2026-11-16T11:59:00Z Previous instance failed",
        },
    }

    assert extract_field("logs_previous", item) == (
        "2026-11-16T11:59:00Z Previous instance failed"
    )


def test_unavailable_mcp_logs_remain_missing():
    item = {
        "source_type": "pod_logs",
        "pod_uid": "pod-uid-1",
        "container_name": "demo-app",
        "payload": {
            "collection_status": "unavailable",
            "availability_reason": "no_previous_terminated_instance",
            "previous": True,
            "logs_available": False,
            "logs": None,
        },
    }

    assert extract_field("logs_previous", item) is MISSING


def test_mcp_event_uid_linkage_and_timestamps():
    matching_event = {
        "reason": "BackOff",
        "message": "Back-off restarting failed container",
        "event_timestamp": "2026-11-16T12:00:00Z",
        "event_time": "2026-11-16T11:59:00Z",
        "series_last_observed_time": "2026-11-16T12:00:00Z",
        "involved_object": {
            "kind": "Pod",
            "name": "demo-api",
            "namespace": "opspilot-lab",
            "uid": "pod-uid-1",
        },
    }

    unrelated_event = {
        "reason": "Scheduled",
        "involved_object": {
            "kind": "Pod",
            "name": "other-pod",
            "namespace": "opspilot-lab",
            "uid": "pod-uid-2",
        },
    }

    item = {
        "source_type": "pod_events",
        "pod_uid": "pod-uid-1",
        "payload": {
            "events": [
                matching_event,
                unrelated_event,
            ]
        },
    }

    linked = extract_field("linked_events", item)

    assert len(linked) == 1
    assert linked[0]["reason"] == "BackOff"

    timestamps = extract_field("event_timestamps", item)

    assert len(timestamps) == 1
    assert timestamps[0]["event_timestamp"] == (
        "2026-11-16T12:00:00Z"
    )
    assert timestamps[0]["event_time"] == (
        "2026-11-16T11:59:00Z"
    )


def test_mcp_event_without_matching_pod_uid_is_ignored():
    item = {
        "source_type": "pod_events",
        "pod_uid": "pod-uid-1",
        "payload": {
            "events": [
                {
                    "reason": "ErrImagePull",
                    "message": "Image pull failed",
                    "involved_object": {
                        "kind": "Pod",
                        "name": "demo-api",
                        "namespace": "opspilot-lab",
                        "uid": "pod-uid-2",
                    },
                }
            ]
        },
    }

    assert extract_field("linked_events", item) is MISSING
