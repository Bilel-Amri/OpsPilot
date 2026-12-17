"""Tests for Pod condition and node extraction used by scheduling scenarios."""

from __future__ import annotations

from eqg.extractors import MISSING, extract_field


def make_item(payload: dict) -> dict:
    return {
        "pod_uid": "pod-uid-1",
        "container_name": "api",
        "payload": payload,
    }


def scheduled_payload() -> dict:
    return {
        "pod_uid": "pod-uid-1",
        "phase": "Pending",
        "node_name": None,
        "conditions": [
            {
                "type": "PodScheduled",
                "status": "False",
                "reason": "Unschedulable",
                "message": "0/1 nodes are available: 1 Insufficient cpu.",
                "last_probe_time": None,
                "last_transition_time": "2026-11-12T23:59:10Z",
            },
            {
                "type": "Ready",
                "status": "False",
                "reason": "PodNotReady",
                "message": None,
            },
        ],
        "containers": [],
    }


def test_scheduled_condition_alias_is_extracted():
    item = make_item(scheduled_payload())

    assert extract_field("pod_condition_scheduled_status", item) == "False"
    assert extract_field("pod_condition_scheduled_reason", item) == "Unschedulable"
    assert (
        extract_field("pod_condition_scheduled_message", item)
        == "0/1 nodes are available: 1 Insufficient cpu."
    )


def test_full_condition_type_is_also_accepted():
    item = make_item(scheduled_payload())

    assert extract_field("pod_condition_podscheduled_reason", item) == (
        "Unschedulable"
    )


def test_whole_condition_object_is_returned():
    item = make_item(scheduled_payload())

    condition = extract_field("pod_condition_scheduled", item)

    assert condition["type"] == "PodScheduled"
    assert condition["status"] == "False"


def test_condition_message_is_none_when_absent():
    # A condition with no message is present but its message attribute is
    # absent: the extractor must report MISSING, never fabricate text.
    payload = scheduled_payload()
    payload["conditions"][0].pop("message")
    item = make_item(payload)

    assert extract_field("pod_condition_scheduled_message", item) is MISSING


def test_unknown_condition_is_missing():
    item = make_item(scheduled_payload())

    assert extract_field("pod_condition_initialized_reason", item) is MISSING


def test_node_name_is_missing_for_an_unscheduled_pod():
    item = make_item(scheduled_payload())

    assert extract_field("node_name", item) is MISSING


def test_node_name_is_extracted_when_present():
    payload = scheduled_payload()
    payload["node_name"] = "opspilot-control-plane"
    item = make_item(payload)

    assert extract_field("node_name", item) == "opspilot-control-plane"


def test_pod_conditions_list_is_returned():
    item = make_item(scheduled_payload())

    conditions = extract_field("pod_conditions", item)

    assert [condition["type"] for condition in conditions] == [
        "PodScheduled",
        "Ready",
    ]
