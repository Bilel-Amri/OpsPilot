import json
from types import SimpleNamespace

import pytest

from diagnosis.service import GroqDiagnosisService
from diagnosis.validator import validate_diagnosis_report


class FakeCompletions:
    def __init__(self, output):
        self.output = output
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        message = SimpleNamespace(content=json.dumps(self.output), refusal=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class FakeGroq:
    def __init__(self, output):
        self.completions = FakeCompletions(output)
        self.chat = SimpleNamespace(completions=self.completions)


def make_output():
    return {
        "assessment_type": "candidate_diagnosis",
        "summary": "The container is repeatedly restarting and is in CrashLoopBackOff.",
        "summary_evidence_ids": ["E-1"],
        "summary_documentation_chunk_ids": ["DOC-1"],
        "observed_facts": [
            {
                "claim": "The container state is Waiting with reason CrashLoopBackOff.",
                "evidence_ids": ["E-1"],
            }
        ],
        "hypotheses": [
            {
                "claim": "The application process may be exiting during startup.",
                "rationale": "The restart history is consistent with repeated process exits.",
                "confidence": "medium",
                "evidence_ids": ["E-1"],
                "documentation_chunk_ids": ["DOC-1"],
            }
        ],
        "recommendations": [
            {
                "action": "Inspect the current and previous container logs.",
                "category": "investigation",
                "rationale": "The logs may expose the application-level failure.",
                "evidence_ids": ["E-1"],
                "documentation_chunk_ids": ["DOC-1"],
                "requires_human_approval": False,
            }
        ],
        "unknowns": ["The exact application exit cause is not yet established."],
    }


def make_context(decision="SUFFICIENT"):
    permissions = {
        "SUFFICIENT": "confirmed_diagnosis_allowed_subject_to_claim_validation",
        "PARTIAL": "tentative_hypotheses_only",
        "STALE": "request_new_evidence_collection",
    }
    eqg = {
        "incident_id": "INC-1",
        "snapshot_id": "SNAP-1",
        "scenario_id": "SC-01",
        "decision": decision,
        "permission": permissions[decision],
    }
    evidence = [
        {
            "evidence_id": "E-1",
            "incident_id": "INC-1",
            "snapshot_id": "SNAP-1",
            "source_type": "pod_status",
            "tool_name": "get_pod_status",
            "namespace": "opspilot-lab",
            "pod_name": "demo-sc01-test",
            "pod_uid": "uid-1",
            "container_name": "api",
            "collected_at": "2026-11-23T10:00:00Z",
            "payload": {"state": {"type": "waiting", "reason": "CrashLoopBackOff"}},
        }
    ]
    docs = {
        "kubernetes_version": "1.37",
        "chunks": [
            {
                "chunk_id": "DOC-1",
                "title": "Pod Lifecycle",
                "kubernetes_version": "1.37",
                "text": "A container in CrashLoopBackOff is being restarted with backoff.",
                "citation": {
                    "label": "Kubernetes v1.37 Pod Lifecycle",
                    "source_path": "content/en/docs/pod-lifecycle.md",
                    "source_url": "https://example.test/pod-lifecycle.md",
                    "start_line": 100,
                    "end_line": 110,
                    "kubernetes_version": "1.37",
                },
            }
        ],
    }
    return eqg, evidence, docs


def test_groq_service_builds_report_and_uses_strict_schema():
    fake = FakeGroq(make_output())
    service = GroqDiagnosisService(client=fake)
    eqg, evidence, docs = make_context()

    report = service.generate_report(
        eqg_report=eqg,
        evidence_items=evidence,
        documentation_result=docs,
        kubernetes_version="1.37",
    )

    assert report["incident"]["incident_id"] == "INC-1"
    assert report["incident"]["resource_name"] == "demo-sc01-test"
    assert report["eqg"]["decision"] == "SUFFICIENT"
    assert report["diagnosis"]["assessment_type"] == "candidate_diagnosis"
    call = fake.completions.calls[0]
    assert call["response_format"]["json_schema"]["strict"] is True
    assert call["model"] == "openai/gpt-oss-20b"

    validation = validate_diagnosis_report(
        report,
        evidence_items=evidence,
        documentation_result=docs,
        eqg_report=eqg,
    )
    assert validation["passed"] is True


def test_partial_eqg_is_sent_to_model_but_must_be_tentative():
    output = make_output()
    output["assessment_type"] = "tentative_hypotheses"
    fake = FakeGroq(output)
    service = GroqDiagnosisService(client=fake)
    eqg, evidence, docs = make_context("PARTIAL")

    report = service.generate_report(
        eqg_report=eqg,
        evidence_items=evidence,
        documentation_result=docs,
        kubernetes_version="1.37",
    )

    assert report["diagnosis"]["assessment_type"] == "tentative_hypotheses"


def test_stale_eqg_blocks_groq_call():
    fake = FakeGroq(make_output())
    service = GroqDiagnosisService(client=fake)
    eqg, evidence, docs = make_context("STALE")

    with pytest.raises(ValueError, match="blocked by EQG"):
        service.generate_report(
            eqg_report=eqg,
            evidence_items=evidence,
            documentation_result=docs,
            kubernetes_version="1.37",
        )

    assert fake.completions.calls == []


def test_documentation_version_mismatch_is_rejected():
    fake = FakeGroq(make_output())
    service = GroqDiagnosisService(client=fake)
    eqg, evidence, docs = make_context()
    docs["kubernetes_version"] = "1.36"

    with pytest.raises(ValueError, match="does not match"):
        service.generate_report(
            eqg_report=eqg,
            evidence_items=evidence,
            documentation_result=docs,
            kubernetes_version="1.37",
        )

    assert fake.completions.calls == []


def test_groq_request_uses_compact_context_and_completion_budget():
    fake = FakeGroq(make_output())
    service = GroqDiagnosisService(
        client=fake,
        max_payload_chars=120,
        max_document_chars=140,
        max_document_chunks=3,
        max_completion_tokens=1600,
    )
    eqg, evidence, docs = make_context()

    # Add more source material than the configured prompt budget permits.
    evidence[0]["payload"] = {"log": "x" * 1000}
    docs["chunks"] = [
        {
            **docs["chunks"][0],
            "chunk_id": f"DOC-{index}",
            "text": "documentation " * 100,
        }
        for index in range(5)
    ]

    service.generate_report(
        eqg_report=eqg,
        evidence_items=evidence,
        documentation_result=docs,
        kubernetes_version="1.37",
    )

    call = fake.completions.calls[0]
    assert call["max_completion_tokens"] == 1600
    request_context = json.loads(
        call["messages"][1]["content"].split("\n\n", 1)[1]
    )
    assert len(request_context["documentation"]) == 3
    assert len(request_context["documentation"][0]["text"]) <= 140
    assert len(
        request_context["operational_evidence"][0]["payload_excerpt_json"]
    ) <= 140
