"""Scenario catalog integrity tests.

These tests keep the scenario directory honest: every committed contract must
load through the production loader, point at an existing manifest, declare a
known category and keep unique identifiers.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from eqg.scenario import ALLOWED_CATEGORIES, load_scenario

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS_DIR = REPO_ROOT / "scenarios"

IMPLEMENTED_SCENARIOS = {
    "SC-01": "sc-01-crashloopbackoff",
    "SC-02": "sc-02-imagepullbackoff",
    "SC-03": "sc-03-pending-pod",
    "SC-04": "sc-04-oomkilled",
    "SC-05": "sc-05-missing-configmap",
    "SC-06": "sc-06-failed-liveness",
}


def contract_paths() -> list[Path]:
    return sorted(SCENARIOS_DIR.glob("*/scenario.yaml"))


def test_every_committed_contract_is_loadable():
    paths = contract_paths()

    assert paths, "no scenario contracts found"

    for path in paths:
        load_scenario(path)


def test_expected_scenarios_are_present_with_unique_ids():
    found: dict[str, str] = {}
    families: set[str] = set()

    for path in contract_paths():
        contract = load_scenario(path)

        scenario_id = contract["scenario_id"]
        family = contract["family"]

        assert scenario_id not in found, (
            f"duplicate scenario_id {scenario_id} in "
            f"{found.get(scenario_id)} and {path}"
        )
        assert family not in families, f"duplicate family {family}"

        found[scenario_id] = path.parent.name
        families.add(family)

    assert found == IMPLEMENTED_SCENARIOS


def test_contracts_declare_catalog_metadata():
    for path in contract_paths():
        contract = load_scenario(path)

        assert contract.get("category") in ALLOWED_CATEGORIES, path
        assert contract.get("priority") in {1, 2, 3, 4, 5}, path
        assert contract.get("status"), path
        assert contract.get("cleanup"), path
        assert contract.get("deployment"), path


def test_declared_manifests_exist_and_live_in_the_lab_namespace():
    for path in contract_paths():
        contract = load_scenario(path)
        manifest = SCENARIOS_DIR / contract["deployment"]

        assert manifest.is_file(), f"missing manifest for {path}: {manifest}"

        documents = list(
            yaml.safe_load_all(manifest.read_text(encoding="utf-8"))
        )

        assert documents, f"empty manifest: {manifest}"

        for document in documents:
            if not isinstance(document, dict) or not document:
                continue

            assert document["metadata"]["namespace"] == "opspilot-lab", (
                f"{manifest} must target opspilot-lab"
            )
            assert (
                document["metadata"].get("labels", {}).get(
                    "opspilot.io/scenario"
                )
                == contract["scenario_id"]
            ), f"{manifest} must carry the scenario label"


@pytest.mark.parametrize("path", contract_paths(), ids=lambda path: path.parent.name)
def test_contract_observations_are_well_formed(path):
    contract = load_scenario(path)

    for rule in contract["required_observations"]:
        assert rule["field"]
        assert rule["source_type"] in {
            "pod_inventory",
            "pod_status",
            "pod_logs",
            "pod_events",
        }
        assert rule["criticality"] in {"critical", "expected"}
