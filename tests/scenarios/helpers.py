"""Shared builders for the extended incident scenario tests.

These fixtures are synthetic and deterministic. They never contact Kubernetes
and they never pretend that a live collection happened.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from eqg import FreshnessPolicy, evaluate_snapshot
from eqg.hashing import calculate_payload_hash
from eqg.scenario import load_scenario
from tests.eqg.helpers import make_item, make_snapshot

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "scenarios"


def load_scenario_by_dir(directory: str) -> dict[str, Any]:
    return load_scenario(SCENARIOS_DIR / directory / "scenario.yaml")


def status_item(
    evidence_id: str,
    *,
    phase: str = "Pending",
    waiting_reason: str | None = None,
    restart_count: int = 0,
    conditions: list[dict[str, Any]] | None = None,
    node_name: str | None = None,
    image: str = "opspilot/demo-app:s1",
    requests: dict[str, str] | None = None,
    container_name: str = "api",
    pod_uid: str = "pod-uid-1",
    collected_at: str = "2026-11-13T00:00:00Z",
) -> dict[str, Any]:
    state: dict[str, Any] = {"type": "running"}

    if waiting_reason is not None:
        state = {"type": "waiting", "reason": waiting_reason}

    payload: dict[str, Any] = {
        "pod_name": "demo-api",
        "namespace": "opspilot-lab",
        "pod_uid": pod_uid,
        "phase": phase,
        "conditions": conditions or [],
        "containers": [
            {
                "name": container_name,
                "image": image,
                "restart_count": restart_count,
                "state": state,
                "last_state": {"type": "terminated", "reason": "Error"},
                "resources": {
                    "requests": requests or {"cpu": "100m", "memory": "64Mi"},
                    "limits": {"memory": "128Mi"},
                },
            }
        ],
    }

    if node_name is not None:
        payload["node_name"] = node_name

    return make_item(
        evidence_id,
        "pod_status",
        "get_pod_status",
        payload,
        pod_uid=pod_uid,
        collected_at=collected_at,
    )


def events_item(
    evidence_id: str,
    events: list[dict[str, Any]],
    *,
    pod_uid: str = "pod-uid-1",
    collected_at: str = "2026-11-13T00:00:00Z",
) -> dict[str, Any]:
    normalized = []

    for event in events:
        normalized.append(
            {
                "type": event.get("type", "Warning"),
                "reason": event.get("reason"),
                "message": event.get("message"),
                "first_timestamp": event.get(
                    "first_timestamp",
                    "2026-11-12T23:59:00Z",
                ),
                "last_timestamp": event.get(
                    "last_timestamp",
                    "2026-11-12T23:59:30Z",
                ),
                "involved_object": {"uid": pod_uid},
            }
        )

    return make_item(
        evidence_id,
        "pod_events",
        "get_recent_events",
        {"events": normalized},
        pod_uid=pod_uid,
        collected_at=collected_at,
    )


def logs_item(
    evidence_id: str,
    *,
    previous: bool,
    logs: str = "demo-app: starting",
    pod_uid: str = "pod-uid-1",
    collected_at: str = "2026-11-13T00:00:00Z",
) -> dict[str, Any]:
    return make_item(
        evidence_id,
        "pod_logs",
        "get_pod_logs",
        {"previous": previous, "available": True, "logs": logs},
        pod_uid=pod_uid,
        collected_at=collected_at,
    )


def default_policy(expected_pod_uid: str | None = None) -> FreshnessPolicy:
    return FreshnessPolicy(
        max_age_seconds_by_source={
            "pod_status": 600,
            "pod_events": 600,
            "pod_logs": 600,
        },
        expected_pod_uid=expected_pod_uid,
    )


def rehash(item: dict[str, Any]) -> dict[str, Any]:
    """Recompute the payload hash after a deliberate test mutation.

    Mutating a payload without re-hashing must produce INVALID_PROVENANCE (that
    behaviour is covered separately). Tests about *content* contradictions need
    a valid hash so the decision reaches the completeness/consistency stage.
    """

    item["payload_hash"] = calculate_payload_hash(item["payload"])
    return item


def evaluate(
    scenario: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    policy: FreshnessPolicy | None = None,
    expected_pod_uid: str | None = None,
):
    return evaluate_snapshot(
        snapshot=make_snapshot(items),
        scenario=scenario,
        evidence_items=items,
        freshness_policy=policy or default_policy(expected_pod_uid),
    )
