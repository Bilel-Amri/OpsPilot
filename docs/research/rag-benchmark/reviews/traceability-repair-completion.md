# Traceability Repair Completion Report — OpsPilot RAG Benchmark

> **Controlled metadata repair, not a re-annotation.** Exactly seven approved corrections from
> `traceability-repair-proposal.md` were applied. No relevance grade, question, outline,
> `must_not_claim`, Kubernetes version, split, chunk ID, source line range, source path or qrels
> value was changed. Nothing was staged, committed, embedded or evaluated.

| Field | Value |
| --- | --- |
| Repair date | 2026-11-23 |
| Corrections applied | 7 of 7 approved |
| Files modified | 2 (both explicitly authorized) |
| Files created by this task | 1 (this report) + 2 backup copies |
| Validation checks | **101 / 101 passed** |
| Grades / questions / splits changed | **none** |

---

## 1. Initial Git status (recorded before the repair)

Command: `git status --short --branch` → `## bilel...origin/bilel`

Counts: **34 modified tracked files**, **86 untracked entries**. The modified tracked files were
identical to the state recorded during the investigation (pre-existing work, unrelated to this
repair, left untouched):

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

Untracked entries include `docs/corpus/`, `docs/research/`, `docs/scenarios/`, `configs/`,
`artifacts/`, `tmp/`, `requirements-rag.txt`, `run-sc03-live.ps1`, several `eqg/*.py`,
`scripts/*.py`, `tests/*`, `scenarios/sc-03..06/`, `contracts/v1/eqg-decision.schema.json`, two
`README-INSTALL*.txt`, and the stray file `"-files --others --exclude-standard"`.

Pre-repair pre-flight also confirmed, before any write:

- Both proposal files exist (`traceability-repair-proposal.md` 24,405 B,
  `traceability-repair-proposal.csv` 11,617 B).
- Every one of the 7 target rows matched **exactly once** in **both** target files, and the stored
  `candidate_document_id` in each file equaled the proposal's `existing_candidate_document_id`.
- `source-relevance-audit.csv`: 113 rows × 43 columns, CRLF only, no embedded newlines,
  byte-identical round-trip through the CSV writer (so unrelated bytes could not drift).
- `provisional_qrels_source_candidates.jsonl`: 113 valid JSON lines, byte-identical round-trip for
  every record.
- OPS-RAG-033 row pre-conditions: excerpt empty, proposed grade `1`, chunks
  `chunk-00040` + `chunk-00043`, lines 562–593.

---

## 2. Backups

Timestamped backups of the **two files authorized for modification** were created **before** any
edit:

| Backup path | Size | SHA-256 (identical to the pre-repair file) |
| --- | --- | --- |
| `docs/research/rag-benchmark/reviews/backups-20261123-022628/source-relevance-audit.csv` | 289,437 B | `5ec103f1d4d36e0a73f446fe144bacdf19f253d3aa7417c4b74525f78b998cd0` |
| `docs/research/rag-benchmark/reviews/backups-20261123-022628/provisional_qrels_source_candidates.jsonl` | 63,976 B | `a8e77e69762c46e0792a43a16e02e5236532b3f2e311092e9cf3f3b1788d58fe` |

Both backups were re-hashed after the repair and are **intact** (unchanged).

A full "before" snapshot of all 113 records of both files was also written outside the repository
(`C:\Users\bilel\AppData\Local\Temp\opencode\traceability_before_snapshot.json`) and used for the
field-by-field before/after comparison in Section 5.

---

## 3. The seven corrections applied

### A. Excerpt fill (1)

**File:** `docs/research/rag-benchmark/reviews/source-relevance-audit.csv`
**Row:** `question_id=OPS-RAG-033`, `kubernetes_version=1.36`,
`source_path=content/en/docs/concepts/configuration/manage-resources-containers.md`
(`audit_index` 74, exactly 1 match)

| Field | Before | After |
| --- | --- | --- |
| `excerpt` | *(empty, 0 characters)* | `In the preceding example, the Pod named "frontend" fails to be scheduled due to insufficient CPU resource on any node. Similar error messages can also suggest failure due to insufficient memory (PodExceedsFreeMemory). In general, if a Pod is pending with a message of this type, there are several things to try:` (311 characters) |

Kept unchanged in the same row: `proposed_grade=1`, `chunk_ids` (`chunk-00040`, `chunk-00043`),
`source_line_start=562`, `source_line_end=593`, `judgment=supporting`,
`relevance_reason`, `section_heading`, `chunk_ranges`, `anchor_*`, `must_not_claim_check`,
`better_source_*` — i.e. every other cell.

The excerpt is the **verbatim** text of raw source lines 578–581 of
`docs/corpus/raw/kubernetes/v1.36/concepts/configuration/manage-resources-containers.md`
(whitespace-normalized only) and was machine-confirmed to be a substring of the cited
`chunk-00043` text **and** of the raw file. It documents the example in the `FailedScheduling`
troubleshooting section; it is **not** treated as proof that CPU shortage caused any incident, and
the grade was not raised.

### B. Six document IDs (6)

**Files (both):**

1. `docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl` → field
   `candidate_document_id`
2. `docs/research/rag-benchmark/reviews/source-relevance-audit.csv` → field `document_id_check`

> **Implementation note (important for reviewers):** the audit CSV has **no**
> `candidate_document_id` column (its 43 columns are fixed and were kept fixed). The stored stale
> value exists in that file only inside the free-text `document_id_check` cell, which read
> `MISMATCH: candidate_document_id \`OLD\` is stale; source_path and manifest agree on \`NEW\``.
> Correction B was therefore applied to the CSV by rewriting that cell to
> `match: NEW (repaired 2026-11-23; previous stale id OLD is not present in manifest.full.json)`.
> This makes the CSV carry the approved ID as the candidate's ID (so the two files agree), keeps an
> explicit audit trail of the old value, and avoids leaving a regex-friendly
> ``candidate_document_id `OLD` `` pattern behind. `manifest_document_id` was **not** touched — it
> already held the approved value. No other column, row or file was altered.

Before/after for every changed field:

| # | Question | Version | Source path | Field | Before | After |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | OPS-RAG-029 | 1.36 | `concepts/scheduling-eviction/assign-pod-node.md` | JSONL `candidate_document_id` | `kubernetes-v1.36-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node` |
| 2 | OPS-RAG-030 | 1.37 | `concepts/scheduling-eviction/taint-and-toleration.md` | JSONL `candidate_document_id` | `kubernetes-v1.37-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.37-concepts-scheduling-eviction-taint-and-toleration` |
| 3 | OPS-RAG-044 | 1.37 | `concepts/workloads/pods/probes.md` | JSONL `candidate_document_id` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| 4 | OPS-RAG-046 | 1.37 | `concepts/workloads/pods/probes.md` | JSONL `candidate_document_id` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| 5 | OPS-RAG-048 | 1.37 | `concepts/workloads/pods/probes.md` | JSONL `candidate_document_id` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| 6 | OPS-RAG-050 | 1.37 | `concepts/workloads/pods/probes.md` | JSONL `candidate_document_id` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |

The six matching CSV `document_id_check` cells changed as described in the note above (from
`MISMATCH: candidate_document_id \`OLD\` is stale; source_path and manifest agree on \`NEW\`` to
`match: NEW (repaired 2026-11-23; previous stale id OLD is not present in manifest.full.json)`),
with the same OLD/NEW pairs as rows 1–6.

The legitimate v1.36 rows that use `kubernetes-v1.36-concepts-configuration-liveness-readiness-startup-probes`
(OPS-RAG-043, 045, 047, 049 with `source_path=concepts/configuration/liveness-readiness-startup-probes.md`)
were **deliberately not touched** — those IDs are correct.

---

## 4. Validation results (Section 5 of the task)

**101 / 101 automated checks passed** (`ALL VALIDATION CHECKS PASSED`).

### A. Excerpt verification — 9/9 passed

| Check | Result |
| --- | --- |
| Target row unique | ✅ 1 match |
| Excerpt equals the approved text exactly (311 chars) | ✅ |
| Proposed grade still `1` | ✅ |
| Chunk IDs unchanged (`chunk-00040`, `chunk-00043`) | ✅ |
| Source line range still 562–593 | ✅ |
| Cited `chunk-00043` exists in `chunks_v2/kubernetes/v1.36/chunks.jsonl` | ✅ |
| Excerpt is verbatim inside `chunk-00043` text (whitespace-normalized) | ✅ |
| `chunk-00043` belongs to v1.36 / correct document / correct path | ✅ |
| Excerpt is verbatim inside the raw source file | ✅ |

### B. Six IDs — 54/54 passed (9 checks × 6 questions)

For every mapped question: exactly 1 JSONL row and 1 CSV row; both carry the approved ID; both
files agree; the stale ID is no longer presented as the candidate ID; `manifest_document_id`
unchanged (already correct); the approved ID **exists in `manifest.full.json`**; the manifest entry
resolves to the **intended `source_path` and `kubernetes_version`**; and `candidate_document_id` is
the **only** JSONL field that changed for that record.

Manifest resolutions confirmed:

| Approved ID | Manifest source path | Version |
| --- | --- | --- |
| `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node` | `content/en/docs/concepts/scheduling-eviction/assign-pod-node.md` | 1.36 |
| `kubernetes-v1.37-concepts-scheduling-eviction-taint-and-toleration` | `content/en/docs/concepts/scheduling-eviction/taint-and-toleration.md` | 1.37 |
| `kubernetes-v1.37-concepts-workloads-pods-probes` | `content/en/docs/concepts/workloads/pods/probes.md` | 1.37 |

### C. Unrelated data unchanged — 38/38 passed

- CSV: valid CSV, **113 rows × 43 columns**, column names identical, CRLF-only line endings.
- JSONL: **113 lines**, every line valid JSON, trailing newline kept, record key sets unchanged.
- All 113 `proposed_grade` values identical → grade distribution still **46 / 48 / 19**.
- All `question_id` (and order), `kubernetes_version`, `split` (76 development / 37 holdout),
  `source_path`, `chunk_ids`, `source_line_start`/`source_line_end`, `question`, `answer_outline`,
  `must_not_claim` and `relevance_reason` values identical.
- **Exactly 7 cells** changed in the audit CSV (1 `excerpt` + 6 `document_id_check`).
- **Exactly 6 cells** changed in the JSONL, all `candidate_document_id`.
- JSONL `candidate_relevance_grade`, `split` and `source_path` arrays identical.
- Untouched files re-hashed and unchanged: `source-relevance-audit.md`,
  `traceability-repair-proposal.md`, `traceability-repair-proposal.csv`,
  `benchmark_master_50.jsonl`, `manifest.full.json`, both `chunks.jsonl` files.
- Both backups still hash to their pre-repair values.

---

## 5. SHA-256 before / after (the two modified files)

| File | SHA-256 **before** | SHA-256 **after** | Size before → after |
| --- | --- | --- | --- |
| `docs/research/rag-benchmark/reviews/source-relevance-audit.csv` | `5ec103f1d4d36e0a73f446fe144bacdf19f253d3aa7417c4b74525f78b998cd0` | `f1f6dc8aa5b9656cf4974d09d195936233aba6b6281bc1cd9a9fb88f6ffccfce` | 289,437 → 289,782 B |
| `docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl` | `a8e77e69762c46e0792a43a16e02e5236532b3f2e311092e9cf3f3b1788d58fe` | `be0293699eb510c060959b64b00737ae834fddb66e0106bfab1c2604cdbe6d5c` | 63,976 → 63,875 B |

Cross-check on the JSONL size change: the six ID substitutions change the total length by
−2 +5 −26×4 = **−101 bytes**, and 63,976 − 101 = **63,875** — exactly the observed size, confirming
no other byte in the file changed.

---

## 6. Confirmation: what did NOT change

- **All relevance grades** — provisional and proposed grade columns are byte-identical across all
  113 rows; distribution remains 46 grade-2 / 48 grade-1 / 19 grade-0.
- **All questions, outlines, `must_not_claim` statements** — unchanged.
- **All Kubernetes versions and all development/holdout splits** (76/37) — unchanged.
- **All source paths, chunk IDs and source line ranges** — unchanged.
- **Qrels** — not regenerated, not finalized; `provisional_qrels_source_candidates.jsonl` was only
  edited in the six approved `candidate_document_id` fields.
- **No** embeddings generated, **no** retrieval benchmark run, **no** qrels freeze.
- **No** corpus, manifest, raw document, parsed document or chunk file touched.
- **No** application code, schema or configuration touched.
- **Nothing staged or committed**; no existing project change was cleaned or reverted.
- Preserved unchanged as instructed: `source-relevance-audit.md`,
  `traceability-repair-proposal.md`, `traceability-repair-proposal.csv`,
  `benchmark_master_50.jsonl`.

---

## 7. Final Git status

Command: `git status --short --branch` after the repair → `## bilel...origin/bilel`
Counts: **34 modified tracked files**, **86 untracked entries** — **identical to the initial state**.

No tracked file was modified by this task (both target files live under the untracked
`docs/research/` tree). The new artifacts are:

```
?? docs/research/ ... (pre-existing untracked tree, now also containing)
   docs/research/rag-benchmark/reviews/backups-20261123-022628/source-relevance-audit.csv
   docs/research/rag-benchmark/reviews/backups-20261123-022628/provisional_qrels_source_candidates.jsonl
   docs/research/rag-benchmark/reviews/traceability-repair-completion.md   (this file)
```

Modification timestamps confirm only the two authorized files were written during the repair
(`source-relevance-audit.csv` and `provisional_qrels_source_candidates.jsonl`); every other file
under `docs/research/rag-benchmark/` retains its previous timestamp.

---

## 8. Unexpected changes or failures

**None.** Specifically:

- No validation check failed (101/101).
- No row was missing or ambiguous; every mapping resolved to exactly one record in each file, so
  no abort condition was triggered.
- No field outside the seven approved changes differed between the before/after snapshots.
- Nothing was written outside `docs/research/rag-benchmark/reviews/` except the two authorized
  files themselves.

Pre-existing items noticed but **not** created, modified or removed by this task:

- `provisional_qrels_source_candidates.jsonl.bak_20261123_005829` and
  `benchmark_master_50.jsonl.bak_20261123_005829` (backups from earlier work at 00:58, before this
  task).
- The stray untracked file `"-files --others --exclude-standard"`.
- The two cosmetic observations already recorded in the proposal (OPS-RAG-048 `*`→`-` list-marker
  normalization vs raw; OPS-RAG-033 row range covering uncited code lines 567–577) — out of scope,
  left as-is.

---

*End of report. Repair complete; results remain a controlled metadata repair only. Any further
change (grades, qrels, corpus, retrieval) requires separate explicit authorization.*
