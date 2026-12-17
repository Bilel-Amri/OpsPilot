
from typing import Any

import pytest

from workflows import investigation


class FakeEQGReport:
    def __init__(self, decision: str):
        self.decision = decision

    def to_dict(self) -> dict[str, Any]:
        permissions = {
            "SUFFICIENT": "confirmed_diagnosis_allowed_subject_to_claim_validation",
            "PARTIAL": "tentative_hypotheses_only",
            "STALE": "request_new_evidence_collection",
            "CONFLICTED": "abstain_on_disputed_cause",
            "INVALID_PROVENANCE": "reject_invalid_evidence_and_block_confirmation",
        }

        return {
            "decision": self.decision,
            "permission": permissions[self.decision],
            "explanation": "Test EQG report",
            "dimensions": {},
            "issues": [],
            "recommended_next_steps": [],
        }


class FakeRetriever:
    def __init__(self):
        self.calls = []

    def retrieve(
        self,
        query: str,
        kubernetes_version: str,
        *,
        top_k: int = 5,
    ):
        self.calls.append({
            "query": query,
            "kubernetes_version": kubernetes_version,
            "top_k": top_k,
        })

        class FakeResult:
            def to_dict(self):
                return {
                    "retrieval_method": "fake_hybrid",
                    "kubernetes_version": kubernetes_version,
                    "chunks": [],
                }

        return FakeResult()


@pytest.fixture
def investigation_input():
    return {
        "snapshot": {"snapshot_id": "SNAP-TEST"},
        "evidence_items": [],
        "scenario": "scenarios/sc-01-crashloopbackoff/scenario.yaml",
        "retrieval_query": "Kubernetes Pod CrashLoopBackOff restart behavior",
        "kubernetes_version": "1.37",
        "freshness_policy": {},
        "top_k": 5,
    }


def mock_eqg(monkeypatch, decision: str):
    def fake_evaluate_snapshot(
        snapshot,
        scenario,
        evidence_items=None,
        freshness_policy=None,
    ):
        return FakeEQGReport(decision)

    monkeypatch.setattr(
        investigation,
        "evaluate_snapshot",
        fake_evaluate_snapshot,
    )


def test_sufficient_evidence_continues_to_rag(
    monkeypatch,
    investigation_input,
):
    mock_eqg(monkeypatch, "SUFFICIENT")

    retriever = FakeRetriever()
    graph = investigation.build_investigation_graph(retriever)

    result = graph.invoke(investigation_input)

    assert result["decision"] == "SUFFICIENT"
    assert result["status"] == "READY_FOR_DIAGNOSIS"
    assert result["documentation_result"]["retrieval_method"] == "fake_hybrid"
    assert len(retriever.calls) == 1
    assert retriever.calls[0]["kubernetes_version"] == "1.37"


def test_partial_evidence_allows_only_limited_result(
    monkeypatch,
    investigation_input,
):
    mock_eqg(monkeypatch, "PARTIAL")

    retriever = FakeRetriever()
    graph = investigation.build_investigation_graph(retriever)

    result = graph.invoke(investigation_input)

    assert result["decision"] == "PARTIAL"
    assert result["status"] == "LIMITED_EVIDENCE"
    assert len(retriever.calls) == 1


@pytest.mark.parametrize(
    "decision",
    ["STALE", "CONFLICTED", "INVALID_PROVENANCE"],
)
def test_blocked_decisions_do_not_call_rag(
    monkeypatch,
    investigation_input,
    decision,
):
    mock_eqg(monkeypatch, decision)

    retriever = FakeRetriever()
    graph = investigation.build_investigation_graph(retriever)

    result = graph.invoke(investigation_input)

    assert result["decision"] == decision
    assert result["status"] == "BLOCKED"
    assert result["documentation_result"] is None
    assert retriever.calls == []


def test_missing_inputs_are_rejected():
    retriever = FakeRetriever()
    graph = investigation.build_investigation_graph(retriever)

    with pytest.raises(ValueError, match="Missing required"):
        graph.invoke({})
