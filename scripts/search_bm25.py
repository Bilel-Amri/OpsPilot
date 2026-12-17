
"""BM25 keyword retrieval for the OpsPilot V2 Kubernetes corpus.

Reads:
    artifacts/rag/bge-small-en-v1.5-v2/chunks_metadata.jsonl

Uses:
    rank-bm25 BM25Okapi

Features:
    - Kubernetes version filtering
    - Exact chunk provenance
    - Technical identifier tokenization
    - Top-k ranking
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi


PROJECT_ROOT = Path(__file__).resolve().parents[1]

METADATA_PATH = (
    PROJECT_ROOT
    / "artifacts/rag/bge-small-en-v1.5-v2/chunks_metadata.jsonl"
)

SUPPORTED_VERSIONS = {"1.36", "1.37"}


def tokenize(text: str) -> list[str]:
    """Lowercase text and extract words and technical identifiers.

    Examples:
        CrashLoopBackOff -> crashloopbackoff
        OOMKilled -> oomkilled
        imagePullPolicy -> imagepullpolicy
        lastState.terminated.reason -> laststate, terminated, reason
        --previous -> previous
    """
    return re.findall(r"[a-z0-9_]+", text.lower())


def load_metadata(
    path: Path,
) -> list[dict[str, Any]]:
    """Load and validate embedding metadata."""

    if not path.is_file():
        raise FileNotFoundError(
            f"Metadata file not found: {path}"
        )

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with path.open("r", encoding="utf-8") as handle:
        for row_index, line in enumerate(handle):
            if not line.strip():
                continue

            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON at line {row_index + 1}: {exc}"
                ) from exc

            required = [
                "chunk_id",
                "document_id",
                "kubernetes_version",
                "source_path",
                "text",
                "embedding_row",
            ]

            missing = [
                field for field in required
                if field not in record
            ]

            if missing:
                raise ValueError(
                    f"Missing metadata fields at row {row_index}: {missing}"
                )

            if record["embedding_row"] != row_index:
                raise ValueError(
                    f"Metadata row alignment error at index {row_index}"
                )

            chunk_id = record["chunk_id"]

            if not chunk_id or chunk_id in seen_ids:
                raise ValueError(
                    f"Missing or duplicate chunk ID: {chunk_id}"
                )

            version = str(record["kubernetes_version"])

            if version not in SUPPORTED_VERSIONS:
                raise ValueError(
                    f"Unexpected Kubernetes version: {version}"
                )

            if not str(record["text"]).strip():
                raise ValueError(
                    f"Empty chunk text: {chunk_id}"
                )

            seen_ids.add(chunk_id)
            records.append(record)

    if not records:
        raise ValueError("The metadata file contains no chunks.")

    print(f"Loaded metadata records: {len(records):,}")

    return records


def retrieve(
    query: str,
    version: str,
    top_k: int,
    records: list[dict[str, Any]],
) -> list[tuple[float, dict[str, Any]]]:
    """Build a version-specific BM25 index and retrieve top-k chunks."""

    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f"Unsupported Kubernetes version: {version}")

    eligible_records = [
        record for record in records
        if str(record["kubernetes_version"]) == version
    ]

    if not eligible_records:
        return []

    tokenized_corpus = [
        tokenize(str(record["text"]))
        for record in eligible_records
    ]

    if any(not tokens for tokens in tokenized_corpus):
        raise ValueError("At least one chunk has no searchable tokens.")

    query_tokens = tokenize(query)

    if not query_tokens:
        raise ValueError("The query contains no searchable tokens.")

    # Default BM25Okapi parameters:
    # k1 = 1.5 (term-frequency saturation)
    # b = 0.75 (document-length normalization)
    bm25 = BM25Okapi(tokenized_corpus)

    scores = bm25.get_scores(query_tokens)

    # Stable ranking: highest score first, original row order breaks ties.
    ranking = sorted(
        range(len(eligible_records)),
        key=lambda index: (-float(scores[index]), index),
    )

    results = []

    for index in ranking[:top_k]:
        results.append(
            (
                float(scores[index]),
                eligible_records[index],
            )
        )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Search OpsPilot Kubernetes documentation using BM25."
    )

    parser.add_argument(
        "--query",
        required=True,
        help="Natural-language or keyword-based search query.",
    )

    parser.add_argument(
        "--version",
        choices=["1.36", "1.37"],
        required=True,
        help="Kubernetes documentation version.",
    )

    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
    )

    args = parser.parse_args()

    if not args.query.strip():
        print("ERROR: query cannot be empty.", file=sys.stderr)
        return 1

    if args.top_k < 1:
        print("ERROR: top-k must be at least 1.", file=sys.stderr)
        return 1

    try:
        print("=" * 65)
        print("OPSPILOT BM25 RETRIEVAL")
        print("=" * 65)

        records = load_metadata(METADATA_PATH)

        print(f"Question: {args.query}")
        print(f"Kubernetes version filter: {args.version}")
        print(f"Requested top-k: {args.top_k}")

        results = retrieve(
            args.query,
            args.version,
            args.top_k,
            records,
        )

        print("\nRETRIEVAL RESULTS")
        print("=" * 65)

        for rank, (score, record) in enumerate(results, start=1):
            print(f"\nRank: {rank}")
            print(f"BM25 score: {score:.4f}")
            print(f"Chunk ID: {record['chunk_id']}")
            print(f"Document: {record.get('title', 'Unknown')}")
            print(f"Document ID: {record['document_id']}")
            print(f"Version: {record['kubernetes_version']}")
            print(f"Source: {record['source_path']}")
            print(
                f"Source lines: "
                f"{record.get('start_line')} - {record.get('end_line')}"
            )
            print(
                f"Section: "
                f"{' > '.join(record.get('heading_path', []))}"
            )

            preview = str(record["text"]).replace("\n", " ")
            print(f"Text: {preview[:600]}")

        if not results:
            print("No matching chunks found.")

        print("\n" + "=" * 65)
        print("BM25 RETRIEVAL COMPLETED")

        return 0

    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
