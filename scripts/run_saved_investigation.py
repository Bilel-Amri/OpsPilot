from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from diagnosis.service import GroqDiagnosisService
from rag.retriever import RAGRetriever
from workflows.investigation import build_investigation_graph


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run EQG -> version-aware RAG -> Groq diagnosis -> report validation."
    )
    parser.add_argument("--collection-dir", required=True, help="Directory containing evidence-snapshot.json and evidence-items.json")
    parser.add_argument("--scenario", required=True, help="Scenario YAML path")
    parser.add_argument("--kubernetes-version", choices=["1.36", "1.37"], required=True)
    parser.add_argument("--query", required=True, help="Documentation retrieval query")
    parser.add_argument("--expected-pod-uid", default=None)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--max-age-pod-inventory", type=int, default=300)
    parser.add_argument("--max-age-pod-status", type=int, default=180)
    parser.add_argument("--max-age-pod-logs", type=int, default=900)
    parser.add_argument("--max-age-pod-events", type=int, default=600)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    collection_dir = Path(args.collection_dir)
    snapshot_path = collection_dir / "evidence-snapshot.json"
    evidence_path = collection_dir / "evidence-items.json"

    if not snapshot_path.is_file() or not evidence_path.is_file():
        raise FileNotFoundError(
            f"Expected both evidence-snapshot.json and evidence-items.json in {collection_dir}"
        )

    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    evidence_items = json.loads(evidence_path.read_text(encoding="utf-8"))
    if not isinstance(evidence_items, list):
        raise ValueError("evidence-items.json must contain a JSON array")

    cluster_version = str(snapshot.get("cluster_version") or "")
    if cluster_version and not cluster_version.startswith(args.kubernetes_version):
        raise ValueError(
            f"Snapshot cluster version {cluster_version} does not match requested "
            f"documentation version {args.kubernetes_version}"
        )

    retriever = RAGRetriever()
    diagnosis_service = GroqDiagnosisService()
    graph = build_investigation_graph(
        retriever,
        diagnosis_service=diagnosis_service,
    )

    result = graph.invoke(
        {
            "snapshot": snapshot,
            "evidence_items": evidence_items,
            "scenario": args.scenario,
            "retrieval_query": args.query,
            "kubernetes_version": args.kubernetes_version,
            "freshness_policy": {
                "max_age_seconds_by_source": {
                    "pod_inventory": args.max_age_pod_inventory,
                    "pod_status": args.max_age_pod_status,
                    "pod_logs": args.max_age_pod_logs,
                    "pod_events": args.max_age_pod_events,
                },
                "expected_pod_uid": args.expected_pod_uid,
            },
            "top_k": args.top_k,
        }
    )

    print("WORKFLOW STATUS:", result.get("status"))
    print("EQG DECISION:", result.get("decision"))
    print("MESSAGE:", result.get("workflow_message"))

    report = result.get("diagnosis_report")
    validation = result.get("report_validation")
    if report:
        diagnosis = report["diagnosis"]
        print("REPORT ID:", report["report_id"])
        print("ASSESSMENT:", diagnosis["assessment_type"])
        print("SUMMARY:", diagnosis["summary"])
        print("HYPOTHESES:", len(diagnosis["hypotheses"]))
        print("RECOMMENDATIONS:", len(diagnosis["recommendations"]))
    if validation:
        print("REPORT VALIDATION:", validation.get("status"))
        print("VALIDATION ERRORS:", json.dumps(validation.get("errors", []), indent=2))

    if report and validation and validation.get("passed"):
        output_dir = Path("artifacts/reports")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{report['report_id']}.json"
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        validation_path = output_dir / f"{report['report_id']}.validation.json"
        validation_path.write_text(json.dumps(validation, indent=2), encoding="utf-8")
        print("REPORT SAVED:", output_path)
        print("VALIDATION SAVED:", validation_path)
        return 0

    if result.get("status") == "BLOCKED":
        print("No diagnosis was generated because EQG blocked the evidence.")
        return 2
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"INVESTIGATION FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
