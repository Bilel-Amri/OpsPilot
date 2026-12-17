"""Live regression test for the historical SC-02 `linked_events` defect.

`INC-SC02-LIVE-001` was collected before the event matcher learned to check the
Event *message* as well as its reason. The saved report therefore says PARTIAL
with `EXPECTED_VALUE_MISMATCH` on `linked_events`, while the same evidence now
passes completeness unchanged.

This test protects both halves of that statement:

1. the historical report stays PARTIAL (the artifact is not retro-edited), and
2. the current matcher accepts the exact same EvidenceItems without weakening
   the expected `ErrImagePull` value.

It reads committed artifacts only, so it needs no cluster. If the artifacts are
absent (for example in a clean checkout) the test skips instead of failing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from eqg.completeness import evaluate_completeness

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTION_DIR = REPO_ROOT / "artifacts" / "collections" / "INC-SC02-LIVE-001"
SCENARIO_PATH = (
    REPO_ROOT / "scenarios" / "sc-02-imagepullbackoff" / "scenario.yaml"
)

pytestmark = pytest.mark.skipif(
    not (
        (COLLECTION_DIR / "eqg-report.json").is_file()
        and (COLLECTION_DIR / "evidence-items.json").is_file()
        and SCENARIO_PATH.is_file()
    ),
    reason="live SC-02 collection artifacts are not present",
)


def load_report() -> dict:
    return json.loads(
        (COLLECTION_DIR / "eqg-report.json").read_text(encoding="utf-8")
    )


def load_items() -> list[dict]:
    return json.loads(
        (COLLECTION_DIR / "evidence-items.json").read_text(encoding="utf-8")
    )


def load_scenario() -> dict:
    return yaml.safe_load(SCENARIO_PATH.read_text(encoding="utf-8"))


def test_historical_sc02_report_is_partial_on_linked_events():
    report = load_report()

    assert report["scenario_id"] == "SC-02"
    assert report["decision"] == "PARTIAL"

    linked_event_issues = [
        issue
        for issue in report["issues"]
        if issue["field"] == "linked_events"
    ]

    assert linked_event_issues, "the historical defect must stay documented"
    assert linked_event_issues[0]["code"] == "EXPECTED_VALUE_MISMATCH"
    assert linked_event_issues[0]["dimension"] == "completeness"


def test_current_matcher_accepts_the_same_sc02_evidence():
    scenario = load_scenario()
    items = load_items()

    issues, checks = evaluate_completeness(scenario, items)

    linked_events_check = next(
        check for check in checks if check["field"] == "linked_events"
    )

    assert linked_events_check["passed"] is True
    assert not [
        issue for issue in issues if issue.field == "linked_events"
    ]

    # The whole contract must now pass on the untouched evidence: this is a
    # matcher improvement, not a lowered expectation.
    assert issues == []
