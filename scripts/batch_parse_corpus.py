"""Batch-parse the Kubernetes documentation corpus using Parser V2.

This runner deliberately reuses scripts.parse_corpus. It does not duplicate or
change the Markdown parsing logic. It adds corpus-wide processing, integrity
checks, a JSON quality report, and a deterministic manual-review sample.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.parse_corpus import build_parsed_document, load_manifest  # noqa: E402

DEFAULT_MANIFEST = PROJECT_ROOT / "docs" / "corpus" / "manifest.full.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "docs" / "corpus" / "parsed"
DEFAULT_REPORT = PROJECT_ROOT / "docs" / "corpus" / "parsing-evaluation-report.json"
METADATA_FIELDS = (
    "document_id",
    "kubernetes_version",
    "local_path",
    "source_url",
    "source_path",
    "sha256",
    "git_blob_sha",
    "source_repository",
    "source_ref",
)


def sha256_file(path: Path) -> str:
    """Calculate the SHA-256 digest of a file without loading it all into RAM."""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_local_path(local_path: str, project_root: Path) -> Path:
    """Resolve a manifest path safely inside the project directory."""
    normalized = local_path.replace("\\", "/")
    relative = Path(normalized)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Unsafe manifest local_path: {local_path}")

    root = project_root.resolve()
    resolved = (root / relative).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Manifest path escapes project root: {local_path}") from exc
    return resolved


def output_path_for(local_path: str, output_root: Path) -> Path:
    """Map raw/kubernetes/<version>/.../*.md to parsed/kubernetes/<version>/.../*.json."""
    parts = PurePosixPath(local_path.replace("\\", "/")).parts
    try:
        kubernetes_index = parts.index("kubernetes")
    except ValueError as exc:
        raise ValueError(
            "Expected local_path to contain 'kubernetes/<version>/...': "
            f"{local_path}"
        ) from exc

    relative_parts = parts[kubernetes_index:]
    if len(relative_parts) < 3 or not relative_parts[-1].lower().endswith(".md"):
        raise ValueError(f"Expected a Kubernetes Markdown path: {local_path}")

    relative_output = Path(*relative_parts).with_suffix(".json")
    return output_root / relative_output


def validate_parsed_document(
    parsed_document: dict[str, Any], metadata: dict[str, Any]
) -> list[str]:
    """Return structural or metadata errors found in a parsed document."""
    errors: list[str] = []

    for field in METADATA_FIELDS:
        expected = metadata.get(field)
        if expected is not None and parsed_document.get(field) != expected:
            errors.append(
                f"metadata mismatch for {field}: expected {expected!r}, "
                f"got {parsed_document.get(field)!r}"
            )

    content = parsed_document.get("content")
    if not isinstance(content, dict):
        return errors + ["content must be a JSON object"]

    headings = content.get("headings")
    blocks = content.get("blocks")
    if not isinstance(headings, list):
        errors.append("content.headings must be a list")
    if not isinstance(blocks, list):
        errors.append("content.blocks must be a list")

    if isinstance(headings, list):
        for index, heading in enumerate(headings):
            if not isinstance(heading, dict):
                errors.append(f"heading {index} must be an object")
                continue
            if not isinstance(heading.get("text"), str):
                errors.append(f"heading {index} is missing string text")
            if not isinstance(heading.get("level"), int):
                errors.append(f"heading {index} is missing integer level")
            if "start_line" in heading and "end_line" in heading:
                start, end = heading["start_line"], heading["end_line"]
                if not isinstance(start, int) or not isinstance(end, int) or start < 1 or end < start:
                    errors.append(f"heading {index} has invalid source line range")

    if isinstance(blocks, list):
        for index, block in enumerate(blocks):
            if not isinstance(block, dict):
                errors.append(f"block {index} must be an object")
                continue
            if not isinstance(block.get("type"), str):
                errors.append(f"block {index} is missing string type")
            if not isinstance(block.get("text"), str):
                errors.append(f"block {index} is missing string text")
            if not isinstance(block.get("heading_path"), list):
                errors.append(f"block {index} is missing heading_path list")
            if "start_line" in block and "end_line" in block:
                start, end = block["start_line"], block["end_line"]
                if not isinstance(start, int) or not isinstance(end, int) or start < 1 or end < start:
                    errors.append(f"block {index} has invalid source line range")

    return errors


def _category_for_sample(local_path: str) -> str:
    parts = PurePosixPath(local_path.replace("\\", "/")).parts
    for index, part in enumerate(parts[:-1]):
        if part.startswith("v1.") and index + 1 < len(parts) - 1:
            return parts[index + 1]
    return "other"


def select_manual_review_sample(
    successful_documents: list[dict[str, Any]], per_version: int = 15
) -> list[dict[str, Any]]:
    """Select a stable, roughly stratified sample, up to N documents per version."""
    by_version_and_category: dict[str, dict[str, deque[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(deque)
    )

    for item in sorted(successful_documents, key=lambda row: str(row.get("document_id", ""))):
        version = str(item.get("kubernetes_version", "unknown"))
        category = _category_for_sample(str(item.get("local_path", "")))
        by_version_and_category[version][category].append(item)

    selected: list[dict[str, Any]] = []
    for version in sorted(by_version_and_category):
        categories = by_version_and_category[version]
        category_names = sorted(categories)
        count_for_version = 0
        while count_for_version < per_version:
            added_in_round = False
            for category in category_names:
                if categories[category] and count_for_version < per_version:
                    item = categories[category].popleft()
                    selected.append(
                        {
                            "document_id": item.get("document_id"),
                            "kubernetes_version": version,
                            "category": category,
                            "source_group": item.get("source_group"),
                            "priority": item.get("priority"),
                            "raw_path": item.get("raw_path"),
                            "parsed_path": item.get("parsed_path"),
                            "review_checks": [
                                "Compare all visible headings and heading levels.",
                                "Check heading_path on representative paragraphs and list items.",
                                "Compare tables, lists, code blocks, HTML, and Hugo shortcode content.",
                                "Check that important wording and technical values are preserved.",
                                "Verify source line numbers against the original Markdown.",
                                "Confirm Kubernetes version and source metadata match the manifest.",
                            ],
                        }
                    )
                    count_for_version += 1
                    added_in_round = True
            if not added_in_round:
                break

    return selected


def run_batch(
    manifest_path: Path,
    output_root: Path,
    report_path: Path,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    """Parse all manifest documents and save a corpus-level evaluation report."""
    project_root = project_root.resolve()
    output_root = output_root.resolve()
    manifest_documents = load_manifest(manifest_path)

    failures: list[dict[str, str]] = []
    successful_documents: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_outputs: set[Path] = set()
    counts = {
        "source_hash_verified": 0,
        "metadata_verified": 0,
        "json_verified": 0,
        "structure_verified": 0,
        "empty_content_documents": 0,
    }

    total = len(manifest_documents)
    for index, metadata in enumerate(manifest_documents, start=1):
        document_id = str(metadata.get("document_id") or f"manifest-entry-{index}")
        stage = "manifest validation"
        output_path: Path | None = None
        try:
            if not metadata.get("document_id"):
                raise ValueError("Manifest entry is missing document_id")
            if document_id in seen_ids:
                raise ValueError(f"Duplicate document_id in manifest: {document_id}")
            seen_ids.add(document_id)

            local_path = metadata.get("local_path")
            if not isinstance(local_path, str) or not local_path.strip():
                raise ValueError("Manifest entry is missing local_path")

            stage = "source file and SHA-256 verification"
            input_path = resolve_local_path(local_path, project_root)
            if not input_path.is_file():
                raise FileNotFoundError(f"Source Markdown file not found: {input_path}")

            expected_hash = metadata.get("sha256")
            if isinstance(expected_hash, str) and expected_hash:
                actual_hash = sha256_file(input_path)
                if actual_hash.casefold() != expected_hash.casefold():
                    raise ValueError(
                        f"SHA-256 mismatch: expected {expected_hash}, got {actual_hash}"
                    )
                counts["source_hash_verified"] += 1

            stage = "output path validation"
            output_path = output_path_for(local_path, output_root).resolve()
            try:
                output_path.relative_to(output_root)
            except ValueError as exc:
                raise ValueError(f"Output path escapes output root: {output_path}") from exc
            if output_path in seen_outputs:
                raise ValueError(f"Duplicate output path in manifest: {output_path}")
            seen_outputs.add(output_path)

            stage = "Markdown parsing"
            parsed_document = build_parsed_document(input_path, metadata)
            validation_errors = validate_parsed_document(parsed_document, metadata)
            if validation_errors:
                raise ValueError("; ".join(validation_errors[:10]))
            counts["metadata_verified"] += 1
            counts["structure_verified"] += 1

            content = parsed_document["content"]
            if not content["headings"] and not content["blocks"]:
                counts["empty_content_documents"] += 1

            stage = "JSON serialization and verification"
            output_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = output_path.with_suffix(output_path.suffix + ".tmp")
            try:
                with temporary_path.open("w", encoding="utf-8", newline="\n") as file:
                    json.dump(parsed_document, file, ensure_ascii=False, indent=2)
                    file.write("\n")
                with temporary_path.open("r", encoding="utf-8") as file:
                    reloaded = json.load(file)
                if reloaded.get("document_id") != document_id:
                    raise ValueError("Serialized JSON document_id does not match manifest")
                temporary_path.replace(output_path)
            finally:
                if temporary_path.exists():
                    temporary_path.unlink()
            counts["json_verified"] += 1

            successful_documents.append(
                {
                    "document_id": document_id,
                    "kubernetes_version": metadata.get("kubernetes_version", "unknown"),
                    "local_path": local_path,
                    "source_group": metadata.get("source_group"),
                    "priority": metadata.get("priority"),
                    "raw_path": str(input_path),
                    "parsed_path": str(output_path),
                    "heading_count": len(content["headings"]),
                    "block_count": len(content["blocks"]),
                }
            )
        except Exception as exc:  # Continue so one bad source does not stop the corpus.
            failures.append(
                {
                    "document_id": document_id,
                    "stage": stage,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )

        if index % 25 == 0 or index == total:
            print(f"Progress: {index}/{total} | Success: {len(successful_documents)} | Failed: {len(failures)}", flush=True)

    manual_sample = select_manual_review_sample(successful_documents, per_version=15)
    report: dict[str, Any] = {
        "report_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "manifest_path": str(manifest_path.resolve()),
        "output_root": str(output_root),
        "summary": {
            "total_manifest_documents": total,
            "successful": len(successful_documents),
            "failed": len(failures),
            "source_hash_verified": counts["source_hash_verified"],
            "metadata_verified": counts["metadata_verified"],
            "json_verified": counts["json_verified"],
            "structure_verified": counts["structure_verified"],
            "empty_content_documents": counts["empty_content_documents"],
            "manual_review_sample_size": len(manual_sample),
            "manual_review_sample_by_version": {
                version: sum(1 for item in manual_sample if item["kubernetes_version"] == version)
                for version in sorted({str(item["kubernetes_version"]) for item in manual_sample})
            },
        },
        "manual_review_sample": manual_sample,
        "successful_documents": successful_documents,
        "failures": failures,
        "limitations": [
            "Automated checks verify file integrity, JSON validity, metadata, and basic structure.",
            "They do not prove semantic equivalence between Markdown and parsed JSON.",
            "The manual review sample must be inspected before declaring parsing quality accepted.",
            "Source SHA-256 verification proves the raw input matches the manifest; it does not prove parser correctness.",
        ],
    }

    report_path = report_path.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return report


def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(
        description="Batch-parse Kubernetes Markdown files using the existing Parser V2."
    )
    argument_parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    argument_parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    argument_parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = argument_parser.parse_args(argv)

    try:
        report = run_batch(
            manifest_path=args.manifest,
            output_root=args.output_root,
            report_path=args.report,
            project_root=PROJECT_ROOT,
        )
    except Exception as exc:
        print(f"FATAL ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    summary = report["summary"]
    print("\nBatch parsing completed.")
    print(f"Total documents: {summary['total_manifest_documents']}")
    print(f"Successful: {summary['successful']}")
    print(f"Failed: {summary['failed']}")
    print(f"SHA-256 verified: {summary['source_hash_verified']}")
    print(f"Metadata verified: {summary['metadata_verified']}")
    print(f"JSON verified: {summary['json_verified']}")
    print(f"Structure verified: {summary['structure_verified']}")
    print(f"Manual review sample: {summary['manual_review_sample_size']}")
    print(f"Report: {args.report.resolve()}")

    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
