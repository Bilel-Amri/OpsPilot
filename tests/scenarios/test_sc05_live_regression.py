"""Live regression test for the SC-05 failed current-log request.

``INC-SC05-LIVE-001`` was collected while the container was waiting with
``CreateContainerConfigError``. The current-log MCP request failed and produced
no EvidenceItem, while the previous-log request succeeded and documented
``no_previous_terminated_instance``. The saved report nevertheless said
``SUFFICIENT``.

These tests read the committed artifacts only. They never modify them. The same
evidence must now produce ``PARTIAL`` with ``OBSERVATION_UNVERIFIED`` on
``logs_current``, both with the real attempt history and through the
manifest-only fallback (historical snapshots embed no attempt history).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from eqg import FreshnessPolicy, evaluate_snapshot

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTION_DIR = (
    REPO_ROOT / "artifacts" / "live-sc-05" / "INC-SC05-LIVE-001"
)
SCENARIO_PATH = (
    REPO_ROOT / "scenarios" / "sc-05-missing-configmap" / "scenario.yaml"
)

pytestmark = pytest.mark.skipif(
    not (
        (COLLECTION_DIR / "eqg-report.json").is_file()
        and (COLLECTION_DIR / "evidence-snapshot.json").is_file()
        and (COLLECTION_DIR / "evidence-items.json").is_file()
        and (COLLECTION_DIR / "collection-metadata.json").is_file()
        and SCENARIO_PATH.is_file()
    ),
    reason="live SC-05 collection artifacts are not present",
)


def load_json(name: str):
    return json.loads(
        (COLLECTION_DIR / name).read_text(encoding="utf-8")
    )


def load_scenario() -> dict:
    return yaml.safe_load(SCENARIO_PATH.read_text(encoding="utf-8"))


def evaluate(snapshot: dict, items: list[dict], attempts=None):
    metadata = load_json("collection-metadata.json")

    policy = FreshnessPolicy(
        max_age_seconds_by_source={
            "pod_inventory": 300,
            "pod_status": 180,
            "pod_logs": 900,
            "pod_events": 600,
        },
        expected_pod_uid=metadata["pod_uid"],
    )

    return evaluate_snapshot(
        snapshot,
        load_scenario(),
        items,
        policy,
        attempt_history=attempts,
    )


def completeness_check(report, field: str) -> dict:
    return next(
        check
        for check in report.dimensions["completeness"].checks
        if check.get("field") == field
    )


def assert_current_failure_is_reported(report) -> None:
    assert report.decision == "PARTIAL"

    current = completeness_check(report, "logs_current")
    previous = completeness_check(report, "logs_previous")

    assert current["passed"] is False
    assert current["log_state"] == "unverified"
    assert previous["passed"] is True

    issue = next(
        issue
        for issue in report.issues
        if issue.code == "OBSERVATION_UNVERIFIED"
    )

    assert issue.field == "logs_current"
    assert issue.dimension == "completeness"


def test_historical_sc05_report_still_documents_the_defect():
    report = load_json("eqg-report.json")

    assert report["scenario_id"] == "SC-05"
    assert report["decision"] == "SUFFICIENT"


def test_sc05_evidence_with_attempt_history_is_partial():
    report = evaluate(
        load_json("evidence-snapshot.json"),
        load_json("evidence-items.json"),
        load_json("collection-metadata.json")["attempt_history"],
    )

    assert_current_failure_is_reported(report)


def test_sc05_evidence_with_embedded_attempts_is_partial():
    snapshot = load_json("evidence-snapshot.json")
    snapshot["collection_attempts"] = load_json(
        "collection-metadata.json"
    )["attempt_history"]

    report = evaluate(snapshot, load_json("evidence-items.json"))

    assert_current_failure_is_reported(report)


def test_sc05_manifest_alone_prevents_verified_absence():
    """Historical snapshots have no attempts; a partial source still fails closed."""

    report = evaluate(
        load_json("evidence-snapshot.json"),
        load_json("evidence-items.json"),
    )

    assert_current_failure_is_reported(report)
