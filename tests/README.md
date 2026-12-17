# Tests

Everything here runs **without a cluster and without network access** (spec
§16.4: no implicit network calls in unit tests). Cluster-level validations
(`kubectl auth can-i`, scenario generation, image build) are executed by
`scripts/*.ps1` and documented in `docs/project/S0_S1_PLAN.md`.

## Repository / contract tests

| File | Covers |
|---|---|
| `test_yaml_validity.py` | Kind config structure + pinned node image; all committed YAML parses; demo app is not the backend and supports the scenario behaviors |
| `test_rbac_manifests.py` | Role grants exactly `pods get,list` / `pods/log get` / `events get,list`; never secrets, never write verbs; RoleBinding scoped to the lab namespace |
| `test_scenario_contracts.py` | The three mandatory scenarios (SC-01/SC-02/SC-04) exist with contract + deployment; SC-02 uses a valid pull-attempt design; workloads target `opspilot-lab` |

## EQG tests

| File | Covers |
|---|---|
| `tests/eqg/test_engine.py` | Decision priority and dimension aggregation |
| `tests/eqg/test_scenario_evaluations.py` | SC-01/02/04 valid, degraded and conflicting fixtures |
| `tests/eqg/test_scenario_aware_collector.py` | Bounded polling, early stop on satisfied criticals, recorded missing critical fields, timeouts |
| `tests/eqg/test_extractor_conditions.py` | Pod condition/node extraction and `scheduled` alias |
| `tests/eqg/test_temporal_completeness.py` | Temporal proof for restart thresholds |

## Scenario tests

| File | Covers |
|---|---|
| `tests/scenarios/test_scenario_catalog.py` | Every committed contract loads; unique IDs/families; metadata, manifest paths and scenario labels |
| `tests/scenarios/test_sc03_pending_pod.py` | SC-03 valid, missing event, wrong reason, unscheduled contradiction, conflicting phases, stale, corrupt provenance |
| `tests/scenarios/test_sc05_missing_configmap.py` | SC-05 valid, missing event, wrong waiting reason, unrelated event, contradiction, stale, corrupt provenance |
| `tests/scenarios/test_sc06_failed_liveness.py` | SC-06 valid, missing probe Event, OOM vs liveness, readiness vs liveness, contradiction, stale, corrupt provenance |
| `tests/scenarios/test_sc02_live_regression.py` | Historical `INC-SC02-LIVE-001` stays PARTIAL; the untouched evidence passes the current matcher. Skips when artifacts are absent. |

Scenario tests are synthetic and deterministic. A live collection is never
required. The SC-02 regression test reads committed artifacts only.

## Run

```powershell
# first time only (from the repository root):
python -m pip install -r requirements-dev.txt

# everything
python -m pytest tests/ -v

# scenario catalog + new scenario contracts + collector
python -m pytest tests/scenarios tests/eqg/test_extractor_conditions.py tests/eqg/test_scenario_aware_collector.py -q

# evidence / decision contracts
python -m pytest tests/contracts -q
```

Later suites (per stage): MCP integration (requires cluster), RBAC runtime
(`kubectl auth can-i`), RAG ingestion/retrieval (S4), workflow (S5),
non-regression frozen set (§16.1).
