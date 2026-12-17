"""Run the provisional OpsPilot document-level retrieval benchmark.

Uses the existing RAGRetriever and either the 35 development questions or
15 held-out questions. Does not modify benchmark datasets, qrels, embeddings,
or RAG code.

Important:
- Qrels are provisional document-level relevance judgments.
- Retrieved chunks are grouped by document_id.
- A document's rank is the rank of its first retrieved chunk.
- Unjudged documents are treated as non-relevant for this provisional run.
- Do not use holdout results to tune the retriever.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rag.retriever import RAGRetriever


BENCHMARK_PATH = (
    ROOT / "docs" / "research" / "rag-benchmark"
    / "benchmark_master_50.jsonl"
)

QRELS_PATH = (
    ROOT / "docs" / "research" / "rag-benchmark"
    / "provisional_qrels_source_candidates.jsonl"
)

OUTPUT_DIR = ROOT / "artifacts" / "evaluation" / "rag-retrieval"
EXPECTED_QUESTION_COUNTS = {
    "development": 35,
    "holdout": 15,
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL file and validate that every row is an object."""
    if not path.is_file():
        raise FileNotFoundError(f"Required file not found: {path}")

    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON in {path}, line {line_number}: {exc}"
                ) from exc
            if not isinstance(item, dict):
                raise ValueError(
                    f"Expected a JSON object in {path}, line {line_number}."
                )
            rows.append(item)
    return rows


def percentile_nearest_rank(values: list[float], percentile: float) -> float:
    """Calculate a percentile using the nearest-rank method."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil((percentile / 100.0) * len(ordered)) - 1)
    return round(ordered[index], 3)


def calculate_dcg(grades: list[int]) -> float:
    """Calculate discounted cumulative gain using graded relevance."""
    return sum(
        (2**grade - 1) / math.log2(rank + 1)
        for rank, grade in enumerate(grades, start=1)
    )


def calculate_metrics(
    ranked_document_ids: list[str],
    relevance_grades: dict[str, int],
) -> dict[str, float]:
    """Calculate document-level retrieval metrics."""
    relevant_documents = {
        document_id
        for document_id, grade in relevance_grades.items()
        if grade > 0
    }
    if not relevant_documents:
        raise ValueError(
            "A benchmark question has no relevant candidate documents."
        )

    top_5 = ranked_document_ids[:5]
    top_10 = ranked_document_ids[:10]
    relevant_top_5 = sum(
        1 for document_id in top_5
        if document_id in relevant_documents
    )

    # Keep the original benchmark definition for comparability.
    precision_at_5 = relevant_top_5 / 5
    recall_at_5 = relevant_top_5 / len(relevant_documents)

    reciprocal_rank = 0.0
    for rank, document_id in enumerate(top_10, start=1):
        if document_id in relevant_documents:
            reciprocal_rank = 1.0 / rank
            break

    retrieved_grades = [
        relevance_grades.get(document_id, 0)
        for document_id in top_10
    ]
    ideal_grades = sorted(relevance_grades.values(), reverse=True)[:10]
    dcg = calculate_dcg(retrieved_grades)
    ideal_dcg = calculate_dcg(ideal_grades)
    ndcg_at_10 = dcg / ideal_dcg if ideal_dcg > 0 else 0.0

    return {
        "precision_at_5": round(precision_at_5, 6),
        "recall_at_5": round(recall_at_5, 6),
        "mrr_at_10": round(reciprocal_rank, 6),
        "ndcg_at_10": round(ndcg_at_10, 6),
    }


def load_dataset(
    split: str,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """Load one question split and its provisional relevance judgments."""
    if split not in EXPECTED_QUESTION_COUNTS:
        raise ValueError(
            f"Unsupported split {split!r}; choose one of "
            f"{', '.join(EXPECTED_QUESTION_COUNTS)}."
        )

    questions = read_jsonl(BENCHMARK_PATH)
    qrels = read_jsonl(QRELS_PATH)

    question_by_id: dict[str, dict[str, Any]] = {}
    for question in questions:
        question_id = question.get("question_id")
        if not question_id or question_id in question_by_id:
            raise ValueError(f"Missing or duplicate question_id: {question_id}")
        question_by_id[question_id] = question

    relevance: dict[str, dict[str, int]] = defaultdict(dict)
    for row in qrels:
        question_id = row.get("question_id")
        if question_id not in question_by_id:
            raise ValueError(f"Qrels reference an unknown question: {question_id}")

        question = question_by_id[question_id]
        if row.get("split") != question.get("split"):
            raise ValueError(f"Split mismatch for question {question_id}.")

        expected_version = str(question.get("retrieval_version_filter"))
        qrels_version = str(row.get("kubernetes_version"))
        if expected_version != qrels_version:
            raise ValueError(
                f"Kubernetes version mismatch for {question_id}: "
                f"{expected_version} != {qrels_version}"
            )

        document_id = row.get("candidate_document_id")
        if not document_id:
            raise ValueError(f"Missing candidate_document_id for {question_id}.")

        try:
            grade = int(row["candidate_relevance_grade"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid candidate_relevance_grade for {question_id}."
            ) from exc
        if grade not in (0, 1, 2):
            raise ValueError(f"Unexpected relevance grade {grade} for {question_id}.")

        previous_grade = relevance[question_id].get(document_id, 0)
        relevance[question_id][document_id] = max(previous_grade, grade)

    selected_questions = [
        question for question in questions
        if question.get("split") == split
    ]
    selected_questions.sort(key=lambda question: question["question_id"])

    expected_count = EXPECTED_QUESTION_COUNTS[split]
    if len(selected_questions) != expected_count:
        raise ValueError(
            f"Expected exactly {expected_count} {split} questions, "
            f"but found {len(selected_questions)}."
        )

    selected_relevance: dict[str, dict[str, int]] = {}
    for question in selected_questions:
        question_id = question["question_id"]
        if question_id not in relevance:
            raise ValueError(f"No relevance judgments found for {question_id}.")
        if not question.get("question"):
            raise ValueError(f"Missing question text for {question_id}.")
        if not any(grade > 0 for grade in relevance[question_id].values()):
            raise ValueError(
                f"No positive relevance judgments found for {question_id}."
            )
        selected_relevance[question_id] = dict(relevance[question_id])

    return selected_questions, selected_relevance


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Run the OpsPilot document-level retrieval benchmark."
    )
    parser.add_argument(
        "--split",
        choices=tuple(EXPECTED_QUESTION_COUNTS),
        default="development",
        help="Question split to evaluate (default: development).",
    )
    parser.add_argument(
        "--candidate-k",
        type=int,
        default=100,
        help="Number of dense/BM25 candidates per retrieval channel.",
    )
    parser.add_argument(
        "--chunk-top-k",
        type=int,
        default=50,
        help="Number of fused chunks returned before document grouping.",
    )
    parser.add_argument(
        "--rrf-k",
        type=int,
        default=60,
        help="Reciprocal Rank Fusion constant.",
    )

    args = parser.parse_args()

    if args.candidate_k < 1 or args.chunk_top_k < 1:
        parser.error("candidate-k and chunk-top-k must be positive.")
    if args.chunk_top_k > args.candidate_k * 2:
        parser.error(
            "chunk-top-k cannot exceed twice candidate-k because "
            "the fused ranking combines two candidate lists."
        )
    if args.rrf_k < 1:
        parser.error("rrf-k must be positive.")

    questions, relevance = load_dataset(args.split)

    print("=" * 65)
    print("OpsPilot RAG Retrieval Benchmark")
    print("=" * 65)
    print("Split:", args.split)
    print("Questions:", len(questions))
    print("Candidate documents:", sum(
        len(relevance[q["question_id"]]) for q in questions
    ))
    print("Candidate K:", args.candidate_k)
    print("Retrieved chunks:", args.chunk_top_k)
    print("RRF K:", args.rrf_k)
    print("Judgment status: PROVISIONAL")
    if args.split == "holdout":
        print("Protocol: held-out evaluation; do not use for tuning.")
    print()

    print("Loading the existing RAG retriever and index...")
    retriever = RAGRetriever(
        candidate_k=args.candidate_k,
        rrf_k=args.rrf_k,
    )

    # Warm-up query is intentionally excluded from latency measurements.
    warmup_question = questions[0]
    retriever.retrieve(
        query=warmup_question["question"],
        kubernetes_version=str(warmup_question["retrieval_version_filter"]),
        top_k=args.chunk_top_k,
        candidate_k=args.candidate_k,
        rrf_k=args.rrf_k,
    )
    print("Warm-up completed.")
    print()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    split_label = "dev" if args.split == "development" else "holdout"
    results_path = OUTPUT_DIR / f"retrieval-{split_label}-{run_id}-queries.jsonl"
    summary_path = OUTPUT_DIR / f"retrieval-{split_label}-{run_id}-summary.json"

    results: list[dict[str, Any]] = []
    latencies: list[float] = []

    with results_path.open("w", encoding="utf-8") as output_file:
        for index, question in enumerate(questions, start=1):
            question_id = question["question_id"]
            query = question["question"]
            version = str(question["retrieval_version_filter"])

            start = time.perf_counter()
            retrieval_result = retriever.retrieve(
                query=query,
                kubernetes_version=version,
                top_k=args.chunk_top_k,
                candidate_k=args.candidate_k,
                rrf_k=args.rrf_k,
            )
            latency_ms = (time.perf_counter() - start) * 1000.0
            latencies.append(latency_ms)

            # Each document keeps the position of its first retrieved chunk.
            first_hit_by_document: dict[str, dict[str, Any]] = {}
            for chunk in retrieval_result.chunks:
                if chunk.document_id not in first_hit_by_document:
                    first_hit_by_document[chunk.document_id] = {
                        "document_id": chunk.document_id,
                        "first_chunk_rank": chunk.rank,
                        "first_chunk_id": chunk.chunk_id,
                        "first_chunk_score": chunk.score,
                    }

            ranked_documents = list(first_hit_by_document.values())
            ranked_document_ids = [
                item["document_id"] for item in ranked_documents
            ]
            question_relevance = relevance[question_id]
            metrics = calculate_metrics(
                ranked_document_ids=ranked_document_ids,
                relevance_grades=question_relevance,
            )
            retrieved_chunks = [
                chunk.to_dict() for chunk in retrieval_result.chunks
            ]

            result_record = {
                "question_id": question_id,
                "split": args.split,
                "scenario_id": question.get("scenario_id"),
                "question_type": question.get("question_type"),
                "question": query,
                "kubernetes_version": version,
                "answerability": question.get("answerability"),
                "retrieval_method": retrieval_result.retrieval_method,
                "latency_ms": round(latency_ms, 3),
                "metrics": metrics,
                "relevance_judgment_status": "provisional",
                "relevant_candidate_documents": question_relevance,
                "ranked_documents": ranked_documents[:10],
                "retrieved_chunks": retrieved_chunks,
            }
            results.append(result_record)
            output_file.write(
                json.dumps(result_record, ensure_ascii=False) + "\n"
            )
            output_file.flush()

            print(
                f"[{index:02d}/{len(questions)}] {question_id} | "
                f"P@5={metrics['precision_at_5']:.3f} | "
                f"R@5={metrics['recall_at_5']:.3f} | "
                f"MRR@10={metrics['mrr_at_10']:.3f} | "
                f"nDCG@10={metrics['ndcg_at_10']:.3f} | "
                f"{latency_ms:.1f} ms"
            )

    metric_names = [
        "precision_at_5",
        "recall_at_5",
        "mrr_at_10",
        "ndcg_at_10",
    ]
    macro_metrics = {
        name: round(
            statistics.fmean(record["metrics"][name] for record in results),
            6,
        )
        for name in metric_names
    }

    limitations = [
        "Relevance judgments are provisional document-level candidates.",
        "Recall is measured only against the currently judged candidate documents.",
        "Unjudged documents are treated as non-relevant.",
        "Results are not final passage-level benchmark scores.",
        f"Only the {args.split} split was evaluated.",
    ]
    if args.split == "holdout":
        limitations.append(
            "Holdout scores must not be used to tune the retriever; "
            "relevance judgments remain provisional."
        )

    summary = {
        "benchmark_id": "OpsPilot-RAG-50-v0.1",
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "split": args.split,
        "evaluation_role": (
            "held-out evaluation; not for tuning"
            if args.split == "holdout"
            else "development evaluation"
        ),
        "question_count": len(results),
        "evaluation_unit": (
            "document_id, ranked by the first occurrence "
            "of its retrieved chunk"
        ),
        "relevance_judgment_status": "provisional",
        "unjudged_documents_treated_as_non_relevant": True,
        "aggregation": "macro-average across questions",
        "configuration": {
            "retrieval_method": "hybrid_rrf",
            "candidate_k": args.candidate_k,
            "chunk_top_k": args.chunk_top_k,
            "rrf_k": args.rrf_k,
            "warmup_queries_excluded_from_latency": 1,
        },
        "metrics": macro_metrics,
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 3),
            "p50": percentile_nearest_rank(latencies, 50),
            "p95": percentile_nearest_rank(latencies, 95),
        },
        "limitations": limitations,
        "query_results_file": results_path.name,
    }

    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print()
    print("=" * 65)
    print("BENCHMARK COMPLETED")
    print("=" * 65)
    for name, value in macro_metrics.items():
        print(f"{name}: {value:.4f}")
    print("Latency mean:", summary["latency_ms"]["mean"], "ms")
    print("Latency p50:", summary["latency_ms"]["p50"], "ms")
    print("Latency p95:", summary["latency_ms"]["p95"], "ms")
    print()
    print("Query results:", results_path.relative_to(ROOT))
    print("Summary:", summary_path.relative_to(ROOT))
    print()
    print("WARNING: Results use provisional relevance judgments.")
    if args.split == "holdout":
        print("IMPORTANT: Do not use holdout results to tune retrieval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
