#!/usr/bin/env python3
"""Correct six verified Kubernetes source paths in OpsPilot benchmark JSONL files.

Default behavior is a dry run. Use --apply to write changes. The script creates
backups and never changes provisional relevance grades or question splits.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BENCHMARK_FILE = ROOT / "docs" / "research" / "rag-benchmark" / "benchmark_master_50.jsonl"
QRELS_FILE = ROOT / "docs" / "research" / "rag-benchmark" / "provisional_qrels_source_candidates.jsonl"

# question_id: old source path -> (verified replacement, expected anchors, review note)
FIXES: dict[str, tuple[str, str, list[str], str]] = {
    "OPS-RAG-029": (
        "content/en/docs/tasks/configure-pod-container/assign-pod-node.md",
        "content/en/docs/concepts/scheduling-eviction/assign-pod-node.md",
        ["nodeSelector", "Node affinity"],
        "Corrected to the v1.36 concepts document; raw file and manifest entry were verified.",
    ),
    "OPS-RAG-030": (
        "content/en/docs/tasks/configure-pod-container/assign-pod-node.md",
        "content/en/docs/concepts/scheduling-eviction/taint-and-toleration.md",
        ["Taints and Tolerations", "NoSchedule", "PreferNoSchedule", "NoExecute"],
        "Replaced the incorrect assign-pod-node path with the v1.37 dedicated taints-and-tolerations document; raw file and manifest entry were verified.",
    ),
    "OPS-RAG-044": (
        "content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md",
        "content/en/docs/concepts/workloads/pods/probes.md",
        ["Liveness probe", "Readiness probe", "failureThreshold"],
        "Replaced the absent v1.37 concepts path with the verified v1.37 Pod probes concepts document.",
    ),
    "OPS-RAG-046": (
        "content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md",
        "content/en/docs/concepts/workloads/pods/probes.md",
        ["initialDelaySeconds", "periodSeconds", "timeoutSeconds", "failureThreshold"],
        "Replaced the absent v1.37 concepts path with the verified v1.37 Pod probes concepts document; it defines all four requested timing/threshold fields.",
    ),
    "OPS-RAG-048": (
        "content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md",
        "content/en/docs/concepts/workloads/pods/probes.md",
        ["httpGet", "path", "port", "HTTP probes"],
        "Replaced the absent v1.37 concepts path with the verified v1.37 Pod probes concepts document. HOLDOUT: source correction only; do not use for tuning.",
    ),
    "OPS-RAG-050": (
        "content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md",
        "content/en/docs/concepts/workloads/pods/probes.md",
        ["Liveness probe", "Readiness probe", "failureThreshold"],
        "Replaced the absent v1.37 concepts path with the verified v1.37 Pod probes concepts document. HOLDOUT: source correction only; do not use for tuning.",
    ),
}

VERIFIED_STATUS = "verified_in_raw_corpus_and_manifest"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Required file not found: {path}")
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {path}, line {line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"Expected a JSON object in {path}, line {line_number}")
            rows.append(value)
    return rows


def update_candidate(candidate: dict[str, Any], new_path: str, anchors: list[str], note: str) -> bool:
    """Update a candidate's path and review metadata without changing its grade."""
    changed = False
    if candidate.get("source_path") != new_path:
        candidate["source_path"] = new_path
        changed = True
    if "expected_section_anchors" in candidate and candidate["expected_section_anchors"] != anchors:
        candidate["expected_section_anchors"] = anchors
        changed = True
    if "path_status" in candidate and candidate["path_status"] != VERIFIED_STATUS:
        candidate["path_status"] = VERIFIED_STATUS
        changed = True
    if "source_path_status" in candidate and candidate["source_path_status"] != VERIFIED_STATUS:
        candidate["source_path_status"] = VERIFIED_STATUS
        changed = True
    if "annotation_note" in candidate and candidate["annotation_note"] != note:
        candidate["annotation_note"] = note
        changed = True
    return changed


def process_file(path: Path, kind: str) -> tuple[list[dict[str, Any]], dict[str, int], bool]:
    rows = read_jsonl(path)
    counts: dict[str, int] = {qid: 0 for qid in FIXES}
    any_changed = False

    for row in rows:
        qid = row.get("question_id")
        if qid not in FIXES:
            continue
        old_path, new_path, anchors, note = FIXES[qid]

        if kind == "benchmark":
            candidates = row.get("candidate_source_passages")
            if not isinstance(candidates, list):
                continue
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                current_path = candidate.get("source_path")
                if current_path in (old_path, new_path):
                    counts[qid] += 1
                    # The candidate may already have the new path; still refresh
                    # its anchors and path-verification note if needed.
                    if update_candidate(candidate, new_path, anchors, note):
                        any_changed = True
        else:
            current_path = row.get("source_path")
            if current_path in (old_path, new_path):
                counts[qid] += 1
                if update_candidate(row, new_path, anchors, note):
                    any_changed = True

    missing = [qid for qid, count in counts.items() if count == 0]
    if missing:
        raise ValueError(
            f"{path.name}: did not find the expected old or corrected source candidate for: "
            + ", ".join(missing)
            + ". No files have been written. Check the JSONL structure before proceeding."
        )
    return rows, counts, any_changed


def write_backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(f"{path.name}.bak_{stamp}")
    # Avoid overwriting a backup if two runs happen in the same second.
    suffix = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak_{stamp}_{suffix}")
        suffix += 1
    backup.write_bytes(path.read_bytes())
    return backup


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write corrections; otherwise perform a dry run")
    parser.add_argument("--root", type=Path, default=ROOT, help="OpsPilot project root (default: inferred from script location)")
    args = parser.parse_args()

    benchmark_file = args.root / "docs" / "research" / "rag-benchmark" / "benchmark_master_50.jsonl"
    qrels_file = args.root / "docs" / "research" / "rag-benchmark" / "provisional_qrels_source_candidates.jsonl"

    try:
        benchmark_rows, benchmark_counts, benchmark_changed = process_file(benchmark_file, "benchmark")
        qrels_rows, qrels_counts, qrels_changed = process_file(qrels_file, "qrels")
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print("Source-path correction review")
    print("-----------------------------")
    for qid in FIXES:
        print(f"{qid}: benchmark candidates={benchmark_counts[qid]}, qrels candidates={qrels_counts[qid]}")
    print("Relevance grades and benchmark splits will NOT be changed.")
    print("OPS-RAG-048 and OPS-RAG-050 remain holdout questions; this only corrects source metadata.")

    if not args.apply:
        print("\nDRY RUN ONLY: no files changed.")
        print("Review the counts, then rerun with --apply to write the corrections.")
        return 0

    backups = [write_backup(benchmark_file), write_backup(qrels_file)]
    write_jsonl(benchmark_file, benchmark_rows)
    write_jsonl(qrels_file, qrels_rows)
    print("\nCorrections written successfully.")
    print("Backups:")
    for backup in backups:
        print(f"  {backup}")
    print("Next: rerun scripts\\validate_benchmark_sources_v2.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
