# Source Relevance Audit — OpsPilot RAG Benchmark (Provisional)

> **Status: provisional and not human-approved.** This is a read-only, evidence-based relevance audit of the
> provisional source candidates. It does **not** finalize qrels and does **not** change any benchmark,
> qrels, corpus, schema, or application file. No retrieval parameters were tuned, and no holdout row was
> used for tuning. Documentation evidence is kept separate from live incident evidence.

| Field | Value |
| --- | --- |
| Audit date | 2026-11-23 |
| Candidate rows inspected | 113 of 113 |
| Questions covered | 50 (development and holdout) |
| Split of candidate rows | 76 development / 37 holdout |
| Proposed grades | **46 grade 2 (primary)**, **48 grade 1 (supporting)**, **19 grade 0 (irrelevant)** |
| Rows with exact chunk evidence | 95 (173 chunk references) |
| Rows with no supporting chunk | 18 |
| Rows changed from provisional grade | 62 of 113 |
| Grade 0/1 rows with a better same-version source | 41 |
| Grade 0/1 rows with no better source in the corpus | 26 |
| Questions with no grade 2 candidate | 16 of 50 |
| Version mismatches | 0 |

Companion row-level file: [`source-relevance-audit.csv`](source-relevance-audit.csv) (113 rows, one per candidate).

## 1. Scope, inputs, and method

### 1.1 Inputs inspected

- `docs/research/rag-benchmark/benchmark_master_50.jsonl` — 50 question records, outlines, `must_not_claim`, split and version filters.
- `docs/research/rag-benchmark/provisional_qrels_source_candidates.jsonl` — 113 provisional candidate rows.
- `docs/research/rag-benchmark/source-validation-report-v2.json` — provisional validation evidence.
- `docs/corpus/manifest.full.json` — 795 exact-version documents (392 v1.36, 403 v1.37).
- `docs/corpus/raw/kubernetes/v1.36` and `v1.37` — 797 raw Markdown files.
- `docs/corpus/parsed/kubernetes/v1.36` and `v1.37` — 795 parsed documents with actual `content.headings` and `content.blocks`.
- `docs/corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl` (11,615 chunks) and `v1.37/chunks.jsonl` (11,952 chunks).

No internet download, embedding model, retrieval benchmark, or automatic qrels finalization was used.

### 1.2 Method

1. Resolved every candidate to exactly one **same-version** manifest entry and verified raw and parsed files.
2. Extracted the actual heading inventory from the parsed document, rather than trusting the benchmark's
   `expected_section_anchors`.
3. Read the candidate passages and their surrounding sections in the raw/parsed text, and mapped each
   supporting passage to an exact V2 chunk (`chunk_id`, heading path, raw-document `start_line`/`end_line`).
4. Assigned an independent document-level grade per candidate:
   - **2 = primary**: directly and substantially answers or establishes the question's claim;
   - **1 = supporting**: useful context or a partial answer, but misses a material part or inference boundary;
   - **0 = irrelevant**: no passage supports the question; the document may even contradict it.
5. Checked each `must_not_claim` against actual passage wording and recorded risks.
6. For every grade 0/1 row, searched same-version corpus content for a better official source
   (41 found; 26 documented as corpus gaps).
7. Kept development/holdout labels unchanged. Holdout rows were read for grading only; no tuning or
   parameter selection was performed on them.

Anchor matching was treated as a **discovery aid only**, never as proof of relevance. A section can
contain an anchor word without answering the question, and several declared anchors do not exist as
headings at all (see §6).

## 2. Executive summary

The provisional candidate set is substantially over-graded. Of 113 candidates, only **46** directly
and substantially answer their question; **48** are useful but partial, and **19** are not
meaningful evidence. The provisional file labels **89** rows as grade 2 and **24** as grade 1,
so the provisional distribution is not usable as final document-level qrels.

- **62 of 113 rows change grade**, including **41 downgrades from 2 to 1**, **4 from 2 to 0**, and **15 from 1 to 0**.
- Only **44** provisional grade-2 rows survive as grade 2, and only **7** provisional grade-1 rows survive as grade 1.
- **2** provisional grade-1 rows are upgraded to grade 2 (registry credential mechanism).
- **95** rows have exact chunk evidence; **18** grade-0 rows have no supporting passage
  (one grade-0 row has a chunk that supports the opposite of the question).
- **16 of 50 questions have no grade-2 candidate** in the current set; their best evidence is supporting only.
- **41** grade 0/1 rows have a better same-version source in the local corpus; **26** have
  a genuine corpus gap (mostly evidence-sufficiency/abstention rules, `ErrImagePull` strings, and
  no-data Pending diagnosis).

The single largest source of over-grading is `tasks/debug/debug-application/debug-pods.md`, whose real
content is generic Pod triage. It is frequently cited for `kubectl logs --previous`, ConfigMap failure
modes, probe failure correlation, and UID/Event identity, none of which it contains. It also contains a
statement that directly contradicts the `must_not_claim` for OPS-RAG-027.

## 3. Counts

### 3.1 Proposed grades

| Grade | Judgment | Rows | Development | Holdout |
| --- | --- | ---: | ---: | ---: |
| 2 | primary | 46 | 35 | 11 |
| 1 | supporting | 48 | 27 | 21 |
| 0 | irrelevant | 19 | 14 | 5 |
| **Total** | | **113** | **76** | **37** |

The 35/15 question split is preserved: 76 development candidate rows and 37 holdout candidate rows.

### 3.2 Provisional vs proposed

| Provisional \ proposed | 0 | 1 | 2 | Total |
| --- | ---: | ---: | ---: | ---: |
| 2 | 4 | 41 | 44 | 89 |
| 1 | 15 | 7 | 2 | 24 |
| **Total** | **19** | **48** | **46** | **113** |

### 3.3 Evidence coverage

| Metric | Count |
| --- | ---: |
| Rows with at least one exact chunk ID | 95 |
| Chunk references recorded (one row may cite several) | 173 |
| Grade-0 rows with no supporting chunk | 18 |
| Grade-0 rows with a contradicting chunk | 1 |
| Grade-0/1 rows with a better source found | 41 |
| Grade-0/1 rows with no better source in corpus | 26 |
| Questions with no grade-2 candidate | 16 |
| Stale `candidate_document_id` metadata | 6 |
| Version mismatches | 0 |

## 4. Version and manifest verification

All 113 candidates resolve to exactly one manifest entry with the **same** version. No candidate required
v1.36/v1.37 substitution. Every manifest path contains the matching `/v<version>/` segment, and every raw
and parsed file exists. No candidate document has zero chunks.

In 6 rows the stored `candidate_document_id` is stale (it points at an older document name
than the candidate's `source_path`), even though the `source_path`, version, and manifest entry all agree.
These are metadata defects, not version mismatches:

| Question | Source path | Stored candidate_document_id | Manifest entry (correct) |
| --- | --- | --- | --- |
| OPS-RAG-029 | `concepts/scheduling-eviction/assign-pod-node.md` | `kubernetes-v1.36-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.36-concepts-scheduling-eviction-assign-pod-node` |
| OPS-RAG-030 | `concepts/scheduling-eviction/taint-and-toleration.md` | `kubernetes-v1.37-tasks-configure-pod-container-assign-pod-node` | `kubernetes-v1.37-concepts-scheduling-eviction-taint-and-toleration` |
| OPS-RAG-044 | `concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| OPS-RAG-046 | `concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| OPS-RAG-048 | `concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |
| OPS-RAG-050 | `concepts/workloads/pods/probes.md` | `kubernetes-v1.37-concepts-configuration-liveness-readiness-startup-probes` | `kubernetes-v1.37-concepts-workloads-pods-probes` |

The audit grades the passage content of the **source_path** version, so the stale IDs do not change any
grade. They should still be corrected before qrels freeze, because a reviewer resolving the candidate by ID
instead of by path would fetch the wrong document (or a non-existent one).

Twenty-three distinct document-version pairs are involved (see Appendix A). Two version-sensitive naming
differences matter:

- The v1.36 probe concept path is `content/en/docs/concepts/configuration/liveness-readiness-startup-probes.md`;
  the v1.37 path is `content/en/docs/concepts/workloads/pods/probes.md`. Both are correct for their versions.
- The v1.37 probe content is reorganized (probe mechanisms now live in `probes.md`), so a v1.36 line/chunk
  mapping must never be reused for a v1.37 question.

One benchmark annotation defect remains: OPS-RAG-001's pod-lifecycle candidate says the path was confirmed
from a parsed **v1.37** document, although the question and candidate are **v1.36**. The exact v1.36
manifest entry, raw file, parsed file, and 80 chunks exist locally, so the candidate itself is valid; the
annotation text is stale and should be corrected in a future benchmark revision.

## 5. What the evidence shows

### 5.1 Strong primary sources (grade 2)

The highest-confidence clusters are:

- **Pod phase vs container state / restart behavior** — `pod-lifecycle.md` (both versions). The `Pod phase`
  section explicitly says the phase is a high-level summary and *not* a comprehensive rollup; `Container
  states` defines `Waiting` (with a reason) and `Terminated` (with reason/exit code) separately.
- **Previous-container logs** — `debug-running-pod.md` (both versions) gives the exact
  `kubectl logs ${POD_NAME} -c ${CONTAINER_NAME} --previous` command.
- **Image pull policy and ImagePullBackOff** — `images.md` (both versions) defines `IfNotPresent`, `Always`,
  `Never`, `ImagePullBackOff`, and the 300-second back-off cap. The v1.37 private-registry task also
  documents `imagePullSecrets` and same-namespace Secret requirements.
- **Requests/limits and OOM** — `manage-resources-containers.md` (both versions) defines requests vs limits
  and shows `Last State: Terminated / Reason: OOMKilled / Exit Code: 137`. `assign-memory-resource.md`
  (both versions) shows `lastState.terminated.reason: OOMKilled` with `exitCode: 137`.
- **ConfigMap semantics, env vars, volumes, namespace** — `configmap.md` and
  `configure-pod-configmap.md` (both versions). The task document's `Restrictions` section is the strongest
  passage for missing-object vs missing-key failure.
- **Probe semantics** — `liveness-readiness-startup-probes.md` (v1.36) / `probes.md` (v1.37) and the
  corresponding task document. Liveness restarts; readiness removes the Pod from EndpointSlices; startup
  gates the other probes until it succeeds.

### 5.2 Weak or partial sources (grade 1)

Grade 1 is the correct label when a document supplies real background but not the asked-for claim. The
main patterns are:

- **Evidence-sufficiency questions** (for example OPS-RAG-002, 004, 008, 009, 021, 023, 025, 033, 041, 049).
  The docs describe the observations (state, reason, exit code, logs, Events, probe fields) but do not state
  what may safely be concluded when those observations are missing. The benchmark's `must_not_claim` rules
  are scenario contracts, not sentences present in the Kubernetes documentation.
- **`debug-pods.md`** in nearly every appearance. It advises `kubectl describe` and buckets Pods into
  Pending/Waiting/crashing, but it has no `kubectl logs`, no `--previous`, no ConfigMap content, no probe
  content, and no UID/Event identity guidance. Its real headings are `Diagnosing the problem`,
  `Debugging Pods`, `My pod stays pending`, `My pod stays waiting`, etc. — not the benchmark's
  `Troubleshooting Pods` / `Pod conditions and Events` anchors.
- **Image-pull diagnosis questions** (OPS-RAG-012, 013, 015). `images.md` documents spec fields and the
  back-off behavior, but does not cover spec-vs-observed-status comparison, Event timestamp/count retention,
  or log availability for a container that never started.
- **No-data Pending questions** (OPS-RAG-031, 033). The docs enumerate possible causes but do not define a
  minimum evidence set or forbid guessing insufficient CPU from Pending alone.
- **Probe attribution** (OPS-RAG-049). The probe docs say liveness failure causes a restart, but do not
  state that a rising restart count alone cannot establish that liveness was the trigger.

### 5.3 Irrelevant sources (grade 0)

Nineteen rows have no supporting passage. Eighteen have no supporting chunk at all; one (OPS-RAG-027,
debug-pods) has a chunk that states the *opposite* of the benchmark's premise. Full reasons are in the CSV;
the removals are listed in §9.1.

## 6. Anchors versus actual headings

There are **482 declared anchor occurrences** across the 113 rows. Of these, **307**
(63.7%) match at least one actual heading in the parsed document, and **369**
(76.6%) match chunk text. **103 rows** have at least one anchor with no heading
match; **61 rows** have at least one anchor with no content match.

The most frequently missing heading anchors are:

| Declared anchor | Rows with no such heading |
| --- | ---: |
| `CrashLoopBackOff` | 28 |
| `Troubleshooting Pods` | 20 |
| `Pod conditions and Events` | 20 |
| `Meaning of CPU` | 12 |
| `Meaning of memory` | 12 |
| `Memory limits and OOM termination` | 12 |
| `Getting information about a Pod` | 8 |
| `Using kubectl logs --previous` | 8 |
| `Scheduling decisions` | 8 |
| `Resource fit` | 8 |
| `ConfigMap volumes` | 8 |
| `Configure a Pod to use a ConfigMap` | 6 |

This is why anchor validation alone cannot justify a grade. Examples:

- `CrashLoopBackOff` is an important benchmark anchor but is not a heading in `pod-lifecycle.md`; it
  appears in body text and in the `Pod phase` note. Absence of a heading does not mean absence of evidence.
- `debug-pods.md` has no `Troubleshooting Pods` or `Pod conditions and Events` headings, even though those
  anchors are attached to it in many rows. Treating those anchor strings as validated would create false
  confidence.
- Several anchors are conceptual rather than literal (`Memory limits and OOM termination`), so exact
  heading matching is the wrong test; content inspection is required.

The audit therefore grades from the actual passages and records the anchor gap explicitly in every CSV row.

## 7. Contradictions, gaps, and `must_not_claim` risks

### 7.1 Direct contradiction

- **OPS-RAG-027 / `debug-pods.md` v1.36.** The document says: *"If a Pod is stuck in `Pending` it means that
  it can not be scheduled onto a node."* This directly contradicts the question premise and the
  `must_not_claim` ("Do not equate every Pending Pod with scheduler failure"). The candidate is graded 0 and
  should not be used as positive evidence. The better passage is `pod-lifecycle.md` `Pod phase`, which says
  Pending includes time waiting to be scheduled **and** time downloading images.

### 7.2 Corpus gaps (no better same-version source exists)

- **`ErrImagePull` / `ErrImageNeverPull` are absent from the entire local corpus** (both versions, raw and
  parsed). `images.md` defines only `ImagePullBackOff`. OPS-RAG-010 and OPS-RAG-014 cannot be fully answered
  from local documentation without adding the missing upstream passages; they remain provisional/partially
  answerable.
- **No document states the evidence-sufficiency rules** required by OPS-RAG-002/004/008/009/021/023/025/033/041/049.
  These questions depend on a scenario contract ("do not infer a cause/value without observation"). The docs
  can support the *observations* but not the *abstention rule*.
- **No document links Event timestamps/counts to registry-pull diagnosis** (OPS-RAG-013).
- **No document covers log availability when a container never started** (OPS-RAG-015).
- **No document covers a completely data-free Pending snapshot** (OPS-RAG-033).

### 7.3 Inference and value-presumption risks

- **OPS-RAG-021 / OPS-RAG-025.** The docs' OOM examples pair `OOMKilled` with `Exit Code: 137`
  (`manage-resources-containers.md` and `assign-memory-resource.md`). They do not say "never report 137
  without observing it" and do not discuss a missing `lastState.terminated.reason`. A naive reader could
  over-infer. These candidates are supporting (1), not primary, and the risk is recorded per row.
- **OPS-RAG-008 / 009.** Cause lists and observation lists can be misread as a diagnosis method. The docs do
  not establish that a given cause is present, only that it is possible.
- **OPS-RAG-012.** `images.md` can be misread as proof that the declared template image is the observed
  image. The `must_not_claim` correctly warns against this; the document does not contain the comparison
  procedure.

## 8. Questions needing better sources

### 8.1 Questions with no grade-2 candidate (16)

| Question | Best grade | Why the current set is insufficient | Recommended next source |
| --- | ---: | --- | --- |
| OPS-RAG-002 | 1 | Mechanism/cause lists only; no explicit statement of what restart count + back-off does/does not establish. | Keep both rows as supporting; add a passage that explicitly separates observed restart/back-off from root-cause inference (none in current corpus). |
| OPS-RAG-004 | 1 | No document covers unavailable logs or evidence integrity. | Keep supporting; scenario contract must carry the abstention rule; add an explicit evidence-handling policy passage if one exists upstream. |
| OPS-RAG-008 | 1 | Cause list without an inference boundary for a no-evidence snapshot. | Keep supporting; no same-version corpus fix; treat as partially answerable. |
| OPS-RAG-009 | 1 | No correlation method for UID, container identity, restart history, logs and Events. | Keep all three supporting; field-selectors (`involvedObject.uid`) is a useful addition but does not cover correlation. |
| OPS-RAG-010 | 1 | Corpus has no `ErrImagePull` or `ErrImageNeverPull` text; `images.md` defines only `ImagePullBackOff`. | Add the upstream image-pull status passage or mark the question unanswerable from the current corpus. |
| OPS-RAG-012 | 1 | Spec fields covered; observed-status comparison and identity preservation not covered. | Combine `images.md` with `debug-running-pod.md` status output; keep both supporting. |
| OPS-RAG-013 | 1 | No Event timestamp/count guidance for registry pulls. | Keep `images.md` + `debug-pods` supporting; add an Event-inspection passage that lists timestamps/counts. |
| OPS-RAG-015 | 1 | No document states whether logs exist when a container never starts. | Keep supporting; add a log-availability statement if available upstream; otherwise leave as scenario contract. |
| OPS-RAG-021 | 1 | No rule against inferring 137; the examples pair OOMKilled with 137. | Keep supporting with an explicit risk note; do not promote to grade 2. |
| OPS-RAG-023 | 1 | No statement that log absence cannot disprove OOMKilled. | Keep supporting; scenario contract carries the rule. |
| OPS-RAG-025 | 1 | No document addresses a missing `lastState.terminated.reason`. | Keep supporting; scenario contract carries abstention; add upstream guidance if available. |
| OPS-RAG-026 | 1 | `field-selectors.md` gives `involvedObject.uid`, but no incident-timing/linkage rule. | Add `field-selectors.md` as supporting; keep pod-lifecycle as the UID-reuse source; no grade-2 candidate. |
| OPS-RAG-031 | 1 | Conditions and Events are covered in separate docs; no single source gives the full collection set. | Use `pod-lifecycle.md` (`Pod conditions`) + `debug-pods.md` (recent Events); both remain supporting. |
| OPS-RAG-033 | 1 | No guidance for a Pending snapshot with no conditions, assignment or Events. | Keep supporting; add a diagnostic checklist passage if available upstream; no corpus fix. |
| OPS-RAG-041 | 1 | The mechanism (missing ConfigMap prevents start) is documented; evidence sufficiency is not. | Keep `configure-pod-configmap.md` supporting; the scenario contract must forbid confirmation without observation. |
| OPS-RAG-049 | 1 | Probe-trigger behavior is documented; no statement that restart count alone is insufficient. | Keep probe docs supporting; add a causal-attribution passage if available upstream. |

### 8.2 Grade 0/1 rows with no better source (26 rows)

These are genuine corpus gaps, not missed obvious documents. The candidate is the closest same-version
source, or the topic simply has no documentation evidence in the local corpus:

- **OPS-RAG-002** `concepts/workloads/pods/pod-lifecycle.md` — The same v1.37 pod-lifecycle passage and the companion debug-running-pod passage describe restarts/back-off and possible causes, but neither states the inferential boundary the question asks for; no same-version corpus document supplies that rule.
- **OPS-RAG-002** `tasks/debug/debug-application/debug-running-pod.md` — debug-running-pod explains how to fetch logs and how to read Waiting/Last State, but no same-version document states how to handle unavailable logs or forbids inferring a cause from their absence.
- **OPS-RAG-004** `tasks/debug/debug-application/debug-running-pod.md` — No same-version document addresses evidence sufficiency or what may be concluded when logs, Events and termination details are all absent; pod-lifecycle and debug-running-pod only describe observations that would normally be collected.
- **OPS-RAG-004** `concepts/workloads/pods/pod-lifecycle.md` — pod-lifecycle lists possible CrashLoopBackOff causes but never states what may safely be concluded when confirming observations are missing; no corpus document fills that gap.
- **OPS-RAG-008** `concepts/workloads/pods/pod-lifecycle.md` — CrashLoopBackOff cause lists are the closest available content, but no same-version document bounds the conclusion when all confirming evidence is absent.
- **OPS-RAG-008** `tasks/debug/debug-application/debug-running-pod.md` — debug-running-pod documents log retrieval but assumes a started/crashed container; no same-version document covers log availability when a container never started.
- **OPS-RAG-009** `concepts/workloads/pods/pod-lifecycle.md` — No same-version document describes a correlation method for Pod UID, container identity, restart history, logs and Events; the candidate set only provides separate observation primitives.
- **OPS-RAG-009** `tasks/debug/debug-application/debug-running-pod.md` — debug-running-pod provides describe/log observations but no UID- or instance-identity linkage guidance; no same-version document covers the full correlation set.
- **OPS-RAG-009** `tasks/debug/debug-application/debug-pods.md` — debug-pods advises checking state, restarts and recent Events but does not cover container-instance identity or temporal correlation; no better same-version source was found.
- **OPS-RAG-010** `concepts/containers/images.md` — Corpus gap: neither v1.37 nor v1.36 raw/parsed/chunk text contains `ErrImagePull` or `ErrImageNeverPull`; images.md defines only ImagePullBackOff, so no same-version document can supply the requested contrast.
- **OPS-RAG-013** `concepts/containers/images.md` — No same-version document explains retaining Event timestamps/counts for registry-pull failures; images.md gives the back-off sequence but not Event field usage.
- **OPS-RAG-013** `tasks/debug/debug-application/debug-pods.md` — debug-pods advises checking recent Events but does not explain which registry-pull Events or why timestamps/counts matter; no better same-version source was found.
- **OPS-RAG-015** `concepts/containers/images.md` — images.md explains pull-failure causes and back-off, but no same-version document states whether application logs are expected when a container never starts.
- **OPS-RAG-021** `concepts/workloads/pods/pod-lifecycle.md` — No same-version document states that an exit code must not be inferred when unobserved; manage-resources-containers instead pairs OOMKilled with Exit Code 137 in an example, so it is not a safe better source for this rule.
- **OPS-RAG-021** `concepts/configuration/manage-resources-containers.md` — The example supplies an observed Exit Code 137 but no rule for a missing exit code; it could encourage presuming 137, so no better same-version source is recommended.
- **OPS-RAG-023** `concepts/workloads/pods/pod-lifecycle.md` — No same-version document states that absent logs cannot disprove OOMKilled; pod-lifecycle only defines the termination fields.
- **OPS-RAG-023** `concepts/configuration/manage-resources-containers.md` — manage-resources-containers shows OOMKilled as a status observation but does not address log absence or its evidential value.
- **OPS-RAG-023** `tasks/debug/debug-application/debug-running-pod.md` — debug-running-pod documents current/previous log retrieval but does not discuss OOMKilled or log-absence inference.
- **OPS-RAG-025** `concepts/configuration/manage-resources-containers.md` — No same-version document addresses the case where `lastState.terminated.reason` is missing; the limit-to-OOM explanation is background, not proof, and no better source exists in the corpus.
- **OPS-RAG-033** `concepts/workloads/pods/pod-lifecycle.md` — No same-version document states what may be concluded from a Pending snapshot lacking conditions, Events and assignment; pod-lifecycle only enumerates possible causes.
- **OPS-RAG-033** `concepts/scheduling-eviction/kube-scheduler.md` — kube-scheduler explains feasibility filtering but not the no-data inference boundary; no better same-version source was found.
- **OPS-RAG-033** `concepts/configuration/manage-resources-containers.md` — The FailedScheduling section assumes Events exist; it does not address a snapshot with no PodScheduled condition, assignment or Events.
- **OPS-RAG-033** `tasks/debug/debug-application/debug-pods.md` — debug-pods gives Pending triage but no guidance for the fully missing-evidence case; no better same-version source was found.
- **OPS-RAG-041** `tasks/configure-pod-container/configure-pod-configmap.md` — The restrictions explain the causal mechanism but do not state that the diagnosis cannot be confirmed without a Pod spec, status or Event; no same-version document supplies that evidence-sufficiency rule.
- **OPS-RAG-049** `concepts/configuration/liveness-readiness-startup-probes.md` — No same-version document states that restart count alone cannot establish liveness failure; the probe docs define the trigger but assume probe observations exist.
- **OPS-RAG-049** `concepts/workloads/pods/pod-lifecycle.md` — pod-lifecycle defines liveness behavior but does not address the missing-probe-data inference boundary; no better same-version source was found.

## 9. Recommended corrections

### 9.1 Remove as positive evidence (grade 0)

| Question | Source | Section inspected | Reason |
| --- | --- | --- | --- |
| OPS-RAG-001 | `tasks/debug/debug-application/debug-pods.md` | Diagnosing the problem > Debugging Pods (checked) | Only generic kubectl describe triage and Pending/Waiting/terminating buckets. |
| OPS-RAG-003 | `tasks/debug/debug-application/debug-pods.md` | My pod is crashing or otherwise unhealthy (checked) | The crashing section only redirects to Debug Running Pods; the document contains no mention of `kubectl logs`, `--previous`, or previous-container output. |
| OPS-RAG-005 | `tasks/debug/debug-application/debug-pods.md` | Diagnosing the problem > Debugging Pods (checked) | Mentions checking recent events with kubectl describe, but contains no discussion of Pod UID, name reuse, or event/object identity. |
| OPS-RAG-008 | `tasks/debug/debug-application/debug-pods.md` | My pod is crashing or otherwise unhealthy (checked) | Only redirects to Debug Running Pods; no CrashLoopBackOff, log availability, Event, or inference-limit discussion. |
| OPS-RAG-010 | `tasks/debug/debug-application/debug-pods.md` | My pod stays waiting (checked) | Says a Waiting Pod has usually failed an image pull and gives generic image-name/push/manual-pull checks, but names neither ErrImagePull nor ImagePullBackOff. |
| OPS-RAG-012 | `tasks/debug/debug-application/debug-pods.md` | My pod stays waiting (checked) | Generic advice to verify the image name, push status and manual pull. |
| OPS-RAG-015 | `tasks/debug/debug-application/debug-pods.md` | My pod stays waiting (checked) | Says a Waiting Pod cannot run and image-pull failure is the common cause; no discussion of log availability or evidence expectations. |
| OPS-RAG-018 | `concepts/workloads/pods/pod-lifecycle.md` | Container states > Terminated (checked) | Only describes the Terminated state generically (reason, exit code, times); the document contains no OOM/OOMKilled explanation. |
| OPS-RAG-021 | `concepts/workloads/pods/pod-lifecycle.md` | Container states > Terminated (checked) | Only says a Terminated container has a reason and exit code. |
| OPS-RAG-025 | `tasks/debug/debug-application/debug-pods.md` | My pod is crashing or otherwise unhealthy (checked) | No OOM, memory-limit or lastState content; only redirects to Debug Running Pods. |
| OPS-RAG-026 | `tasks/debug/debug-application/debug-pods.md` | My pod is crashing or otherwise unhealthy (checked) | No OOM, UID, or Event-attribution content. |
| OPS-RAG-027 | `tasks/debug/debug-application/debug-pods.md` | Diagnosing the problem > Debugging Pods > My pod stays pending | Says 'If a Pod is stuck in Pending it means that it can not be scheduled onto a node', directly contradicting the question premise and the must_not_claim. |
| OPS-RAG-030 | `concepts/scheduling-eviction/kube-scheduler.md` | kube-scheduler (checked) | The document explains filtering/scoring and affinity but contains no mention of taints or tolerations. |
| OPS-RAG-031 | `concepts/scheduling-eviction/kube-scheduler.md` | Scheduling overview / kube-scheduler (checked) | Explains how the scheduler picks nodes but gives no guidance on which Pod status or Events to collect when diagnosing Pending. |
| OPS-RAG-036 | `tasks/debug/debug-application/debug-pods.md` | My pod is running but not doing what I told it to do (checked) | No ConfigMap content at all; the document covers generic Pod triage and spec-vs-apiserver comparison. |
| OPS-RAG-040 | `tasks/debug/debug-application/debug-pods.md` | My pod is running but not doing what I told it to do (checked) | No ConfigMap content; only generic Pod triage. |
| OPS-RAG-041 | `tasks/debug/debug-application/debug-pods.md` | My pod is crashing or otherwise unhealthy (checked) | No ConfigMap content; only redirects to Debug Running Pods. |
| OPS-RAG-047 | `tasks/debug/debug-application/debug-pods.md` | Diagnosing the problem > Debugging Pods (checked) | Only generic state/restart/Event triage; no liveness/readiness/startup probe content. |
| OPS-RAG-049 | `tasks/debug/debug-application/debug-pods.md` | Diagnosing the problem > Debugging Pods (checked) | No probe content; only generic restart/state triage. |

These rows should not be used as positive qrels. OPS-RAG-027/debug-pods is special: its chunk states the
opposite of the `must_not_claim`, so it should be removed and, if retained for error analysis, marked as a
contradicting passage rather than a low-relevance one.

### 9.2 Downgrade to supporting (grade 1)

41 provisional grade-2 rows should be downgraded to supporting and 19 rows
removed entirely; 7 provisional grade-1 rows remain supporting. The largest group is `debug-pods.md`; others are the partial evidence-integrity,
image-diagnosis and no-data-Pending rows described in §5.2. Row-level reasons are in the CSV.

### 9.3 Upgrades

Two provisional grade-1 rows are upgraded to grade 2 because they directly document the asked-for mechanism:

- **OPS-RAG-016** `tasks/configure-pod-container/pull-image-private-registry.md` — Create a Pod that uses your Secret (provisional 1 → proposed 2).
- **OPS-RAG-047** `tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md` — Define a liveness HTTP request | Define a liveness command (provisional 1 → proposed 2).

### 9.4 Add better sources to the candidate pool

For the 41 grade-0/1 rows with `FOUND`, the CSV records the exact same-version document, section, chunk ID,
line range and excerpt. The most common additions are:

| Document | Rows where it is the better source |
| --- | ---: |
| `concepts/workloads/pods/pod-lifecycle.md` | 18 |
| `concepts/configuration/manage-resources-containers.md` | 12 |
| `tasks/configure-pod-container/configure-pod-configmap.md` | 11 |
| `concepts/overview/working-with-objects/field-selectors.md` | 4 |
| `concepts/containers/images.md` | 3 |
| `concepts/workloads/pods/probes.md` | 3 |
| `tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md` | 3 |
| `tasks/debug/debug-application/debug-running-pod.md` | 2 |
| `concepts/scheduling-eviction/assign-pod-node.md` | 2 |
| `concepts/scheduling-eviction/taint-and-toleration.md` | 2 |
| `tasks/debug/debug-application/debug-pods.md` | 2 |
| `tasks/configure-pod-container/assign-memory-resource.md` | 1 |
| `concepts/configuration/configmap.md` | 1 |
| `concepts/configuration/liveness-readiness-startup-probes.md` | 1 |

### 9.5 Benchmark hygiene

- Replace the aspirational `expected_section_anchors` with actual heading names (or mark them as
  content anchors). At minimum, fix `Troubleshooting Pods`, `Pod conditions and Events`, `Meaning of CPU`,
  `Meaning of memory`, `Memory limits and OOM termination`, `Scheduling decisions`, `Resource fit`,
  `ConfigMap volumes`, and `Using kubectl logs --previous`, none of which are literal headings in the
  documents they are attached to.
- Correct OPS-RAG-001's annotation note that references a v1.37 inspection while the candidate is v1.36.
- Record the exact manifest path and version in every qrels row so a future reviewer cannot silently
  substitute v1.37 for v1.36 (or vice versa).
- Do not finalize qrels from these proposed grades without human review. This audit is a proposal, not an
  annotation freeze.

## 10. Risks to the benchmark

1. **False positives in retrieval evaluation.** Using the provisional grades would reward retrieval of
   documents that do not answer the question, especially `debug-pods.md`.
2. **Teaching a wrong rule.** The OPS-RAG-027 contradiction could train or evaluate an assistant to equate
   every Pending Pod with scheduler failure.
3. **Unsupported abstention expectations.** Questions marked `must_abstain_on_cause` or
   `must_not_assume_value` rely on a scenario contract that the documentation does not state. Without a
   human-approved contract, a correct documentation answer can look wrong.
4. **Over-inference from OOM examples.** The paired `OOMKilled`/`137` examples can encourage reporting 137
   when the snapshot has no exit code. The benchmark's rule is right, but the corpus does not teach it.
5. **Corpus-coverage false negatives.** `ErrImagePull`/`ErrImageNeverPull` are absent, so OPS-RAG-010/014
   cannot be answered from the local corpus even in principle.
6. **Anchor-only validation.** 175 of 482 anchor occurrences have no heading match, and 113 of 482 have no
   content match. Treating anchor presence as validation would inflate confidence and hide missing evidence.
7. **Stale document IDs.** 6 rows carry a `candidate_document_id` that does not match their
   `source_path`. A reviewer (or a tool) that resolves candidates by ID rather than by path would load the
   wrong document.
8. **Holdout contamination.** These labels were not used to tune retrieval, but any future use of the
   holdout rows for source selection or threshold choice would violate the 35/15 policy. Keep the holdout
   labels frozen until after the development run and human review.

## 11. Limitations

- Read-only audit; no files outside the two review outputs were created or changed.
- No internet access, embeddings, retrieval run, or automatic qrels finalization.
- Grades are document-level passage judgments, not exhaustive paragraph-level qrels. A grade 2 means the
  document contains a directly relevant passage, not that every paragraph is relevant.
- Chunk boundaries follow the V2 chunker; some chunks include boilerplate (`Document:`, `Kubernetes
  version:`, `Section:`) and template headings such as `{{% heading "prerequisites" %}}`. Excerpts are
  illustrative and trimmed for readability.
- Line numbers are raw-document line numbers. Chunk `start_line`/`end_line` are authoritative; a row that
  cites several chunks reports the overall min/max plus per-chunk ranges.
- Some questions depend on live incident evidence or scenario contracts that are outside the documentation
  corpus. The audit records only what the documentation says and keeps that separate from scenario rules.
- No human reviewer has approved these grades. They remain **provisional**.

## Appendix A. Document-version pairs inspected

| Version | Document | Candidates | Grade 2 | Grade 1 | Grade 0 |
| --- | --- | ---: | ---: | ---: | ---: |
| 1.36 | `concepts/configuration/configmap.md` | 4 | 3 | 1 | 0 |
| 1.36 | `concepts/configuration/liveness-readiness-startup-probes.md` | 4 | 2 | 2 | 0 |
| 1.36 | `concepts/configuration/manage-resources-containers.md` | 5 | 1 | 4 | 0 |
| 1.36 | `concepts/containers/images.md` | 4 | 0 | 4 | 0 |
| 1.36 | `concepts/scheduling-eviction/assign-pod-node.md` | 1 | 1 | 0 | 0 |
| 1.36 | `concepts/scheduling-eviction/kube-scheduler.md` | 4 | 0 | 3 | 1 |
| 1.36 | `concepts/workloads/pods/pod-lifecycle.md` | 16 | 8 | 7 | 1 |
| 1.36 | `tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md` | 1 | 1 | 0 | 0 |
| 1.36 | `tasks/configure-pod-container/configure-pod-configmap.md` | 3 | 2 | 1 | 0 |
| 1.36 | `tasks/debug/debug-application/debug-pods.md` | 14 | 0 | 5 | 9 |
| 1.36 | `tasks/debug/debug-application/debug-running-pod.md` | 3 | 1 | 2 | 0 |
| 1.37 | `concepts/configuration/configmap.md` | 4 | 2 | 2 | 0 |
| 1.37 | `concepts/configuration/manage-resources-containers.md` | 7 | 6 | 1 | 0 |
| 1.37 | `concepts/containers/images.md` | 5 | 2 | 3 | 0 |
| 1.37 | `concepts/scheduling-eviction/kube-scheduler.md` | 4 | 2 | 1 | 1 |
| 1.37 | `concepts/scheduling-eviction/taint-and-toleration.md` | 1 | 1 | 0 | 0 |
| 1.37 | `concepts/workloads/pods/pod-lifecycle.md` | 12 | 4 | 7 | 1 |
| 1.37 | `concepts/workloads/pods/probes.md` | 4 | 4 | 0 | 0 |
| 1.37 | `tasks/configure-pod-container/configure-liveness-readiness-startup-probes.md` | 2 | 0 | 2 | 0 |
| 1.37 | `tasks/configure-pod-container/configure-pod-configmap.md` | 3 | 3 | 0 | 0 |
| 1.37 | `tasks/configure-pod-container/pull-image-private-registry.md` | 1 | 1 | 0 | 0 |
| 1.37 | `tasks/debug/debug-application/debug-pods.md` | 6 | 0 | 0 | 6 |
| 1.37 | `tasks/debug/debug-application/debug-running-pod.md` | 5 | 2 | 3 | 0 |

## Appendix B. Audit trail and reproducibility

- Row order in `source-relevance-audit.csv` matches the 113-row order of
  `provisional_qrels_source_candidates.jsonl` (audit_index 1–113).
- Every grade-2/1 row records `question_id`, `source_path`, `kubernetes_version`, `proposed_grade`,
  `relevance_reason`, `section_heading`, source line start/end, exact `chunk_id`, chunk file path, and a
  short excerpt.
- Every grade-0/1 row records a better-source search result: either a same-version `FOUND` document with
  section, lines, chunk ID, excerpt and evidence note, or `NONE_FOUND` with the precise gap.
- No benchmark JSONL, qrels JSONL, manifest, raw file, parsed file, chunk file, schema, or application code
  was modified.

## Appendix C. Key artifacts

- Row-level audit: [`source-relevance-audit.csv`](source-relevance-audit.csv)
- This report: [`source-relevance-audit.md`](source-relevance-audit.md)
- Source candidates: `../provisional_qrels_source_candidates.jsonl`
- Benchmark: `../benchmark_master_50.jsonl`
- Manifest: `../../corpus/manifest.full.json`
- Raw corpus: `../../corpus/raw/kubernetes/`
- Parsed corpus: `../../corpus/parsed/kubernetes/`
- Chunks: `../../corpus/chunks_v2/kubernetes/v1.36/chunks.jsonl`, `.../v1.37/chunks.jsonl`

---

**Provisional — not human-approved. Do not finalize qrels from this audit without review.**
