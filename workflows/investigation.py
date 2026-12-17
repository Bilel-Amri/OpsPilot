from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from diagnosis.validator import validate_diagnosis_report
from eqg.engine import evaluate_snapshot
from eqg.freshness import FreshnessPolicy


class InvestigationState(TypedDict, total=False):
    # Inputs
    snapshot: dict[str, Any]
    evidence_items: list[dict[str, Any]]
    scenario: str
    retrieval_query: str
    kubernetes_version: str
    freshness_policy: dict[str, Any]
    top_k: int

    # EQG outputs
    eqg_report: dict[str, Any]
    decision: str
    diagnosis_permission: str

    # RAG and diagnosis outputs
    documentation_result: dict[str, Any] | None
    diagnosis_report: dict[str, Any]
    report_validation: dict[str, Any]

    # Workflow outputs
    status: str
    workflow_message: str


def build_investigation_graph(
    retriever: Any,
    diagnosis_service: Any | None = None,
):
    """Build the evidence-first OpsPilot investigation graph.

    Pass a GroqDiagnosisService instance as diagnosis_service to enable
    diagnosis generation. Leaving it unset preserves retrieval-only mode
    for tests and offline workflows.
    """

    def evaluate_evidence(state: InvestigationState) -> dict[str, Any]:
        required_inputs = (
            "snapshot",
            "evidence_items",
            "scenario",
            "freshness_policy",
        )
        missing = [field for field in required_inputs if field not in state]
        if missing:
            raise ValueError(f"Missing required investigation inputs: {missing}")

        policy = FreshnessPolicy(**state["freshness_policy"])
        report = evaluate_snapshot(
            state["snapshot"],
            state["scenario"],
            evidence_items=state["evidence_items"],
            freshness_policy=policy,
        )
        report_data = report.to_dict()
        return {
            "eqg_report": report_data,
            "decision": report_data["decision"],
            "diagnosis_permission": report_data["permission"],
        }

    def route_after_eqg(state: InvestigationState) -> str:
        if state["decision"] in {"SUFFICIENT", "PARTIAL"}:
            return "retrieve_documentation"
        return "stop_investigation"

    def retrieve_documentation(state: InvestigationState) -> dict[str, Any]:
        required_inputs = ("retrieval_query", "kubernetes_version")
        missing = [field for field in required_inputs if field not in state]
        if missing:
            raise ValueError(f"Missing documentation retrieval inputs: {missing}")

        version = state["kubernetes_version"]
        if version not in {"1.36", "1.37"}:
            raise ValueError(f"Unsupported Kubernetes documentation version: {version}")

        result = retriever.retrieve(
            query=state["retrieval_query"],
            kubernetes_version=version,
            top_k=state.get("top_k", 5),
        )
        result_data = result.to_dict()

        if state["decision"] == "SUFFICIENT":
            status = "READY_FOR_DIAGNOSIS"
            message = (
                "Evidence passed EQG and version-filtered documentation was retrieved. "
                "Diagnosis generation and claim/reference validation are next."
            )
        else:
            status = "LIMITED_EVIDENCE"
            message = (
                "Evidence is partial. Only tentative hypotheses may be generated."
            )
        return {
            "documentation_result": result_data,
            "status": status,
            "workflow_message": message,
        }

    def route_after_retrieval(state: InvestigationState) -> str:
        return "generate_diagnosis" if diagnosis_service is not None else "finish"

    def generate_diagnosis(state: InvestigationState) -> dict[str, Any]:
        if diagnosis_service is None:
            raise RuntimeError("Diagnosis service was not configured")

        report = diagnosis_service.generate_report(
            eqg_report=state["eqg_report"],
            evidence_items=state["evidence_items"],
            documentation_result=state["documentation_result"],
            kubernetes_version=state["kubernetes_version"],
        )
        return {"diagnosis_report": report}

    def validate_report(state: InvestigationState) -> dict[str, Any]:
        result = validate_diagnosis_report(
            state["diagnosis_report"],
            evidence_items=state["evidence_items"],
            documentation_result=state["documentation_result"],
            eqg_report=state["eqg_report"],
        )

        if not result["passed"]:
            return {
                "report_validation": result,
                "status": "REPORT_VALIDATION_FAILED",
                "workflow_message": (
                    "The generated report failed reference or EQG policy validation. "
                    "Do not present it as a validated diagnosis."
                ),
            }

        if state["decision"] == "PARTIAL":
            status = "TENTATIVE_DIAGNOSIS_VALIDATED"
            message = (
                "A tentative diagnosis report passed structural, reference and EQG "
                "policy validation. Root cause is not confirmed."
            )
        else:
            status = "DIAGNOSIS_REPORT_VALIDATED"
            message = (
                "The candidate diagnosis report passed structural, reference and "
                "EQG policy validation. Semantic claim accuracy still requires review."
            )

        return {
            "report_validation": result,
            "status": status,
            "workflow_message": message,
        }

    def stop_investigation(state: InvestigationState) -> dict[str, Any]:
        messages = {
            "STALE": "Evidence is stale. New evidence collection is required.",
            "CONFLICTED": "Evidence contains conflicts. Do not confirm the disputed cause.",
            "INVALID_PROVENANCE": "Evidence provenance is invalid. Confirmation is blocked.",
        }
        return {
            "documentation_result": None,
            "status": "BLOCKED",
            "workflow_message": messages.get(
                state["decision"],
                "Investigation stopped because the evidence is not sufficient.",
            ),
        }

    graph = StateGraph(InvestigationState)
    graph.add_node("evaluate_evidence", evaluate_evidence)
    graph.add_node("retrieve_documentation", retrieve_documentation)
    graph.add_node("generate_diagnosis", generate_diagnosis)
    graph.add_node("validate_report", validate_report)
    graph.add_node("stop_investigation", stop_investigation)

    graph.set_entry_point("evaluate_evidence")
    graph.add_conditional_edges(
        "evaluate_evidence",
        route_after_eqg,
        {
            "retrieve_documentation": "retrieve_documentation",
            "stop_investigation": "stop_investigation",
        },
    )
    graph.add_conditional_edges(
        "retrieve_documentation",
        route_after_retrieval,
        {
            "generate_diagnosis": "generate_diagnosis",
            "finish": END,
        },
    )
    graph.add_edge("generate_diagnosis", "validate_report")
    graph.add_edge("validate_report", END)
    graph.add_edge("stop_investigation", END)

    return graph.compile()
