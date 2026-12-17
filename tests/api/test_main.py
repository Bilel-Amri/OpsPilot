import json
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as api


class FakeGraph:
    def invoke(self, state):
        assert state["freshness_policy"]["expected_pod_uid"] == "POD-UID-TEST"
        assert len(state["evidence_items"]) == 1

        report = {
            "schema_version": "1.0",
            "report_id": "RPT-API-TEST-001",
            "incident": {
                "incident_id": "INC-API-TEST",
                "snapshot_id": "SNAP-API-TEST",
                "scenario_id": "SC-01",
                "kubernetes_version": "1.37",
            },
            "eqg": {
                "decision": "SUFFICIENT",
                "permission": (
                    "confirmed_diagnosis_allowed_subject_to_claim_validation"
                ),
            },
            "diagnosis": {
                "assessment_type": "candidate_diagnosis",
                "summary": "Test report only.",
            },
        }

        return {
            "status": "DIAGNOSIS_REPORT_VALIDATED",
            "workflow_message": "Test workflow completed.",
            "decision": "SUFFICIENT",
            "eqg_report": {"decision": "SUFFICIENT"},
            "diagnosis_report": report,
            "report_validation": {
                "passed": True,
                "status": "passed",
                "errors": [],
            },
            "documentation_result": {
                "retrieval_method": "fake_hybrid",
                "chunks": [{"chunk_id": "DOC-TEST"}],
            },
        }


def prepare_test_paths(tmp_path, monkeypatch):
    collections_dir = tmp_path / "collections"
    collection_dir = collections_dir / "INC-API-TEST"
    collection_dir.mkdir(parents=True)

    snapshot = {
        "incident_id": "INC-API-TEST",
        "snapshot_id": "SNAP-API-TEST",
    }
    evidence = [
        {
            "evidence_id": "E-API-TEST",
            "incident_id": "INC-API-TEST",
            "snapshot_id": "SNAP-API-TEST",
            "pod_uid": "POD-UID-TEST",
        }
    ]

    (collection_dir / "evidence-snapshot.json").write_text(
        json.dumps(snapshot),
        encoding="utf-8",
    )
    (collection_dir / "evidence-items.json").write_text(
        json.dumps(evidence),
        encoding="utf-8",
    )

    scenario = tmp_path / "scenario.yaml"
    scenario.write_text("scenario_id: SC-01\n", encoding="utf-8")

    monkeypatch.setattr(api, "COLLECTIONS_DIR", collections_dir)
    monkeypatch.setattr(api, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(api, "INVESTIGATIONS_DIR", tmp_path / "investigations")
    monkeypatch.setattr(api, "SCENARIO_PATHS", {"SC-01": scenario})


def test_health_ready_when_components_initialize(monkeypatch):
    monkeypatch.setattr(api, "RAGRetriever", lambda: object())
    monkeypatch.setattr(api, "GroqDiagnosisService", lambda: object())
    monkeypatch.setattr(
        api,
        "build_investigation_graph",
        lambda retriever, diagnosis_service=None: FakeGraph(),
    )
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    with TestClient(api.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["components"]["investigation_graph"] is True


def test_post_investigation_and_get_report(tmp_path, monkeypatch):
    prepare_test_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(api, "RAGRetriever", lambda: object())
    monkeypatch.setattr(api, "GroqDiagnosisService", lambda: object())
    monkeypatch.setattr(
        api,
        "build_investigation_graph",
        lambda retriever, diagnosis_service=None: FakeGraph(),
    )
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    with TestClient(api.app) as client:
        response = client.post(
            "/api/v1/investigations",
            json={
                "collection_id": "INC-API-TEST",
                "scenario_id": "SC-01",
                "kubernetes_version": "1.37",
                "query": "CrashLoopBackOff diagnosis",
            },
        )

        assert response.status_code == 200
        result = response.json()
        assert result["status"] == "completed"
        assert result["eqg_decision"] == "SUFFICIENT"
        assert result["report_id"] == "RPT-API-TEST-001"
        assert result["retrieved_chunk_count"] == 1

        investigation_response = client.get(
            f"/api/v1/investigations/{result['investigation_id']}"
        )
        assert investigation_response.status_code == 200
        assert investigation_response.json()["status"] == "completed"

        report_response = client.get("/api/v1/reports/RPT-API-TEST-001")
        assert report_response.status_code == 200
        assert report_response.json()["validation"]["passed"] is True

    assert (tmp_path / "reports" / "RPT-API-TEST-001.json").is_file()
    assert (
        tmp_path / "reports" / "RPT-API-TEST-001.validation.json"
    ).is_file()


def test_rejects_collection_path_traversal(monkeypatch):
    monkeypatch.setattr(api, "RAGRetriever", lambda: object())
    monkeypatch.setattr(api, "GroqDiagnosisService", lambda: object())
    monkeypatch.setattr(
        api,
        "build_investigation_graph",
        lambda retriever, diagnosis_service=None: FakeGraph(),
    )
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    with TestClient(api.app) as client:
        response = client.post(
            "/api/v1/investigations",
            json={
                "collection_id": "INC-../../secrets",
                "scenario_id": "SC-01",
                "kubernetes_version": "1.37",
            },
        )

    assert response.status_code == 422


def test_rejects_collection_with_multiple_pod_uids(tmp_path, monkeypatch):
    prepare_test_paths(tmp_path, monkeypatch)
    collection_file = (
        tmp_path / "collections" / "INC-API-TEST" / "evidence-items.json"
    )
    evidence = json.loads(collection_file.read_text(encoding="utf-8"))
    evidence.append(
        {
            "evidence_id": "E-OTHER",
            "incident_id": "INC-API-TEST",
            "snapshot_id": "SNAP-API-TEST",
            "pod_uid": "ANOTHER-POD-UID",
        }
    )
    collection_file.write_text(json.dumps(evidence), encoding="utf-8")

    monkeypatch.setattr(api, "RAGRetriever", lambda: object())
    monkeypatch.setattr(api, "GroqDiagnosisService", lambda: object())
    monkeypatch.setattr(
        api,
        "build_investigation_graph",
        lambda retriever, diagnosis_service=None: FakeGraph(),
    )
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    with TestClient(api.app) as client:
        response = client.post(
            "/api/v1/investigations",
            json={
                "collection_id": "INC-API-TEST",
                "scenario_id": "SC-01",
                "kubernetes_version": "1.37",
                "query": "CrashLoopBackOff diagnosis",
            },
        )

    assert response.status_code == 422
    assert "exactly one target Pod UID" in response.json()["detail"]
