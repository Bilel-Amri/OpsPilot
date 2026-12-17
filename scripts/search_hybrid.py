
"""Hybrid retrieval for OpsPilot using Dense + BM25 + RRF.

Dense retrieval:
    BGE-small-en-v1.5 embeddings with cosine similarity.

Sparse retrieval:
    BM25Okapi keyword ranking.

Fusion:
    Reciprocal Rank Fusion (RRF).

Both retrievers use the same V2 chunks and Kubernetes version filter.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer


PROJECT_ROOT = Path(__file__).resolve().parents[1]

MODEL_NAME = "BAAI/bge-small-en-v1.5"
QUERY_INSTRUCTION = (
    "Represent this sentence for searching relevant passages: "
)

INDEX_DIR = (
    PROJECT_ROOT / "artifacts/rag/bge-small-en-v1.5-v2"
)

EMBEDDINGS_PATH = INDEX_DIR / "embeddings.npy"
METADATA_PATH = INDEX_DIR / "chunks_metadata.jsonl"


def tokenize(text: str) -> list[str]:
    """Tokenize natural language and Kubernetes technical identifiers."""
    return re.findall(r"[a-z0-9_]+", text.lower())


def load_index() -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Load embeddings and verify their metadata alignment."""

    if not EMBEDDINGS_PATH.is_file():
        raise FileNotFoundError(EMBEDDINGS_PATH)

    if not METADATA_PATH.is_file():
        raise FileNotFoundError(METADATA_PATH)

    embeddings = np.load(
        EMBEDDINGS_PATH,
        mmap_mode="r",
        allow_pickle=False,
    )

    if embeddings.ndim != 2 or embeddings.shape[1] != 384:
        raise ValueError(
            f"Unexpected embedding shape: {embeddings.shape}"
        )

    if embeddings.dtype != np.float32:
        raise ValueError(
            f"Expected float32 vectors, got {embeddings.dtype}"
        )

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with METADATA_PATH.open("r", encoding="utf-8") as handle:
        for row_index, line in enumerate(handle):
            record = json.loads(line)

            if record.get("embedding_row") != row_index:
                raise ValueError(
                    f"Metadata alignment error at row {row_index}"
                )

            chunk_id = record.get("chunk_id")

            if not chunk_id or chunk_id in seen_ids:
                raise ValueError(
                    f"Missing or duplicate chunk ID at row {row_index}"
                )

            if str(record.get("kubernetes_version")) not in {
                "1.36",
                "1.37",
            }:
                raise ValueError(
                    f"Unexpected version at row {row_index}"
                )

            seen_ids.add(chunk_id)
            records.append(record)

    if len(records) != embeddings.shape[0]:
        raise ValueError(
            f"Vector/metadata count mismatch: "
            f"{embeddings.shape[0]} vs {len(records)}"
        )

    print(f"Loaded vectors: {embeddings.shape}")
    print(f"Loaded metadata: {len(records):,}")

    return embeddings, records


def build_candidates(
    query: str,
    version: str,
    candidate_k: int,
    embeddings: np.ndarray,
    records: list[dict[str, Any]],
    model: SentenceTransformer,
) -> tuple[
    list[tuple[int, float]],
    list[tuple[int, float]],
]:
    """Generate dense and BM25 rankings for one version."""

    eligible_indices = [
        index
        for index, record in enumerate(records)
        if str(record["kubernetes_version"]) == version
    ]

    if not eligible_indices:
        return [], []

    eligible_records = [
        records[index] for index in eligible_indices
    ]

    count = min(candidate_k, len(eligible_records))

    # -------------------------------------------------
    # 1. Dense retrieval
    # -------------------------------------------------

    instructed_query = QUERY_INSTRUCTION + query

    query_tokens = model.tokenizer(
        instructed_query,
        add_special_tokens=True,
        truncation=False,
    )["input_ids"]

    if len(query_tokens) > model.max_seq_length:
        raise ValueError(
            f"Question exceeds model limit: {len(query_tokens)} tokens"
        )

    query_vector = model.encode(
        [instructed_query],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )[0].astype(np.float32)

    version_vectors = embeddings[eligible_indices]

    # Both vector sets are normalized, so dot product = cosine similarity.
    dense_scores = version_vectors @ query_vector

    dense_order = np.argsort(
        -dense_scores,
        kind="stable",
    )[:count]

    dense_ranking = [
        (
            int(index),
            float(dense_scores[index]),
        )
        for index in dense_order
    ]

    # -------------------------------------------------
    # 2. BM25 retrieval
    # -------------------------------------------------

    tokenized_corpus = [
        tokenize(str(record["text"]))
        for record in eligible_records
    ]

    if any(not tokens for tokens in tokenized_corpus):
        raise ValueError("An indexed chunk has no searchable tokens")

    query_terms = tokenize(query)

    if not query_terms:
        raise ValueError("Query contains no searchable terms")

    bm25 = BM25Okapi(tokenized_corpus)
    bm25_scores = bm25.get_scores(query_terms)

    bm25_order = sorted(
        range(len(eligible_records)),
        key=lambda index: (
            -float(bm25_scores[index]),
            index,
        ),
    )[:count]

    bm25_ranking = [
        (
            int(index),
            float(bm25_scores[index]),
        )
        for index in bm25_order
    ]

    return dense_ranking, bm25_ranking


def fuse_rankings(
    dense_ranking: list[tuple[int, float]],
    bm25_ranking: list[tuple[int, float]],
    eligible_records: list[dict[str, Any]],
    rrf_k: int,
    top_k: int,
) -> list[dict[str, Any]]:
    """Combine ranked results using Reciprocal Rank Fusion."""

    fused: dict[int, dict[str, Any]] = {}

    def get_entry(local_index: int) -> dict[str, Any]:
        if local_index not in fused:
            fused[local_index] = {
                "record": eligible_records[local_index],
                "rrf_score": 0.0,
                "dense_rank": None,
                "dense_similarity": None,
                "bm25_rank": None,
                "bm25_score": None,
            }

        return fused[local_index]

    # Add contributions from dense retrieval.
    for rank, (local_index, similarity) in enumerate(
        dense_ranking,
        start=1,
    ):
        entry = get_entry(local_index)
        entry["dense_rank"] = rank
        entry["dense_similarity"] = similarity
        entry["rrf_score"] += 1.0 / (rrf_k + rank)

    # Add contributions from BM25.
    for rank, (local_index, bm25_score) in enumerate(
        bm25_ranking,
        start=1,
    ):
        entry = get_entry(local_index)
        entry["bm25_rank"] = rank
        entry["bm25_score"] = bm25_score
        entry["rrf_score"] += 1.0 / (rrf_k + rank)

    results = sorted(
        fused.values(),
        key=lambda item: (
            -item["rrf_score"],
            item["dense_rank"] or float("inf"),
            item["bm25_rank"] or float("inf"),
            item["record"]["chunk_id"],
        ),
    )

    return results[:top_k]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="OpsPilot hybrid retrieval using RRF."
    )

    parser.add_argument(
        "--query",
        required=True,
        help="Natural-language Kubernetes question.",
    )

    parser.add_argument(
        "--version",
        choices=["1.36", "1.37"],
        required=True,
    )

    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
    )

    parser.add_argument(
        "--candidate-k",
        type=int,
        default=20,
        help="Candidate count retrieved by each search method.",
    )

    parser.add_argument(
        "--rrf-k",
        type=int,
        default=60,
    )

    args = parser.parse_args()

    if not args.query.strip():
        print("ERROR: Query cannot be empty.", file=sys.stderr)
        return 1

    if args.top_k < 1 or args.candidate_k < 1 or args.rrf_k < 1:
        print("ERROR: top-k, candidate-k and rrf-k must be positive.")
        return 1

    if args.top_k > args.candidate_k:
        print("ERROR: top-k cannot exceed candidate-k.")
        return 1

    try:
        print("=" * 65)
        print("OPSPILOT HYBRID RETRIEVAL - RRF")
        print("=" * 65)

        embeddings, records = load_index()

        print(f"\nLoading model: {MODEL_NAME}")

        model = SentenceTransformer(
            MODEL_NAME,
            device="cpu",
        )

        eligible_records = [
            record
            for record in records
            if str(record["kubernetes_version"]) == args.version
        ]

        print(f"Question: {args.query}")
        print(f"Kubernetes version: {args.version}")
        print(f"Candidate-k: {args.candidate_k}")
        print(f"Final top-k: {args.top_k}")
        print(f"RRF constant: {args.rrf_k}")

        dense_ranking, bm25_ranking = build_candidates(
            args.query,
            args.version,
            args.candidate_k,
            embeddings,
            records,
            model,
        )

        results = fuse_rankings(
            dense_ranking,
            bm25_ranking,
            eligible_records,
            args.rrf_k,
            args.top_k,
        )

        print("\nHYBRID RESULTS")
        print("=" * 65)

        for rank, result in enumerate(results, start=1):
            record = result["record"]

            print(f"\nRank: {rank}")
            print(f"RRF score: {result['rrf_score']:.6f}")

            print(
                f"Dense rank: {result['dense_rank']} | "
                f"Cosine similarity: "
                f"{result['dense_similarity'] if result['dense_similarity'] is not None else 'N/A'}"
            )

            print(
                f"BM25 rank: {result['bm25_rank']} | "
                f"BM25 score: "
                f"{result['bm25_score'] if result['bm25_score'] is not None else 'N/A'}"
            )

            print(f"Chunk ID: {record['chunk_id']}")
            print(f"Document: {record.get('title', 'Unknown')}")
            print(f"Document ID: {record['document_id']}")
            print(f"Version: {record['kubernetes_version']}")
            print(f"Source: {record['source_path']}")

            print(
                f"Source lines: "
                f"{record.get('start_line')} - {record.get('end_line')}"
            )

            heading = " > ".join(
                record.get("heading_path", [])
            )
            print(f"Section: {heading}")

            preview = str(record["text"]).replace("\n", " ")
            print(f"Text: {preview[:600]}")

        print("\n" + "=" * 65)
        print("HYBRID RETRIEVAL COMPLETED")

        return 0

    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
