"""Collect live Kubernetes evidence through MCP, adapt it and run EQG."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
from pathlib import Path
from uuid import uuid4

from .engine import evaluate_snapshot
from .evidence_adapter import (
    build_evidence_bundle,
    validate_evidence_bundle,
)
from .freshness import FreshnessPolicy
from .mcp_collector import collect_from_mcp
from .scenario import load_scenario


def non_negative_int(value: str) -> int:
    """Argparse type for an integer greater than or equal to zero."""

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


def positive_int(value: str) -> int:
    """Argparse type for a positive integer."""

    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Value must be an integer."
        ) from exc

    if number < 1:
        raise argparse.ArgumentTypeError(
            "Value must be greater than zero."
        )

    return number


def non_negative_float(value: str) -> float:
    """Argparse type for a finite non-negative float."""

    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Value must be a number."
        ) from exc

    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError(
            "Value must be a finite number greater than or equal to zero."
        )

    return number


def positive_float(value: str) -> float:
    """Argparse type for a finite positive float."""

    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Value must be a number."
        ) from exc

    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(
            "Value must be a finite number greater than zero."
        )

    return number


def incident_directory_name(value: str) -> str:
    """Reject path separators and unsafe incident directory names."""

    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value):
        raise argparse.ArgumentTypeError(
            "Incident ID can contain only letters, numbers, dot, "
            "underscore and hyphen."
        )

    if value in {".", ".."}:
        raise argparse.ArgumentTypeError(
            "Incident ID cannot be '.' or '..'."
        )

    return value


def write_json(path: Path, data: object) -> None:
    """Write JSON with stable, readable formatting."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(path.name + ".tmp")

    temporary_path.write_text(
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )

    temporary_path.replace(path)


async def run_collection(args: argparse.Namespace) -> int:
    """Run the complete MCP -> adapter -> schema -> EQG workflow."""

    incident_id = args.incident_id or f"INC-{uuid4().hex}"

    # Load and validate the scenario before connecting to MCP. The same
    # validated contract guides collection and the final EQG evaluation.
    scenario_data = load_scenario(args.scenario)

    # 1. Collect from the live MCP server using scenario-aware polling.
    collection = await collect_from_mcp(
        pod_name=args.pod_name,
        mcp_url=args.mcp_url,
        expected_namespace=args.namespace,
        sample_interval_seconds=args.sample_interval_seconds,
        since_seconds=args.since_seconds,
        event_limit=args.event_limit,
        scenario=scenario_data,
        max_status_samples=args.max_status_samples,
        max_collection_duration_seconds=args.collection_timeout_seconds,
        per_call_timeout_seconds=args.per_call_timeout_seconds,
        finalization_reserve_seconds=args.finalization_reserve_seconds,
    )

    # 2. Convert MCP responses into the two evidence contracts.
    snapshot, evidence_items = build_evidence_bundle(
        target_pod_name=args.pod_name,
        incident_id=incident_id,
        pod_inventory=collection.pod_inventory,
        pod_status_samples=collection.pod_status_samples,
        pod_logs=collection.pod_logs,
        recent_events=collection.recent_events,
        tool_errors=collection.tool_errors,
        expected_namespace=args.namespace,
        expected_status_samples=collection.expected_status_samples,
        collection_attempts=collection.attempt_history,
    )

    # 3. Validate the snapshot and every EvidenceItem.
    validate_evidence_bundle(
        snapshot,
        evidence_items,
        schema_dir=args.schema_dir,
    )

    # 4. Configure freshness for every canonical source type.
    policy = FreshnessPolicy(
        max_age_seconds_by_source={
            "pod_inventory": args.max_age_pod_inventory,
            "pod_status": args.max_age_pod_status,
            "pod_logs": args.max_age_pod_logs,
            "pod_events": args.max_age_pod_events,
        },
        expected_pod_uid=collection.target_pod["uid"],
    )

    # 5. Run the existing deterministic EQG engine.
    report = evaluate_snapshot(
        snapshot=snapshot,
        scenario=scenario_data,
        evidence_items=evidence_items,
        freshness_policy=policy,
        attempt_history=collection.attempt_history,
    )
    report_dict = report.to_dict()

    # 6. Save exact evidence, EQG results and an audit trail for collection.
    output_directory = Path(args.output_dir) / incident_id
    output_directory.mkdir(parents=True, exist_ok=True)

    snapshot_path = output_directory / "evidence-snapshot.json"
    items_path = output_directory / "evidence-items.json"
    report_path = output_directory / "eqg-report.json"
    metadata_path = output_directory / "collection-metadata.json"

    collection_metadata = {
        "scenario_id": scenario_data["scenario_id"],
        "target_pod_name": collection.target_pod["name"],
        "namespace": collection.target_pod["namespace"],
        "pod_uid": collection.target_pod["uid"],
        "collection_started_at": collection.collection_started_at,
        "collection_finished_at": collection.collection_finished_at,
        "collection_duration_seconds": collection.collection_duration_seconds,
        "status_collection_duration_seconds": (
            collection.status_collection_duration_seconds
        ),
        "finalization_duration_seconds": (
            collection.finalization_duration_seconds
        ),
        "finalization_reserve_seconds": (
            collection.finalization_reserve_seconds
        ),
        "collection_stop_reason": collection.collection_stop_reason,
        "critical_observations_satisfied": (
            collection.critical_observations_satisfied
        ),
        "missing_critical_observations": (
            collection.missing_critical_observations
        ),
        "status_samples_collected": len(collection.pod_status_samples),
        "log_responses_collected": len(collection.pod_logs),
        "attempt_history": collection.attempt_history,
        "tool_errors": collection.tool_errors,
    }

    write_json(snapshot_path, snapshot)
    write_json(items_path, evidence_items)
    write_json(report_path, report_dict)
    write_json(metadata_path, collection_metadata)

    # 7. Print a useful collection summary.
    print("\n=== OpsPilot Live Evidence Collection ===")
    print(f"Incident ID:          {incident_id}")
    print(f"Scenario:             {report_dict.get('scenario_id')}")
    print(f"Namespace:            {args.namespace}")
    print(f"Pod:                  {collection.target_pod['name']}")
    print(f"Pod UID:              {collection.target_pod['uid']}")
    print(f"Status samples:       {len(collection.pod_status_samples)}")
    print(f"Log responses:        {len(collection.pod_logs)}")
    print(
        "Event count:          "
        f"{len(collection.recent_events.get('events', [])) if collection.recent_events else 0}"
    )
    print(f"EvidenceItems:        {len(evidence_items)}")
    print(f"Collection duration:  {collection.collection_duration_seconds:.2f}s")
    print(
        "Status phase:         "
        f"{collection.status_collection_duration_seconds:.2f}s"
    )
    print(
        "Finalization phase:   "
        f"{collection.finalization_duration_seconds:.2f}s"
    )
    print(
        "Finalization reserve: "
        f"{collection.finalization_reserve_seconds:.2f}s"
    )
    print(f"Collection stop:      {collection.collection_stop_reason}")
    print(
        "Critical requirements: "
        f"{collection.critical_observations_satisfied}"
    )

    if collection.missing_critical_observations:
        print(
            "Missing critical:     "
            + ", ".join(collection.missing_critical_observations)
        )

    print("\nSource manifest:")
    for entry in snapshot["source_manifest"]:
        print(
            f"  {entry['tool_name']}: "
            f"{entry['status']} "
            f"({len(entry['evidence_ids'])} EvidenceItems)"
        )

    if collection.tool_errors:
        print("\nCollection warnings/errors:")
        for tool_name, messages in collection.tool_errors.items():
            for message in messages:
                print(f"  {tool_name}: {message}")

    print("\nSaved files:")
    print(f"  EvidenceSnapshot:     {snapshot_path}")
    print(f"  EvidenceItems:        {items_path}")
    print(f"  EQG report:           {report_path}")
    print(f"  Collection metadata:  {metadata_path}")

    print("\n=== EQG Decision ===")
    print(json.dumps(
        report_dict,
        indent=2,
        ensure_ascii=False,
    ))

    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the live collection command-line parser."""

    parser = argparse.ArgumentParser(
        description=(
            "Collect live Kubernetes evidence through OpsPilot MCP, "
            "build the evidence contracts and evaluate them with EQG."
        )
    )

    parser.add_argument(
        "--scenario",
        required=True,
        help="Path to the scenario YAML file.",
    )
    parser.add_argument(
        "--pod-name",
        required=True,
        help="Exact target Pod name in the configured namespace.",
    )
    parser.add_argument(
        "--namespace",
        default="opspilot-lab",
        help="Expected namespace. Default: opspilot-lab.",
    )
    parser.add_argument(
        "--incident-id",
        help="Incident ID. A new ID is generated when omitted.",
    )
    parser.add_argument(
        "--mcp-url",
        default="http://127.0.0.1:8001/mcp",
        help="MCP Streamable HTTP URL.",
    )
    parser.add_argument(
        "--output-dir",
        default="artifacts/collections",
        help="Directory where evidence and EQG report are saved.",
    )
    parser.add_argument(
        "--schema-dir",
        default=str(
            Path(__file__).resolve().parents[1]
            / "contracts"
            / "v1"
        ),
        help="Directory containing the two JSON schemas.",
    )

    parser.add_argument(
        "--max-status-samples",
        "--status-samples",
        dest="max_status_samples",
        type=positive_int,
        default=120,
        help=(
            "Maximum number of status observations in scenario-aware mode. "
            "--status-samples is retained as a compatibility alias. "
            "Default: 120."
        ),
    )
    parser.add_argument(
        "--sample-interval-seconds",
        type=non_negative_float,
        default=1.0,
        help="Delay between status observations. Default: 1 second.",
    )
    parser.add_argument(
        "--collection-timeout-seconds",
        type=positive_float,
        default=180.0,
        help="Overall collection time budget. Default: 180 seconds.",
    )
    parser.add_argument(
        "--per-call-timeout-seconds",
        type=positive_float,
        default=15.0,
        help="Maximum duration of one MCP tool call. Default: 15 seconds.",
    )
    parser.add_argument(
        "--finalization-reserve-seconds",
        type=positive_float,
        default=60.0,
        help=(
            "Time reserved for the final Event and log collection phase. "
            "Default: 60 seconds. The effective reserve is capped at half "
            "of the overall collection budget."
        ),
    )
    parser.add_argument(
        "--since-seconds",
        type=positive_int,
        default=86400,
        help="Event look-back window. Default: 86400 seconds.",
    )
    parser.add_argument(
        "--event-limit",
        type=positive_int,
        default=100,
        help="Maximum number of returned Events. Maximum: 500.",
    )

    parser.add_argument(
        "--max-age-pod-inventory",
        type=non_negative_int,
        default=300,
    )
    parser.add_argument(
        "--max-age-pod-status",
        type=non_negative_int,
        default=180,
    )
    parser.add_argument(
        "--max-age-pod-logs",
        type=non_negative_int,
        default=900,
    )
    parser.add_argument(
        "--max-age-pod-events",
        type=non_negative_int,
        default=600,
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        args.incident_id = (
            incident_directory_name(args.incident_id)
            if args.incident_id
            else None
        )

        if args.event_limit > 500:
            parser.error("--event-limit cannot exceed 500.")

        return asyncio.run(run_collection(args))

    except KeyboardInterrupt:
        print(
            "\nCollection interrupted by the user.",
            file=sys.stderr,
        )
        return 130

    except Exception as exc:
        print(
            f"\nOpsPilot collection failed: {exc}",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
