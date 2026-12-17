# OpsPilot Architecture

Source of truth: `docs/specification/Cahier_des_charges_OpsPilot.pdf` V1.3
(canonical copy; spec §7–§11, §14).
This page explains the architecture in the repository's own words for day-to-day work.

## 1. Design principles

1. **Modular monolith, not microservices** (spec §4.2, §7.2): one FastAPI backend
   contains the API, workflow coordination, RAG access and EQG service. One
   deliberate exception to the single process: the **MCP server is a separate
   component** so the Kubernetes-facing permissions live in exactly one place.
2. **EQG is a deterministic Python module**, independent of any LLM provider
   (spec §7.2). No network, no randomness, no model behind the gate. Votes on the
   quality of evidence come from typed rules, not from the model.
3. **Read-only Kubernetes access, forever** (spec §15.3): OpsPilot never creates,
   updates, patches, deletes, restarts or scales anything. RBAC + tools + tests all
   enforce this. The *only* allowed cluster mutations are the scenario scripts that
   deploy the deliberately-broken demo workloads (a human explicitly runs them and
   the scripts are documented lab actions, not system behavior).
4. **Determinism where decisions are made, honesty everywhere**: snapshots are
   immutable, evidence fields unknown stay `null`/`unknown` (never fabricated), and
   any collection error is surfaced, never silently converted into neutral data
   (NFR-01).
5. **Separate citation domains**: operational observations are referenced `E…`,
   documentation passages `D…` (spec §8.6). Documentation `D` explains a mechanism
   but **never proves** that something happened in the cluster.

## 2. Logical architecture

```mermaid
flowchart TB
    subgraph UI["Interface layer (S5)"]
        RE["React + TypeScript web UI<br/>(dashboard, incident, evidence & EQG,<br/>diagnostic, benchmark, corpus screens)"]
    end

    subgraph BE["FastAPI backend - modular monolith (S5)"]
        API["REST API + Pydantic validation<br/>(routes per spec §13.3)"]
        WF["LangGraph investigation workflow<br/>(one graph, explicit state)"]
        EQG["EQG module - pure deterministic Python (S3)"]
        RAGv["RAG service (S4)<br/>lexical / dense / hybrid / rerank"]
        VAL["Post-generation report validator<br/>(claims, E/D refs, permitted status)"]
    end

    subgraph MCP["MCP server (S2) - separate process"]
        TOOLS["4 read-only tools:<br/>list_pods, get_pod_status,<br/>get_pod_logs, get_recent_events"]
        RBAC["RBAC: opspilot-mcp ServiceAccount<br/>pods: get,list · pods/log: get · events: get,list<br/>NO secrets · NO mutations"]
    end

    subgraph DATA["Data layer"]
        PG[("PostgreSQL<br/>incidents, snapshots, evidence,<br/>EQG results, docs/chunks,<br/>evaluation runs, audit")]
        PV[("pgvector (S4, optional)<br/>dense embeddings")]
    end

    subgraph LAB["Incident laboratory (implemented S0/S1, untested until G0)"]
        KIND["Kind cluster<br/>namespace opspilot-lab"]
        SC["Scenario manifests SC-01 / SC-02 / SC-04<br/>+ demo-app image"]
    end

    RE -->|HTTP| API
    API --> WF
    WF -->|"MCP client call (real required, spec §9.1)"| TOOLS
    TOOLS --> RBAC --> KIND
    SC -->|generates incidents| KIND
    WF --> EQG
    WF --> RAGv
    WF --> VAL
    API --> PG
    EQG --> PG
    RAGv --> PG
    RAGv -.-> PV
```

## 3. Investigation data flow (spec §7.3, §11.1)

```mermaid
flowchart LR
    A[Incident declared<br/>UC-01] --> B[FastAPI validates<br/>namespace + resource id]
    B --> C[MCP client calls<br/>read-only tools]
    C --> D[Raw responses kept +<br/>normalized to EvidenceItems]
    D --> E[Immutable snapshot<br/>frozen + hashed]
    E --> F{{EQG evaluation<br/>completeness / freshness /<br/>consistency / provenance}}
    F -->|decision + reasons| G[RAG retrieves version-<br/>compatible documentation]
    G --> H[Constrained LLM context]
    H --> I[Structured report<br/>claims, E refs, D refs, limitations]
    I --> J{Post-generation validator:<br/>IDs exist? refs typed? status<br/>allowed by EQG decision?}
    J -->|reject| H
    J -->|accept| K[PostgreSQL persists report<br/>+ audit trail]
```

The EQG decision (spec §10.5) gates what generation may state:

| Decision | Meaning | Allowed diagnosis strength |
|---|---|---|
| `SUFFICIENT` | critical fields present, provenance valid, identity/time coherent | confirmed (subject to validator) |
| `PARTIAL` | non-critical info missing | tentative hypotheses with explicit limits |
| `STALE` | critical evidence not attachable to incident window/instance | no confirmed diagnosis; recommend recollection |
| `CONFLICTED` | critical observations incompatible for same identity/window | abstain on the conflicting cause, expose conflict |
| `INVALID_PROVENANCE` | required source/identity/hash/collection missing or invalid | evidence rejected; confirmed diagnosis blocked |

Dimensions are kept as **independent flags** — a snapshot can be simultaneously
`PARTIAL` and `STALE`; the aggregate decision follows a documented priority
policy (spec §10.5). Freshness thresholds are per-source/per-scenario, never a
universal TTL (spec §10.5, R-05).

## 4. Layer responsibilities & technology (spec §7.1)

| Layer | Responsibility | Technology |
|---|---|---|
| Interface | declare incident; view evidence, EQG, report, metrics | React + TypeScript (S5) |
| API | request validation, access control, orchestration, persistence | FastAPI + Pydantic (S5) |
| Collect | access Kubernetes resources, return structured evidence | MCP Python SDK v2, k8s API (S2) |
| EQG | evaluate observation properties with deterministic rules | pure Python, typed schemas (S3) |
| RAG | ingestion, metadata, retrieval, reranking, citations | LangChain, PostgreSQL FTS, pgvector (S4) |
| Workflow | steps, errors, state, EQG-driven branching | LangGraph (S5) |
| Data | persist incidents, snapshots, docs, runs, audits | PostgreSQL, pgvector optional (S4/S5) |
| Quality | tests, CI, evaluation reports | pytest, GitHub Actions, MLflow optional (S2/S6) |

## 5. Component-by-repository mapping

| Repository path | Component | Stage | Status |
|---|---|---|---|
| `k8s/kind-config.yaml` | Kind cluster definition (kind v0.33.0; Kubernetes 1.37.0 node, `@sha256`-pinned from the kind v0.33.0 release notes) | S0 | pin verified vs release notes, **cluster creation pending G0** |
| `k8s/rbac/*` | namespace `opspilot-lab`, ServiceAccount `opspilot-mcp`, Role, RoleBinding | S0 | implemented, apply untested |
| `scenarios/*` | SC-01 CrashLoopBackOff, SC-02 ImagePullBackOff, SC-03 Pending Pod, SC-04 OOMKilled, SC-05 Missing ConfigMap, SC-06 Failed liveness manifests + contracts | S0–S3 | implemented; SC-01/02/04 live-validated, SC-03/05/06 unit-tested |
| `demo-app/*` | small **FastAPI** app whose behaviors generate the incidents (this is *not* the backend) | S1 | implemented and used by live collections |
| `scripts/*.ps1` | environment check, cluster create, image build/load, scenario run/reset, manual evidence collect | S0/S1 | implemented for SC-01…SC-06 |
| `backend/` | FastAPI modular monolith (API + EQG service + RAG + workflow) | S5 | **not created yet** — kept from the repo until S5 to avoid placeholder modules |
| `mcp/` | MCP read-only server (4 tools) | S2 | implemented; live calls recorded |
| `eqg/` | evidence normalization, collector, scenario loader, deterministic evaluation | S3 | implemented; unit tests + live reports |
| `evaluation/` | RAG / EQG / end-to-end benchmark runners | S6 | not created yet |
| `tests/` | repository, MCP contract, EQG and scenario tests | S0+ | runs without a cluster |

## 6. MCP server design (S2, spec §9)

- Four tools exactly: `list_pods`, `get_pod_status`, `get_pod_logs`, `get_recent_events`
  (spec §9.2 table = the tool contract).
- Output contracts **distinguish Pod phase from container states** (spec §9.3):
  `CrashLoopBackOff` is a container `Waiting.reason`, not a Pod phase.
- Parameter bounds: allowed namespace, `tail_lines` bounded, event `limit` bounded,
  `previous` flag for logs (spec §9.2, SEC-05: schema validation on every tool input).
- MCP Python SDK **v2 stable** line, Python ≥ 3.11, version frozen in dependencies
  once chosen; no mixing of v1 examples (spec §9.5).
- A *real* MCP call from the workflow is required to satisfy the course requirement —
  the existence of a schema file is not sufficient (spec §9.1).

### 6.1 Incident scenario layer (S1–S3)

- A `scenarios/<dir>/scenario.yaml` is a **test contract**, not a gate on user
  requests. It declares `scenario_id`, `title`, `family`, and
  `required_observations` (`field`, `source_type`, `criticality`, optional
  `expected_value` / `expected_condition` / `expected_absence`). Optional catalog
  metadata (`category`, `priority`, `deployment`, `cleanup`) is validated by
  `eqg/scenario.py`; older contracts stay loadable.
- Only four evidence source types exist: `pod_inventory`, `pod_status`,
  `pod_logs`, `pod_events`. New scenarios may not invent other sources; missing
  capabilities are tracked in `docs/scenarios/MCP_GAPS.md`.
- Scenario-aware collection (`eqg/mcp_collector.py`) reuses the EQG's own field
  extraction and completeness rules to decide when critical observations are
  satisfied. It stops early only on satisfied criticals and records
  `missing_critical_observations`; it never drops required temporal samples.
- **Mode A (known scenario):** a matching contract supplies evidence
  requirements and tests. **Mode B (unrecognized incident):** no contract is
  matched; the system must still collect supported evidence, report only what it
  proves, list missing sources, and keep hypotheses tentative. A scenario is
  never invented to make an unknown incident look recognized.
- The catalog (`docs/scenarios/SCENARIO_CATALOG.md`) separates planned,
  implemented, unit-tested, live-reproduced, MCP-collected and EQG-validated
  states. SC-07…SC-17 are blocked on read-only MCP tools, not implemented with
  Pod-only substitutes.

## 7. RAG pipeline design (S4, spec §8)

- Corpus: official Kubernetes documentation, versions **1.36 and 1.37**, 30–50 pages
  per version → ~60–100 pages before deduplication, frozen in a **corpus manifest**
  (URL, version, collection date, content hash, CC-BY-4.0 attribution).
- Ingestion per spec §8.3: discovery → collection → normalization → segmentation
  (title/anchors kept) → metadata (§8.4 fields) → deduplication → indexing → update.
- Retrieval configurations compared in S6: **R1** lexical PostgreSQL
  (`tsvector`/`ts_rank[_cd]` — never called "BM25"), **R2** dense via pgvector,
  **R3** hybrid (documented fusion, e.g. RRF), **R4** hybrid + cross-encoder rerank.
- `k8s_version` is mandatory metadata; `unknown` is forbidden for strict filtering.
  Unknown cluster version ⇒ no implicit filter, ask or limit (spec §13.4 of
  error-handling expectations, §11.4).

## 8. Security architecture (spec §6.3)

| Control | Mechanism |
|---|---|
| SEC-01/SC limits | dedicated ServiceAccount `opspilot-mcp` in lab namespace only |
| SEC-02 verbs allowed | `pods get/list`, `pods/log get`, `events get/list` only; refusal verified per verb via `kubectl auth can-i` (`tests/test_rbac_manifests.py` + script step) |
| SEC-03 secrets | Role explicitly excludes `secrets`; no code path reads secrets |
| SEC-04 data hygiene | logs/docs treated as untrusted data, never instructions; deterministic policy layer |
| SEC-05 input guards | schema validation, bounds, allowed namespace, timeouts on tool inputs |
| SEC-06 output guards | post-generation validator: E/D ids exist, type-correct refs, status allowed by EQG decision |
| SEC-07 keys | `.env` only (git-ignored), `.env.example` documented |
| SEC-08 no remediation | no write verbs in RBAC, no write code, no write tools |

## 9. Data model summary (spec §14)

Main entities: `User`, `Incident`, `EvidenceSnapshot`, `EvidenceItem`, `EQGResult`,
`Document`, `DocumentChunk`, `Investigation`, `DiagnosisClaim`,
`EvaluationQuestion`, `EvaluationRun`, `EvaluationCase`. Persistence principles:
original snapshots immutable; degraded variants reference a parent snapshot and
describe the transformation (spec §14.2); EQG results versioned by rule version;
every investigation records model, prompt version, parameters, corpus and snapshot.
Indexing (spec §14.3): incident_id, snapshot_id, namespace, pod_uid, source_type,
collected_at, doc version, document_id, evaluation split; pgvector index created
only after the embedding model is selected.

## 10. Known architectural trade-offs

- Kind + local services co-hosting costs RAM: if constrained, services run
  **sequentially** (spec §20.5 fallback) — the fast path is lab scripts, then
  backend+PG on demand.
- MCP as a separate process adds IPC complexity but isolates K8s permissions —
  deliberate, spec-required (§7.2).
- PostgreSQL FTS is not BM25 and must not be labeled BM25 in any report (spec §12.1).
- A small monolith-for-two-students trades horizontal scalability for
  reviewability — acceptable per spec §4.2.
