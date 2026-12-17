# MCP Capability Gaps for Incident Scenarios

> Status date: 2026-11-20.
> Companion to [`SCENARIO_CATALOG.md`](SCENARIO_CATALOG.md). This document lists
> what the current read-only MCP server can prove, what it cannot, and the
> smallest safe additions required for the planned scenarios.

## 1. Current capability (implemented and exercised)

Server: `mcp/server.py`. Identity: ServiceAccount `opspilot-mcp` bound to
`opspilot-mcp-readonly` in `opspilot-lab` (`k8s/rbac/`).

| Tool | Kubernetes API call | RBAC verb | Fields OpsPilot can use | Evidence source |
|---|---|---|---|---|
| `list_pods()` | `pods.list` | `pods list` | name, namespace, UID, resourceVersion, container name/image/imagePullPolicy | `pod_inventory` |
| `get_pod_status(pod_name)` | `pods.get` | `pods get` | UID, phase, Pod reason/message, nodeName, PodIP, hostIP, startTime, conditions, containers (image, requests/limits, restartCount, state, lastState, ready, started) | `pod_status` |
| `get_pod_logs(pod_name, container_name, previous, tail_lines, timestamps, limit_bytes)` | `pods/log.get` | `pods/log get` | current/previous logs, availability, container id | `pod_logs` |
| `get_recent_events(pod_name?, since_seconds, event_type, limit)` | `events.list` | `events get,list` | Event type/reason/message/timestamps, involvedObject (kind/name/namespace/UID), source, count | `pod_events` |

What this supports well: container lifecycle failures (CrashLoopBackOff,
ImagePullBackOff, OOMKilled, config errors, liveness restarts) and Pod-level
scheduling state (`PodScheduled=False`, `FailedScheduling` Event).

What it explicitly **cannot** do:

- Read Secrets (by policy, not an oversight).
- Return probe configuration, env vars, volume mounts, ConfigMap/Secret refs.
- Read Services, EndpointSlices, PVCs, PVs, StorageClasses, Nodes,
  NetworkPolicies, ServiceAccounts, Roles, or RoleBindings.
- Scope Events to a non-Pod object in the evidence adapter; `pod_events` items are
  tied to one Pod UID.

## 2. Gap-to-scenario matrix

| Scenario | Missing evidence | Missing tool(s) | Why Pod-only evidence is not enough |
|---|---|---|---|
| SC-07 Service without endpoints | Service selector, EndpointSlices, ready Pods | `list_services`, `get_service`, `list_endpointslices` | A Ready Pod does not prove a Service selects it. A Service with zero endpoints requires both objects. |
| SC-08 DNS failure | Service name/namespace, CoreDNS logs, Pod DNS config | `get_service`, `get_pod_status` extension, `get_pod_logs` for CoreDNS | Application logs alone show a symptom; proving DNS needs the resolution target and DNS path. |
| SC-09 NetworkPolicy blocks traffic | Policy spec, pod selector, ingress/egress rules | `list_networkpolicies` | Nothing in Pod status shows a policy denial. |
| SC-10 PVC Pending | PVC phase, Events, StorageClass, PV | `list_pvcs`, `get_pvc`, `get_storageclass`, resource-scoped events | A Pending Pod says nothing about why the claim is unbound. |
| SC-11 Failed volume mount | Pod volumes, PVC binding, kubelet mount Events | `get_pod_status` volume fields + PVC/PV tools | Container state may be `ContainerCreating`; the cause is in volume status and Events. |
| SC-12 Missing Secret | Secret reference metadata (never contents) | metadata-only Secret inspection | Reading Secret data is forbidden. Only the reference and the kubelet Event are acceptable. |
| SC-13 RBAC Forbidden | ServiceAccount identity, Role/RoleBinding, authorization decision | `check_rbac_permissions` (`SelfSubjectAccessReview`) | Application logs show `403`; proving which permission is missing requires an authorization check. |
| SC-14 Image pull auth failure | Pull secret reference + Event detail | `get_pod_status` imagePullSecrets metadata | `ImagePullBackOff` is not specific to authentication; the Event message and pull-secret reference are needed. |
| SC-15 NodeNotReady | Node conditions, taints | `get_node_status`, `list_nodes` | Pod status only shows the effect (Pending/Unknown), not the node cause. |
| SC-16 MemoryPressure | Node conditions, allocatable, usage | `get_node_status` (+ optional metrics) | Pod eviction alone does not prove node pressure. |
| SC-17 Failed readiness probe | Probe configuration, ready condition, Service endpoints | `get_pod_status` probe fields + Service/EndpointSlice tools | Readiness impact is endpoint removal; without the Service link the diagnosis is incomplete. |

## 3. Proposed tools (design only — NOT implemented)

Nothing in this section exists in code or RBAC today. Each proposed tool is
read-only, namespace-scoped where the resource allows it, and must reject
unknown input before calling the API.

### P1 — `list_pvcs` / `get_pvc`

- Purpose: SC-10, SC-11.
- Input: `list_pvcs()`; `get_pvc(pvc_name)`.
- Output: name, namespace, UID, resourceVersion, phase, storageClassName,
  volumeName, accessModes, capacity, conditions, Events summary.
- RBAC: `persistentvolumeclaims get,list`.
- Errors: 404 → explicit `not_found`; 403 → explicit refusal; never fabricate.
- Tests: fixture with Pending/Bound phases; wrong namespace; missing claim.
- Evidence: new `pvc_status` source type + adapter + contract tests.

### P1 — `get_storageclass`

- Purpose: SC-10 (unprovisionable claim).
- Input: `get_storageclass(name)`.
- Output: name, provisioner, volumeBindingMode, reclaimPolicy, parameters
  (no sensitive values expected), allowedTopologies.
- RBAC: `storageclasses get` (cluster-scoped; justify in review).
- Tests: present/absent class; default-class annotation.
- Evidence: `storageclass` source type.

### P1 — `list_services` / `get_service` / `list_endpointslices`

- Purpose: SC-07, SC-17.
- Input: `list_services()`, `get_service(name)`, `list_endpointslices(service_name?)`.
- Output: Service selector/ports/type/clusterIP/UID; EndpointSlice labels,
  endpoints with `conditions.ready`, targetRef Pod UID.
- RBAC: `services get,list`; `discovery.k8s.io/endpointslices get,list`.
- Relationship rule: link Service → selector → Pod labels → EndpointSlice
  `targetRef.uid`. Never mix a Pod from another Service.
- Tests: zero endpoints; ready vs not-ready endpoints; selector mismatch.
- Evidence: `service`, `endpointslice` source types.

### P2 — `get_node_status` / `list_nodes`

- Purpose: SC-15, SC-16.
- Input: `get_node_status(node_name)`, `list_nodes()`.
- Output: conditions (Ready, MemoryPressure, DiskPressure, PIDPressure),
  taints, capacity/allocatable, kubelet version. No node shell, no logs.
- RBAC: `nodes get,list` (cluster-scoped, read-only; least privilege review).
- Tests: NotReady, MemoryPressure, taints, unknown node.
- Evidence: `node_status` source type.

### P2 — `check_rbac_permissions`

- Purpose: SC-13.
- Input: `check_rbac_permissions(verb, resource, namespace?, subresource?)`.
- Output: `allowed: bool`, evaluation notes from `SelfSubjectAccessReview`.
- RBAC: `authorization.k8s.io selfsubjectaccessreviews create` (the only
  non-get verb; it evaluates, it does not grant). Must be reviewed explicitly.
- Tests: allowed and denied cases against the lab ServiceAccount.
- Evidence: `authorization_decision` source type.
- Constraint: never mutate RBAC to "fix" a scenario.

### P3 — `list_networkpolicies`

- Purpose: SC-09.
- Input: `list_networkpolicies()`.
- Output: name, UID, podSelector, policyTypes, ingress/egress rules.
- RBAC: `networking.k8s.io networkpolicies get,list`.
- Tests: empty policy, default-deny, selector matching.
- Evidence: `networkpolicy` source type.

### P3 — metadata-only ConfigMap/Secret inspection

- Purpose: SC-05 (richer proof), SC-12.
- Input: `get_configmap_metadata(name)`, `get_secret_metadata(name)`.
- Output: name, UID, keys **names only**, creationTimestamp. Never `data` or
  `stringData`.
- RBAC: ConfigMaps `get`; Secrets `get` would expose contents through the API
  even if code ignores them. The acceptable alternative is `list` with a
  server-side field selector that omits data, or an admission/policy design
  reviewed by the supervisor. Until then SC-12 stays blocked.
- Tests: assert no `data` key is ever serialized; refusal path.
- Evidence: `configmap_metadata`, `secret_metadata` source types.

## 4. Cross-cutting requirements before any tool is added

1. **Evidence schema:** add the source type to `eqg/source_types.py`
   (`ALLOWED_SOURCE_TYPES`, `SOURCE_TOOL_MAP`, `TOOL_TO_SOURCE_TYPE`).
2. **Adapter:** `eqg/evidence_adapter.py` must preserve UID/namespace/name and
   reject mixed identities.
3. **Extractor:** add fields to `eqg/extractors.py` without changing existing
   fields. Existing contracts must keep loading.
4. **Provenance:** every new source needs a valid tool mapping, identity check
   and payload hash.
5. **RBAC:** least privilege, explicit refusal tests in
   `tests/test_rbac_manifests.py`, runtime `kubectl auth can-i` verification.
6. **Contract tests:** valid / incomplete / contradictory / stale / corrupt-hash
   fixtures per new scenario.
7. **No Secret contents:** a tool that returns Secret `data` is rejected even if
   the scenario would be easier to diagnose.

## 5. What OpsPilot must do with the current gaps (Mode B)

When no implemented contract covers the incident:

- Collect only Pod inventory, Pod status, Pod logs and Pod Events.
- Evaluate provenance, freshness, completeness and consistency **without**
  scenario-specific expectations.
- Report what the evidence supports, and state which resources/tools were not
  available.
- Keep the diagnosis tentative; never claim a known scenario passed.
- Never invent Service, PVC, Node or RBAC evidence.

This is why the catalog marks SC-07…SC-17 as planned and blocked instead of
shipping weak contracts that would force `SUFFICIENT`.
