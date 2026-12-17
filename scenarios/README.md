# OpsPilot incident scenarios

Each folder contains:

- `<manifest>.yaml` — the manifest that creates the incident (usually a
  Deployment; SC-03 is a bare Pod).
- `scenario.yaml` — the contract: scenario id, family, category, priority,
  expected observations, criticality, cleanup, and the expected pitfalls.

Contracts are loaded and validated by `eqg/scenario.py`. They describe what a
**healthy collection** should contain; they never fabricate observations
(NFR-01). Observed facts come only from MCP collection or saved live artifacts.

## Current catalog

| ID | Folder | Incident | Category | Contract status |
|---|---|---|---|---|
| SC-01 | `sc-01-crashloopbackoff/` | CrashLoopBackOff | workloads | implemented, unit-tested, live-validated |
| SC-02 | `sc-02-imagepullbackoff/` | ImagePullBackOff | workloads | implemented, unit-tested, live-validated |
| SC-03 | `sc-03-pending-pod/` | Pending Pod / FailedScheduling | scheduling | implemented, unit-tested (no live run) |
| SC-04 | `sc-04-oomkilled/` | OOMKilled | workloads | implemented, unit-tested, live-validated |
| SC-05 | `sc-05-missing-configmap/` | Missing ConfigMap | configuration | implemented, unit-tested (no live run) |
| SC-06 | `sc-06-failed-liveness/` | Failed liveness probe | debugging | implemented, unit-tested (no live run) |

"Live-validated" means the scenario was reproduced in the lab, collected through
MCP, and evaluated by EQG with a saved `SUFFICIENT` report. SC-03/05/06 have only
synthetic tests so far.

The full eight-category matrix (including planned IDs SC-07…SC-17) and the exact
status definitions are in
[`docs/scenarios/SCENARIO_CATALOG.md`](../docs/scenarios/SCENARIO_CATALOG.md).
Missing read-only tools are documented in
[`docs/scenarios/MCP_GAPS.md`](../docs/scenarios/MCP_GAPS.md).

## Numbering

SC-01/SC-02/SC-04 are the mandatory MVP families (spec §4.1) and are never
renumbered. SC-03 was reserved for the optional Pending Pod extension (spec
§4.3) and is now implemented. The remaining identifiers are reserved as listed
in the catalog.

## Supported evidence sources

Only these source types exist in the implementation:

- `pod_inventory`
- `pod_status`
- `pod_logs`
- `pod_events`

A contract that needs Services, PVCs, Nodes or RBAC evidence cannot be added
until the corresponding MCP tool, RBAC rule, evidence adapter and source type
exist. Do not fake `EvidenceItem`s.

## Run, collect, reset

```powershell
./scripts/run-scenario.ps1 -Scenario SC-03
./scripts/collect-manual-evidence.ps1 -Scenario SC-03
./scripts/reset-scenario.ps1 -Scenario SC-03      # or -Scenario ALL
```

Valid values: `SC-01`, `SC-02`, `SC-03`, `SC-04`, `SC-05`, `SC-06`.

Generation is human-triggered only (`scripts/run-scenario.ps1`), consistent with
the no-remediation boundary (spec §15.3): the MVP itself never mutates the
cluster; these manifests exist solely to create laboratory incidents.

## Safety

- Apply only inside `opspilot-lab`.
- Never delete the cluster or unrelated namespaces.
- Never read Secret contents.
- SC-03 requests 64 CPUs so the Pod stays Pending and consumes no CPU.
- Cleanup commands are declared per contract and implemented in
  `scripts/reset-scenario.ps1`.
