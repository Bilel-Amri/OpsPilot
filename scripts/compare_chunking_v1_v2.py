"""Compare OpsPilot Chunking V1 and V2 with the real BGE tokenizer.

This script is read-only with respect to the chunk corpora. It:
- Independently recounts tokens with BAAI/bge-small-en-v1.5.
- Includes special tokens and disables truncation.
- Reports distributions overall, by version, and by chunk type.
- Checks IDs, content hashes, required metadata, and source ranges.
- Compares V1 and V2 counts, token statistics, and model-limit violations.
- Writes one JSON evaluation report.

It does NOT generate embeddings or modify either chunk corpus.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sentence_transformers import SentenceTransformer


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_V1_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks"
DEFAULT_V2_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks_v2"
DEFAULT_OUTPUT = (
    DEFAULT_V2_ROOT / "v1-v2-comparison-bge-small-en-v1.5.json"
)
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_VERSIONS = ("v1.36", "v1.37")
DEFAULT_BATCH_SIZE = 128

REQUIRED_FIELDS = (
    "document_id",
    "kubernetes_version",
    "source_path",
    "source_url",
    "chunk_id",
    "chunk_index",
    "chunk_type",
    "text",
    "content_sha256",
)


def percentile(values: list[int], percentage: float) -> int:
    """Calculate a nearest-rank percentile."""
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, math.ceil(percentage * len(ordered)) - 1)
    return ordered[index]


def summarize(values: list[int], target: int, model_limit: int) -> dict[str, Any]:
    """Return descriptive token-length statistics."""
    if not values:
        return {
            "count": 0,
            "minimum": 0,
            "maximum": 0,
            "mean": 0,
            "p50": 0,
            "p90": 0,
            "p95": 0,
            "p99": 0,
            "over_target": 0,
            "over_model_limit": 0,
        }
    return {
        "count": len(values),
        "minimum": min(values),
        "maximum": max(values),
        "mean": round(sum(values) / len(values), 2),
        "p50": percentile(values, 0.50),
        "p90": percentile(values, 0.90),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "over_target": sum(value > target for value in values),
        "over_model_limit": sum(value > model_limit for value in values),
    }


def is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


class CorpusAccumulator:
    """Collect token statistics and integrity checks for one corpus."""

    def __init__(self, name: str, target: int, model_limit: int) -> None:
        self.name = name
        self.target = target
        self.model_limit = model_limit
        self.lengths: list[int] = []
        self.by_version: dict[str, list[int]] = defaultdict(list)
        self.by_type: dict[str, list[int]] = defaultdict(list)
        self.by_version_type: dict[str, dict[str, list[int]]] = defaultdict(
            lambda: defaultdict(list)
        )
        self.documents_by_version: dict[str, set[str]] = defaultdict(set)
        self.chunk_ids: set[str] = set()
        self.duplicate_chunk_ids = 0
        self.content_hashes: set[str] = set()
        self.duplicate_content_hashes = 0
        self.required_field_missing: Counter[str] = Counter()
        self.missing_start_line = 0
        self.missing_end_line = 0
        self.invalid_top_level_ranges = 0
        self.valid_top_level_ranges = 0
        self.source_ranges_present = 0
        self.source_range_entries = 0
        self.invalid_source_range_entries = 0
        self.version_path_mismatches = 0
        self.missing_source_ranges_for_v2_html = 0
        self.oversized: list[dict[str, Any]] = []
        self.total_chunks = 0
        self.files_by_version: dict[str, str] = {}

    def add_record_metadata(
        self,
        record: dict[str, Any],
        path_version: str,
    ) -> None:
        self.total_chunks += 1
        record_version = str(record.get("kubernetes_version", "unknown"))
        chunk_type = str(record.get("chunk_type", "unknown"))
        document_id = str(record.get("document_id", ""))
        chunk_id = str(record.get("chunk_id", ""))

        for field in REQUIRED_FIELDS:
            value = record.get(field)
            if value is None or value == "":
                self.required_field_missing[field] += 1

        if chunk_id:
            if chunk_id in self.chunk_ids:
                self.duplicate_chunk_ids += 1
            self.chunk_ids.add(chunk_id)

        content_hash = record.get("content_sha256")
        if isinstance(content_hash, str) and content_hash:
            if content_hash in self.content_hashes:
                self.duplicate_content_hashes += 1
            self.content_hashes.add(content_hash)

        if document_id:
            self.documents_by_version[path_version].add(document_id)

        if record_version != path_version.removeprefix("v"):
            self.version_path_mismatches += 1

        start_line = record.get("start_line")
        end_line = record.get("end_line")
        if start_line is None:
            self.missing_start_line += 1
        if end_line is None:
            self.missing_end_line += 1

        if start_line is not None or end_line is not None:
            if (
                is_positive_int(start_line)
                and is_positive_int(end_line)
                and end_line >= start_line
            ):
                self.valid_top_level_ranges += 1
            else:
                self.invalid_top_level_ranges += 1

        source_ranges = record.get("source_ranges")
        if isinstance(source_ranges, list):
            self.source_ranges_present += 1
            for source_range in source_ranges:
                self.source_range_entries += 1
                if not isinstance(source_range, dict):
                    self.invalid_source_range_entries += 1
                    continue
                range_start = source_range.get("start_line")
                range_end = source_range.get("end_line")
                if not (
                    is_positive_int(range_start)
                    and is_positive_int(range_end)
                    and range_end >= range_start
                ):
                    self.invalid_source_range_entries += 1
        elif self.name == "v2" and chunk_type == "html_table":
            self.missing_source_ranges_for_v2_html += 1

    def add_token_count(
        self,
        record: dict[str, Any],
        path_version: str,
        token_count: int,
    ) -> None:
        chunk_type = str(record.get("chunk_type", "unknown"))
        self.lengths.append(token_count)
        self.by_version[path_version].append(token_count)
        self.by_type[chunk_type].append(token_count)
        self.by_version_type[path_version][chunk_type].append(token_count)

        if token_count > self.model_limit:
            self.oversized.append(
                {
                    "chunk_id": record.get("chunk_id"),
                    "document_id": record.get("document_id"),
                    "kubernetes_version": path_version,
                    "chunk_type": chunk_type,
                    "actual_tokens": token_count,
                    "model_limit": self.model_limit,
                }
            )

    def to_report(self) -> dict[str, Any]:
        return {
            "total_chunks": self.total_chunks,
            "total_unique_documents": len(
                set().union(*self.documents_by_version.values())
                if self.documents_by_version
                else set()
            ),
            "documents_by_version": {
                version: len(documents)
                for version, documents in sorted(self.documents_by_version.items())
            },
            "files_by_version": dict(sorted(self.files_by_version.items())),
            "token_summary": summarize(
                self.lengths, self.target, self.model_limit
            ),
            "by_version": {
                version: summarize(values, self.target, self.model_limit)
                for version, values in sorted(self.by_version.items())
            },
            "by_chunk_type": {
                chunk_type: summarize(values, self.target, self.model_limit)
                for chunk_type, values in sorted(self.by_type.items())
            },
            "by_version_and_chunk_type": {
                version: {
                    chunk_type: summarize(values, self.target, self.model_limit)
                    for chunk_type, values in sorted(types.items())
                }
                for version, types in sorted(self.by_version_type.items())
            },
            "integrity_checks": {
                "duplicate_chunk_ids": self.duplicate_chunk_ids,
                "unique_chunk_ids": len(self.chunk_ids),
                "duplicate_content_hashes": self.duplicate_content_hashes,
                "unique_content_hashes": len(self.content_hashes),
                "missing_required_fields": dict(sorted(self.required_field_missing.items())),
                "missing_start_line": self.missing_start_line,
                "missing_end_line": self.missing_end_line,
                "valid_top_level_source_ranges": self.valid_top_level_ranges,
                "invalid_or_incomplete_top_level_source_ranges": self.invalid_top_level_ranges,
                "chunks_with_source_ranges": self.source_ranges_present,
                "source_range_entries": self.source_range_entries,
                "invalid_source_range_entries": self.invalid_source_range_entries,
                "version_path_mismatches": self.version_path_mismatches,
                "v2_html_chunks_missing_source_ranges": self.missing_source_ranges_for_v2_html,
            },
            "actual_oversized_count": len(self.oversized),
            "largest_oversized_chunks": sorted(
                self.oversized,
                key=lambda item: item["actual_tokens"],
                reverse=True,
            )[:25],
        }


def validate_json_record(
    raw_line: str,
    path: Path,
    line_number: int,
) -> dict[str, Any]:
    try:
        record = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Invalid JSON in {path}, line {line_number}: {exc}"
        ) from exc
    if not isinstance(record, dict):
        raise ValueError(
            f"Expected a JSON object in {path}, line {line_number}"
        )
    if not isinstance(record.get("text"), str):
        raise ValueError(
            f"Missing string text in {path}, line {line_number}; "
            f"chunk_id={record.get('chunk_id')}"
        )
    return record


def evaluate_corpus(
    name: str,
    root: Path,
    versions: tuple[str, ...],
    tokenizer: Any,
    target: int,
    model_limit: int,
    batch_size: int,
) -> CorpusAccumulator:
    accumulator = CorpusAccumulator(name, target, model_limit)

    for version in versions:
        path = root / "kubernetes" / version / "chunks.jsonl"
        if not path.is_file():
            raise FileNotFoundError(
                f"Missing {name} {version} chunk file: {path}"
            )
        accumulator.files_by_version[version] = str(path.resolve())
        print(f"\nEvaluating {name.upper()} {version}: {path}")

        batch: list[dict[str, Any]] = []
        batch_line_numbers: list[int] = []
        processed_for_version = 0

        def consume_batch() -> None:
            nonlocal batch, batch_line_numbers
            if not batch:
                return
            texts = [record["text"] for record in batch]
            encoded = tokenizer(
                texts,
                add_special_tokens=True,
                truncation=False,
                padding=False,
            )
            token_lists = encoded["input_ids"]
            if len(token_lists) != len(batch):
                raise RuntimeError(
                    f"Tokenizer returned {len(token_lists)} rows for "
                    f"{len(batch)} records in {path}"
                )
            for record, line_number, token_ids in zip(
                batch, batch_line_numbers, token_lists
            ):
                accumulator.add_record_metadata(
                    record, version
                )
                accumulator.add_token_count(record, version, len(token_ids))
            batch = []
            batch_line_numbers = []

        with path.open("r", encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue
                record = validate_json_record(line, path, line_number)
                batch.append(record)
                batch_line_numbers.append(line_number)
                processed_for_version += 1
                if len(batch) >= batch_size:
                    consume_batch()
                    if processed_for_version % 1024 < batch_size:
                        print(
                            f"  Tokenized {processed_for_version} {version} chunks"
                        )
            consume_batch()

        print(
            f"  Completed {name.upper()} {version}: "
            f"{processed_for_version} chunks"
        )

    return accumulator


def compare_summaries(
    v1_report: dict[str, Any],
    v2_report: dict[str, Any],
) -> dict[str, Any]:
    v1_stats = v1_report["token_summary"]
    v2_stats = v2_report["token_summary"]
    v1_count = v1_report["total_chunks"]
    v2_count = v2_report["total_chunks"]
    chunk_delta = v2_count - v1_count
    return {
        "chunk_count": {
            "v1": v1_count,
            "v2": v2_count,
            "absolute_delta_v2_minus_v1": chunk_delta,
            "percentage_change": round(
                (chunk_delta / v1_count) * 100, 2
            ) if v1_count else None,
        },
        "actual_token_statistics": {
            "mean_v1": v1_stats["mean"],
            "mean_v2": v2_stats["mean"],
            "p50_v1": v1_stats["p50"],
            "p50_v2": v2_stats["p50"],
            "p95_v1": v1_stats["p95"],
            "p95_v2": v2_stats["p95"],
            "p99_v1": v1_stats["p99"],
            "p99_v2": v2_stats["p99"],
            "maximum_v1": v1_stats["maximum"],
            "maximum_v2": v2_stats["maximum"],
        },
        "model_limit_violations": {
            "v1": v1_stats["over_model_limit"],
            "v2": v2_stats["over_model_limit"],
            "reduction": (
                v1_stats["over_model_limit"]
                - v2_stats["over_model_limit"]
            ),
        },
        "target_480_violations": {
            "v1": v1_stats["over_target"],
            "v2": v2_stats["over_target"],
        },
        "chunk_type_counts": {
            "v1": {
                key: value["count"]
                for key, value in v1_report["by_chunk_type"].items()
            },
            "v2": {
                key: value["count"]
                for key, value in v2_report["by_chunk_type"].items()
            },
            "interpretation_note": (
                "V1's 'table' type represents Markdown tables; HTML tables "
                "were generally embedded in text. V2 distinguishes 'html_table' "
                "and 'markdown_table', so raw type counts are not one-to-one."
            ),
        },
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Independently compare OpsPilot V1 and V2 chunk corpora using "
            "the selected embedding model's real tokenizer."
        )
    )
    parser.add_argument("--v1-root", type=Path, default=DEFAULT_V1_ROOT)
    parser.add_argument("--v2-root", type=Path, default=DEFAULT_V2_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--versions", nargs="+", default=list(DEFAULT_VERSIONS)
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--target-tokens", type=int, default=480)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.batch_size < 1:
        print("ERROR: --batch-size must be >= 1", file=sys.stderr)
        return 1
    if args.target_tokens < 1:
        print("ERROR: --target-tokens must be >= 1", file=sys.stderr)
        return 1

    for root_name, root in (("V1", args.v1_root), ("V2", args.v2_root)):
        if not root.is_dir():
            print(f"ERROR: {root_name} root does not exist: {root}", file=sys.stderr)
            return 1

    print(f"Loading tokenizer through SentenceTransformer: {args.model}")
    model = SentenceTransformer(args.model, device="cpu")
    tokenizer = model.tokenizer
    model_limit = int(model.max_seq_length)
    print("Model maximum sequence length:", model_limit)
    print("Special tokens included: True")
    print("Truncation during evaluation: Disabled")
    print("Target chunk tokens:", args.target_tokens)

    try:
        v1 = evaluate_corpus(
            "v1", args.v1_root, tuple(args.versions), tokenizer,
            args.target_tokens, model_limit, args.batch_size,
        )
        v2 = evaluate_corpus(
            "v2", args.v2_root, tuple(args.versions), tokenizer,
            args.target_tokens, model_limit, args.batch_size,
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    v1_report = v1.to_report()
    v2_report = v2.to_report()
    report = {
        "report_version": 1,
        "evaluation": "independent_v1_vs_v2_chunking_comparison",
        "model_name": args.model,
        "maximum_sequence_length": model_limit,
        "target_tokens": args.target_tokens,
        "count_includes_special_tokens": True,
        "truncation_enabled_during_evaluation": False,
        "batch_size": args.batch_size,
        "versions": list(args.versions),
        "v1": v1_report,
        "v2": v2_report,
        "comparison": compare_summaries(v1_report, v2_report),
        "interpretation_limitations": [
            "Token-length and metadata checks do not measure retrieval relevance.",
            "Chunk-type counts are not directly equivalent because V1 did not classify HTML tables separately.",
            "Source-range validity checks verify numeric ranges, not that every cited line maps to every fragment item.",
            "Duplicate content hashes are flagged for review; repeated content is not automatically an error.",
        ],
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\n" + "=" * 65)
    print("V1 VS V2 TOKEN AND INTEGRITY COMPARISON")
    print("=" * 65)
    for label, corpus in (("V1", v1_report), ("V2", v2_report)):
        stats = corpus["token_summary"]
        integrity = corpus["integrity_checks"]
        print(f"\n{label}:")
        print("  Documents:", corpus["total_unique_documents"])
        print("  Chunks:", corpus["total_chunks"])
        print("  Mean tokens:", stats["mean"])
        print("  P95 tokens:", stats["p95"])
        print("  P99 tokens:", stats["p99"])
        print("  Maximum tokens:", stats["maximum"])
        print("  Above 480 target:", stats["over_target"])
        print("  Above model limit:", stats["over_model_limit"])
        print("  Duplicate chunk IDs:", integrity["duplicate_chunk_ids"])
        print("  Invalid source ranges:", integrity["invalid_or_incomplete_top_level_source_ranges"])

    comparison = report["comparison"]
    print("\nV2 chunk-count change:", comparison["chunk_count"]["absolute_delta_v2_minus_v1"])
    print("V2 chunk-count percentage change:", comparison["chunk_count"]["percentage_change"])
    print("Model-limit violations reduced by:", comparison["model_limit_violations"]["reduction"])
    print("\nReport:", args.output.resolve())

    # A failed corpus evaluation is never hidden behind a successful report.
    if v1_report["total_chunks"] == 0 or v2_report["total_chunks"] == 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
