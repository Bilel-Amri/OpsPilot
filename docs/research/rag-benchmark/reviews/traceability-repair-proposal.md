# Traceability Repair Proposal — OpsPilot RAG Audit (READ-ONLY investigation)

> **Status: proposal only. No correction has been applied.** This document records a read-only
> investigation of seven traceability issues found in
> `docs/research/rag-benchmark/reviews/source-relevance-audit.csv`. No existing project file was
> modified. No relevance grade, question, split, qrels or corpus file was changed. Human review is
> required before anything is corrected.

| Field | Value |
| --- | --- |
| Investigation date | 2026-11-23 |
| Scope | 1 missing excerpt (OPS-RAG-033) + 6 stale `candidate_document_id` values |
| Candidates inspected | 7 (of 113 audit rows) |
| Proposed corrections | 7 (1 excerpt fill, 6 document-ID corrections) |
| Grades affected | none — all grades preserved |
| Files created by this task | 2 (this `.md` + `traceability-repair-proposal.csv`) |
| Existing files modified | **0** |

---

## 1. Executive summary

Seven rows in the audit CSV have metadata defects. They are of two kinds:

1. **One empty excerpt.** Audit row 74 (`OPS-RAG-033`,
   `concepts/configuration/manage-resources-containers.md`, v1.36, lines 562–593) has both cited chunk
   IDs present and correct, but the `excerpt` column is empty. The underlying evidence is intact: both
   chunks exist in `docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl`, belong to the right document
   and version, and the recorded line range matches the chunk metadata. A verified excerpt (exact
   source text, no invented wording) is proposed in Section 3.

2. **Six stale `candidate_document_id` values.** The stored IDs point at document names that **do not
   exist anywhere in `manifest.full.json`** (checked against all 795 entries). In every case the
   `source_path`, `kubernetes_version` and manifest entry agree with each other, and the audit's own
   `manifest_document_id` column already holds the correct value. Only the stored
   `candidate_document_id` (which comes from `provisional_qrels_source_candidates.jsonl`) is wrong.
   Correct IDs are proposed in Section 4.

No version was substituted (no v1.36 ↔ v1.37 mixing), no source path was rewritten, no grade was
changed, and no qrels were generated or finalized.

---

## 2. Initial Git status (recorded before any work)

Command: `git status --short --branch` → branch `bilel...origin/bilel`.

Pre-existing **modified tracked files (34)** — all unrelated to this investigation and left untouched:

```
 M contracts/v1/evidence-snapshot.schema.json
 M demo-app/app.py
 M docs/architecture/ARCHITECTURE.md
 M docs/project/REQUIREMENTS_TRACEABILITY.md
 M docs/project/ROADMAP.md
 M eqg/cli.py
 M eqg/completeness.py
 M eqg/consistency.py
 M eqg/engine.py
 M eqg/extractors.py
 M eqg/freshness.py
 M eqg/provenance.py
 M eqg/scenario.py
 M examples/scenarios/sc-01-crashloopbackoff/scenario.yaml
 M examples/scenarios/sc-01-crashloopbackoff/snapshot.json
 M examples/scenarios/sc-01-crashloopbackoff/snapshot_bad_hash.json
 M examples/scenarios/sc-01-crashloopbackoff/snapshot_conflicted.json
 M examples/scenarios/sc-01-crashloopbackoff/snapshot_missing_previous_logs.json
 M examples/scenarios/sc-01-crashloopbackoff/snapshot_stale_previous_logs.json
 M examples/scenarios/sc-02-imagepullbackoff/scenario.yaml
 M examples/scenarios/sc-04-oomkilled/scenario.yaml
 M mcp/server.py
 M scenarios/README.md
 M scenarios/sc-01-crashloopbackoff/scenario.yaml
 M scenarios/sc-02-imagepullbackoff/scenario.yaml
 M scenarios/sc-04-oomkilled/scenario.yaml
 M scripts/collect-manual-evidence.ps1
 M scripts/reset-scenario.ps1
 M scripts/run-scenario.ps1
 M tests/README.md
 M tests/eqg/test_engine.py
 M tests/eqg/test_scenario_evaluations.py
 M tests/mcp/smoke_test_client.py
 M tests/mcp/test_pod_logs.py
```

Pre-existing **untracked entries** include `docs/corpus/`, `docs/research/`, `docs/scenarios/`,
`configs/`, `artifacts/`, `tmp/`, `requirements-rag.txt`, `run-sc03-live.ps1`, several `eqg/*.py`,
`scripts/*.py`, `tests/*`, `scenarios/sc-03..06/`, `contracts/v1/eqg-decision.schema.json`, two
`README-INSTALL*.txt`, and one stray file literally named `"-files --others --exclude-standard"`
(a pre-existing artefact of a mistyped git command; unrelated to this task, not touched).

Because `docs/corpus/` and `docs/research/` are **untracked**, `git status` cannot prove they were
left alone. SHA-256 hashes of the protected files were therefore recorded before and after the
investigation (Section 8).

---

## 3. Investigation A — OPS-RAG-033 missing excerpt

### 3.1 Row identification (verified unique)

| Field | Value |
| --- | --- |
| Audit row | `audit_index` 74 (CSV line 75), **1 match** for `(question_id, source_path)` |
| Question ID | `OPS-RAG-033` (split: **holdout**) |
| Kubernetes version | **1.36** |
| Source path | `content/en/docs/concepts/configuration/manage-resources-containers.md` |
| Manifest local path | `docs/corpus/raw/kubernetes/v1.36/concepts/configuration/manage-resources-containers.md` |
| Manifest document ID | `kubernetes-v1.36-concepts-configuration-manage-resources-containers` |
| Stored `candidate_document_id` | `kubernetes-v1.36-concepts-configuration-manage-resources-containers` (**not stale** — matches manifest) |
| Reported source lines | 562–593 |
| Reported chunk IDs | `...::chunk-00040`, `...::chunk-00043` |
| Section heading | `Troubleshooting > My Pods are pending with event message \`FailedScheduling\`` |
| Grade | provisional 2 → proposed **1 (supporting)** — *unchanged by this proposal* |
| Excerpt in audit CSV | **empty (length 0)** |

The empty excerpt is isolated: a scan of all 113 audit rows found **exactly one** row with an empty
`excerpt` — this one.

### 3.2 Chunk verification

Chunk file opened: `docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl` (the row's own `chunk_file`).

Both reported chunk IDs were found — **2 of 2, none substituted**:

| Chunk ID | `document_id` | `kubernetes_version` | `source_path` | lines | `chunk_type` | heading path |
| --- | --- | --- | --- | --- | --- | --- |
| `kubernetes-v1.36-concepts-configuration-manage-resources-containers::chunk-00040` | `kubernetes-v1.36-concepts-configuration-manage-resources-containers` (matches) | `1.36` (matches) | `content/en/docs/concepts/configuration/manage-resources-containers.md` (matches) | 562–566 | `text` | `Troubleshooting > My Pods are pending with event message \`FailedScheduling\`` |
| `kubernetes-v1.36-concepts-configuration-manage-resources-containers::chunk-00043` | same (matches) | `1.36` (matches) | same (matches) | 578–593 | `text` | same |

Additional chunk metadata (both chunks): `local_path` = the manifest raw path above,
`source_ref` = `snapshot-initial-v1.36`, `source_repository` = `kubernetes/website`,
document `sha256` = `78c5b437623648c4…` (identical for both chunks, as expected).

The document has **53 chunks** in the v1.36 chunk file (matching the row's `version_check` text).

### 3.3 Line-range check

- Row reports **562–593**.
- `chunk-00040` = 562–566, `chunk-00043` = 578–593 → `min(start)=562`, `max(end)=593`.
- The row range therefore **matches the chunk metadata exactly** (it is the min/max convention used
  across the audit).
- Caveat (reported, not corrected): lines **567–577 are inside the row range but are not covered by
  either cited chunk**. They are covered by `chunk-00041` (line 569) and `chunk-00042`
  (lines 572–575), which are `code` chunks (the `kubectl describe … Events` example output) and are
  not cited by the row. This is a range-coverage nuance, not a metadata error.

### 3.4 Exact source text (verbatim quotations)

Text below is copied from the raw file
`docs/corpus/raw/kubernetes/v1.36/concepts/configuration/manage-resources-containers.md`.
Only line breaks were collapsed into single spaces; **no word was added, removed or reworded**.
These are quotations from the source, not from my explanation.

**Quotation 1 — raw lines 562–566 (= body of `chunk-00040`), 321 characters:**

> If the scheduler cannot find any node where a Pod can fit, the Pod remains unscheduled until a place can be found. An [Event](/docs/reference/kubernetes-api/cluster-resources/event-v1/) is produced each time the scheduler fails to find a place for the Pod. You can use `kubectl` to view the events for a Pod; for example:

**Quotation 2 — raw lines 578–581 (= first block of `chunk-00043`), 311 characters:**

> In the preceding example, the Pod named "frontend" fails to be scheduled due to insufficient CPU resource on any node. Similar error messages can also suggest failure due to insufficient memory (PodExceedsFreeMemory). In general, if a Pod is pending with a message of this type, there are several things to try:

Both quotations were machine-checked to be whitespace-normalized substrings of (a) the raw file and
(b) the corresponding cited chunk's `text` field. Both checks returned **True**.

Note: each chunk's `text` field begins with a three-line chunker header
(`Document: …` / `Kubernetes version: 1.36` / `Section: …`) that is **not** present in the raw source.
The audit's excerpt convention excludes that header; the proposed excerpt does too.

### 3.5 What the passages say (explanation, not quotation)

*My wording — not source text:*

- **Quotation 1 (`chunk-00040`)** states that a Pod stays unscheduled until the scheduler finds room,
  that a Kubernetes **Event is emitted on each failed scheduling attempt**, and that `kubectl` can be
  used to read those Events. For OPS-RAG-033 (a Pending snapshot with **no** Events) this is useful
  supporting context about what evidence normally exists — and it also makes clear that the document
  assumes Events are present, which is exactly why it cannot answer the no-data case. Consistent with
  the row's `relevance_reason` and with `must_not_claim` ("do not guess insufficient CPU from Pending
  alone"): nothing here permits inferring a cause.
- **Quotation 2 (`chunk-00043`)** explains that in the shown example the Pod failed because of
  **insufficient CPU on all nodes**, that a similar message can mean insufficient memory, and then
  lists remediation steps (add nodes, free capacity, check the Pod is not larger than every node,
  check taints) plus `kubectl describe nodes` for capacity/allocations. This supports the
  evidence-collection part of the answer (resource requests, node capacity) and shows "insufficient
  CPU" as *one possible* scheduling cause — not a conclusion to draw from a data-free snapshot.
  Again consistent with `must_not_claim`.

Neither passage enumerates the full set (conditions, Events, requests, capacity, placement
constraints) required by the question's outline, which is why the proposed grade stays **1
(supporting)** — unchanged.

### 3.6 Proposed excerpt (single value for the `excerpt` column)

The audit's excerpt convention (derived from the 112 non-empty excerpts) is: one **contiguous** window
of at most **380 characters**, whitespace-collapsed to a single line, leading/trailing `...` used only
for truncation, and **no mid-string ellipsis** (0 of 112 excerpts contain `" ... "`).

**Recommended value (311 characters, exact, untruncated — raw lines 578–581):**

```
In the preceding example, the Pod named "frontend" fails to be scheduled due to insufficient CPU resource on any node. Similar error messages can also suggest failure due to insufficient memory (PodExceedsFreeMemory). In general, if a Pod is pending with a message of this type, there are several things to try:
```

**Alternative value, equally verified (321 characters, exact, untruncated — raw lines 562–566,
`chunk-00040`; identical to Quotation 1 in Section 3.4):**

```
If the scheduler cannot find any node where a Pod can fit, the Pod remains unscheduled until a place can be found. An [Event](/docs/reference/kubernetes-api/cluster-resources/event-v1/) is produced each time the scheduler fails to find a place for the Pod. You can use `kubectl` to view the events for a Pod; for example:
```

Both values were machine-checked as whitespace-normalized substrings of the raw file **and** of the
cited chunk's `text` field (both checks True). The recommended value is the one carried in
`traceability-repair-proposal.csv` under `verified_excerpt`.

---

## 4. Investigation B — six stale `candidate_document_id` values

### 4.1 Summary table

| Question | Version | Source path | Existing ID | Proposed ID | Verification result |
| --- | --- | --- | --- | --- | --- |
| OPS-RAG-029 | 1.36 | `content/en/docs/concepts/scheduling-eviction/assign-pod-node.md` | `kubernetes-v1.36-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node` | **Verified** — 1 unique manifest entry for (1.36, path); raw 32,605 B + parsed JSON exist; 45 chunks; cited chunks 2/2 found, 0 mismatches; existing ID absent from all 795 manifest entries |
| OPS-RAG-030 | 1.37 | `content/en/docs/concepts/scheduling-eviction/taint-and-toleration.md` | `kubernetes-v1.37-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.37-concepts-scheduling-eviction-taint-and-toleration` | **Verified** — 1 unique manifest entry for (1.37, path); raw 18,854 B + parsed JSON exist; 31 chunks; cited chunks 2/2 found, 0 mismatches; existing ID absent from all 795 entries |
| OPS-RAG-044 | 1.37 | `content/en/docs/concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` | **Verified** — 1 unique manifest entry for (1.37, path); raw 22,548 B + parsed JSON exist; 30 chunks; cited chunks 3/3 found, 0 mismatches; existing ID absent from all 795 entries |
| OPS-RAG-046 | 1.37 | `content/en/docs/concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` | **Verified** — same evidence as OPS-RAG-044; cited chunks 2/2 found, 0 mismatches |
| OPS-RAG-048 | 1.37 | `content/en/docs/concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` | **Verified** — same evidence as OPS-RAG-044; cited chunks 3/3 found, 0 mismatches (see excerpt caveat, §6.1) |
| OPS-RAG-050 | 1.37 | `content/en/docs/concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` | **Verified** — same evidence as OPS-RAG-044; cited chunks 2/2 found, 0 mismatches |

Grades for all six rows are **unchanged** (provisional 2 → proposed 2, `primary`). This investigation
is metadata-only.

### 4.2 Evidence supporting every proposed correction

Common evidence for all six:

1. `docs/corpus/manifest.full.json` contains **795 documents with 795 unique `document_id` values**
   (no duplicates), so an ID lookup is unambiguous.
2. For each row, the pair `(kubernetes_version, source_path)` maps to **exactly one** manifest entry —
   the one shown as "Proposed ID". Its `source_path` equals the row's `source_path` byte-for-byte and
   its `kubernetes_version` equals the row's `kubernetes_version`.
3. The **existing (stale) ID does not appear as a `document_id` anywhere in the manifest** — not for
   its own version and not for the other version. So the stored value is dangling: a resolver that
   looked the candidate up by ID would find nothing (or, worse, be tempted to substitute a similarly
   named document).
4. Raw file exists at the entry's `local_path`, and the parsed JSON exists under
   `docs/corpus/parsed/kubernetes/v<version>/…` (paths and sizes recorded in the CSV
   `evidence_notes`).
5. The corresponding `docs/corpus/chunks_v2/kubernetes/v<version>/chunks.jsonl` contains chunks for
   the proposed `document_id` (counts: 45 / 31 / 30), and **every chunk ID cited by the audit row
   exists**, with `document_id`, `kubernetes_version` and `source_path` all equal to the row's values
   (0 mismatches across all six rows).
6. The row's existing `excerpt` was re-checked to be a whitespace-normalized substring of the cited
   chunks' text — **True for all six** (so only the ID needs fixing, not the evidence).

Per-question specifics:

- **OPS-RAG-029 (v1.36).** Existing ID claims a `tasks/configure-pod-container/assign-pod-node`
  document. No such document exists in the manifest for **either** version, and the raw file
  `content/en/docs/tasks/configure-pod-container/assign-pod-node.md` does not exist in v1.36 or
  v1.37. The candidate's actual content comes from
  `concepts/scheduling-eviction/assign-pod-node.md` (manifest ID
  `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node`, 45 chunks). The similarly named
  `…-tasks-configure-pod-container-assign-pods-nodes` and `…-assign-pods-nodes-using-node-affinity`
  are **different documents** and must not be substituted.
- **OPS-RAG-030 (v1.37).** Existing ID repeats the same stale `tasks-…-assign-pod-node` pattern with
  a v1.37 prefix; it too exists nowhere in the manifest. The candidate's content is from
  `concepts/scheduling-eviction/taint-and-toleration.md` (31 chunks).
- **OPS-RAG-044/046/048/050 (v1.37).** Existing ID is
  `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes`. This ID does not exist
  for any version. The manifest does contain
  `kubernetes-v1.36-concepts-configuration-liveness-readiness-startup-probes`
  (`content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md`, **v1.36 only**) —
  so the stale value is a **v1.37-prefixed copy of a v1.36-only ID**. In v1.37 the topic lives at
  `content/en/docs/concepts/workloads/pods/probes.md`
  (`kubernetes-v1.37-concepts-workloads-pods-probes`). Two substitutions that must **not** be made:
  pointing these v1.37 rows at the v1.36 document (version substitution), or at
  `kubernetes-v1.37-tasks-configure-pod-container-configure-liveness-readiness-startup-probes`
  (a different, task-oriented document that is a separate candidate in its own right).

### 4.3 Cross-checks performed

| Check | Result |
| --- | --- |
| Each of the 7 candidates uniquely identified by `(question_id, source_path)` | ✅ 1 match each (audit rows 74, 62, 64, 97, 101, 107, 112) |
| No Kubernetes version accidentally substituted | ✅ row version, chunk `kubernetes_version`, manifest `kubernetes_version` and path segment `/v1.36/` or `/v1.37/` agree on all 7 rows |
| No source path silently rewritten | ✅ `source_path` copied unchanged into the proposal; nothing was edited in place |
| No proposed ID belongs to another document | ✅ each proposed ID's manifest `source_path` equals the row's `source_path` |
| OPS-RAG-033 excerpt comes from the exact reported chunks | ✅ recommended excerpt is verbatim raw lines 578–581 and a substring of `chunk-00043`'s text (alternative is verbatim raw 562–566 = `chunk-00040`'s body) |
| Original values and proposed values both recorded | ✅ `existing_candidate_document_id` and `proposed_candidate_document_id` are separate columns in `traceability-repair-proposal.csv` |
| Grades / questions / splits / qrels untouched | ✅ proposal records the grades for reference only; nothing was rewritten |

---

## 5. Unresolved issues

Nothing inside the agreed scope remains unverified. Two observations are recorded here **without**
expanding the repair scope:

1. **OPS-RAG-048 excerpt vs raw markdown (cosmetic).** The excerpt matches the cited chunk text but
   not the raw file byte-for-byte: the parser converts raw `*` list markers to `-` and drops the
   2-space indentation (raw lines 318–333 of `probes.md`). The evidence and line numbers are
   unaffected; only a byte-level diff against raw would notice. No change proposed.
2. **OPS-RAG-033 row range covers uncited middle lines (cosmetic).** Lines 567–577 fall inside the
   reported 562–593 range but belong to code chunks `chunk-00041`/`chunk-00042`, which the row does
   not cite. This follows the audit's min/max range convention. Optional follow-up (would require
   authorising a scope change): either cite the two code chunks or narrow the range.

Unrelated, pre-existing, untouched: the stray untracked file `"-files --others --exclude-standard"`
in the repository root.

---

## 6. Final decision table

| # | Question | Proposed change | Decision |
| --- | --- | --- | --- |
| 1 | OPS-RAG-033 | Fill empty `excerpt` with verified exact text (raw 578–581) | ✅ **Verified and ready for human approval** |
| 2 | OPS-RAG-029 | `candidate_document_id` → `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node` | ✅ **Verified and ready for human approval** |
| 3 | OPS-RAG-030 | `candidate_document_id` → `kubernetes-v1.37-concepts-scheduling-eviction-taint-and-toleration` | ✅ **Verified and ready for human approval** |
| 4 | OPS-RAG-044 | `candidate_document_id` → `kubernetes-v1.37-concepts-workloads-pods-probes` | ✅ **Verified and ready for human approval** |
| 5 | OPS-RAG-046 | `candidate_document_id` → `kubernetes-v1.37-concepts-workloads-pods-probes` | ✅ **Verified and ready for human approval** |
| 6 | OPS-RAG-048 | `candidate_document_id` → `kubernetes-v1.37-concepts-workloads-pods-probes` | ✅ **Verified and ready for human approval** (excerpt caveat noted, no change needed) |
| 7 | OPS-RAG-050 | `candidate_document_id` → `kubernetes-v1.37-concepts-workloads-pods-probes` | ✅ **Verified and ready for human approval** |
| — | — | **Not verified** | **none** |
| — | — | **Requires additional investigation** | **none in scope**; the two cosmetic observations in §5 are optional follow-ups requiring separate authorisation |

Where information could not be verified, the proposal CSV leaves the field empty — **nothing was
guessed**. (In practice every field for these 7 rows could be verified.)

---

## 7. Confirmation: no existing project files were changed

- This task created **exactly two new files**, both inside
  `docs/research/rag-benchmark/reviews/`:
  - `docs/research/rag-benchmark/reviews/traceability-repair-proposal.md` (this file)
  - `docs/research/rag-benchmark/reviews/traceability-repair-proposal.csv`
- It did **not** modify `source-relevance-audit.csv`, `source-relevance-audit.md`,
  `provisional_qrels_source_candidates.jsonl`, `benchmark_master_50.jsonl`, the corpus manifest, any
  raw/parsed document, any chunk file, any schema, or any application code.
- It did **not** change any relevance grade (0/1/2), question, outline, split, or qrels, and did
  **not** finalize/regenerate qrels, generate embeddings, or run retrieval benchmarks.
- It did **not** apply any proposed correction.

SHA-256 of protected files, recorded before and after the investigation (identical):

| File | SHA-256 (before = after) |
| --- | --- |
| `docs/research/rag-benchmark/reviews/source-relevance-audit.csv` | `5ec103f1d4d36e0a73f446fe144bacdf19f253d3aa7417c4b74525f78b998cd0` |
| `docs/research/rag-benchmark/reviews/source-relevance-audit.md` | `fa7f75e4cdfa34522f158891197a670038d04ccb65cf0042c8a521b106e06f00` |
| `docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl` | `a8e77e69762c46e0792a43a16e02e5236532b3f2e311092e9cf3f3b1788d58fe` |
| `docs/research/rag-benchmark/benchmark_master_50.jsonl` | `ce60f52ccfd7e60049110a17023ee216a53479858acd179f905359daa8dd76c1` |
| `docs/corpus/manifest.full.json` | `5290aa5f2605760aa2d221348c5d3108a2b8139df4920e60fbec3e0e8c36c9e1` |
| `docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl` | `3356822615b7fd17a7f6f9fcfba87cbcfadadf6771ff2ea4bf5b42124693f83d` |
| `docs/corpus/chunks_v2/kubernetes/v1.37/chunks.jsonl` | `c07ebb50dcdb8d86358440a36b5c2f9f9cbc9a643ae43dcf98c2d97ba45e82e0` |

---

## 8. Files and methods used (read-only)

Read: `source-relevance-audit.csv` (113 rows), `source-relevance-audit.md`,
`provisional_qrels_source_candidates.jsonl`, `benchmark_master_50.jsonl`,
`docs/corpus/manifest.full.json` (795 documents), raw docs under `docs/corpus/raw/`, parsed JSON under
`docs/corpus/parsed/`, and `docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl` +
`.../v1.37/chunks.jsonl`.

All verification ran from throwaway scripts in the system temp directory
(`C:\Users\bilel\AppData\Local\Temp\opencode\`), outside the repository.
