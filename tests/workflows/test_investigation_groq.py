from typing import Any

from workflows.investigation import build_investigation_graph


class FakeEQGReport:
    def to_dict(self):
        return {
            "scenario_id": "SC-01",
            "snapshot_id": "SNAP-1",
            "incident_id": "INC-1",
            "decision": "SUFFICIENT",
            "permission": "confirmed_diagnosis_allowed_subject_to_claim_validation",
            "explanation": "All checks passed.",
            "dimensions": {},
            "issues": [],
            "recommended_next_steps": [],
        }


class FakeRetriever:
    def retrieve(self, query, kubernetes_version, *, top_k=5):
        class Result:
            def to_dict(self):
                return {
                    "retrieval_method": "fake_hybrid",
                    "kubernetes_version": kubernetes_version,
                    "chunks": [
                        {
                            "chunk_id": "DOC-1",
                            "title": "Pod Lifecycle",
                            "kubernetes_version": kubernetes_version,
                            "text": "Pod restart backoff documentation.",
                            "citation": {
                                "label": "Kubernetes v1.37",
                                "source_path": "pod-lifecycle.md",
                                "source_url": "https://example.test/pod-lifecycle.md",
                                "start_line": 1,
                                "end_line": 5,
                                "kubernetes_version": kubernetes_version,
                            },
                        }
                    ],
                }
        return Result()


class FakeDiagnosisService:
    def generate_report(self, **kwargs):
        eqg = kwargs["eqg_report"]
        return {
            "schema_version": "1.0",
            "report_id": "RPT-1",
            "incident": {
                "incident_id": eqg["incident_id"],
                "snapshot_id": eqg["snapshot_id"],
                "scenario_id": eqg["scenario_id"],
                "kubernetes_version": kwargs["kubernetes_version"],
            },
            "eqg": {
                "decision": eqg["decision"],
                "permission": eqg["permission"],
            },
            "diagnosis": {
                "assessment_type": "candidate_diagnosis",
                "summary": "The Pod has a CrashLoopBackOff container.",
                "summary_evidence_ids": ["E-1"],
                "summary_documentation_chunk_ids": ["DOC-1"],
                "observed_facts": [
                    {"claim": "The container is waiting.", "evidence_ids": ["E-1"]}
                ],
                "hypotheses": [
                    {
                        "claim": "The application may exit during startup.",
                        "rationale": "Repeated restarts are consistent with this.",
                        "confidence": "medium",
                        "evidence_ids": ["E-1"],
                        "documentation_chunk_ids": ["DOC-1"],
                    }
                ],
                "recommendations": [
                    {
                        "action": "Inspect container logs.",
                        "category": "investigation",
                        "rationale": "Logs may clarify the process exit.",
                        "evidence_ids": ["E-1"],
                        "documentation_chunk_ids": ["DOC-1"],
                        "requires_human_approval": False,
                    }
                ],
                "unknowns": ["The exact application error is unknown."],
            },
        }


def test_graph_generates_and_validates_diagnosis(monkeypatch):
    import workflows.investigation as module
    monkeypatch.setattr(module, "evaluate_snapshot", lambda *args, **kwargs: FakeEQGReport())

    graph = build_investigation_graph(FakeRetriever(), FakeDiagnosisService())
    result = graph.invoke(
        {
            "snapshot": {"snapshot_id": "SNAP-1"},
            "evidence_items": [
                {
                    "evidence_id": "E-1",
                    "incident_id": "INC-1",
                    "snapshot_id": "SNAP-1",
                    "source_type": "pod_status",
                }
            ],
            "scenario": "SC-01",
            "retrieval_query": "CrashLoopBackOff",
            "kubernetes_version": "1.37",
            "freshness_policy": {},
        }
    )

    assert result["status"] == "DIAGNOSIS_REPORT_VALIDATED"
    assert result["report_validation"]["passed"] is True
    assert result["diagnosis_report"]["report_id"] == "RPT-1"
