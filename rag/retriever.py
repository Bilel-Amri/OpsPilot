"""Reusable, version-aware hybrid retriever for OpsPilot documentation."""

from __future__ import annotations

from typing import Any

from scripts import search_hybrid

from rag.models import RAGQueryResult, RetrievedChunk


def _load_sentence_transformer(model_name: str) -> Any:
    """Load the embedding model lazily when a retriever is constructed."""
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


class RAGRetriever:
    """Load the RAG assets once and reuse them across retrieval requests.

    The existing ``scripts.search_hybrid`` module remains the source of truth
    for dense retrieval, BM25 retrieval, and Reciprocal Rank Fusion. This class
    adds a reusable service interface and structured citation metadata.
    """

    def __init__(
        self,
        *,
        embeddings: Any | None = None,
        records: list[dict[str, Any]] | None = None,
        model: Any | None = None,
        candidate_k: int = 20,
        rrf_k: int = 60,
    ) -> None:
        if (embeddings is None) != (records is None):
            raise ValueError(
                "Pass both embeddings and records for dependency injection, "
                "or pass neither to load the configured index."
            )

        self.default_candidate_k = self._validate_positive_int(
            "candidate_k", candidate_k
        )
        self.default_rrf_k = self._validate_positive_int("rrf_k", rrf_k)

        if embeddings is None and records is None:
            # Uses the paths and integrity checks already defined by the tested
            # search_hybrid module.
            embeddings, records = search_hybrid.load_index()

        self.embeddings = embeddings
        self.records = records
        self._validate_index()

        # The model is created once here, not inside retrieve().
        self.model = (
            model
            if model is not None
            else _load_sentence_transformer(search_hybrid.MODEL_NAME)
        )

        self.supported_versions = tuple(
            sorted(
                {
                    str(record["kubernetes_version"])
                    for record in self.records
                }
            )
        )

    @staticmethod
    def _validate_positive_int(name: str, value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer.")
        return value

    def _validate_index(self) -> None:
        if self.embeddings is None or not hasattr(self.embeddings, "shape"):
            raise ValueError("The embeddings index is missing or invalid.")
        if len(self.embeddings.shape) != 2:
            raise ValueError(
                f"Expected a 2D embeddings matrix; got shape {self.embeddings.shape}."
            )
        if not isinstance(self.records, list) or not self.records:
            raise ValueError("The chunk metadata must be a non-empty list.")
        if self.embeddings.shape[0] != len(self.records):
            raise ValueError(
                "Index alignment error: the embeddings row count "
                f"({self.embeddings.shape[0]}) does not match the metadata "
                f"record count ({len(self.records)})."
            )

        required_fields = {
            "chunk_id",
            "document_id",
            "kubernetes_version",
            "source_path",
            "text",
        }
        seen_chunk_ids: set[str] = set()

        for row_number, record in enumerate(self.records):
            if not isinstance(record, dict):
                raise ValueError(f"Metadata row {row_number} is not an object.")

            missing = required_fields.difference(record)
            if missing:
                raise ValueError(
                    f"Metadata row {row_number} is missing fields: "
                    f"{', '.join(sorted(missing))}."
                )

            chunk_id = str(record["chunk_id"])
            if chunk_id in seen_chunk_ids:
                raise ValueError(f"Duplicate chunk_id in metadata: {chunk_id}")
            seen_chunk_ids.add(chunk_id)

            # The embedding builder stores the metadata row mapping explicitly.
            # Validate it when the field is present; do not require it for small
            # injected test indexes.
            if "embedding_row" in record:
                try:
                    embedding_row = int(record["embedding_row"])
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"Invalid embedding_row in metadata row {row_number}."
                    ) from exc
                if embedding_row != row_number:
                    raise ValueError(
                        "Index alignment error at metadata row "
                        f"{row_number}: embedding_row is {embedding_row}."
                    )

    def retrieve(
        self,
        query: str,
        kubernetes_version: str,
        *,
        top_k: int = 5,
        candidate_k: int | None = None,
        rrf_k: int | None = None,
    ) -> RAGQueryResult:
        """Retrieve relevant chunks from exactly one Kubernetes doc version."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string.")
        if not isinstance(kubernetes_version, str) or not kubernetes_version.strip():
            raise ValueError("kubernetes_version must be a non-empty string.")

        normalized_query = query.strip()
        normalized_version = kubernetes_version.strip()

        if normalized_version not in self.supported_versions:
            supported = ", ".join(self.supported_versions)
            raise ValueError(
                f"Unsupported or unavailable Kubernetes documentation version: "
                f"{normalized_version}. Indexed versions: {supported}."
            )

        resolved_top_k = self._validate_positive_int("top_k", top_k)
        resolved_candidate_k = self._validate_positive_int(
            "candidate_k",
            candidate_k if candidate_k is not None else self.default_candidate_k,
        )
        resolved_rrf_k = self._validate_positive_int(
            "rrf_k", rrf_k if rrf_k is not None else self.default_rrf_k
        )

        if resolved_top_k > resolved_candidate_k:
            raise ValueError(
                "top_k cannot be greater than candidate_k. "
                "Increase candidate_k or reduce top_k."
            )

        eligible_records = [
            record
            for record in self.records
            if str(record["kubernetes_version"]) == normalized_version
        ]
        if not eligible_records:
            # Normally prevented by supported_versions; retained as a defensive
            # check in case metadata is changed after initialization.
            raise ValueError(
                f"No documentation chunks are indexed for version {normalized_version}."
            )

        dense_ranking, bm25_ranking = search_hybrid.build_candidates(
            query=normalized_query,
            version=normalized_version,
            candidate_k=resolved_candidate_k,
            embeddings=self.embeddings,
            records=self.records,
            model=self.model,
        )

        fused_results = search_hybrid.fuse_rankings(
            dense_ranking=dense_ranking,
            bm25_ranking=bm25_ranking,
            eligible_records=eligible_records,
            rrf_k=resolved_rrf_k,
            top_k=resolved_top_k,
        )

        chunks = tuple(
            RetrievedChunk.from_fused_entry(rank=index, entry=entry)
            for index, entry in enumerate(fused_results, start=1)
        )

        return RAGQueryResult(
            query=normalized_query,
            kubernetes_version=normalized_version,
            retrieval_method="hybrid_rrf",
            top_k=resolved_top_k,
            candidate_k=resolved_candidate_k,
            rrf_k=resolved_rrf_k,
            chunks=chunks,
        )
