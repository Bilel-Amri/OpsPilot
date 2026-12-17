from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from mcp import Client

from eqg.mcp_collector import (
    MCPCollectionError,
    _call_tool,
    _structured_content,
    collect_from_mcp,
)
from eqg.evidence_adapter import build_evidence_bundle, validate_evidence_bundle
from eqg.scenario import load_scenario


router = APIRouter()
ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = ROOT / "artifacts" / "collections"
REPORTS = ROOT / "artifacts" / "reports"
SCENARIOS = {
    "SC-01": ROOT / "scenarios/sc-01-crashloopbackoff/scenario.yaml",
    "SC-02": ROOT / "scenarios/sc-02-imagepullbackoff/scenario.yaml",
    "SC-03": ROOT / "scenarios/sc-03-pending-pod/scenario.yaml",
    "SC-04": ROOT / "scenarios/sc-04-oomkilled/scenario.yaml",
    "SC-05": ROOT / "scenarios/sc-05-missing-configmap/scenario.yaml",
    "SC-06": ROOT / "scenarios/sc-06-failed-liveness/scenario.yaml",
}
MCP_URL = os.getenv("OPSPILOT_MCP_URL", "http://127.0.0.1:8001/mcp")
NAMESPACE = "opspilot-lab"
FRESHNESS = {
    "pod_inventory": 300,
    "pod_status": 180,
    "pod_logs": 900,
    "pod_events": 600,
}


class LiveInvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pod_name: str = Field(min_length=1, max_length=253)
    scenario_id: str = Field(pattern=r"^SC-0[1-6]$")
    kubernetes_version: Literal["1.36", "1.37"]
    query: str = Field(min_length=5, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=10)


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _read(path: Path) -> Any:
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Collection file not found")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid collection JSON") from exc


@router.get("/api/v1/pods")
async def get_live_pods() -> dict[str, Any]:
    try:
        async with Client(MCP_URL) as client:
            tools_result = await client.list_tools()
            available = {tool.name for tool in getattr(tools_result, "tools", [])}
            if "list_pods" not in available:
                raise MCPCollectionError("MCP server does not expose list_pods.")
            result = await _call_tool(
                client, "list_pods", {}, timeout_seconds=15
            )
        pods = result.get("pods")
        if not isinstance(pods, list):
            raise MCPCollectionError("list_pods response has no pods array.")
        return {
            "namespace": NAMESPACE,
            "pods": [
                pod for pod in pods
                if isinstance(pod, dict)
                and pod.get("namespace") == NAMESPACE
            ],
        }
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Could not read Pods from MCP: {type(exc).__name__}: {exc}",
        ) from exc


@router.post("/api/v1/investigations/live")
async def create_live_investigation(
    payload: LiveInvestigationRequest,
    request: Request,
) -> dict[str, Any]:
    graph = request.app.state.graph
    if graph is None:
        raise HTTPException(status_code=503, detail="Investigation API is not ready.")

    scenario_path = SCENARIOS[payload.scenario_id]
    if not scenario_path.is_file():
        raise HTTPException(status_code=404, detail="Scenario file not found.")

    collection_id = f"INC-{uuid.uuid4().hex}"
    collection_dir = COLLECTIONS / collection_id

    try:
        scenario = load_scenario(scenario_path)

        collection = await collect_from_mcp(
            pod_name=payload.pod_name,
            mcp_url=MCP_URL,
            expected_namespace=NAMESPACE,
            sample_interval_seconds=1,
            since_seconds=86400,
            event_limit=100,
            scenario=scenario,
            max_status_samples=90,
            max_collection_duration_seconds=120,
            per_call_timeout_seconds=15,
            finalization_reserve_seconds=30,
        )

        snapshot, evidence_items = build_evidence_bundle(
            target_pod_name=payload.pod_name,
            incident_id=collection_id,
            pod_inventory=collection.pod_inventory,
            pod_status_samples=collection.pod_status_samples,
            pod_logs=collection.pod_logs,
            recent_events=collection.recent_events,
            tool_errors=collection.tool_errors,
            expected_namespace=NAMESPACE,
            expected_status_samples=collection.expected_status_samples,
            collection_attempts=collection.attempt_history,
        )

        validate_evidence_bundle(
            snapshot,
            evidence_items,
            schema_dir=ROOT / "contracts" / "v1",
        )

        metadata = {
            "collection_id": collection_id,
            "scenario_id": payload.scenario_id,
            "namespace": NAMESPACE,
            "target_pod": collection.target_pod,
            "collection_started_at": collection.collection_started_at,
            "collection_finished_at": collection.collection_finished_at,
            "collection_duration_seconds": collection.collection_duration_seconds,
            "collection_stop_reason": collection.collection_stop_reason,
            "expected_status_samples": collection.expected_status_samples,
            "status_sample_count": len(collection.pod_status_samples),
            "log_response_count": len(collection.pod_logs),
            "attempt_history": collection.attempt_history,
            "tool_errors": collection.tool_errors,
            "missing_critical_observations": collection.missing_critical_observations,
        }

        collection_dir.mkdir(parents=True, exist_ok=True)
        _write(collection_dir / "evidence-snapshot.json", snapshot)
        _write(collection_dir / "evidence-items.json", evidence_items)
        _write(collection_dir / "collection-metadata.json", metadata)

        expected_uid = collection.target_pod.get("uid")
        if not isinstance(expected_uid, str) or not expected_uid:
            raise MCPCollectionError("Collected target Pod has no UID.")

        result = graph.invoke({
            "snapshot": snapshot,
            "evidence_items": evidence_items,
            "scenario": str(scenario_path),
            "retrieval_query": payload.query,
            "kubernetes_version": payload.kubernetes_version,
            "freshness_policy": {
                "max_age_seconds_by_source": dict(FRESHNESS),
                "expected_pod_uid": expected_uid,
            },
            "top_k": payload.top_k,
        })

        eqg_report = result.get("eqg_report")
        if isinstance(eqg_report, dict):
            _write(collection_dir / "eqg-report.json", eqg_report)

        diagnosis = result.get("diagnosis_report")
        validation = result.get("report_validation")
        report_id = None

        if isinstance(diagnosis, dict):
            candidate_id = diagnosis.get("report_id")
            if isinstance(candidate_id, str) and candidate_id.startswith("RPT-"):
                report_id = candidate_id
                _write(REPORTS / f"{report_id}.json", diagnosis)
                if isinstance(validation, dict):
                    _write(REPORTS / f"{report_id}.validation.json", validation)

        docs = result.get("documentation_result") or {}
        chunks = docs.get("chunks", []) if isinstance(docs, dict) else []

        return {
            "status": (
                "blocked" if result.get("status") == "BLOCKED"
                else "completed" if validation and validation.get("passed") is True
                else "validation_failed" if validation is not None
                else "completed"
            ),
            "workflow_status": result.get("status", "UNKNOWN"),
            "workflow_message": result.get("workflow_message"),
            "eqg_decision": result.get("decision"),
            "collection_id": collection_id,
            "pod_name": payload.pod_name,
            "pod_uid": expected_uid,
            "evidence_item_count": len(evidence_items),
            "report_id": report_id,
            "report_validation": validation,
            "retrieval_method": docs.get("retrieval_method") if isinstance(docs, dict) else None,
            "retrieved_chunk_count": len(chunks) if isinstance(chunks, list) else 0,
        }

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Live investigation failed: {type(exc).__name__}: {str(exc)[:700]}",
        ) from exc


@router.get("/api/v1/collections/{collection_id}")
def get_collection_details(collection_id: str) -> dict[str, Any]:
    if not collection_id.startswith("INC-") or "/" in collection_id or "\\" in collection_id:
        raise HTTPException(status_code=422, detail="Invalid collection_id")

    directory = (COLLECTIONS / collection_id).resolve()
    if directory.parent != COLLECTIONS.resolve():
        raise HTTPException(status_code=422, detail="Invalid collection path")

    return {
        "snapshot": _read(directory / "evidence-snapshot.json"),
        "evidence_items": _read(directory / "evidence-items.json"),
        "eqg_report": _read(directory / "eqg-report.json")
        if (directory / "eqg-report.json").is_file() else None,
        "metadata": _read(directory / "collection-metadata.json")
        if (directory / "collection-metadata.json").is_file() else None,
    }
