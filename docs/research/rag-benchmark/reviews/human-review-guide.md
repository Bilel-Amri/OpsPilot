# Human Relevance Review Guide — OpsPilot RAG Benchmark

> **Status:** the two review CSVs are ready for human annotation. Every `reviewer_*` field is
> empty on purpose — this guide does not make any decision for you. All grades, polarity values
> and decisions in the package are **proposals** derived from the automated
> `source-relevance-audit` and must be confirmed, corrected or rejected by a human reviewer.

| Item | Value |
| --- | --- |
| Review date prepared | 2026-11-23 |
| Candidates to review | 113 (76 development / 37 holdout) |
| Review rows | 191 (173 candidate–chunk pairs + 18 rows with no cited passage) |
| Development file | `human-review-development.csv` — 127 rows × 27 columns |
| Holdout file | `human-review-holdout-sealed.csv` — 64 rows × 27 columns |
| Reviewer fields | all empty (`reviewer_grade`, `reviewer_evidence_polarity`, `reviewer_decision`, `reviewer_reason`) |
| Row state | `review_status = pending_reviewer` (workflow state, **not** a decision) |
| Existing grades | unchanged — no grade was applied or finalized by this package |

---

## 1. The two files and the holdout seal

- **`human-review-development.csv`** — the 76 development candidates (127 rows). Use this file
  for all review work, calibration, rubric discussion and any iteration on the review process.
- **`human-review-holdout-sealed.csv`** — the 37 holdout candidates (64 rows), kept in a
  separate file.

> ⚠️ **HOLDOUT: NOT FOR RETRIEVAL TUNING OR PARAMETER SELECTION.**
> The holdout rows carry this exact notice in the `holdout_use_restriction` column. Do not use
> holdout judgments to choose chunking, embedding models, retrievers, thresholds, prompts or any
> other parameter. Holdout judgments exist to **measure** a frozen configuration, never to shape
> it. Review holdout rows only under the same frozen rubric used for development, and only after
> the development review is complete.

The development/holdout split matches `benchmark_master_50.jsonl` exactly (verified: 0 split
mismatches, 0 version mismatches, 0 missing question IDs).

---

## 2. Grading rubric (document-level grade, one per candidate)

The `proposed_document_grade` column carries the **document-level** proposal (Grade 0 / Grade 1 /
Grade 2). Your `reviewer_grade` is your own judgment for this candidate:

| Grade | Name | Definition |
| --- | --- | --- |
| **2** | Primary | The passage **directly and substantially** supports the question's requested answer. A reviewer acting only on this passage (plus ordinary Kubernetes knowledge) could produce a correct, complete answer to the question. |
| **1** | Supporting | The passage provides **relevant background** or supports **only part** of the answer. It moves the answer forward but is not sufficient on its own — e.g. it explains a related concept, gives a partial procedure, or covers one clause of a multi-part question. |
| **0** | Irrelevant | The passage does **not support** the question, or it **directly contradicts** its premise. |

Decision shortcut for 2 vs. 1: *could this passage alone carry the answer?* Yes → 2. *Does it
still help, but only partially?* Yes → 1. *Neither?* → 0.

### 2.1 Evidence polarity (separate field — never inferred silently)

`reviewer_evidence_polarity` records **what the passage does to the claim**, independently of
how useful it is:

| Value | Meaning |
| --- | --- |
| `supports` | The passage confirms the answer the question is looking for. |
| `partially_supports` | The passage confirms part of the answer, or supports it only under conditions the question does not state. |
| `contradicts` | The passage **conflicts** with the question's premise or with a `must_not_claim` statement. |
| `no_relevant_evidence` | The passage is simply not about the question — no evidence either way. |

Rules:

- **A contradiction is never an ordinary grade-0.** If a passage contradicts, record
  `reviewer_evidence_polarity = contradicts` (with grade 0) and explain the conflict in
  `reviewer_reason`. Collapsing it into `no_relevant_evidence` destroys the one signal the
  benchmark most needs.
- Grade and polarity are **orthogonal but consistent**: grade 2 ⇒ normally `supports`; grade 1
  ⇒ normally `partially_supports`; grade 0 ⇒ `no_relevant_evidence` **or** `contradicts`.
  If you find a combination outside that pattern (e.g. a grade-0 `supports`), write down why in
  `reviewer_reason` — it usually means the rubric needs a note, not that you made a mistake.
- `evidence_polarity_proposal` in the CSV is the **machine proposal** (derived from the audit's
  document-level judgment: grade 2 → `supports`, grade 1 → `partially_supports`, grade 0 with a
  `contradicts:` marker → `contradicts`, other grade 0 → `no_relevant_evidence`). It is a
  starting point only; re-check it against the actual chunk text.

---

## 3. Chunk-level review (this is where the real work is)

Retrieval returns **chunks**, not documents. The audit was written at document level; the review
package explodes it to passage level:

- One row per **candidate–chunk pair** (173 rows). A candidate citing 3 chunks produces 3 rows,
  each with its own `chunk_id`, `chunk_line_start`, `chunk_line_end`, `chunk_text` and
  `chunk_heading_path`.
- **Never copy the document grade onto every chunk.** `proposed_document_grade` describes the
  *document as a whole* as judged by the audit. A document graded 2 may contain one chunk that
  is primary evidence and another that is background. Grade **the text in `chunk_text`**, for
  **this question**.
- 18 rows have **no cited chunk** (`chunk_id`, line numbers and `chunk_text` are empty and
  `passage_note` says `no supporting passage identified…`). The source candidate is preserved
  because it still needs a decision: either confirm it has no usable passage (grade 0 /
  `no_relevant_evidence`) or name a better passage in `reviewer_reason`.

### Per-row workflow

1. Read `question_text`, `expected_answer` (the answer outline) and `must_not_claim`.
2. Read `chunk_text` in full (it is stored verbatim, including the chunker's 3-line header
   `document_id / source_path / chunk_id` at the top — that header is provenance, not prose).
3. Check `chunk_heading_path` and `chunk_line_start`–`chunk_line_end` against `source_path` to
   confirm you are looking at the right section.
4. Ask: *does this exact text help answer this exact question?* Grade it (0/1/2).
5. Ask: *does it support, partially support, contradict, or say nothing?* Set polarity.
6. Set `reviewer_decision` (e.g. `accept_proposal`, `change_grade`, `reject_candidate`,
   `needs_second_reviewer` — your team's vocabulary) and explain in `reviewer_reason`.
7. Leave `review_status = pending_reviewer` or update it to your workflow state
   (`in_review`, `reviewed`, `disputed`) — it is a state field, never a judgment.

Do **not** invent missing fields: if `expected_answer` or `must_not_claim` is empty for a row,
leave it empty and note the gap in `reviewer_reason`.

---

## 4. Do not confuse documentation evidence with live-incident evidence

This is the most common failure mode for this benchmark, and it is exactly what several
proposed grades are probing.

### 4.1 What the corpus is

Every passage comes from **Kubernetes v1.36 / v1.37 documentation** (static `.md` files in
`docs/corpus/raw/…`, chunked into `docs/corpus/chunks_v2/…`). Documentation explains *how
Kubernetes behaves in general*. It never observed the cluster in the scenarios.

### 4.2 What the questions ask about

Questions are grounded in **saved incident scenarios** (`scenarios/sc-01-crashloopbackoff`,
`sc-02-imagepullbackoff`, `sc-04-oomkilled`, …): real Pod states, container restart counts,
exit codes, `LastState.Terminated` fields and event messages captured during a lab run.

Therefore:

- A documentation passage **supports an answer** when it explains the mechanism that makes the
  observed state interpretable (e.g. *why a Pod can be `Running` while a container is
  `Waiting`/`CrashLoopBackOff`*).
- A documentation passage **does not become incident evidence** by mentioning the same keywords.
  `debug-pods.md` describing `kubectl debug` tells you *how to investigate*; it does not tell
  you *what happened in this incident*. Grading it as primary evidence for an incident question
  confuses a tooling recipe with a diagnosis — this is precisely why the audit proposes 15
  `1 → 0` downgrades on `debug-pods.md`.
- Conversely, do not demand that documentation "prove" the incident. The question asks for the
  interpretation of the incident; documentation is the legitimate source for the interpretation.

### 4.3 Scenario-contract rules (`must_not_claim`)

Each question carries `must_not_claim` — a list of statements the final answer must **never**
make (e.g. "Do not call CrashLoopBackOff a Pod phase", "Do not infer OOMKill from exit code 137
without checking the container's `LastState`"). These are contract rules from the scenario
design, not facts about the world.

- A passage that would **lead an answer into a `must_not_claim`** is at best grade 1 and should
  be flagged; a passage that **actively asserts** a forbidden claim gets
  `reviewer_evidence_polarity = contradicts`.
- `must_not_claim` violations are judged at **question/answer level**, not by keyword presence.
  The audit's `must_not_claim_check` column (carried into the audit's own record) shows the
  machine's view; re-check it against the chunk text yourself.
- Do not grade a passage down merely because the *scenario* forbids something the passage never
  mentions.

### 4.4 Quick separation test

| Passage says… | Treat as |
| --- | --- |
| "A Pod can be Running while a container waits/restarts" (general mechanism) | Documentation evidence — can support an incident question |
| "Use `kubectl describe pod` to see the last state" (procedure) | Documentation evidence about *tooling* — usually grade 1 for incident questions, not 2 |
| "The container was killed because memory limit was X" (asserted about *this* cluster) | Not available from documentation — documentation cannot supply incident facts |
| Any text asserting a `must_not_claim` statement | `contradicts` (record explicitly) |

---

## 5. Review summary — what is in the package

All counts are **candidate-level** (113 candidates) unless marked otherwise. Every count below
describes a *proposal* awaiting your confirmation.

### 5.1 The six required categories

| # | Category | Count | Composition |
| --- | --- | --- | --- |
| 1 | **Proposed grade-0 candidates** | **19** | 4 rows that were `2 → 0` + 15 rows that were `1 → 0` (all `debug-pods.md`). |
| 2 | **Grade-2 → grade-1 downgrades** | **41** | Proposed grade 1 where the provisional grade was 2. |
| 3 | **Grade-2 → grade-0 downgrades** | **4** | audit idx 37 `OPS-RAG-018`, 42 `OPS-RAG-021`, 65 `OPS-RAG-030`, 68 `OPS-RAG-031` (all `pod-lifecycle.md` / `kube-scheduler.md`). |
| 4 | **Grade-1 → grade-0 downgrades** | **15** | All `debug-pods.md` rows (audit idx 2, 6, 10, 16, 21, 25, 30, 53, 55, 59, 81, 90, 93, 106, 111 — one per question). |
| 5 | **Grade-1 → grade-2 upgrades** | **2** | audit idx 32 `OPS-RAG-016` (`pull-image-private-registry.md`, holdout) and idx 104 `OPS-RAG-047` (`configure-liveness-readiness-startup-probes.md`, development). |
| 6 | **Questions with no proposed grade-2 candidate** | **16** | `OPS-RAG-002`, `OPS-RAG-004`, `OPS-RAG-008`, `OPS-RAG-009`, `OPS-RAG-010`, `OPS-RAG-012`, `OPS-RAG-013`, `OPS-RAG-015`, `OPS-RAG-021`, `OPS-RAG-023`, `OPS-RAG-025`, `OPS-RAG-026`, `OPS-RAG-031`, `OPS-RAG-033`, `OPS-RAG-041`, `OPS-RAG-049`. |

Sanity check: 19 grade-0 = 4 (`2→0`) + 15 (`1→0`); 62 rows changed grade overall
(41 + 4 + 15 + 2 = 62), 51 rows unchanged.

### 5.2 Which candidates belong to multiple categories

The categories overlap because they describe **different properties of the same rows**:

- **Grade-0 is the union of the two downgrade-to-0 categories.** Category 1 (19 rows) =
  category 3 (4 rows) + category 4 (15 rows). Every grade-0 row is also a downgrade, so
  category 1 is not an independent set — do not count it as additional work on top of 3 and 4.
- **Question-level overlap across the six categories.** 33 of the 50 questions carry at least
  one category; **25 sit in two or more**:
  - **Four categories — 11 questions.** `OPS-RAG-008, 010, 012, 015, 021, 025, 026, 031, 041,
    049` are each in grade-0 + `2→1` + (`1→0` or `2→0`) + no-grade-2. `OPS-RAG-047` is the only
    question in grade-0 + `2→1` + `1→0` + `1→2` — it carries an upgrade *and* a `debug-pods`
    grade-0 row *and* a `2→1` downgrade at the same time.
  - **Three categories — 3 questions.** `OPS-RAG-027, 036, 040` (grade-0 + `2→1` + `1→0`).
  - **Two categories — 11 questions.** `OPS-RAG-001, 003, 005` (grade-0 + `1→0`);
    `OPS-RAG-018, 030` (grade-0 + `2→0`); `OPS-RAG-002, 004, 009, 013, 023, 033`
    (`2→1` + no-grade-2).
  - **One category — 8 questions.** `OPS-RAG-011, 017, 020, 022, 024, 029, 032` (`2→1` only)
    and `OPS-RAG-016` (`1→2` only).
- **All 16 no-grade-2 questions sit in ≥2 categories** — none appears alone. Each has either a
  grade-0 row (its primary candidate was rejected) or only downgraded candidates, often both.
- **Multi-category questions are the highest-risk ones**: a question can lose its primary
  candidate (grade-0 row), keep only downgraded ones (`2→1`), and end up with **no proposed
  grade-2** — which would make it unanswerable by the benchmark as annotated. Review those 16
  no-grade-2 questions together with their other category memberships before accepting any
  single row.

### 5.3 Entry-level (row-level) proposal profile

For orientation only — 191 review rows, not 113:

- Proposed grades: **89 × grade 2, 83 × grade 1, 19 × grade 0**
- Polarity proposals: **89 `supports`, 83 `partially_supports`, 18 `no_relevant_evidence`,
  1 `contradicts`**
- The single `contradicts` proposal: audit idx **59**, `OPS-RAG-027`, `debug-pods.md`,
  `chunk-00006` — the contradictory Pending diagnosis. It is the only row where the audit
  recorded a direct `must_not_claim` conflict; the other 18 grade-0 rows have no cited passage.
- Question types across the 50 questions: troubleshooting 12, evidence_collection 9, concept 8,
  evidence_interpretation 8, contrast 6, abstention 5, state_interpretation 2.

---

## 6. Review priorities (work in this order)

1. **`OPS-RAG-027` — contradictory Pending diagnosis.** Three rows: idx 57 `pod-lifecycle.md`
   (2→2, 2 chunks), idx 58 `kube-scheduler.md` (2→1, 2 chunks), idx 59 `debug-pods.md`
   (**1→0, `contradicts`, the only contradicting chunk in the package**). Verify the conflict
   against `must_not_claim` and record it as a contradiction, not as plain irrelevance.
2. **`OPS-RAG-021` — OOMKilled and exit-code inference.** idx 42 `pod-lifecycle.md`
   (**2→0, no cited passage**) and idx 43 `manage-resources-containers.md` (2→1, 1 chunk).
   This question also lost its primary candidate — check whether any other candidate can carry
   the answer (it is in the 16 no-grade-2 questions).
3. **`OPS-RAG-010` and `OPS-RAG-014` — missing image-pull status documentation.**
   `OPS-RAG-010`: idx 20 `images.md` (2→1), idx 21 `debug-pods.md` (1→0, no passage).
   `OPS-RAG-014`: idx 28 `images.md` (2→2, 1 chunk). Judge whether the documentation really
   lacks the image-pull status detail the question needs, or whether the cited section is simply
   the wrong one.
4. **`OPS-RAG-033` — Pending with no useful evidence.** All four rows are holdout
   (idx 72 `pod-lifecycle.md` 2→1, idx 73 `kube-scheduler.md` 2→1, idx 74
   `manage-resources-containers.md` 2→1 — note this row now carries the repaired excerpt,
   idx 75 `debug-pods.md` 1→1). The question has **no proposed grade-2**. Review only after the
   development rubric is settled, and never feed the result back into tuning.
5. **`debug-pods.md` used as positive evidence — 20 rows total.** 15 are proposed grade-0
   (`1→0`); **5 are still proposed as positive evidence (grade 1)**: idx 19 `OPS-RAG-009`
   (holdout), 27 `OPS-RAG-013` (dev), 35 `OPS-RAG-017` (holdout), 66 `OPS-RAG-031` (dev),
   75 `OPS-RAG-033` (holdout). Apply the §4.2 test: a debugging *procedure* is not an incident
   *diagnosis*. Decide whether these 5 deserve grade 1 or grade 0, consistently with the other 15.
6. **The two proposed upgrades.** idx 32 `OPS-RAG-016` → `pull-image-private-registry.md`
   (holdout, "Create a Pod that uses your Secret") and idx 104 `OPS-RAG-047` →
   `configure-liveness-readiness-startup-probes.md` (dev, liveness HTTP request/command, 3
   chunks). Upgrades raise a candidate into grade 2 and can change whether a question has any
   primary evidence — verify them especially carefully. Note `OPS-RAG-047` is also a
   multi-category question (§5.2).
7. **Remaining grade-change decisions — 38 rows** (35 × `2→1`, 3 × `2→0`; 24 development /
   14 holdout). The other 24 changed rows are already covered by priorities 1–6. For each,
   re-read the cited chunk(s) and confirm the downgrade is about *this passage for this
   question*, not about the document in general.

After priorities 1–7, the 51 unchanged rows still need review — they are proposals too.

---

## 7. Column reference

Required columns (in file order), then the six documented extras:

| Column | Content |
| --- | --- |
| `question_id` | Benchmark question ID (matches `benchmark_master_50.jsonl`) |
| `scenario_id` | Scenario (SC-01 … SC-06) the question belongs to |
| `split` | `development` or `holdout` (matches the benchmark exactly) |
| `kubernetes_version` | Corpus version of the source document |
| `question_text` | Exact question text |
| `expected_answer` | `expected_answer_outline` from the benchmark (empty if absent) |
| `must_not_claim` | Contract statements the answer must never make (` \| `-joined; empty if absent) |
| `source_path` | Document path in the corpus |
| `document_id` | Manifest-verified document ID (resolves to this path + version) |
| `chunk_id` | Cited V2 chunk ID (empty for no-passage rows) |
| `chunk_line_start` / `chunk_line_end` | Chunk line range in the source document |
| `chunk_text` | Verbatim chunk text, including the chunker's 3-line header |
| `proposed_document_grade` | Audit's **document-level** 0/1/2 proposal — context only |
| `proposed_relevance_reason` | Audit's rationale (document-level) |
| `evidence_polarity_proposal` | Machine-proposed polarity (§2.1) — re-check per chunk |
| `reviewer_grade` | **empty** — your 0/1/2 |
| `reviewer_evidence_polarity` | **empty** — your `supports`/`partially_supports`/`contradicts`/`no_relevant_evidence` |
| `reviewer_decision` | **empty** — your workflow decision |
| `reviewer_reason` | **empty** — your justification |
| `review_status` | `pending_reviewer` (state, not a judgment) |
| `audit_index` | *extra* — row number in `source-relevance-audit.csv` (1–113) |
| `question_type` | *extra* — concept / troubleshooting / … (7 types) |
| `retrieval_version_filter` | *extra* — version filter the retriever must apply |
| `chunk_heading_path` | *extra* — ` > `-joined heading hierarchy of the chunk |
| `passage_note` | *extra* — no-passage marker or contradiction flag |
| `holdout_use_restriction` | *extra* — holdout seal text on holdout rows, empty otherwise |

Notes:

- `must_not_claim` in these CSVs is flattened with ` | ` (all 50 benchmark questions have 0 or
  1 statement, so no information is lost).
- CSVs are UTF-8 with CRLF line endings; `chunk_text` may contain embedded newlines — open them
  with a real CSV parser, not by splitting on line breaks.
- The 18 no-passage rows are identified by an empty `chunk_id` and a `passage_note` beginning
  `no supporting passage identified`.

---

## 8. Boundaries of this package

- Nothing here has been applied: **no grade was written back, no qrels were finalized**, no
  embeddings were generated, no retrieval run was executed.
- The audit CSV/Markdown, benchmark, qrels JSONL, corpus, manifest, chunks, code and schemas
  were **not modified** by this package — only the three files in this `reviews/` folder were
  created.
- `proposed_*` columns reproduce the post-repair audit (`traceability-repair-completion.md`);
  the seven approved traceability repairs are already reflected here (including the repaired
  OPS-RAG-033 excerpt and the six corrected `document_id`s, which resolve through the manifest).
- Reviewer outputs are yours: fill the four `reviewer_*` columns, keep the holdout sealed, and
  only then — in a separate, explicitly authorized step — consider applying grades or
  finalizing qrels.

*End of guide. Review files: `human-review-development.csv`, `human-review-holdout-sealed.csv`,
this guide. Stop here; do not apply grades or finalize qrels.*
