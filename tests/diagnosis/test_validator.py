
from diagnosis.validator import validate_diagnosis_report


def make_inputs():
    eqg = {
        "incident_id": "INC-TEST",
        "snapshot_id": "SNAP-TEST",
        "scenario_id": "SC-01",
        "decision": "SUFFICIENT",
        "permission": (
            "confirmed_diagnosis_allowed_subject_to_claim_validation"
        ),
    }

    evidence = [
        {
            "evidence_id": "E-TEST-001",
            "incident_id": "INC-TEST",
            "snapshot_id": "SNAP-TEST",
            "source_type": "pod_status",
        }
    ]

    documentation = {
        "kubernetes_version": "1.37",
        "chunks": [
            {
                "chunk_id": "DOC-TEST-001",
                "kubernetes_version": "1.37",
                "citation": {
                    "kubernetes_version": "1.37",
                    "source_path": (
                        "content/en/docs/concepts/workloads/pods/"
                        "pod-lifecycle.md"
                    ),
                    "source_url": "https://example.test/pod-lifecycle.md",
                    "start_line": 100,
                    "end_line": 110,
                },
            }
        ],
    }

    report = {
        "schema_version": "1.0",
        "report_id": "RPT-TEST-001",
        "incident": {
            "incident_id": "INC-TEST",
            "snapshot_id": "SNAP-TEST",
            "scenario_id": "SC-01",
            "kubernetes_version": "1.37",
            "namespace": "opspilot-lab",
        },
        "eqg": {
            "decision": "SUFFICIENT",
            "permission": (
                "confirmed_diagnosis_allowed_subject_to_claim_validation"
            ),
        },
        "diagnosis": {
            "assessment_type": "candidate_diagnosis",
            "summary": (
                "The container is repeatedly restarting and is in "
                "CrashLoopBackOff."
            ),
            "summary_evidence_ids": ["E-TEST-001"],
            "summary_documentation_chunk_ids": ["DOC-TEST-001"],
            "observed_facts": [
                {
                    "claim": "The container is in CrashLoopBackOff.",
                    "evidence_ids": ["E-TEST-001"],
                }
            ],
            "hypotheses": [
                {
                    "claim": (
                        "The application may be exiting during startup."
                    ),
                    "rationale": (
                        "Repeated restarts are consistent with an "
                        "application process that exits."
                    ),
                    "confidence": "medium",
                    "evidence_ids": ["E-TEST-001"],
                    "documentation_chunk_ids": ["DOC-TEST-001"],
                }
            ],
            "recommendations": [
                {
                    "action": (
                        "Inspect the current and previous container logs."
                    ),
                    "category": "investigation",
                    "rationale": (
                        "Logs may identify the application-level failure."
                    ),
                    "evidence_ids": ["E-TEST-001"],
                    "documentation_chunk_ids": ["DOC-TEST-001"],
                    "requires_human_approval": False,
                }
            ],
            "unknowns": [
                "The exact application exit cause is not yet established."
            ],
        },
    }

    return report, evidence, documentation, eqg


def run_validator(report, evidence, documentation, eqg):
    return validate_diagnosis_report(
        report,
        evidence_items=evidence,
        documentation_result=documentation,
        eqg_report=eqg,
    )


def test_valid_report_passes():
    report, evidence, documentation, eqg = make_inputs()

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is True
    assert result["status"] == "passed"
    assert result["checks"]["evidence_references_checked"] == 4
    assert result["checks"]["documentation_references_checked"] == 3


def test_unknown_evidence_id_fails():
    report, evidence, documentation, eqg = make_inputs()
    report["diagnosis"]["observed_facts"][0]["evidence_ids"] = [
        "E-DOES-NOT-EXIST"
    ]

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("unknown evidence ID" in e for e in result["errors"])


def test_unknown_documentation_chunk_fails():
    report, evidence, documentation, eqg = make_inputs()
    report["diagnosis"]["summary_documentation_chunk_ids"] = [
        "DOC-DOES-NOT-EXIST"
    ]

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("unknown documentation chunk" in e for e in result["errors"])


def test_wrong_documentation_version_fails():
    report, evidence, documentation, eqg = make_inputs()
    documentation["chunks"][0]["kubernetes_version"] = "1.36"
    documentation["chunks"][0]["citation"]["kubernetes_version"] = "1.36"

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("wrong version" in e for e in result["errors"])


def test_partial_eqg_requires_tentative_hypotheses():
    report, evidence, documentation, eqg = make_inputs()

    eqg["decision"] = "PARTIAL"
    eqg["permission"] = "tentative_hypotheses_only"
    report["eqg"] = {
        "decision": "PARTIAL",
        "permission": "tentative_hypotheses_only",
    }
    report["diagnosis"]["assessment_type"] = "candidate_diagnosis"

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any(
        "PARTIAL evidence permits only tentative_hypotheses" in e
        for e in result["errors"]
    )


def test_evidence_from_another_incident_fails():
    report, evidence, documentation, eqg = make_inputs()
    evidence[0]["incident_id"] = "INC-OTHER"

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("different incident" in e for e in result["errors"])


def test_remediation_without_human_approval_fails():
    report, evidence, documentation, eqg = make_inputs()

    recommendation = report["diagnosis"]["recommendations"][0]
    recommendation["category"] = "remediation"
    recommendation["requires_human_approval"] = False

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("requires human approval" in e for e in result["errors"])


def test_blocked_eqg_decision_fails():
    report, evidence, documentation, eqg = make_inputs()

    eqg["decision"] = "STALE"
    eqg["permission"] = "request_new_evidence_collection"
    report["eqg"] = {
        "decision": "STALE",
        "permission": "request_new_evidence_collection",
    }

    result = run_validator(report, evidence, documentation, eqg)

    assert result["passed"] is False
    assert any("Diagnosis is blocked" in e for e in result["errors"])
