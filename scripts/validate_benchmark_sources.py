"""Validate provisional OpsPilot RAG benchmark source candidates locally.

This script checks candidate documentation paths against manifest.full.json,
then checks that the corresponding parsed JSON exists and that expected section
anchors can be found in its heading metadata. It does NOT finalize qrels or
replace human passage-level relevance judgments.

Run from the OpsPilot repository root:
    python scripts/validate_rag_benchmark_sources.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def normalize_path(value: str) -> str:
    return value.replace("\\", "/").lstrip("./").casefold()


def normalize_heading(value: str) -> str:
    value = re.sub(r"\s+\{#[^{}]+\}\s*$", "", value.strip())
    value = re.sub(r"\s+", " ", value)
    return value.casefold()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def parsed_path_from_local(local_path: str, parsed_root: Path) -> Path:
    normalized = local_path.replace("\\", "/")
    marker = "docs/corpus/raw/kubernetes/"
    if marker in normalized:
        relative = normalized.split(marker, 1)[1]
    else:
        # Fallback for manifests that store a path relative to the raw root.
        relative = normalized
        for prefix in ("docs/corpus/parsed/kubernetes/", "docs/corpus/raw/"):
            if relative.startswith(prefix):
                relative = relative[len(prefix):]
                break
    return parsed_root / Path(relative).with_suffix(".json")


def find_anchor_matches(
    parsed_document: dict[str, Any], anchors: list[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    headings = parsed_document.get("content", {}).get("headings", [])
    blocks = parsed_document.get("content", {}).get("blocks", [])
    if not isinstance(headings, list):
        headings = []
    if not isinstance(blocks, list):
        blocks = []

    matches: list[dict[str, Any]] = []
    missing: list[str] = []
    for anchor in anchors:
        needle = normalize_heading(str(anchor))
        heading_hits = []
        for heading in headings:
            if not isinstance(heading, dict):
                continue
            heading_text = normalize_heading(str(heading.get("text", "")))
            heading_path = [normalize_heading(str(x)) for x in heading.get("heading_path", [])]
            if needle and (needle == heading_text or needle in heading_text or any(needle == x or needle in x for x in heading_path)):
                heading_hits.append(heading)

        if not heading_hits:
            missing.append(str(anchor))
            continue

        for heading in heading_hits:
            path_parts = [str(x) for x in heading.get("heading_path", [])]
            related_blocks = []
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                block_path = [normalize_heading(str(x)) for x in block.get("heading_path", [])]
                if any(normalize_heading(part) in block_path for part in path_parts):
                    start_line = block.get("start_line")
                    end_line = block.get("end_line")
                    if isinstance(start_line, int) and isinstance(end_line, int):
                        related_blocks.append((start_line, end_line))
            matches.append({
                "requested_anchor": str(anchor),
                "matched_heading": heading.get("text"),
                "heading_path": path_parts,
                "heading_start_line": heading.get("start_line"),
                "content_start_line": min((x[0] for x in related_blocks), default=None),
                "content_end_line": max((x[1] for x in related_blocks), default=None),
            })
    return matches, missing


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("docs/corpus/manifest.full.json"))
    parser.add_argument("--qrels", type=Path, default=Path("docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl"))
    parser.add_argument("--parsed-root", type=Path, default=Path("docs/corpus/parsed/kubernetes"))
    parser.add_argument("--output", type=Path, default=Path("docs/research/rag-benchmark/source-validation-report.json"))
    args = parser.parse_args()

    if not args.manifest.is_file():
        print(f"ERROR: manifest not found: {args.manifest}", file=sys.stderr)
        return 1
    if not args.qrels.is_file():
        print(f"ERROR: provisional qrels not found: {args.qrels}", file=sys.stderr)
        return 1

    manifest = load_json(args.manifest)
    documents = manifest.get("documents")
    if not isinstance(documents, list):
        print("ERROR: manifest must contain a documents list", file=sys.stderr)
        return 1

    manifest_index: dict[tuple[str, str], dict[str, Any]] = {}
    for item in documents:
        if not isinstance(item, dict):
            continue
        source_path = item.get("source_path")
        version = str(item.get("kubernetes_version", ""))
        if isinstance(source_path, str) and version:
            manifest_index[(version, normalize_path(source_path))] = item

    candidates = []
    with args.qrels.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid qrels JSONL line {line_number}: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"Qrels line {line_number} must be a JSON object")
            candidates.append(item)

    results = []
    status_counts: Counter[str] = Counter()
    for candidate in candidates:
        version = str(candidate.get("kubernetes_version", ""))
        source_path = str(candidate.get("source_path", ""))
        key = (version, normalize_path(source_path))
        manifest_item = manifest_index.get(key)

        result: dict[str, Any] = {
            "question_id": candidate.get("question_id"),
            "split": candidate.get("split"),
            "kubernetes_version": version,
            "source_path": source_path,
            "candidate_relevance_grade": candidate.get("candidate_relevance_grade"),
            "expected_section_anchors": candidate.get("expected_section_anchors", []),
            "candidate_document_id": candidate.get("candidate_document_id"),
        }

        if manifest_item is None:
            result["validation_status"] = "missing_in_manifest"
            result["parsed_json_path"] = None
            result["matched_anchors"] = []
            result["missing_anchors"] = candidate.get("expected_section_anchors", [])
        else:
            local_path = manifest_item.get("local_path")
            result["manifest_document_id"] = manifest_item.get("document_id")
            result["local_path"] = local_path
            raw_exists = bool(local_path and Path(str(local_path)).is_file())
            result["raw_file_exists"] = raw_exists
            if not isinstance(local_path, str):
                parsed_path = None
            else:
                parsed_path = parsed_path_from_local(local_path, args.parsed_root)
            result["parsed_json_path"] = str(parsed_path) if parsed_path else None

            if parsed_path is None or not parsed_path.is_file():
                result["validation_status"] = "parsed_json_missing"
                result["matched_anchors"] = []
                result["missing_anchors"] = candidate.get("expected_section_anchors", [])
            else:
                parsed_document = load_json(parsed_path)
                matched, missing = find_anchor_matches(
                    parsed_document,
                    candidate.get("expected_section_anchors", []) or [],
                )
                result["matched_anchors"] = matched
                result["missing_anchors"] = missing
                if missing:
                    result["validation_status"] = "path_found_some_anchors_missing"
                else:
                    result["validation_status"] = "path_and_all_anchors_found"

        status_counts[result["validation_status"]] += 1
        results.append(result)

    report = {
        "report_version": 1,
        "benchmark_id": "OpsPilot-RAG-50-v0.1",
        "manifest_path": str(args.manifest),
        "provisional_qrels_path": str(args.qrels),
        "parsed_root": str(args.parsed_root),
        "candidate_rows": len(candidates),
        "unique_source_version_pairs": len({(str(x.get('kubernetes_version')), normalize_path(str(x.get('source_path', '')))) for x in candidates}),
        "validation_status_counts": dict(sorted(status_counts.items())),
        "final_qrels_ready": False,
        "warning": "This is automated path/heading validation only. A human must verify exact passage relevance, line ranges, and grades before freezing gold qrels.",
        "results": results,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("RAG benchmark source validation completed.")
    print("Candidate rows:", len(candidates))
    print("Validation statuses:", dict(status_counts))
    print("Final passage qrels ready: NO (human relevance annotation still required)")
    print("Report:", args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
