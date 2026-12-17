"""SC-05 Missing ConfigMap: deterministic EQG tests."""

from __future__ import annotations

import copy

from tests.scenarios.helpers import (
    evaluate,
    events_item,
    load_scenario_by_dir,
    rehash,
    status_item,
)

SCENARIO = load_scenario_by_dir("sc-05-missing-configmap")


def config_error_status(**overrides):
    return status_item(
        "E-SC05-STATUS-001",
        phase="Pending",
        waiting_reason="CreateContainerConfigError",
        **overrides,
    )


def missing_configmap_event(**overrides):
    return events_item(
        "E-SC05-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "Failed",
                "message": (
                    'Error: configmap "demo-sc05-missing-config" not found'
                ),
            }
        ],
        **overrides,
    )


def test_valid_missing_configmap_evidence_is_sufficient():
    result = evaluate(SCENARIO, [config_error_status(), missing_configmap_event()])

    assert result.decision == "SUFFICIENT", result.to_dict()
    assert result.dimensions["completeness"].status == "pass"


def test_missing_configmap_event_prevents_confirmation():
    result = evaluate(SCENARIO, [config_error_status()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "CRITICAL_OBSERVATION_MISSING"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_image_pull_reason_is_a_different_incident_family():
    status = status_item(
        "E-SC05-STATUS-001",
        phase="Pending",
        waiting_reason="ImagePullBackOff",
    )

    result = evaluate(SCENARIO, [status, missing_configmap_event()])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "container_state_waiting_reason"
        for issue in result.issues
    )


def test_unrelated_event_message_is_not_accepted():
    unrelated = events_item(
        "E-SC05-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "Failed",
                "message": "Error: ImagePullBackOff",
            }
        ],
    )

    result = evaluate(SCENARIO, [config_error_status(), unrelated])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_missing_key_in_an_existing_configmap_is_out_of_scope():
    """SC-05 is the entirely-missing-ConfigMap variant.

    A missing key inside an existing ConfigMap also yields
    CreateContainerConfigError, but its Event message differs. Accepting it
    would silently change the scenario's meaning.
    """

    missing_key = events_item(
        "E-SC05-EVENT-001",
        [
            {
                "type": "Warning",
                "reason": "Failed",
                "message": (
                    "Error: couldn't find key message in ConfigMap "
                    "opspilot-lab/demo-sc05-missing-config"
                ),
            }
        ],
    )

    result = evaluate(SCENARIO, [config_error_status(), missing_key])

    assert result.decision == "PARTIAL"
    assert any(
        issue.code == "EXPECTED_VALUE_MISMATCH"
        and issue.field == "linked_events"
        for issue in result.issues
    )


def test_near_simultaneous_contradictory_waiting_reasons_are_conflicted():
    config_error = config_error_status()
    image_pull = copy.deepcopy(config_error)
    image_pull["evidence_id"] = "E-SC05-STATUS-002"
    image_pull["payload"]["containers"][0]["state"] = {
        "type": "waiting",
        "reason": "ImagePullBackOff",
    }
    rehash(image_pull)

    result = evaluate(
        SCENARIO,
        [config_error, image_pull, missing_configmap_event()],
    )

    assert result.decision == "CONFLICTED"
    assert any(
        issue.code == "CONTRADICTORY_OBSERVATIONS"
        for issue in result.issues
    )


def test_stale_configuration_evidence_requires_recollection():
    status = config_error_status(collected_at="2026-11-12T20:00:00Z")

    result = evaluate(SCENARIO, [status, missing_configmap_event()])

    assert result.decision == "STALE"


def test_corrupted_provenance_is_rejected():
    status = config_error_status()
    status["payload_hash"] = "0" * 64

    result = evaluate(SCENARIO, [status, missing_configmap_event()])

    assert result.decision == "INVALID_PROVENANCE"


def test_evidence_from_a_different_pod_uid_is_not_accepted():
    result = evaluate(
        SCENARIO,
        [
            config_error_status(),
            missing_configmap_event(pod_uid="other-pod-uid"),
        ],
        expected_pod_uid="pod-uid-1",
    )

    assert result.decision == "STALE"
    assert any(
        issue.code == "POD_UID_NOT_CURRENT" for issue in result.issues
    )
