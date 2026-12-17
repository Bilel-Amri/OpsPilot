OpsPilot Groq Diagnosis Integration patch

Contents:
- diagnosis/llm_output.schema.json: strict Groq response schema
- diagnosis/service.py: Groq generation service, evidence minimization/redaction,
  local report construction and JSON Schema validation
- workflows/investigation.py: LangGraph graph with diagnosis and validation nodes
- tests/diagnosis/test_groq_service.py: fake-Groq unit tests
- tests/workflows/test_investigation_groq.py: workflow test
- scripts/run_saved_investigation.py: run a saved collection through the full workflow

Apply this ZIP to the OpsPilot repository root, preserving folder paths.
It does not replace your existing diagnosis validator, report schema, RAG
retriever or EQG implementation.

Install dependencies in .venv-embedding-lab:
  .venv-embedding-lab\Scripts\python.exe -m pip install groq jsonschema

Run focused tests:
  .venv-embedding-lab\Scripts\python.exe -m pytest tests\diagnosis tests\workflows -q

Inspect the MCP collector CLI before creating a fresh collection:
  .venv-embedding-lab\Scripts\python.exe -m eqg.collect_cli --help

After a fresh collection, run for example:
  .venv-embedding-lab\Scripts\python.exe scripts\run_saved_investigation.py --collection-dir artifacts\collections\YOUR-INCIDENT-ID --scenario scenarios\sc-01-crashloopbackoff\scenario.yaml --kubernetes-version 1.37 --query "Kubernetes Pod CrashLoopBackOff container restart behavior" --expected-pod-uid YOUR-POD-UID

The script uses the configured freshness limits and saves validated reports to
artifacts/reports. Do not loosen freshness limits just to reuse an old snapshot.
