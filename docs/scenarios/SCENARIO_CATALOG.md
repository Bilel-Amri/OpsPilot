# OpsPilot Scenario Catalog

> Status date: 2026-11-20.
> This catalog is the **single source of truth** for which Kubernetes incidents
> OpsPilot can currently diagnose, which ones are prepared, and which ones are
> blocked by missing read-only MCP capability.

## Status vocabulary (never merge these levels)

| Label | Exact meaning |
|---|---|
| **Planned** | Identifier reserved and design documented; no contract/manifest committed. |
| **Implemented** | `scenario.yaml` contract + reproduction manifest exist in `scenarios/`. |
| **Unit-tested** | Deterministic synthetic fixtures exercise the contract (valid, incomplete, contradictory, stale, provenance-corrupt). No cluster needed. |
| **Live-reproduced** | The manifest was applied to the isolated Kind lab and the expected failure state was observed. |
| **MCP-collected** | The four read-only MCP tools returned the evidence for that incident and an evidence snapshot was saved. |
| **EQG-validated** | A saved EQG report for the live collection is `SUFFICIENT` (or the documented expected decision) with zero unexplained issues. |

A scenario is **not** "fully validated" because a YAML file exists. The table
below lists each level separately.

## Coverage matrix — eight incident areas

All scenario IDs are stable. `SC-01`, `SC-02`, `SC-04` are the mandatory MVP
families and are never renumbered or replaced.

| ID | Category | Incident | Status | Test coverage | Priority |
|---|---|---|---|---|---|
| SC-01 | Workloads | CrashLoopBackOff | Implemented · Unit-tested · Live-reproduced · MCP-collected · EQG-validated | `tests/eqg/test_scenario_evaluations.py`, `tests/eqg/test_scenario_aware_collector.py`, `tests/test_scenario_contracts.py` | 1 |
| SC-02 | Workloads | ImagePullBackOff | Implemented · Unit-tested · Live-reproduced · MCP-collected · EQG-validated | same + `tests/scenarios/test_sc02_live_regression.py` | 1 |
| SC-03 | Scheduling | Pending Pod / FailedScheduling (covers unsatisfiable resource requests) | Implemented · Unit-tested | `tests/scenarios/test_sc03_pending_pod.py`, `tests/eqg/test_extractor_conditions.py`, `tests/scenarios/test_scenario_catalog.py` | 2 |
| SC-04 | Workloads (resources) | OOMKilled | Implemented · Unit-tested · Live-reproduced · MCP-collected · EQG-validated | `tests/eqg/test_scenario_evaluations.py`, `tests/eqg/test_scenario_aware_collector.py` | 1 |
| SC-05 | Configuration | Missing ConfigMap (`CreateContainerConfigError`) | Implemented · Unit-tested | `tests/scenarios/test_sc05_missing_configmap.py` | 4 |
| SC-06 | Debugging | Failed liveness probe (kubelet restarts) | Implemented · Unit-tested | `tests/scenarios/test_sc06_failed_liveness.py` | 5 |
| SC-07 | Networking | Service without ready endpoints | Planned — blocked | — | 3 |
| SC-08 | Networking | DNS resolution failure | Planned — blocked | — | 3 |
| SC-09 | Networking | NetworkPolicy blocks traffic | Planned — blocked | — | 3 |
| SC-10 | Storage | PVC Pending | Planned — blocked | — | 2 |
| SC-11 | Storage | Failed volume mount | Planned — blocked | — | 2 |
| SC-12 | Configuration | Missing Secret | Planned — blocked | — | 4 |
| SC-13 | Security | RBAC Forbidden | Planned — blocked | — | 4 |
| SC-14 | Security | Image pull authentication failure | Planned — blocked | — | 4 |
| SC-15 | Nodes | NodeNotReady | Planned — blocked | — | 5 |
| SC-16 | Nodes | MemoryPressure | Planned — blocked | — | 5 |
| SC-17 | Debugging | Failed readiness probe | Planned — blocked | — | 5 |

"Blocked" always means **blocked by missing read-only MCP tools**, never by a
missing test idea. See [`MCP_GAPS.md`](MCP_GAPS.md).

## Implemented scenarios — evidence requirements

Every contract lives in `scenarios/<dir>/scenario.yaml` and uses only the four
supported source types: `pod_inventory`, `pod_status`, `pod_logs`,
`pod_events`. Contracts are validated by `eqg/scenario.py`.

### SC-01 — CrashLoopBackOff

- Manifest: `scenarios/sc-01-crashloopbackoff/deployment.yaml`
- Live evidence: collection `INC-77c631368e524ffb9a6187cf3e1d1c8a` → `SUFFICIENT`, zero issues.
- Critical evidence: `pod_uid`, `pod_phase`, `container_state_waiting_reason`
  = `CrashLoopBackOff`, `restart_count`, `container_image`.
- Strong evidence: `last_state_terminated`, `resource_requests_limits`,
  `logs_current`, `logs_previous`, `linked_events`.
- Pitfall: a Pod phase is not a container state; `Running` phase plus a waiting
  container is expected.

### SC-02 — ImagePullBackOff

- Manifest: `scenarios/sc-02-imagepullbackoff/deployment.yaml`
- Live evidence: collection `INC-SC02-LIVE-002` → `SUFFICIENT`, zero issues.
- Critical evidence: `pod_uid`, `pod_phase`, `container_state_waiting_reason`
  = `ImagePullBackOff`, `container_image`, `no_errimageneverpull`,
  `linked_events` matching `ErrImagePull`.
- Pitfall: `ErrImagePull` and `ImagePullBackOff` are consecutive phases of the
  same failure. A generic `Failed` event reason is **not** accepted as proof.
- Historical regression: `INC-SC02-LIVE-001` is recorded as `PARTIAL` because the
  old matcher compared only the Event reason. `tests/scenarios/test_sc02_live_regression.py`
  proves the untouched evidence now passes without lowering the expectation.

### SC-04 — OOMKilled

- Manifest: `scenarios/sc-04-oomkilled/deployment.yaml`
- Live evidence: collection `INC-SC04-LIVE-001` → `SUFFICIENT`, zero issues.
- Critical evidence: `pod_uid`, `container_last_state_terminated_reason` =
  `OOMKilled`, `exit_code`, `restart_count`, `resource_limits`.
- Pitfall: `OOMKilled` must come from the observed terminated reason; exit code
  137 alone is not proof.

### SC-03 — Pending Pod / FailedScheduling

- Manifest: `scenarios/sc-03-pending-pod/pod.yaml` (bare Pod; no controller).
- Reproduction: the Pod requests 64 CPUs, which the single-node Kind lab cannot
  satisfy. The Pod stays `Pending` with `PodScheduled=False` /
  `reason=Unschedulable` and a `FailedScheduling` Event.
- Critical evidence: `pod_uid`, `pod_phase=Pending`,
  `pod_condition_scheduled_status=False`,
  `pod_condition_scheduled_reason=Unschedulable`, `node_name` expected absent,
  `resource_requests`, `linked_events` matching `FailedScheduling`.
- Supporting: condition message, container image, event timestamps.
- Expected absence: current and previous logs (the container never started).
- Pitfall: `Pending` alone is not `FailedScheduling`. A present `node_name`
  contradicts the unscheduled state. Logs must not be invented.
- Deduplication: "unsatisfied CPU/memory request" is the same evidence family
  (`PodScheduled=False` + `FailedScheduling` Event) and is represented by SC-03
  instead of a duplicate scenario.

### SC-05 — Missing ConfigMap

- Manifest: `scenarios/sc-05-missing-configmap/deployment.yaml`
- Reproduction: the container reads a key from a ConfigMap that is deliberately
  never created. **The entire ConfigMap object is absent** (not a missing key in
  an existing ConfigMap). The container enters
  `Waiting(reason=CreateContainerConfigError)` and the kubelet emits a `Failed`
  Event naming the ConfigMap.
- Critical evidence: `pod_uid`, `pod_phase=Pending`,
  `container_state_waiting_reason=CreateContainerConfigError`,
  `container_image`, `linked_events` matching
  `configmap "demo-sc05-missing-config" not found`.
- Supporting: event timestamps; logs are expected absent.
- Pitfall: this is not `ImagePullBackOff` and not `CrashLoopBackOff`.
- Safety: the ConfigMap is never created by the scenario, and no Secret is read.

### SC-06 — Failed liveness probe

- Manifest: `scenarios/sc-06-failed-liveness/deployment.yaml`
- Reproduction: the healthy demo app serves `/healthz`, but the liveness probe
  targets `/probe-not-configured` (HTTP 404). The kubelet reports `Unhealthy`
  and restarts the container until back-off.
- Critical evidence: `pod_uid`, `container_state_waiting_reason=CrashLoopBackOff`,
  `restart_count >= 2`, `container_image`, `linked_events` matching
  `Liveness probe failed`.
- Supporting: event timestamps; logs are optional and may be unavailable.
- Pitfall: a readiness failure only removes a ready Pod from Service endpoints;
  it must never be reported as a liveness restart. Probe **configuration** is not
  yet returned by `get_pod_status`, so the proof comes from the Event message.

## Planned scenarios — why each is blocked

| ID | Required evidence | Missing capability |
|---|---|---|
| SC-07 | Service, selector, ready endpoints, EndpointSlices | `list_services` / `get_endpointslices` |
| SC-08 | Pod logs with resolution errors + Service/DNS context | `get_service` + CoreDNS/Pod DNS config; logs alone are a hypothesis |
| SC-09 | NetworkPolicy spec + affected traffic path | `list_networkpolicies` |
| SC-10 | PVC phase, events, StorageClass, PV | `list_pvcs` / `get_pvc` / `get_storageclass` |
| SC-11 | Pod volume mounts, PVC binding, kubelet mount Events | volume fields in `get_pod_status` + PVC/PV tools |
| SC-12 | Secret reference metadata only (never contents) | `get_secret_metadata` with `secrets get` would violate the no-secret rule; needs a metadata-only API design |
| SC-13 | ServiceAccount, Role/RoleBinding, authorization decision | `check_rbac_permissions` (`SelfSubjectAccessReview`) |
| SC-14 | Event detail + registry auth context | Event evidence exists, but registry auth context needs `imagePullSecrets` metadata (references only) |
| SC-15 | Node conditions, taints, readiness | `get_node_status` / `list_nodes` |
| SC-16 | Node conditions + allocatable/usage | `get_node_status` + metrics (metrics-server optional) |
| SC-17 | Readiness probe configuration + Pod ready condition | probe fields in `get_pod_status`; a Service/EndpointSlice link for impact |

These incidents are **not** weakly modeled with Pod-only evidence. A Pod-only
contract would either pass on evidence that does not prove the cause or force an
unnatural `SUFFICIENT`. Both would violate the EQG rules.

## Mode A vs Mode B

- **Mode A — known scenario.** A contract matches the incident family. The
  collector polls only the sources required by its critical observations and the
  EQG applies the contract rules.
- **Mode B — unrecognized incident.** No contract exists. OpsPilot must not
  reject the request and must not borrow an unrelated contract. It collects
  whatever the four read-only tools support, evaluates provenance / freshness /
  completeness **without scenario-specific expectations**, reports only supported
  observations, lists missing evidence, and keeps hypotheses tentative.
- A scenario YAML is a test contract, never a gate on user requests.

## Reproduction and reset

```powershell
# Reproduce (human-triggered; OpsPilot itself never mutates the cluster)
./scripts/run-scenario.ps1 -Scenario SC-03

# Optional manual evidence snapshot (S1 script, no MCP)
./scripts/collect-manual-evidence.ps1 -Scenario SC-03

# Reset only this scenario's objects
./scripts/reset-scenario.ps1 -Scenario SC-03

# Reset every lab scenario (still namespace-scoped)
./scripts/reset-scenario.ps1 -Scenario ALL
```

Valid `-Scenario` values: `SC-01`, `SC-02`, `SC-03`, `SC-04`, `SC-05`, `SC-06`.

### Safety rules for live reproduction

- Apply only inside the isolated `opspilot-lab` namespace.
- Never delete the cluster, unrelated namespaces or persistent user data.
- Never read Secret contents.
- SC-03 consumes no CPU (the Pod never runs); SC-06 uses a 128Mi limit.
- Live reproduction of SC-03/05/06 was **not** performed in this iteration: it
  requires explicit authorization to apply manifests to the user's cluster.

## Contracts: supported fields

Existing required keys: `scenario_id`, `title`, `family`,
`required_observations`. Optional catalog metadata added and validated by
`eqg/scenario.py`: `category` (one of the eight categories), `priority` (1–5),
`cleanup` (non-empty string), `deployment` (non-empty string). Existing v1
contracts without these fields still load.

An observation rule supports: `field`, `source_type`, `criticality`
(`critical` / `expected`), `expected_value`, `expected_condition`,
`expected_absence`, `absence_policy`, and documentation-only `note`.

## Known limitations

- SC-03/05/06 are **not** live-reproduced, MCP-collected or EQG-validated yet.
  Their tests are synthetic and deterministic.
- The collector still polls a fixed status budget; it stops early only when all
  critical observations pass. Missing critical fields are now recorded, but no
  new polling source exists.
- `get_pod_status` does not return probe configuration, volume mounts,
  ConfigMap/Secret references, or container environment. Contracts relying on
  those must wait for MCP work.
- The eight-category coverage is a **catalog** coverage; only six scenarios are
  implemented. Networking, storage, security and node categories remain blocked.
