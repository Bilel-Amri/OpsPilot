
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


ALLOWED_DIAGNOSIS_DECISIONS = {"SUFFICIENT", "PARTIAL"}

EXPECTED_PERMISSIONS = {
    "SUFFICIENT": "confirmed_diagnosis_allowed_subject_to_claim_validation",
    "PARTIAL": "tentative_hypotheses_only",
}

ALLOWED_ASSESSMENT_TYPES = {
    "candidate_diagnosis",
    "tentative_hypotheses",
}


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_diagnosis_report(
    report: Mapping[str, Any],
    *,
    evidence_items: Sequence[Mapping[str, Any]],
    documentation_result: Mapping[str, Any],
    eqg_report: Mapping[str, Any],
) -> dict[str, Any]:
    """
    Validate report structure, EQG policy and source-reference integrity.

    This validator confirms that referenced evidence and documentation
    exist and belong to the expected incident/version.

    It does NOT prove semantic entailment: a valid evidence ID does not
    automatically prove that the natural-language claim is correct.
    That requires claim-level evaluation and, for the MVP, human review.
    """

    errors: list[str] = []

    report = _mapping(report)
    eqg_report = _mapping(eqg_report)
    documentation_result = _mapping(documentation_result)

    incident = _mapping(report.get("incident"))
    report_eqg = _mapping(report.get("eqg"))
    diagnosis = _mapping(report.get("diagnosis"))

    expected_decision = eqg_report.get("decision")
    expected_permission = eqg_report.get("permission")
    expected_incident_id = eqg_report.get("incident_id")
    expected_snapshot_id = eqg_report.get("snapshot_id")
    expected_scenario_id = eqg_report.get("scenario_id")

    # ---------------------------------------------------------
    # 1. Basic report structure
    # ---------------------------------------------------------

    if not _text(report.get("report_id")):
        errors.append("report_id must be a non-empty string")

    if report.get("schema_version") != "1.0":
        errors.append("Unsupported or missing report schema_version")

    if not incident:
        errors.append("Missing incident metadata")

    if not report_eqg:
        errors.append("Missing EQG metadata")

    if not diagnosis:
        errors.append("Missing diagnosis content")

    # ---------------------------------------------------------
    # 2. Incident identity must match the evaluated snapshot
    # ---------------------------------------------------------

    identity_fields = (
        ("incident_id", expected_incident_id),
        ("snapshot_id", expected_snapshot_id),
        ("scenario_id", expected_scenario_id),
    )

    for field, expected in identity_fields:
        actual = incident.get(field)

        if not _text(actual):
            errors.append(f"incident.{field} must be a non-empty string")
        elif expected is not None and actual != expected:
            errors.append(
                f"incident.{field} does not match the EQG report"
            )

    kubernetes_version = incident.get("kubernetes_version")

    if kubernetes_version not in {"1.36", "1.37"}:
        errors.append(
            "incident.kubernetes_version must be 1.36 or 1.37"
        )

    # ---------------------------------------------------------
    # 3. EQG permission policy
    # ---------------------------------------------------------

    decision = report_eqg.get("decision")
    permission = report_eqg.get("permission")

    if decision != expected_decision:
        errors.append("Report EQG decision does not match actual EQG result")

    if permission != expected_permission:
        errors.append("Report EQG permission does not match actual EQG result")

    if decision not in ALLOWED_DIAGNOSIS_DECISIONS:
        errors.append(
            "Diagnosis is blocked: EQG must be SUFFICIENT or PARTIAL"
        )

    if decision in EXPECTED_PERMISSIONS:
        if permission != EXPECTED_PERMISSIONS[decision]:
            errors.append(
                f"Invalid permission for EQG decision {decision}"
            )

    assessment_type = diagnosis.get("assessment_type")

    if assessment_type not in ALLOWED_ASSESSMENT_TYPES:
        errors.append("Invalid or missing diagnosis.assessment_type")

    if (
        decision == "PARTIAL"
        and assessment_type != "tentative_hypotheses"
    ):
        errors.append(
            "PARTIAL evidence permits only tentative_hypotheses"
        )

    if not _text(diagnosis.get("summary")):
        errors.append("Diagnosis summary must not be empty")

    # ---------------------------------------------------------
    # 4. Build trusted evidence and documentation indexes
    # ---------------------------------------------------------

    evidence_by_id: dict[str, Mapping[str, Any]] = {}

    for item in evidence_items:
        if not isinstance(item, Mapping):
            continue

        evidence_id = item.get("evidence_id")

        if not _text(evidence_id):
            continue

        if evidence_id in evidence_by_id:
            errors.append(f"Duplicate evidence ID in input: {evidence_id}")
            continue

        evidence_by_id[evidence_id] = item

    chunks = _list(documentation_result.get("chunks"))
    documentation_by_id: dict[str, Mapping[str, Any]] = {}

    if (
        documentation_result.get("kubernetes_version") is not None
        and documentation_result.get("kubernetes_version")
        != kubernetes_version
    ):
        errors.append(
            "Documentation result version does not match incident version"
        )

    for chunk in chunks:
        if not isinstance(chunk, Mapping):
            continue

        chunk_id = chunk.get("chunk_id")

        if not _text(chunk_id):
            continue

        if chunk_id in documentation_by_id:
            errors.append(f"Duplicate documentation chunk ID: {chunk_id}")
            continue

        documentation_by_id[chunk_id] = chunk

        chunk_version = chunk.get("kubernetes_version")

        if chunk_version != kubernetes_version:
            errors.append(
                f"Documentation chunk {chunk_id} has the wrong version"
            )

        citation = _mapping(chunk.get("citation"))

        if (
            not _text(citation.get("source_path"))
            or not _text(citation.get("source_url"))
            or not isinstance(citation.get("start_line"), int)
            or not isinstance(citation.get("end_line"), int)
        ):
            errors.append(
                f"Documentation chunk {chunk_id} has incomplete citation metadata"
            )

        if citation.get("kubernetes_version") != chunk_version:
            errors.append(
                f"Documentation citation version mismatch for {chunk_id}"
            )

    # ---------------------------------------------------------
    # 5. Reference validation helpers
    # ---------------------------------------------------------

    reference_counts = {
        "evidence_references_checked": 0,
        "documentation_references_checked": 0,
    }

    def check_evidence_refs(
        owner: Mapping[str, Any],
        field: str,
        section_name: str,
        *,
        required: bool,
    ) -> int:
        refs = owner.get(field)

        if not isinstance(refs, list):
            errors.append(f"{section_name}.{field} must be a list")
            return 0

        if required and not refs:
            errors.append(
                f"{section_name}.{field} must contain at least one evidence ID"
            )

        valid_count = 0

        if len(refs) != len(set(refs)):
            errors.append(f"{section_name}.{field} contains duplicate IDs")

        for reference in refs:
            if not _text(reference):
                errors.append(
                    f"{section_name}.{field} contains an invalid reference"
                )
                continue

            reference_counts["evidence_references_checked"] += 1
            item = evidence_by_id.get(reference)

            if item is None:
                errors.append(
                    f"{section_name} references unknown evidence ID {reference}"
                )
                continue

            if (
                expected_incident_id is not None
                and item.get("incident_id") != expected_incident_id
            ):
                errors.append(
                    f"Evidence {reference} belongs to a different incident"
                )
                continue

            if (
                expected_snapshot_id is not None
                and item.get("snapshot_id") != expected_snapshot_id
            ):
                errors.append(
                    f"Evidence {reference} belongs to a different snapshot"
                )
                continue

            valid_count += 1

        return valid_count

    def check_documentation_refs(
        owner: Mapping[str, Any],
        field: str,
        section_name: str,
    ) -> int:
        refs = owner.get(field)

        if not isinstance(refs, list):
            errors.append(
                f"{section_name}.{field} must be a list"
            )
            return 0

        if len(refs) != len(set(refs)):
            errors.append(f"{section_name}.{field} contains duplicate IDs")

        valid_count = 0

        for reference in refs:
            if not _text(reference):
                errors.append(
                    f"{section_name}.{field} contains an invalid reference"
                )
                continue

            reference_counts["documentation_references_checked"] += 1
            chunk = documentation_by_id.get(reference)

            if chunk is None:
                errors.append(
                    f"{section_name} references unknown documentation chunk "
                    f"{reference}"
                )
                continue

            if chunk.get("kubernetes_version") != kubernetes_version:
                errors.append(
                    f"{section_name} references a documentation version "
                    f"that does not match the incident"
                )
                continue

            valid_count += 1

        return valid_count

    # ---------------------------------------------------------
    # 6. Validate summary references
    # ---------------------------------------------------------

    check_evidence_refs(
        diagnosis,
        "summary_evidence_ids",
        "diagnosis.summary",
        required=True,
    )

    check_documentation_refs(
        diagnosis,
        "summary_documentation_chunk_ids",
        "diagnosis.summary",
    )

    # ---------------------------------------------------------
    # 7. Validate observed facts
    # Facts about the live cluster require operational evidence.
    # Documentation alone cannot prove them.
    # ---------------------------------------------------------

    observed_facts = _list(diagnosis.get("observed_facts"))

    for index, fact in enumerate(observed_facts):
        fact = _mapping(fact)
        section = f"observed_facts[{index}]"

        if not _text(fact.get("claim")):
            errors.append(f"{section}.claim must not be empty")

        check_evidence_refs(
            fact,
            "evidence_ids",
            section,
            required=True,
        )

    # ---------------------------------------------------------
    # 8. Validate hypotheses
    # A hypothesis must reference at least one real source.
    # ---------------------------------------------------------

    hypotheses = _list(diagnosis.get("hypotheses"))

    for index, hypothesis in enumerate(hypotheses):
        hypothesis = _mapping(hypothesis)
        section = f"hypotheses[{index}]"

        if not _text(hypothesis.get("claim")):
            errors.append(f"{section}.claim must not be empty")

        if not _text(hypothesis.get("rationale")):
            errors.append(f"{section}.rationale must not be empty")

        if hypothesis.get("confidence") not in {
            "low",
            "medium",
            "high",
        }:
            errors.append(f"{section}.confidence is invalid")

        evidence_count = check_evidence_refs(
            hypothesis,
            "evidence_ids",
            section,
            required=False,
        )

        documentation_count = check_documentation_refs(
            hypothesis,
            "documentation_chunk_ids",
            section,
        )

        if evidence_count + documentation_count == 0:
            errors.append(
                f"{section} must cite at least one valid source"
            )

    # ---------------------------------------------------------
    # 9. Validate recommendations
    # Remediation recommendations always require human approval.
    # ---------------------------------------------------------

    recommendations = _list(diagnosis.get("recommendations"))

    for index, recommendation in enumerate(recommendations):
        recommendation = _mapping(recommendation)
        section = f"recommendations[{index}]"

        if not _text(recommendation.get("action")):
            errors.append(f"{section}.action must not be empty")

        if not _text(recommendation.get("rationale")):
            errors.append(f"{section}.rationale must not be empty")

        category = recommendation.get("category")

        if category not in {
            "investigation",
            "read_only",
            "remediation",
        }:
            errors.append(f"{section}.category is invalid")

        if not isinstance(
            recommendation.get("requires_human_approval"),
            bool,
        ):
            errors.append(
                f"{section}.requires_human_approval must be boolean"
            )
        elif (
            category == "remediation"
            and recommendation["requires_human_approval"] is not True
        ):
            errors.append(
                f"{section}: remediation requires human approval"
            )

        evidence_count = check_evidence_refs(
            recommendation,
            "evidence_ids",
            section,
            required=False,
        )

        documentation_count = check_documentation_refs(
            recommendation,
            "documentation_chunk_ids",
            section,
        )

        if evidence_count + documentation_count == 0:
            errors.append(
                f"{section} must cite at least one valid source"
            )

    # ---------------------------------------------------------
    # 10. Validate unknowns and return machine-readable result
    # ---------------------------------------------------------

    unknowns = diagnosis.get("unknowns")

    if not isinstance(unknowns, list):
        errors.append("diagnosis.unknowns must be a list")
    elif any(not _text(item) for item in unknowns):
        errors.append("diagnosis.unknowns contains an empty or invalid item")

    passed = len(errors) == 0

    return {
        "passed": passed,
        "status": "passed" if passed else "failed",
        "validation_scope": "reference_integrity_and_policy_only",
        "errors": errors,
        "checks": {
            "eqg_permission": (
                decision in ALLOWED_DIAGNOSIS_DECISIONS
                and report_eqg.get("permission")
                == EXPECTED_PERMISSIONS.get(decision)
            ),
            "incident_identity": not any(
                error.startswith("incident.")
                for error in errors
            ),
            "evidence_references_checked": reference_counts[
                "evidence_references_checked"
            ],
            "documentation_references_checked": reference_counts[
                "documentation_references_checked"
            ],
        },
    }
