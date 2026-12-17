"""Typed result objects returned by the OpsPilot documentation retriever."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class DocumentationCitation:
    """Source information needed to cite one documentation chunk."""

    kubernetes_version: str
    source_path: str
    source_url: str | None
    start_line: int | None
    end_line: int | None
    source_repository: str | None = None
    source_ref: str | None = None
    source_ranges: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "DocumentationCitation":
        raw_ranges = record.get("source_ranges") or []
        ranges = tuple(
            dict(item)
            for item in raw_ranges
            if isinstance(item, Mapping)
        )

        return cls(
            kubernetes_version=str(record["kubernetes_version"]),
            source_path=str(record["source_path"]),
            source_url=(
                str(record["source_url"])
                if record.get("source_url")
                else None
            ),
            start_line=_optional_int(record.get("start_line")),
            end_line=_optional_int(record.get("end_line")),
            source_repository=(
                str(record["source_repository"])
                if record.get("source_repository")
                else None
            ),
            source_ref=(
                str(record["source_ref"])
                if record.get("source_ref")
                else None
            ),
            source_ranges=ranges,
        )

    @property
    def label(self) -> str:
        """Human-readable citation label, including the source line range."""
        location = self.source_path
        if self.start_line is not None and self.end_line is not None:
            location = f"{location}:{self.start_line}-{self.end_line}"
        elif self.start_line is not None:
            location = f"{location}:{self.start_line}"
        return f"Kubernetes v{self.kubernetes_version} — {location}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "kubernetes_version": self.kubernetes_version,
            "source_repository": self.source_repository,
            "source_ref": self.source_ref,
            "source_path": self.source_path,
            "source_url": self.source_url,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "source_ranges": [dict(item) for item in self.source_ranges],
        }


@dataclass(frozen=True)
class RetrievedChunk:
    """One ranked chunk, including retrieval signals and its citation."""

    rank: int
    chunk_id: str
    document_id: str
    title: str
    kubernetes_version: str
    score: float
    dense_similarity: float | None
    dense_rank: int | None
    bm25_score: float | None
    bm25_rank: int | None
    text: str
    citation: DocumentationCitation
    topic: str | None = None

    @classmethod
    def from_fused_entry(
        cls,
        rank: int,
        entry: Mapping[str, Any],
    ) -> "RetrievedChunk":
        record = entry["record"]
        return cls(
            rank=rank,
            chunk_id=str(record["chunk_id"]),
            document_id=str(record["document_id"]),
            title=str(record.get("title") or record["document_id"]),
            kubernetes_version=str(record["kubernetes_version"]),
            score=float(entry["rrf_score"]),
            dense_similarity=_optional_float(entry.get("dense_similarity")),
            dense_rank=_optional_int(entry.get("dense_rank")),
            bm25_score=_optional_float(entry.get("bm25_score")),
            bm25_rank=_optional_int(entry.get("bm25_rank")),
            text=str(record["text"]),
            citation=DocumentationCitation.from_record(record),
            topic=(str(record["topic"]) if record.get("topic") else None),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "topic": self.topic,
            "kubernetes_version": self.kubernetes_version,
            # The primary score is the Reciprocal Rank Fusion score.
            "score": self.score,
            "rrf_score": self.score,
            "dense_similarity": self.dense_similarity,
            "dense_rank": self.dense_rank,
            "bm25_score": self.bm25_score,
            "bm25_rank": self.bm25_rank,
            "text": self.text,
            "citation": self.citation.to_dict(),
        }


@dataclass(frozen=True)
class RAGQueryResult:
    """Complete result for one version-filtered hybrid retrieval request."""

    query: str
    kubernetes_version: str
    retrieval_method: str
    top_k: int
    candidate_k: int
    rrf_k: int
    chunks: tuple[RetrievedChunk, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "kubernetes_version": self.kubernetes_version,
            "retrieval_method": self.retrieval_method,
            "top_k": self.top_k,
            "candidate_k": self.candidate_k,
            "rrf_k": self.rrf_k,
            "result_count": len(self.chunks),
            "chunks": [chunk.to_dict() for chunk in self.chunks],
        }
