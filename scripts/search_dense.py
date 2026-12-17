
"""Dense retrieval for the OpsPilot V2 Kubernetes corpus.

Uses:
- BAAI/bge-small-en-v1.5
- Existing normalized document embeddings
- NumPy exact cosine similarity
- Kubernetes version filtering

No new vector database is required.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from sentence_transformers import SentenceTransformer


PROJECT_ROOT = Path(__file__).resolve().parents[1]

MODEL_NAME = "BAAI/bge-small-en-v1.5"

QUERY_INSTRUCTION = (
    "Represent this sentence for searching relevant passages: "
)

INDEX_DIR = (
    PROJECT_ROOT / "artifacts/rag/bge-small-en-v1.5-v2"
)


def load_index(
    index_dir: Path,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Load document vectors and their corresponding chunk metadata."""

    vector_path = index_dir / "embeddings.npy"
    metadata_path = index_dir / "chunks_metadata.jsonl"

    if not vector_path.is_file():
        raise FileNotFoundError(f"Embeddings not found: {vector_path}")

    if not metadata_path.is_file():
        raise FileNotFoundError(f"Metadata not found: {metadata_path}")

    embeddings = np.load(
        vector_path,
        mmap_mode="r",
        allow_pickle=False,
    )

    if embeddings.ndim != 2 or embeddings.shape[1] != 384:
        raise ValueError(
            f"Unexpected embedding matrix shape: {embeddings.shape}"
        )

    if embeddings.dtype != np.float32:
        raise ValueError(
            f"Expected float32 embeddings, got {embeddings.dtype}"
        )

    metadata: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with metadata_path.open("r", encoding="utf-8") as handle:
        for row_index, line in enumerate(handle):
            record = json.loads(line)

            if record.get("embedding_row") != row_index:
                raise ValueError(
                    f"Metadata/vector alignment error at row {row_index}"
                )

            chunk_id = record.get("chunk_id")

            if not chunk_id or chunk_id in seen_ids:
                raise ValueError(
                    f"Missing or duplicate chunk ID at row {row_index}"
                )

            if record.get("kubernetes_version") not in {"1.36", "1.37"}:
                raise ValueError(
                    f"Unexpected Kubernetes version at row {row_index}"
                )

            seen_ids.add(chunk_id)
            metadata.append(record)

    if len(metadata) != embeddings.shape[0]:
        raise ValueError(
            f"Row mismatch: vectors={embeddings.shape[0]}, "
            f"metadata={len(metadata)}"
        )

    print(f"Loaded vectors: {embeddings.shape}")
    print(f"Loaded metadata: {len(metadata):,} rows")

    return embeddings, metadata


def retrieve(
    query: str,
    version: str,
    top_k: int,
    embeddings: np.ndarray,
    metadata: list[dict[str, Any]],
    model: SentenceTransformer,
) -> list[tuple[float, dict[str, Any]]]:
    """Encode a question and retrieve the highest-scoring chunks."""

    query_with_instruction = QUERY_INSTRUCTION + query

    token_ids = model.tokenizer(
        query_with_instruction,
        add_special_tokens=True,
        truncation=False,
    )["input_ids"]

    if len(token_ids) > model.max_seq_length:
        raise ValueError(
            f"Question has {len(token_ids)} tokens; "
            f"model limit is {model.max_seq_length}. "
            "Shorten the question instead of silently truncating it."
        )

    query_vector = model.encode(
        [query_with_instruction],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0].astype(np.float32)

    if query_vector.shape != (384,):
        raise ValueError(
            f"Unexpected query vector shape: {query_vector.shape}"
        )

    # Filter documents by Kubernetes version.
    eligible_indices = np.array(
        [
            i
            for i, record in enumerate(metadata)
            if record["kubernetes_version"] == version
        ],
        dtype=np.int64,
    )

    if eligible_indices.size == 0:
        return []

    # Both document and query vectors are normalized.
    # Their dot product equals cosine similarity.
    version_vectors = embeddings[eligible_indices]

    scores = np.asarray(
        version_vectors @ query_vector,
        dtype=np.float32,
    )

    count = min(top_k, len(scores))

    # Select top-k and sort them from highest to lowest score.
    selected = np.argpartition(
        scores,
        -count,
    )[-count:]

    selected = selected[
        np.argsort(scores[selected])[::-1]
    ]

    results = []

    for local_index in selected:
        metadata_index = int(eligible_indices[local_index])

        results.append(
            (
                float(scores[local_index]),
                metadata[metadata_index],
            )
        )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Search OpsPilot Kubernetes documentation using dense retrieval."
    )

    parser.add_argument(
        "--query",
        required=True,
        help="Natural-language incident question.",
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
        print("OPSPILOT DENSE RETRIEVAL")
        print("=" * 65)

        embeddings, metadata = load_index(INDEX_DIR)

        print(f"\nLoading model: {MODEL_NAME}")

        model = SentenceTransformer(
            MODEL_NAME,
            device="cpu",
        )

        print(f"Question: {args.query}")
        print(f"Kubernetes version filter: {args.version}")
        print(f"Requested top-k: {args.top_k}")

        results = retrieve(
            args.query,
            args.version,
            args.top_k,
            embeddings,
            metadata,
            model,
        )

        print("\nRETRIEVAL RESULTS")
        print("=" * 65)

        for rank, (score, record) in enumerate(results, start=1):
            print(f"\nRank: {rank}")
            print(f"Cosine similarity: {score:.4f}")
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
        print("DENSE RETRIEVAL COMPLETED")

        return 0

    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
