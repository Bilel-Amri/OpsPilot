
"""Run EQG from a snapshot, evidence items and scenario YAML."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .engine import evaluate_snapshot
from .freshness import FreshnessPolicy


def non_negative_int(value: str) -> int:
    """Argparse type that accepts integers greater than or equal to zero."""

    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Value must be an integer."
        ) from exc

    if number < 0:
        raise argparse.ArgumentTypeError(
            "Value must be greater than or equal to zero."
        )

    return number


def read_json_file(
    path: str,
    description: str,
    parser: argparse.ArgumentParser,
) -> Any:
    """Read a JSON file and report useful errors through argparse."""

    file_path = Path(path)

    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except OSError as exc:
        parser.error(f"Cannot read {description} '{path}': {exc}")
    except json.JSONDecodeError as exc:
        parser.error(
            f"Invalid JSON in {description} '{path}': {exc}"
        )


def load_inputs(
    snapshot_path: str,
    evidence_items_path: str | None,
    parser: argparse.ArgumentParser,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load the formal separate inputs, with legacy snapshot compatibility."""

    snapshot = read_json_file(
        snapshot_path,
        "snapshot file",
        parser,
    )

    if not isinstance(snapshot, dict):
        parser.error("The snapshot JSON root must be an object.")

    if evidence_items_path:
        if "evidence_items" in snapshot:
            parser.error(
                "The snapshot contains an embedded 'evidence_items' "
                "property while --evidence-items was also supplied. "
                "Use one input format, not both."
            )

        evidence_items = read_json_file(
            evidence_items_path,
            "evidence items file",
            parser,
        )
    else:
        # Temporary compatibility for existing bundled example snapshots.
        evidence_items = snapshot.pop("evidence_items", None)

        if evidence_items is None:
            parser.error(
                "Evidence items are missing. Supply --evidence-items "
                "with a JSON array, or use a legacy bundled snapshot."
            )

    if not isinstance(evidence_items, list):
        parser.error("Evidence items JSON root must be an array.")

    for index, item in enumerate(evidence_items):
        if not isinstance(item, dict):
            parser.error(
                f"Evidence item #{index + 1} must be a JSON object."
            )

    return snapshot, evidence_items


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate an OpsPilot EvidenceSnapshot and its EvidenceItems."
        )
    )

    parser.add_argument(
        "--scenario",
        required=True,
        help="Path to the scenario YAML contract.",
    )

    parser.add_argument(
        "--snapshot",
        required=True,
        help="Path to the EvidenceSnapshot JSON file.",
    )

    parser.add_argument(
        "--evidence-items",
        help=(
            "Path to a JSON array containing EvidenceItems. "
            "When omitted, legacy bundled snapshots are supported."
        ),
    )

    parser.add_argument(
        "--pod-uid",
        help="Expected Pod UID for this incident.",
    )

    parser.add_argument(
        "--max-age-pod-inventory",
        type=non_negative_int,
        help="Maximum age in seconds for pod inventory evidence.",
    )

    parser.add_argument(
        "--max-age-pod-status",
        type=non_negative_int,
        help="Maximum age in seconds for Pod specification/status evidence.",
    )

    parser.add_argument(
        "--max-age-pod-logs",
        type=non_negative_int,
        help="Maximum age in seconds for Pod log evidence.",
    )

    parser.add_argument(
        "--max-age-pod-events",
        type=non_negative_int,
        help="Maximum age in seconds for Pod event evidence.",
    )

    args = parser.parse_args()

    snapshot, evidence_items = load_inputs(
        args.snapshot,
        args.evidence_items,
        parser,
    )

    max_ages = {}

    for source, value in (
        ("pod_inventory", args.max_age_pod_inventory),
        ("pod_status", args.max_age_pod_status),
        ("pod_logs", args.max_age_pod_logs),
        ("pod_events", args.max_age_pod_events),
    ):
        if value is not None:
            max_ages[source] = value

    policy = FreshnessPolicy(
        max_age_seconds_by_source=max_ages,
        expected_pod_uid=args.pod_uid,
    )

    result = evaluate_snapshot(
        snapshot=snapshot,
        scenario=args.scenario,
        evidence_items=evidence_items,
        freshness_policy=policy,
    )

    print(
        json.dumps(
            result.to_dict(),
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
