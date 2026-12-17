
"""Load and validate a scenario contract YAML file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .source_types import ALLOWED_SOURCE_TYPES


ALLOWED_CRITICALITY = {"critical", "expected"}

# The eight incident areas tracked by the scenario catalog
# (docs/scenarios/SCENARIO_CATALOG.md). The field is optional so existing
# version-1 contracts remain loadable.
ALLOWED_CATEGORIES = {
    "workloads",
    "scheduling",
    "networking",
    "storage",
    "configuration",
    "security",
    "nodes",
    "debugging",
}

ALLOWED_PRIORITIES = {1, 2, 3, 4, 5}


class ScenarioContractError(ValueError):
    """Raised when a scenario YAML contract is missing required structure."""


def validate_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(scenario, dict):
        raise ScenarioContractError("Scenario root must be a YAML object.")

    for key in ("scenario_id", "title", "family", "required_observations"):
        if key not in scenario:
            raise ScenarioContractError(
                f"Scenario is missing required key: {key}"
            )

    # Optional catalog metadata. Unknown extra keys stay allowed for
    # backward compatibility, but a declared value must be usable by the
    # catalog and by the run/reset scripts.
    category = scenario.get("category")

    if category is not None:
        if (
            not isinstance(category, str)
            or category not in ALLOWED_CATEGORIES
        ):
            raise ScenarioContractError(
                f"Scenario category '{category}' is invalid. Allowed values: "
                f"{', '.join(sorted(ALLOWED_CATEGORIES))}."
            )

    priority = scenario.get("priority")

    if priority is not None:
        if (
            isinstance(priority, bool)
            or not isinstance(priority, int)
            or priority not in ALLOWED_PRIORITIES
        ):
            raise ScenarioContractError(
                "Scenario priority must be an integer from 1 to 5."
            )

    for key in ("deployment", "cleanup"):
        value = scenario.get(key)

        if value is not None and (
            not isinstance(value, str) or not value.strip()
        ):
            raise ScenarioContractError(
                f"Scenario '{key}' must be a non-empty string when present."
            )

    rules = scenario["required_observations"]

    if not isinstance(rules, list) or not rules:
        raise ScenarioContractError(
            "required_observations must be a non-empty list."
        )

    seen: set[str] = set()

    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ScenarioContractError(
                f"Observation rule #{index + 1} must be an object."
            )

        for key in ("field", "source_type", "criticality"):
            if key not in rule:
                raise ScenarioContractError(
                    f"Rule #{index + 1} is missing '{key}'."
                )

        field = rule["field"]
        source_type = rule["source_type"]
        criticality = rule["criticality"]

        if not isinstance(field, str) or not field.strip():
            raise ScenarioContractError(
                f"Rule #{index + 1} has an invalid field name."
            )

        if field in seen:
            raise ScenarioContractError(
                f"Duplicate observation field in scenario: {field}"
            )

        seen.add(field)

        if (
            not isinstance(source_type, str)
            or source_type not in ALLOWED_SOURCE_TYPES
        ):
            raise ScenarioContractError(
                f"Rule '{field}' uses unsupported source_type "
                f"'{source_type}'. Allowed values: "
                f"{', '.join(sorted(ALLOWED_SOURCE_TYPES))}."
            )

        if (
            not isinstance(criticality, str)
            or criticality not in ALLOWED_CRITICALITY
        ):
            raise ScenarioContractError(
                f"Rule '{field}' criticality must be "
                "'critical' or 'expected'."
            )

        absence_policy = rule.get("absence_policy", "required")

        if (
            not isinstance(absence_policy, str)
            or absence_policy not in {"required", "allowed"}
        ):
            raise ScenarioContractError(
                f"Rule '{field}' absence_policy must be "
                "'required' or 'allowed'."
            )

    return scenario


def load_scenario(path: str | Path) -> dict[str, Any]:
    scenario_path = Path(path)

    if not scenario_path.is_file():
        raise FileNotFoundError(
            f"Scenario file not found: {scenario_path}"
        )

    with scenario_path.open("r", encoding="utf-8-sig") as file:
        data = yaml.safe_load(file)

    return validate_scenario(data)
