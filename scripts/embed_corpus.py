
"""Generate normalized BGE embeddings for the OpsPilot V2 corpus.

Inputs:
    docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl
    docs/corpus/chunks_v2/kubernetes/v1.37/chunks.jsonl

Outputs:
    artifacts/rag/bge-small-en-v1.5-v2/embeddings.npy
    artifacts/rag/bge-small-en-v1.5-v2/chunks_metadata.jsonl
    artifacts/rag/bge-small-en-v1.5-v2/embedding_manifest.json

Document chunks are encoded without a query instruction.
The BGE retrieval instruction is recorded for future query encoding.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import sentence_transformers
import torch
import transformers
from sentence_transformers import SentenceTransformer


PROJECT_ROOT = Path(__file__).resolve().parents[1]

MODEL_NAME = "BAAI/bge-small-en-v1.5"
QUERY_INSTRUCTION = (
    "Represent this sentence for searching relevant passages: "
)

INPUT_FILES = [
    (
        "1.36",
        PROJECT_ROOT
        / "docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl",
    ),
    (
        "1.37",
        PROJECT_ROOT
        / "docs/corpus/chunks_v2/kubernetes/v1.37/chunks.jsonl",
    ),
]

DEFAULT_OUTPUT = (
    PROJECT_ROOT / "artifacts/rag/bge-small-en-v1.5-v2"
)

EXPECTED_DIMENSION = 384


class EmbeddingError(RuntimeError):
    """Raised when the embedding pipeline cannot safely continue."""


def sha256_file(path: Path) -> str:
    """Calculate a file SHA-256 without loading the whole file into memory."""
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)

    return digest.hexdigest()


def load_chunks() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load and validate the two version-specific V2 JSONL files."""

    chunks: list[dict[str, Any]] = []
    input_information: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for expected_version, path in INPUT_FILES:
        if not path.is_file():
            raise FileNotFoundError(
                f"Chunk file not found: {path}"
            )

        file_count = 0

        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue

                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise EmbeddingError(
                        f"Invalid JSON in {path}, line {line_number}: {exc}"
                    ) from exc

                if not isinstance(chunk, dict):
                    raise EmbeddingError(
                        f"Expected a JSON object at {path}:{line_number}"
                    )

                required_fields = [
                    "chunk_id",
                    "document_id",
                    "kubernetes_version",
                    "source_path",
                    "text",
                    "token_count",
                ]

                missing = [
                    field
                    for field in required_fields
                    if field not in chunk
                ]

                if missing:
                    raise EmbeddingError(
                        f"Missing fields {missing} at {path}:{line_number}"
                    )

                chunk_id = str(chunk["chunk_id"])
                text = str(chunk["text"])

                if not chunk_id.strip() or not text.strip():
                    raise EmbeddingError(
                        f"Empty chunk ID or text at {path}:{line_number}"
                    )

                if chunk["kubernetes_version"] != expected_version:
                    raise EmbeddingError(
                        f"Version mismatch at {path}:{line_number}: "
                        f"expected {expected_version}, "
                        f"found {chunk['kubernetes_version']}"
                    )

                if chunk_id in seen_ids:
                    raise EmbeddingError(
                        f"Duplicate chunk ID: {chunk_id}"
                    )

                if (
                    not isinstance(chunk["token_count"], int)
                    or isinstance(chunk["token_count"], bool)
                ):
                    raise EmbeddingError(
                        f"Invalid token_count for {chunk_id}"
                    )

                seen_ids.add(chunk_id)
                chunks.append(chunk)
                file_count += 1

        if file_count == 0:
            raise EmbeddingError(
                f"No chunks found in {path}"
            )

        input_information.append(
            {
                "path": str(path.relative_to(PROJECT_ROOT)),
                "version": expected_version,
                "chunk_count": file_count,
                "sha256": sha256_file(path),
            }
        )

        print(
            f"Loaded Kubernetes v{expected_version}: "
            f"{file_count:,} chunks"
        )

    if not chunks:
        raise EmbeddingError("The combined corpus is empty.")

    print(f"Total chunks: {len(chunks):,}")

    return chunks, input_information


def validate_token_lengths(
    tokenizer: Any,
    chunks: list[dict[str, Any]],
    max_sequence_length: int,
    batch_size: int,
) -> None:
    """Ensure actual BGE input lengths match chunk metadata and fit the model."""

    print("\nValidating tokenizer lengths...")

    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        texts = [str(chunk["text"]) for chunk in batch]

        tokenized = tokenizer(
            texts,
            add_special_tokens=True,
            padding=False,
            truncation=False,
        )

        actual_lengths = [
            len(input_ids)
            for input_ids in tokenized["input_ids"]
        ]

        for chunk, actual_length in zip(batch, actual_lengths):
            stored_length = chunk["token_count"]
            chunk_id = chunk["chunk_id"]

            if actual_length > max_sequence_length:
                raise EmbeddingError(
                    f"{chunk_id} has {actual_length} tokens, "
                    f"exceeding model limit {max_sequence_length}"
                )

            if actual_length != stored_length:
                raise EmbeddingError(
                    f"Token count mismatch for {chunk_id}: "
                    f"stored={stored_length}, actual={actual_length}"
                )

        completed = min(start + len(batch), len(chunks))

        if completed % (batch_size * 20) == 0 or completed == len(chunks):
            print(f"Validated: {completed:,}/{len(chunks):,}")


def generate_embeddings(
    model: SentenceTransformer,
    chunks: list[dict[str, Any]],
    batch_size: int,
) -> np.ndarray:
    """Encode document chunks into normalized float32 vectors."""

    all_vectors: list[np.ndarray] = []
    total = len(chunks)
    total_batches = (total + batch_size - 1) // batch_size

    print("\nGenerating document embeddings...")
    print(f"Batch size: {batch_size}")
    print(f"Device: CPU")

    for batch_number, start in enumerate(
        range(0, total, batch_size),
        start=1,
    ):
        batch = chunks[start:start + batch_size]
        texts = [str(chunk["text"]) for chunk in batch]

        vectors = model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )

        vectors = np.asarray(vectors, dtype=np.float32)

        expected_shape = (
            len(batch),
            EXPECTED_DIMENSION,
        )

        if vectors.shape != expected_shape:
            raise EmbeddingError(
                f"Unexpected embedding shape: {vectors.shape}; "
                f"expected {expected_shape}"
            )

        if not np.isfinite(vectors).all():
            raise EmbeddingError(
                f"Non-finite vector detected in batch {batch_number}"
            )

        norms = np.linalg.norm(vectors, axis=1)

        if not np.allclose(norms, 1.0, atol=1e-4):
            raise EmbeddingError(
                f"Vector normalization failed in batch {batch_number}"
            )

        all_vectors.append(vectors)

        if batch_number % 20 == 0 or batch_number == total_batches:
            print(
                f"Embedded batch {batch_number}/{total_batches} "
                f"({min(start + len(batch), total):,}/{total:,} chunks)"
            )

    matrix = np.concatenate(all_vectors, axis=0)

    if matrix.shape != (total, EXPECTED_DIMENSION):
        raise EmbeddingError(
            f"Final matrix shape is incorrect: {matrix.shape}"
        )

    return matrix


def write_outputs(
    output_dir: Path,
    chunks: list[dict[str, Any]],
    embeddings: np.ndarray,
    input_information: list[dict[str, Any]],
    model: SentenceTransformer,
    device: str,
    overwrite: bool,
) -> None:
    """Write vectors, full chunk records and a reproducibility manifest."""

    output_dir.mkdir(parents=True, exist_ok=True)

    vector_path = output_dir / "embeddings.npy"
    metadata_path = output_dir / "chunks_metadata.jsonl"
    manifest_path = output_dir / "embedding_manifest.json"

    final_paths = [
        vector_path,
        metadata_path,
        manifest_path,
    ]

    if not overwrite:
        existing = [str(path) for path in final_paths if path.exists()]
        if existing:
            raise EmbeddingError(
                "Output files already exist. Refusing to overwrite:\n"
                + "\n".join(existing)
                + "\nUse --overwrite only when you intend to replace them."
            )

    vector_temp = output_dir / "embeddings.npy.tmp"
    metadata_temp = output_dir / "chunks_metadata.jsonl.tmp"
    manifest_temp = output_dir / "embedding_manifest.json.tmp"

    temp_paths = [vector_temp, metadata_temp, manifest_temp]

    try:
        print("\nSaving embedding matrix...")

        with vector_temp.open("wb") as handle:
            np.save(handle, embeddings, allow_pickle=False)

        print("Saving chunk records and metadata...")

        with metadata_temp.open(
            "w",
            encoding="utf-8",
            newline="\n",
        ) as handle:
            for row, chunk in enumerate(chunks):
                record = dict(chunk)
                record["embedding_row"] = row

                handle.write(
                    json.dumps(record, ensure_ascii=False) + "\n"
                )

        manifest = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "model_name": MODEL_NAME,
            "embedding_dimension": model.get_embedding_dimension(),
            "model_max_sequence_length": model.max_seq_length,
            "device": device,
            "normalization": "L2 unit norm",
            "vector_dtype": str(embeddings.dtype),
            "vector_shape": list(embeddings.shape),
            "document_instruction_prefix": None,
            "query_instruction_prefix": QUERY_INSTRUCTION,
            "sentence_transformers_version": sentence_transformers.__version__,
            "transformers_version": transformers.__version__,
            "torch_version": torch.__version__,
            "numpy_version": np.__version__,
            "chunk_count": len(chunks),
            "chunks_by_version": {
                version: sum(
                    1 for chunk in chunks
                    if chunk["kubernetes_version"] == version
                )
                for version, _ in (
                    ("1.36", None),
                    ("1.37", None),
                )
            },
            "batch_metadata_order": "same order as chunks_metadata.jsonl",
            "input_files": input_information,
            "outputs": {
                "embeddings.npy": {
                    "sha256": sha256_file(vector_temp),
                },
                "chunks_metadata.jsonl": {
                    "sha256": sha256_file(metadata_temp),
                },
            },
        }

        manifest_temp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # Replace final files only after all temporary files are complete.
        for temporary, final in zip(temp_paths, final_paths):
            os.replace(temporary, final)

    except Exception:
        for path in temp_paths:
            if path.exists():
                path.unlink()
        raise

    print("\nOUTPUT FILES")
    print(f"Embeddings: {vector_path}")
    print(f"Metadata:   {metadata_path}")
    print(f"Manifest:   {manifest_path}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate BGE embeddings for OpsPilot V2 chunks."
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=32,
        help="Number of chunks encoded per batch (default: 32).",
    )
    parser.add_argument(
        "--device",
        choices=["cpu"],
        default="cpu",
        help="Execution device (currently CPU).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT,
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace the three output files if they already exist.",
    )

    args = parser.parse_args()

    if args.batch_size < 1:
        print("ERROR: batch size must be at least 1.", file=sys.stderr)
        return 1

    try:
        print("=" * 65)
        print("OPSPILOT V2 CORPUS EMBEDDING PIPELINE")
        print("=" * 65)

        chunks, input_information = load_chunks()

        print(f"\nLoading model: {MODEL_NAME}")

        model = SentenceTransformer(
            MODEL_NAME,
            device=args.device,
        )

        dimension = model.get_embedding_dimension()
        max_length = model.max_seq_length

        print(f"Embedding dimensions: {dimension}")
        print(f"Maximum sequence length: {max_length}")

        if dimension != EXPECTED_DIMENSION:
            raise EmbeddingError(
                f"Expected {EXPECTED_DIMENSION} dimensions, got {dimension}"
            )

        validate_token_lengths(
            model.tokenizer,
            chunks,
            max_length,
            args.batch_size,
        )

        embeddings = generate_embeddings(
            model,
            chunks,
            args.batch_size,
        )

        write_outputs(
            args.output_dir,
            chunks,
            embeddings,
            input_information,
            model,
            args.device,
            args.overwrite,
        )

        norms = np.linalg.norm(embeddings, axis=1)

        print("\nFINAL VALIDATION")
        print("-" * 65)
        print(f"Chunk count: {len(chunks):,}")
        print(f"Embedding shape: {embeddings.shape}")
        print(f"Embedding dtype: {embeddings.dtype}")
        print(f"Minimum vector norm: {norms.min():.6f}")
        print(f"Maximum vector norm: {norms.max():.6f}")
        print("All vectors finite: True")
        print("All vectors normalized: True")
        print("All metadata rows aligned: True")

        print("\nEMBEDDING GENERATION COMPLETED")
        return 0

    except (OSError, ValueError, EmbeddingError) as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
