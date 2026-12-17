
"""Inspect the largest actual oversized OpsPilot chunks.

This is a diagnostic script. It does not modify chunks
or generate embeddings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from transformers import AutoTokenizer


PROJECT_ROOT = Path(__file__).resolve().parents[1]

CHUNK_ROOT = PROJECT_ROOT / "docs" / "corpus" / "chunks"

MODEL_NAME = "BAAI/bge-small-en-v1.5"

MODEL_LIMIT = 512
BATCH_SIZE = 64
TOP_N = 3

VERSIONS = ("v1.36", "v1.37")

CHUNK_TYPES = ("text", "code", "table")


def load_chunks() -> dict[str, list[dict[str, Any]]]:
    """Load chunks from both Kubernetes versions."""
    chunks_by_type = {
        chunk_type: []
        for chunk_type in CHUNK_TYPES
    }

    for version in VERSIONS:
        path = CHUNK_ROOT / "kubernetes" / version / "chunks.jsonl"

        if not path.is_file():
            raise FileNotFoundError(f"Missing file: {path}")

        with path.open("r", encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue

                record = json.loads(line)
                chunk_type = record.get("chunk_type")

                if chunk_type not in chunks_by_type:
                    continue

                if not isinstance(record.get("text"), str):
                    raise ValueError(
                        f"Missing text at {path}, line {line_number}"
                    )

                chunks_by_type[chunk_type].append(record)

    return chunks_by_type


def find_largest_oversized(
    records: list[dict[str, Any]],
    tokenizer: Any,
) -> list[tuple[int, dict[str, Any]]]:
    """Find the largest records using the actual tokenizer."""
    oversized = []

    for start in range(0, len(records), BATCH_SIZE):
        batch = records[start:start + BATCH_SIZE]

        encoded = tokenizer(
            [record["text"] for record in batch],
            add_special_tokens=True,
            truncation=False,
            padding=False,
        )

        for record, token_ids in zip(batch, encoded["input_ids"]):
            actual_tokens = len(token_ids)

            if actual_tokens > MODEL_LIMIT:
                oversized.append((actual_tokens, record))

    oversized.sort(key=lambda item: item[0], reverse=True)

    return oversized[:TOP_N]


def display_results(
    chunk_type: str,
    results: list[tuple[int, dict[str, Any]]],
) -> None:
    """Display the largest examples and their content."""
    print("\n" + "=" * 75)
    print(f"OVERSIZED {chunk_type.upper()} CHUNKS")
    print("=" * 75)

    if not results:
        print("No oversized chunks found.")
        return

    for rank, (actual_tokens, record) in enumerate(results, start=1):
        print(f"\nRANK: {rank}")
        print("Chunk ID:", record.get("chunk_id"))
        print("Document:", record.get("document_id"))
        print("Version:", record.get("kubernetes_version"))
        print("Estimated tokens:", record.get("token_count_estimate"))
        print("Actual BGE tokens:", actual_tokens)
        print("Original lines:",
              record.get("start_line"),
              "-",
              record.get("end_line"))

        print("Heading path:", " > ".join(
            record.get("heading_path", [])
        ))

        print("\nCONTENT:")
        content = record["text"]

        print(content[:2500])

        if len(content) > 2500:
            print("\n[Content shortened for display]")

        print("\n" + "-" * 75)


def main() -> int:
    print("Loading BGE tokenizer:", MODEL_NAME)

    tokenizer = AutoTokenizer.from_pretrained(
        MODEL_NAME,
        use_fast=True,
    )

    print("Model token limit:", MODEL_LIMIT)

    chunks_by_type = load_chunks()

    for chunk_type in CHUNK_TYPES:
        records = chunks_by_type[chunk_type]

        print(
            f"\nInspecting {chunk_type}: "
            f"{len(records)} total chunks"
        )

        results = find_largest_oversized(
            records,
            tokenizer,
        )

        display_results(chunk_type, results)

    print("\nDiagnostic inspection completed.")
    print("No existing chunks were modified.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
