OpsPilot FastAPI batch
======================

Files:
- app/__init__.py
- app/main.py
- tests/api/test_main.py

This API wraps the existing:
- RAGRetriever
- GroqDiagnosisService
- build_investigation_graph

It reads an existing evidence collection from:
artifacts/collections/<INCIDENT_ID>/

Required collection files:
- evidence-snapshot.json
- evidence-items.json

It does not collect live Kubernetes evidence. The MCP collector remains a
separate process on port 8001. This API runs locally on port 8000 and never
performs Kubernetes mutations.

Install (if needed):
.venv-embedding-lab\Scripts\python.exe -m pip install fastapi uvicorn groq jsonschema

Tests:
.venv-embedding-lab\Scripts\python.exe -m pytest tests\api -q

Run from the OpsPilot repository root:
.venv-embedding-lab\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Open API docs:
http://127.0.0.1:8000/docs

Endpoints:
GET  /health
POST /api/v1/investigations
GET  /api/v1/investigations/{investigation_id}
GET  /api/v1/reports/{report_id}

Example request:
{
  "collection_id": "INC-SC01-GROQ-20261123-01",
  "scenario_id": "SC-01",
  "kubernetes_version": "1.37",
  "query": "Kubernetes CrashLoopBackOff repeated restarts application exit",
  "top_k": 5
}

Example PowerShell request:
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/api/v1/investigations" `
  -ContentType "application/json" `
  -Body '{"collection_id":"INC-SC01-GROQ-20261123-01","scenario_id":"SC-01","kubernetes_version":"1.37","query":"Kubernetes CrashLoopBackOff repeated restarts application exit","top_k":5}'

The API applies the current EQG freshness policy:
pod_inventory: 300s
pod_status: 180s
pod_logs: 900s
pod_events: 600s

It derives the expected Pod UID from the collection and rejects collections
that contain evidence for multiple Pod UIDs.
