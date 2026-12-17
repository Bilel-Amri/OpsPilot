"""Tests for the reusable OpsPilot documentation RAG retriever."""

from __future__ import annotations

import numpy as np
import pytest

from rag import retriever as retriever_module
from rag.retriever import RAGRetriever
from scripts import search_hybrid


class FakeTokenizer:
    def __call__(
        self,
        text: str,
        *,
        add_special_tokens: bool = True,
        truncation: bool = False,
    ) -> dict[str, list[int]]:
        del text, add_special_tokens, truncation
        return {"input_ids": [101, 102, 103]}


class FakeEmbeddingModel:
    """Small deterministic stand-in; no model download is needed in tests."""

    tokenizer = FakeTokenizer()
    max_seq_length = 512

    def encode(
        self,
        texts: list[str],
        *,
        normalize_embeddings: bool,
        convert_to_numpy: bool,
        show_progress_bar: bool,
    ) -> np.ndarray:
        del texts, normalize_embeddings, convert_to_numpy, show_progress_bar
        vector = np.zeros(384, dtype=np.float32)
        vector[0] = 1.0
        return np.asarray([vector], dtype=np.float32)


def sample_index() -> tuple[np.ndarray, list[dict[str, object]]]:
    embeddings = np.zeros((2, 384), dtype=np.float32)
    embeddings[0, 1] = 1.0  # Kubernetes v1.36 chunk
    embeddings[1, 0] = 1.0  # Kubernetes v1.37 chunk

    records: list[dict[str, object]] = [
        {
            "chunk_id": "kubernetes-v1.36-demo::chunk-00001",
            "document_id": "kubernetes-v1.36-demo",
            "title": "A v1.36 example",
            "kubernetes_version": "1.36",
            "source_repository": "kubernetes/website",
            "source_ref": "test-v1.36",
            "source_path": "content/en/docs/v1.36-example.md",
            "source_url": "https://example.invalid/v1.36-example.md",
            "text": "node scheduling and service networking",
            "start_line": 4,
            "end_line": 9,
            "source_ranges": [
                {"source_kind": "paragraph", "start_line": 4, "end_line": 9}
            ],
            "embedding_row": 0,
        },
        {
            "chunk_id": "kubernetes-v1.37-demo::chunk-00001",
            "document_id": "kubernetes-v1.37-demo",
            "title": "Pod lifecycle and CrashLoopBackOff",
            "kubernetes_version": "1.37",
            "source_repository": "kubernetes/website",
            "source_ref": "test-v1.37",
            "source_path": "content/en/docs/concepts/workloads/pods/pod-lifecycle.md",
            "source_url": "https://example.invalid/pod-lifecycle.md",
            "text": (
                "CrashLoopBackOff is a waiting reason when a container "
                "repeatedly exits and Kubernetes delays restarting it."
            ),
            "topic": "pod-lifecycle",
            "start_line": 20,
            "end_line": 28,
            "source_ranges": [
                {"source_kind": "paragraph", "start_line": 20, "end_line": 24},
                {"source_kind": "paragraph", "start_line": 26, "end_line": 28},
            ],
            "embedding_row": 1,
        },
    ]
    return embeddings, records


def make_retriever() -> RAGRetriever:
    embeddings, records = sample_index()
    return RAGRetriever(
        embeddings=embeddings,
        records=records,
        model=FakeEmbeddingModel(),
    )


def test_retrieve_filters_by_version_and_returns_citation_metadata() -> None:
    retriever = make_retriever()

    result = retriever.retrieve(
        "What does CrashLoopBackOff mean?",
        "1.37",
        top_k=1,
    )

    assert result.kubernetes_version == "1.37"
    assert result.retrieval_method == "hybrid_rrf"
    assert len(result.chunks) == 1

    chunk = result.chunks[0]
    assert chunk.kubernetes_version == "1.37"
    assert chunk.chunk_id == "kubernetes-v1.37-demo::chunk-00001"
    assert chunk.score > 0
    assert chunk.dense_similarity is not None
    assert chunk.dense_rank == 1
    assert chunk.citation.source_path.endswith("pod-lifecycle.md")
    assert chunk.citation.start_line == 20
    assert chunk.citation.end_line == 28
    assert len(chunk.citation.source_ranges) == 2

    serialized = result.to_dict()
    assert serialized["chunks"][0]["score"] == chunk.score
    assert serialized["chunks"][0]["citation"]["kubernetes_version"] == "1.37"
    assert serialized["chunks"][0]["citation"]["source_ranges"][0]["start_line"] == 20


def test_retrieve_rejects_unindexed_version() -> None:
    retriever = make_retriever()

    with pytest.raises(ValueError, match="Indexed versions: 1.36, 1.37"):
        retriever.retrieve("CrashLoopBackOff", "1.35")


def test_retrieve_rejects_blank_query() -> None:
    retriever = make_retriever()

    with pytest.raises(ValueError, match="query must be a non-empty string"):
        retriever.retrieve("   ", "1.37")


def test_retrieve_rejects_top_k_greater_than_candidate_k() -> None:
    retriever = make_retriever()

    with pytest.raises(ValueError, match="top_k cannot be greater than candidate_k"):
        retriever.retrieve("CrashLoopBackOff", "1.37", top_k=5, candidate_k=4)


def test_constructor_rejects_misaligned_embeddings_and_metadata() -> None:
    embeddings, records = sample_index()

    with pytest.raises(ValueError, match="does not match the metadata record count"):
        RAGRetriever(
            embeddings=embeddings[:1],
            records=records,
            model=FakeEmbeddingModel(),
        )


def test_index_and_model_are_loaded_once_per_retriever(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings, records = sample_index()
    model = FakeEmbeddingModel()
    calls = {"index": 0, "model": 0}

    def fake_load_index() -> tuple[np.ndarray, list[dict[str, object]]]:
        calls["index"] += 1
        return embeddings, records

    def fake_load_model(model_name: str) -> FakeEmbeddingModel:
        assert model_name == search_hybrid.MODEL_NAME
        calls["model"] += 1
        return model

    monkeypatch.setattr(search_hybrid, "load_index", fake_load_index)
    monkeypatch.setattr(retriever_module, "_load_sentence_transformer", fake_load_model)

    retriever = RAGRetriever()
    retriever.retrieve("CrashLoopBackOff", "1.37", top_k=1)
    retriever.retrieve("CrashLoopBackOff", "1.37", top_k=1)

    assert calls == {"index": 1, "model": 1}
