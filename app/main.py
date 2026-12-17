
from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from app.live import router as live_router
from diagnosis.service import GroqDiagnosisService
from rag.retriever import RAGRetriever
from workflows.investigation import build_investigation_graph


PROJECT_ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS_DIR = PROJECT_ROOT / "artifacts" / "collections"
REPORTS_DIR = PROJECT_ROOT / "artifacts" / "reports"
INVESTIGATIONS_DIR = PROJECT_ROOT / "artifacts" / "investigations"

SCENARIO_PATHS: dict[str, Path] = {
    "SC-01": PROJECT_ROOT / "scenarios" / "sc-01-crashloopbackoff" / "scenario.yaml",
    "SC-02": PROJECT_ROOT / "scenarios" / "sc-02-imagepullbackoff" / "scenario.yaml",
    "SC-03": PROJECT_ROOT / "scenarios" / "sc-03-pending-pod" / "scenario.yaml",
    "SC-04": PROJECT_ROOT / "scenarios" / "sc-04-oomkilled" / "scenario.yaml",
    "SC-05": PROJECT_ROOT / "scenarios" / "sc-05-missing-configmap" / "scenario.yaml",
    "SC-06": PROJECT_ROOT / "scenarios" / "sc-06-failed-liveness" / "scenario.yaml",
}

FRESHNESS_LIMITS = {
    "pod_inventory": 300,
    "pod_status": 180,
    "pod_logs": 900,
    "pod_events": 600,
}

COLLECTION_ID_RE = re.compile(r"^INC-[A-Za-z0-9._-]{1,110}$")
INVESTIGATION_ID_RE = re.compile(r"^INV-[0-9a-f]{32}$")
REPORT_ID_RE = re.compile(r"^RPT-[A-Za-z0-9-]{1,100}$")


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_id: str = Field(
        min_length=5,
        max_length=120,
        pattern=r"^INC-[A-Za-z0-9._-]{1,110}$",
        description="Name of an existing folder under artifacts/collections.",
    )
    scenario_id: str = Field(
        pattern=r"^SC-0[1-6]$",
        description="Scenario identifier, for example SC-01.",
    )
    kubernetes_version: Literal["1.36", "1.37"]
    query: str = Field(
        default="Kubernetes incident diagnosis and troubleshooting",
        min_length=5,
        max_length=1000,
    )
    top_k: int = Field(default=5, ge=1, le=10)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temp_path, path)


def _read_json(path: Path, *, label: str) -> Any:
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{label} not found")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{label} is unreadable or invalid JSON",
        ) from exc


def _load_collection(collection_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    if not COLLECTION_ID_RE.fullmatch(collection_id):
        raise HTTPException(status_code=422, detail="Invalid collection_id")

    collection_dir = (COLLECTIONS_DIR / collection_id).resolve()
    collections_root = COLLECTIONS_DIR.resolve()

    if collection_dir.parent != collections_root:
        raise HTTPException(status_code=422, detail="Invalid collection path")

    snapshot = _read_json(
        collection_dir / "evidence-snapshot.json",
        label="Evidence snapshot",
    )
    evidence_items = _read_json(
        collection_dir / "evidence-items.json",
        label="Evidence items",
    )

    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=422, detail="Snapshot must be a JSON object")
    if not isinstance(evidence_items, list) or not evidence_items:
        raise HTTPException(status_code=422, detail="Evidence items must be a non-empty JSON list")

    if snapshot.get("incident_id") != collection_id:
        raise HTTPException(
            status_code=409,
            detail="Collection folder and snapshot incident_id do not match",
        )

    snapshot_id = snapshot.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise HTTPException(status_code=422, detail="Snapshot has no snapshot_id")

    pod_uids: set[str] = set()
    for index, item in enumerate(evidence_items):
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=422,
                detail=f"Evidence item at index {index} is not an object",
            )
        if item.get("incident_id") != collection_id:
            raise HTTPException(
                status_code=409,
                detail=f"Evidence item at index {index} belongs to another incident",
            )
        if item.get("snapshot_id") != snapshot_id:
            raise HTTPException(
                status_code=409,
                detail=f"Evidence item at index {index} belongs to another snapshot",
            )
        pod_uid = item.get("pod_uid")
        if isinstance(pod_uid, str) and pod_uid.strip():
            pod_uids.add(pod_uid.strip())

    if len(pod_uids) != 1:
        raise HTTPException(
            status_code=422,
            detail=(
                "Expected exactly one target Pod UID in the collection; "
                f"found {len(pod_uids)}"
            ),
        )

    return snapshot, evidence_items, next(iter(pod_uids))


def _investigation_file(investigation_id: str) -> Path:
    if not INVESTIGATION_ID_RE.fullmatch(investigation_id):
        raise HTTPException(status_code=422, detail="Invalid investigation_id")
    return INVESTIGATIONS_DIR / f"{investigation_id}.json"


def _report_file(report_id: str) -> Path:
    if not REPORT_ID_RE.fullmatch(report_id):
        raise HTTPException(status_code=422, detail="Invalid report_id")
    return REPORTS_DIR / f"{report_id}.json"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.graph = None
    app.state.initialization_error = None
    app.state.retriever_ready = False
    app.state.groq_ready = False

    try:
        if not os.getenv("GROQ_API_KEY"):
            raise RuntimeError("GROQ_API_KEY is not visible to the API process")

        retriever = RAGRetriever()
        app.state.retriever_ready = True

        diagnosis_service = GroqDiagnosisService()
        app.state.groq_ready = True

        app.state.graph = build_investigation_graph(
            retriever,
            diagnosis_service=diagnosis_service,
        )
    except Exception as exc:
        app.state.initialization_error = f"{type(exc).__name__}: {exc}"

    yield


app = FastAPI(
    title="OpsPilot API",
    version="1.0.0",
    description=(
        "Evidence-quality-aware Kubernetes incident investigation API. "
        "The API reads saved evidence collections and never mutates Kubernetes."
    ),
    lifespan=lifespan,
)
app.include_router(live_router)

@app.get("/health")
def health(request: Request) -> dict[str, Any]:
    ready = request.app.state.graph is not None
    return {
        "status": "ready" if ready else "degraded",
        "components": {
            "rag_retriever": bool(request.app.state.retriever_ready),
            "groq_diagnosis": bool(request.app.state.groq_ready),
            "investigation_graph": ready,
        },
        "initialization_error": request.app.state.initialization_error,
    }


@app.post("/api/v1/investigations")
def create_investigation(
    payload: InvestigationRequest,
    request: Request,
) -> dict[str, Any]:
    graph = request.app.state.graph
    if graph is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "OpsPilot API is not ready. Check GET /health. "
                f"Initialization error: {request.app.state.initialization_error}"
            ),
        )

    scenario_path = SCENARIO_PATHS.get(payload.scenario_id)
    if scenario_path is None or not scenario_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Scenario file not found for {payload.scenario_id}",
        )

    snapshot, evidence_items, expected_pod_uid = _load_collection(
        payload.collection_id
    )

    investigation_id = f"INV-{uuid.uuid4().hex}"
    created_at = _utc_now()
    record: dict[str, Any] = {
        "investigation_id": investigation_id,
        "status": "running",
        "created_at": created_at,
        "updated_at": created_at,
        "request": payload.model_dump(),
        "collection_id": payload.collection_id,
        "expected_pod_uid": expected_pod_uid,
    }
    record_path = _investigation_file(investigation_id)
    _write_json(record_path, record)

    try:
        result = graph.invoke(
            {
                "snapshot": snapshot,
                "evidence_items": evidence_items,
                "scenario": str(scenario_path),
                "retrieval_query": payload.query,
                "kubernetes_version": payload.kubernetes_version,
                "freshness_policy": {
                    "max_age_seconds_by_source": dict(FRESHNESS_LIMITS),
                    "expected_pod_uid": expected_pod_uid,
                },
                "top_k": payload.top_k,
            }
        )

        diagnosis_report = result.get("diagnosis_report")
        validation = result.get("report_validation")
        report_id = None

        if isinstance(diagnosis_report, dict):
            report_id = diagnosis_report.get("report_id")
            if isinstance(report_id, str) and REPORT_ID_RE.fullmatch(report_id):
                _write_json(_report_file(report_id), diagnosis_report)
                if isinstance(validation, dict):
                    _write_json(
                        REPORTS_DIR / f"{report_id}.validation.json",
                        validation,
                    )
            else:
                report_id = None

        workflow_status = result.get("status", "UNKNOWN")
        if workflow_status == "BLOCKED":
            api_status = "blocked"
        elif isinstance(validation, dict) and validation.get("passed") is True:
            api_status = "completed"
        elif validation is not None:
            api_status = "validation_failed"
        else:
            api_status = "completed"

        documentation_result = result.get("documentation_result") or {}
        chunks = documentation_result.get("chunks", [])

        summary = {
            "investigation_id": investigation_id,
            "status": api_status,
            "workflow_status": workflow_status,
            "workflow_message": result.get("workflow_message"),
            "eqg_decision": result.get("decision"),
            "report_id": report_id,
            "report_validation": validation,
            "retrieval_method": documentation_result.get("retrieval_method"),
            "retrieved_chunk_count": len(chunks) if isinstance(chunks, list) else 0,
        }

        record.update(
            {
                "status": api_status,
                "updated_at": _utc_now(),
                "result": summary,
            }
        )
        _write_json(record_path, record)
        return summary

    except HTTPException:
        raise
    except Exception as exc:
        record.update(
            {
                "status": "failed",
                "updated_at": _utc_now(),
                "error": {
                    "type": type(exc).__name__,
                    "message": str(exc)[:1000],
                },
            }
        )
        _write_json(record_path, record)
        raise HTTPException(
            status_code=500,
            detail=f"Investigation failed: {type(exc).__name__}: {str(exc)[:500]}",
        ) from exc


@app.get("/api/v1/investigations/{investigation_id}")
def get_investigation(investigation_id: str) -> dict[str, Any]:
    path = _investigation_file(investigation_id)
    return _read_json(path, label="Investigation")


@app.get("/api/v1/reports/{report_id}")
def get_report(report_id: str) -> dict[str, Any]:
    report = _read_json(_report_file(report_id), label="Diagnosis report")
    validation_path = REPORTS_DIR / f"{report_id}.validation.json"
    validation = None
    if validation_path.is_file():
        validation = _read_json(validation_path, label="Report validation")
    return {
        "report": report,
        "validation": validation,
    }
