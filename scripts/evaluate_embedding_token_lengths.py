
"""Evaluate actual BGE token lengths across the OpsPilot chunk corpus.

This script:
- Uses the selected model's real tokenizer.
- Includes special tokens in the count.
- Disables truncation during evaluation.
- Reports chunks exceeding the model sequence limit.
- Compares actual counts with the old character-based estimate.

It does NOT generate embeddings or modify existing chunks.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from sentence_transformers import SentenceTransformer


PROJECT_ROOT = Path(__file__).resolve().parents[1]

CHUNK_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks"

OUTPUT_PATH = (
    CHUNK_ROOT / "embedding-token-evaluation-bge-small-en-v1.5.json"
)

MODEL_NAME = "BAAI/bge-small-en-v1.5"

VERSIONS = ("v1.36", "v1.37")

BATCH_SIZE = 128

OLD_ESTIMATED_LIMIT = 500


def percentile(values: list[int], percentage: float) -> int:
    """Calculate a nearest-rank percentile."""
    if not values:
        return 0

    ordered = sorted(values)
    index = max(0, math.ceil(percentage * len(ordered)) - 1)

    return ordered[index]


def tokenize_batch(
    records: list[dict[str, Any]],
    tokenizer: Any,
) -> list[tuple[dict[str, Any], int]]:
    """Count actual tokens without truncating the input."""
    texts = [record["text"] for record in records]

    encoded = tokenizer(
        texts,
        add_special_tokens=True,
        truncation=False,
        padding=False,
    )

    return [
        (record, len(token_ids))
        for record, token_ids in zip(
            records,
            encoded["input_ids"],
        )
    ]


def summarize(
    values: list[int],
    maximum_sequence_length: int,
) -> dict[str, Any]:
    """Generate descriptive statistics for token counts."""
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
        "over_model_limit": sum(
            value > maximum_sequence_length
            for value in values
        ),
    }


def main() -> int:
    # -----------------------------------------------------
    # 1. Validate input files
    # -----------------------------------------------------

    files = {
        version: (
            CHUNK_ROOT / "kubernetes" / version / "chunks.jsonl"
        )
        for version in VERSIONS
    }

    for version, path in files.items():
        if not path.is_file():
            print(f"ERROR: Missing {version} chunk file: {path}")
            return 1

    # -----------------------------------------------------
    # 2. Load the embedding model and its tokenizer
    # -----------------------------------------------------

    print(f"Loading tokenizer from {MODEL_NAME}")

    model = SentenceTransformer(
        MODEL_NAME,
        device="cpu",
    )

    tokenizer = model.tokenizer
    maximum_sequence_length = model.max_seq_length

    print("Maximum model sequence length:", maximum_sequence_length)
    print("Special tokens included: True")
    print("Truncation during evaluation: Disabled")

    # -----------------------------------------------------
    # 3. Initialize evaluation data
    # -----------------------------------------------------

    all_lengths: list[int] = []

    by_version: dict[str, list[int]] = {
        version: [] for version in VERSIONS
    }

    by_type: dict[str, list[int]] = {}

    oversized_chunks: list[dict[str, Any]] = []

    total_chunks = 0
    estimated_over_old_limit = 0

    estimated_compliant_but_actual_oversized = 0
    estimated_oversized_but_actual_compliant = 0

    # -----------------------------------------------------
    # 4. Process each version
    # -----------------------------------------------------

    for version, path in files.items():
        print(f"\nEvaluating {version}: {path.name}")

        batch: list[dict[str, Any]] = []

        def consume_batch(
            records: list[dict[str, Any]],
        ) -> None:
            """Tokenize a batch and update evaluation statistics."""
            nonlocal estimated_over_old_limit
            nonlocal estimated_compliant_but_actual_oversized
            nonlocal estimated_oversized_but_actual_compliant

            if not records:
                return

            results = tokenize_batch(records, tokenizer)

            for record, actual_count in results:
                estimated_count = int(
                    record.get("token_count_estimate", 0)
                )

                chunk_type = str(
                    record.get("chunk_type", "unknown")
                )

                all_lengths.append(actual_count)
                by_version[version].append(actual_count)

                by_type.setdefault(
                    chunk_type, []
                ).append(actual_count)

                # Compare against the old 500-token estimate.
                if estimated_count > OLD_ESTIMATED_LIMIT:
                    estimated_over_old_limit += 1

                # The old estimate said this chunk was acceptable,
                # but the actual tokenizer says it exceeds the model.
                if (
                    estimated_count <= OLD_ESTIMATED_LIMIT
                    and actual_count > maximum_sequence_length
                ):
                    estimated_compliant_but_actual_oversized += 1

                # The old estimate flagged this chunk,
                # but it actually fits the model's sequence limit.
                if (
                    estimated_count > OLD_ESTIMATED_LIMIT
                    and actual_count <= maximum_sequence_length
                ):
                    estimated_oversized_but_actual_compliant += 1

                # Record actual model-limit violations.
                if actual_count > maximum_sequence_length:
                    oversized_chunks.append(
                        {
                            "chunk_id": record.get("chunk_id"),
                            "document_id": record.get("document_id"),
                            "kubernetes_version": version,
                            "chunk_type": chunk_type,
                            "estimated_tokens": estimated_count,
                            "actual_tokens": actual_count,
                            "model_limit": maximum_sequence_length,
                        }
                    )

        # -------------------------------------------------
        # Read JSONL incrementally
        # -------------------------------------------------

        with path.open("r", encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue

                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Invalid JSON in {path}, "
                        f"line {line_number}: {exc}"
                    ) from exc

                if not isinstance(record, dict):
                    raise ValueError(
                        f"Expected a JSON object in {path}, "
                        f"line {line_number}"
                    )

                if not isinstance(record.get("text"), str):
                    raise ValueError(
                        f"Missing text for chunk: "
                        f"{record.get('chunk_id')}"
                    )

                batch.append(record)
                total_chunks += 1

                if len(batch) >= BATCH_SIZE:
                    consume_batch(batch)
                    batch.clear()

                    if total_chunks % 1024 < BATCH_SIZE:
                        print(
                            f"Tokenized chunks: {total_chunks}"
                        )

        # Process the final batch for this version.
        if batch:
            consume_batch(batch)
            batch.clear()

    # -----------------------------------------------------
    # 5. Build the evaluation report
    # -----------------------------------------------------

    report = {
        "report_version": 1,
        "model_name": MODEL_NAME,
        "maximum_sequence_length": maximum_sequence_length,
        "count_includes_special_tokens": True,
        "truncation_enabled_during_evaluation": False,
        "total_chunks": total_chunks,

        "all_chunks_summary": summarize(
            all_lengths,
            maximum_sequence_length,
        ),

        "by_version": {
            version: summarize(
                values,
                maximum_sequence_length,
            )
            for version, values in by_version.items()
        },

        "by_chunk_type": {
            chunk_type: summarize(
                values,
                maximum_sequence_length,
            )
            for chunk_type, values in by_type.items()
        },

        "comparison_with_old_estimator": {
            "old_estimated_limit": OLD_ESTIMATED_LIMIT,
            "estimated_oversized": estimated_over_old_limit,
            "estimated_compliant_but_actual_oversized": (
                estimated_compliant_but_actual_oversized
            ),
            "estimated_oversized_but_actual_compliant": (
                estimated_oversized_but_actual_compliant
            ),
        },

        "actual_oversized_count": len(oversized_chunks),

        "largest_oversized_chunks": sorted(
            oversized_chunks,
            key=lambda item: item["actual_tokens"],
            reverse=True,
        )[:25],
    }

    # -----------------------------------------------------
    # 6. Save report
    # -----------------------------------------------------

    OUTPUT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    OUTPUT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # -----------------------------------------------------
    # 7. Print summary
    # -----------------------------------------------------

    print("\n" + "=" * 60)
    print("TOKEN EVALUATION COMPLETED")
    print("=" * 60)

    print("Total chunks:", total_chunks)
    print("Maximum BGE sequence length:", maximum_sequence_length)
    print("Actual oversized chunks:", len(oversized_chunks))

    print(
        "Estimated compliant but actually oversized:",
        estimated_compliant_but_actual_oversized,
    )

    print(
        "Estimated oversized but actually compliant:",
        estimated_oversized_but_actual_compliant,
    )

    print("Report:", OUTPUT_PATH)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
